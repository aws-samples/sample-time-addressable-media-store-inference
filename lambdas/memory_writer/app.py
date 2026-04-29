"""
memory_writer Lambda — Writes segment analysis events to AgentCore Memory.

Triggered by DynamoDB Streams on chunk-analysis table (INSERT events).
Maps TAMS concepts to AgentCore Memory:
  - Session ID = root flow_id (broadcast channel)
  - Actor ID   = sub flow_id (individual stream/feed)

For each new segment analysis, creates a conversational event in AgentCore Memory
containing the fused understanding, transcript, and visual analysis. The configured
memory strategies (semantic, summary) automatically extract long-term memories.
"""

import json
import os
import time
from datetime import datetime

import boto3
from boto3.dynamodb.types import TypeDeserializer

MEMORY_ID = os.environ.get("MEMORY_ID", "")
REGION = os.environ.get("AWS_REGION", "us-east-1")

_deserializer = TypeDeserializer()
_data_client = boto3.client("bedrock-agentcore", region_name=REGION)


def deserialize(record):
    """Convert DynamoDB stream image to Python dict."""
    return {k: _deserializer.deserialize(v) for k, v in record.items()}


def build_memory_event(item):
    """Build an AgentCore Memory event payload from a segment analysis item."""
    transcript = item.get("transcript", "")
    fused_summary = item.get("fused_summary", "")
    visual_scene = item.get("visual_scene", "")
    content_type = item.get("fused_content_type", "unknown")
    sentiment = item.get("fused_sentiment", "unknown")
    topics = item.get("audio_topics", [])
    transition = item.get("topic_transition", False)
    transition_reason = item.get("topic_transition_reason", "")
    start_fmt = item.get("stream_start_fmt", "?")
    end_fmt = item.get("stream_end_fmt", "?")
    segment_id = item.get("segment_id", "unknown")

    # Build a rich text representation for the memory event
    segment_text = (
        f"[Segment {segment_id} | {start_fmt} → {end_fmt} | "
        f"type={content_type} | sentiment={sentiment}]\n"
        f"Summary: {fused_summary}\n"
        f"Visual: {visual_scene}\n"
        f"Topics: {', '.join(topics) if topics else 'none'}"
    )
    if transition:
        segment_text += f"\nTOPIC TRANSITION: {transition_reason}"
    if transcript:
        segment_text += f"\nTranscript: {transcript[:500]}"

    # AgentCore Memory uses conversational events
    # We model this as: system reports segment analysis, assistant summarises
    payload = [
        {
            "conversational": {
                "role": "USER",
                "content": {"text": segment_text},
            }
        },
        {
            "conversational": {
                "role": "ASSISTANT",
                "content": {
                    "text": (
                        f"Segment analysed: {content_type} content, "
                        f"{sentiment} sentiment. {fused_summary}"
                    )
                },
            }
        },
    ]
    return payload


def lambda_handler(event, context):
    """Process DynamoDB Stream INSERT events and write to AgentCore Memory."""
    if not MEMORY_ID:
        print("MEMORY_ID not set, skipping")
        return {"statusCode": 200}

    written = 0
    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue

        new_image = record.get("dynamodb", {}).get("NewImage")
        if not new_image:
            continue

        item = deserialize(new_image)
        channel_id = item.get("channel_id", "")
        flow_id = item.get("flow_id", channel_id)

        if not channel_id or channel_id == "unknown":
            continue

        # Session ID = channel_id (root flow), Actor ID = flow_id (sub flow)
        session_id = channel_id
        actor_id = flow_id

        payload = build_memory_event(item)

        try:
            _data_client.create_event(
                memoryId=MEMORY_ID,
                actorId=actor_id,
                sessionId=session_id,
                eventTimestamp=datetime.now(),
                payload=payload,
            )
            written += 1
            print(
                f"Memory event written: session={session_id[:12]}... "
                f"actor={actor_id[:12]}... segment={item.get('segment_id', '?')}"
            )
        except Exception as e:
            print(f"Error writing memory event: {e}")

    print(f"Wrote {written} events to AgentCore Memory {MEMORY_ID}")
    return {"statusCode": 200}
