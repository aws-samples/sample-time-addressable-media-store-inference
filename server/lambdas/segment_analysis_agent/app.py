"""
segment_analysis_agent Lambda

Handles GET /agent/moments and GET /agent/segments.
Pure DynamoDB reads — no Bedrock or other AI services needed.

Query params:
  channel_ids  — comma-separated list of channel/flow IDs (required)
"""

import json
import os
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr

dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))

CHUNK_TABLE   = os.environ.get("DYNAMODB_TABLE", "tams-inference-chunk-analysis-dev")
MOMENTS_TABLE = os.environ.get("MOMENTS_TABLE", "tams-inference-key-moments-dev")
CHAPTERS_TABLE = os.environ.get("CHAPTERS_TABLE", "tams-inference-chapters-dev")
FLOWS_TABLE   = os.environ.get("FLOWS_TABLE", "tams-inference-flows-dev")
LOOKBACK_HOURS = int(os.environ.get("LOOKBACK_HOURS", "24"))


class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)


HEADERS = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}


def get_channel_ids(event):
    """Extract channel_ids from query params or body."""
    query = event.get("queryStringParameters") or {}
    ids = query.get("channel_ids", "")
    if ids:
        return [c.strip() for c in ids.split(",") if c.strip()]
    body = {}
    if event.get("body"):
        body = json.loads(event["body"]) if isinstance(event["body"], str) else event["body"]
    cid = body.get("channel_id") or query.get("channel_id")
    cids = body.get("channel_ids", [])
    if not cids and cid:
        cids = [cid]
    return cids


def handle_moments(channel_ids):
    """Return key moments for the given channels."""
    table = dynamodb.Table(MOMENTS_TABLE)
    all_moments = []
    for cid in channel_ids:
        resp = table.query(
            KeyConditionExpression="channel_id = :c",
            ExpressionAttributeValues={":c": cid},
        )
        all_moments.extend(resp.get("Items", []))

    # Filter out internal state records
    all_moments = [m for m in all_moments if m.get("moment_id") != "__state__"]
    # Sort by start_sec descending (latest first), keep top 20
    all_moments.sort(key=lambda x: float(x.get("start_sec", 0)), reverse=True)
    all_moments = all_moments[:20]
    # Re-sort chronologically for display
    all_moments.sort(key=lambda x: float(x.get("start_sec", 0)))

    moments_out = []
    for m in all_moments:
        moments_out.append({
            "moment_id":    m.get("moment_id", ""),
            "channel_id":   m.get("channel_id", ""),
            "moment_type":  m.get("moment_type", ""),
            "title":        m.get("title", ""),
            "description":  m.get("description", ""),
            "start_sec":    float(m.get("start_sec", 0)),
            "end_sec":      float(m.get("end_sec", 0)),
            "confidence":   float(m.get("confidence", 0)),
            "evidence":     m.get("evidence", ""),
            "detected_at":  m.get("detected_at", ""),
        })
    return {"statusCode": 200, "headers": HEADERS,
            "body": json.dumps({"moments": moments_out, "total": len(moments_out)}, cls=DecimalEncoder)}


def handle_segments(channel_ids):
    """Return latest 30 segment analysis for the given channels."""
    cutoff = str(int(time.time()) - LOOKBACK_HOURS * 3600)
    table = dynamodb.Table(CHUNK_TABLE)
    all_items = []
    MAX_SEGMENTS = 30

    for cid in channel_ids:
        kwargs = {
            "FilterExpression": Attr("channel_id").eq(cid) & Attr("timestamp").gte(cutoff),
            "Limit": 200,  # Scan at most 200 items per page to avoid timeout
        }
        while True:
            resp = table.scan(**kwargs)
            all_items.extend(resp.get("Items", []))
            # Stop early if we have enough — no need to scan the whole table
            if len(all_items) >= MAX_SEGMENTS * 2 or "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    segments_out = []
    for c in all_items:
        segments_out.append({
            "segment_key":      c.get("segment_key", ""),
            "segment_id":       c.get("segment_id", c.get("segment_key", "")),
            "channel_id":       c.get("channel_id", ""),
            "tams_timerange":   c.get("tams_timerange", ""),
            "stream_start_sec": float(c.get("stream_start_sec", 0) or 0),
            "stream_end_sec":   float(c.get("stream_end_sec", 0) or 0),
            "stream_start_fmt": c.get("stream_start_fmt", ""),
            "stream_end_fmt":   c.get("stream_end_fmt", ""),
            "duration_seconds": float(c.get("duration_seconds", 0) or 0),
            "timestamp":        c.get("timestamp", ""),
            "fused_summary":    c.get("fused_summary", ""),
            "fused_content_type": c.get("fused_content_type", "unknown"),
            "fused_sentiment":  c.get("fused_sentiment", "unknown"),
            "fused_events":     c.get("fused_events", ""),
            "topic_transition": bool(c.get("topic_transition", False)),
            "topic_transition_reason": c.get("topic_transition_reason", ""),
            "transcript":       c.get("transcript", "")[:300],
            "audio_topics":     list(c.get("audio_topics", [])),
            "visual_scene":     c.get("visual_scene", ""),
            "visual_frames":    list(c.get("visual_frames", [])),
            "nova_model":       c.get("nova_model", ""),
            "iframe_count":     int(c.get("iframe_count", 0) or 0),
            "inference_duration_sec": float(c.get("inference_duration_sec", 0) or 0),
        })

    segments_out.sort(key=lambda x: x["stream_start_sec"], reverse=True)
    segments_out = segments_out[:30]
    return {"statusCode": 200, "headers": HEADERS,
            "body": json.dumps({"segments": segments_out, "total": len(segments_out)}, cls=DecimalEncoder)}


