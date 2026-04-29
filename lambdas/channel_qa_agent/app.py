"""
channel_qa_agent Lambda

Takes a channel_id + question, fetches all inferences from live-chunk-analysis,
builds context, and answers the question using Nova.

Invoke via API Gateway:
  POST /qa
  { "channel_id": "ed4650cf-...", "question": "What topics were discussed?" }

Returns:
  { "answer": "...", "channel_id": "...", "chunks_used": N }
"""

import json
import os
import re
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr

# Custom JSON encoder to handle DynamoDB Decimal types
class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)

dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
bedrock  = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))

TABLE      = os.environ.get("DYNAMODB_TABLE", "live-chunk-analysis")
NOVA_MODEL = os.environ.get("NOVA_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
LOOKBACK_HOURS = int(os.environ.get("LOOKBACK_HOURS", "2"))


def fetch_chunks_multi(channel_ids, bearer_token=None):
    """Fetch chunks for multiple channel/flow IDs, last LOOKBACK_HOURS. Caps at 60 chunks."""
    cutoff = str(int(time.time()) - LOOKBACK_HOURS * 3600)
    table  = dynamodb.Table(TABLE)
    all_items = []
    MAX_CHUNKS = 60  # Cap to avoid timeout on large tables

    for fid in channel_ids:
        kwargs = {
            "FilterExpression": Attr("channel_id").eq(fid) & Attr("timestamp").gte(cutoff),
            "Limit": 200,
        }
        while True:
            resp = table.scan(**kwargs)
            all_items.extend(resp.get("Items", []))
            if len(all_items) >= MAX_CHUNKS or "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        print(f"  {fid}: {len(all_items)} chunks (capped at {MAX_CHUNKS})")
    return sorted(all_items, key=lambda x: int(x.get("chunk_idx", 0)))


def fetch_chunks(channel_id, bearer_token=None):
    """Fetch chunks for channel_id and all sub-flows, last LOOKBACK_HOURS."""
    cutoff   = str(int(time.time()) - LOOKBACK_HOURS * 3600)
    table    = dynamodb.Table(TABLE)
    flow_ids = resolve_flow_ids(channel_id, bearer_token)
    print(f"Querying DynamoDB for flow_ids: {flow_ids}")

    all_items = []
    for fid in flow_ids:
        items, kwargs = [], {
            "FilterExpression": Attr("channel_id").eq(fid) & Attr("timestamp").gte(cutoff)
        }
        while True:
            resp = table.scan(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        print(f"  {fid}: {len(items)} chunks")
        all_items.extend(items)

    return sorted(all_items, key=lambda x: int(x.get("chunk_idx", 0)))


def build_context(chunks):
    lines = []
    for i, c in enumerate(chunks):
        t0    = c.get("stream_start_fmt", "?")
        t1    = c.get("stream_end_fmt", "?")
        s0    = float(c.get("stream_start_sec", 0))
        s1    = float(c.get("stream_end_sec", 0))
        fsum  = c.get("fused_summary", "")[:200]
        tx    = c.get("transcript", "")[:150]
        vtype = c.get("fused_content_type", "?")
        fsent = c.get("fused_sentiment", "?")
        topics = c.get("audio_topics", [])
        transition = c.get("topic_transition", False)
        transition_reason = c.get("topic_transition_reason", "")

        # Per-frame summary (description + scene_change flag)
        frames = c.get("visual_frames", [])
        frame_lines = []
        for f in frames:
            sc = "⚡SCENE_CHANGE" if f.get("scene_change") else ""
            txt = f.get("text_on_screen", "")
            frame_lines.append(
                f"    frame {f.get('frame_index','')} @{f.get('abs_time_sec','?')}s: "
                f"{f.get('description','')[:80]} {sc}"
                + (f" | text: \"{txt}\"" if txt else "")
            )
        frame_summary = "\n".join(frame_lines) if frame_lines else "    (no frame data)"

        transition_note = f" ⚡TOPIC_TRANSITION: {transition_reason}" if transition else ""
        lines.append(
            f"[chunk={i} time={t0}→{t1} start_sec={s0:.3f} end_sec={s1:.3f}] "
            f"type={vtype} sentiment={fsent}{transition_note}\n"
            f"  summary: {fsum}\n"
            f"  transcript: {tx}\n"
            f"  topics: {topics}\n"
            f"  frames:\n{frame_summary}"
        )
    return "\n\n".join(lines)


def answer_question(channel_id, question, chunks):
    total_sec = sum(float(c.get("duration_seconds", 0)) for c in chunks)
    h, r = divmod(total_sec, 3600)
    m, s = divmod(r, 60)
    duration = f"{int(h):02d}:{int(m):02d}:{s:05.2f}"

    context = build_context(chunks)

    prompt = f"""You are an AI assistant analysing a live broadcast channel. You have per-segment inferences below.

Channel ID : {channel_id}
Segments   : {len(chunks)}
Duration   : {duration}

=== SEGMENT ANALYSIS ===
Each line: [chunk=N time=HH:MM:SS→HH:MM:SS start_sec=F end_sec=F] type sentiment
  summary / transcript / topics

{context}

=== QUESTION ===
{question}

=== INSTRUCTIONS ===
Answer the question clearly and concisely, referencing timestamps where helpful."""

    resp = bedrock.invoke_model(
        modelId=NOVA_MODEL,
        body=json.dumps({
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": 1024, "temperature": 0.3},
        }),
        contentType="application/json",
        accept="application/json",
    )
    raw = json.loads(resp["body"].read())["output"]["message"]["content"][0]["text"].strip()
    print(f"Nova raw response (last 300): ...{raw[-300:]}")

    return raw


def lambda_handler(event, context):
    # Handle both direct invocation and API Gateway
    if "body" in event:
        body = json.loads(event["body"]) if isinstance(event["body"], str) else event["body"]
    else:
        body = event

    # Route by path
    path = event.get("rawPath") or event.get("path") or "/qa"

    # Support both GET (query params) and POST (body) for channel_id/channel_ids
    query_params = event.get("queryStringParameters") or {}
    channel_id  = body.get("channel_id") or query_params.get("channel_id")
    channel_ids = body.get("channel_ids", [])
    if not channel_ids and query_params.get("channel_ids"):
        channel_ids = query_params["channel_ids"].split(",")
    if not channel_ids and channel_id:
        channel_ids = [channel_id]

    headers_out = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}
    headers_in  = event.get("headers", {}) if "body" in event else {}
    bearer_token = headers_in.get("authorization") or headers_in.get("Authorization", "")

    # ── /moments — return key moments for the channel ────────────────────────
    if path.endswith("/moments"):
        if not channel_ids:
            return {"statusCode": 400, "headers": headers_out,
                    "body": json.dumps({"error": "channel_ids required"})}
        moments_table = dynamodb.Table("live-key-moments")
        all_moments = []
        for cid in channel_ids:
            resp = moments_table.query(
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
        return {"statusCode": 200, "headers": headers_out,
                "body": json.dumps({"moments": moments_out, "total": len(moments_out)}, cls=DecimalEncoder)}

    # ── /segments — return raw segment list for the table view ───────────────
    if path.endswith("/segments"):
        if not channel_ids:
            return {"statusCode": 400, "headers": headers_out,
                    "body": json.dumps({"error": "channel_ids required"})}
        chunks = fetch_chunks_multi(channel_ids, bearer_token)
        # Return lightweight projection — no analysis_raw blob
        segments_out = []
        for c in chunks:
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
        # Sort by stream_start_sec
        # Sort descending (latest first), keep last 30, return newest first
        segments_out.sort(key=lambda x: x["stream_start_sec"], reverse=True)
        segments_out = segments_out[:30]
        return {"statusCode": 200, "headers": headers_out,
                "body": json.dumps({"segments": segments_out, "total": len(segments_out)}, cls=DecimalEncoder)}

    # ── /qa — answer a question ───────────────────────────────────────────────
    question = body.get("question")
    if not channel_ids or not question:
        return {
            "statusCode": 400,
            "headers": headers_out,
            "body": json.dumps({"error": "channel_id (or channel_ids) and question are required"}),
        }

    primary_channel = channel_ids[0]
    print(f"QA: channel_ids={channel_ids} question={question[:100]}")

    chunks = fetch_chunks_multi(channel_ids, bearer_token)
    if not chunks:
        return {
            "statusCode": 404,
            "headers": headers_out,
            "body": json.dumps({
                "answer": f"No inference data found for the provided flow IDs in the last {LOOKBACK_HOURS} hour(s). The channel may not have been analysed yet.",
                "channel_id": primary_channel,
                "chunks_used": 0,
            }),
        }

    answer = answer_question(primary_channel, question, chunks)
    print(f"Answer: {answer[:200]}")

    return {
        "statusCode": 200,
        "headers": headers_out,
        "body": json.dumps({
            "answer": answer,
            "channel_id": primary_channel,
            "chunks_used": len(chunks),
        }),
    }