def handle_chapters(channel_ids):
    """Return chapters for the given channels."""
    table = dynamodb.Table(CHAPTERS_TABLE)
    all_chapters = []
    for cid in channel_ids:
        resp = table.query(
            KeyConditionExpression="channel_id = :c",
            ExpressionAttributeValues={":c": cid},
        )
        all_chapters.extend(resp.get("Items", []))

    # Filter out state records, keep finalized + open, latest 20 descending
    all_chapters = [c for c in all_chapters if c.get("chapter_id") != "__state__" and c.get("status") in ("finalized", "open")]
    all_chapters.sort(key=lambda x: float(x.get("start_sec", 0)), reverse=True)
    all_chapters = all_chapters[:20]

    chapters_out = []
    for c in all_chapters:
        chapters_out.append({
            "chapter_id":    c.get("chapter_id", ""),
            "channel_id":   c.get("channel_id", ""),
            "title":        c.get("title", ""),
            "description":  c.get("description", ""),
            "status":       c.get("status", ""),
            "start_sec":    float(c.get("start_sec", 0)),
            "end_sec":      float(c.get("end_sec", 0)),
            "start_fmt":    c.get("start_fmt", ""),
            "end_fmt":      c.get("end_fmt", ""),
            "segment_count": int(c.get("segment_count", 0)),
            "created_at":   c.get("created_at", ""),
            "finalized_at": c.get("finalized_at", ""),
        })
    return {"statusCode": 200, "headers": HEADERS,
            "body": json.dumps({"chapters": chapters_out, "total": len(chapters_out)}, cls=DecimalEncoder)}


def handle_flows():
    """Return all registered flow IDs from the flows table."""
    table = dynamodb.Table(FLOWS_TABLE)
    all_flows = []
    kwargs = {}
    while True:
        resp = table.scan(**kwargs)
        all_flows.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    flows_out = []
    for f in all_flows:
        flows_out.append({
            "flow_id":          f.get("flow_id", ""),
            "source_id":        f.get("source_id", ""),
            "label":            f.get("label", ""),
            "description":      f.get("description", ""),
            "format":           f.get("format", ""),
            "flow_collection":  list(f.get("flow_collection", [])),
            "created":          f.get("created", ""),
            "created_at":       f.get("created_at", ""),
        })
    flows_out.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return {"statusCode": 200, "headers": HEADERS,
            "body": json.dumps({"flows": flows_out, "total": len(flows_out)}, cls=DecimalEncoder)}


def lambda_handler(event, context):
    path = event.get("rawPath") or event.get("path") or ""

    # /agent/flows doesn't require channel_ids
    if path.endswith("/flows"):
        return handle_flows()

    channel_ids = get_channel_ids(event)

    if not channel_ids:
        return {"statusCode": 400, "headers": HEADERS,
                "body": json.dumps({"error": "channel_ids query parameter required"})}

    if path.endswith("/moments"):
        return handle_moments(channel_ids)
    elif path.endswith("/segments"):
        return handle_segments(channel_ids)
    elif path.endswith("/chapters"):
        return handle_chapters(channel_ids)
    else:
        return {"statusCode": 404, "headers": HEADERS,
                "body": json.dumps({"error": f"Unknown path: {path}"})}
