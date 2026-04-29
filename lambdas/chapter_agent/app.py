"""
chapter_agent Lambda — Rolling chapter detection from segment analysis.

Triggered by DynamoDB Streams on chunk-analysis table (INSERT events).

Strategy:
  1. On each new segment, load the channel's chapter state from chapters table
  2. Fetch segments since the last finalized chapter's end_sec
  3. Ask Nova: does this block of segments form a coherent chapter, or has a
     new topic started?
  4. If topic transition detected → finalize current chapter (set end_sec),
     start a new open chapter
  5. If same topic continues → update the open chapter's end_sec

DynamoDB Schema (chapters table):
  PK: channel_id
  SK: chapter_id (ch-001, ch-002, ... or __state__)

  __state__ record tracks:
    - open_chapter_id: current open chapter
    - chapter_counter: next chapter number
    - last_processed_sec: end_sec of last processed segment
"""

import hashlib
import json
import os
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr
from boto3.dynamodb.types import TypeDeserializer

dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
bedrock = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))

ANALYSIS_TABLE = os.environ.get("ANALYSIS_TABLE", "tams-inference-chunk-analysis-dev")
CHAPTERS_TABLE = os.environ.get("CHAPTERS_TABLE", "tams-inference-chapters-dev")
NOVA_MODEL = os.environ.get("NOVA_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
LOOKBACK_SEC = int(os.environ.get("LOOKBACK_SEC", "7200"))
MIN_SEGMENTS_FOR_CHAPTER = 3

STATE_SK = "__state__"
_deserializer = TypeDeserializer()


def deserialize(record):
    return {k: _deserializer.deserialize(v) for k, v in record.items()}


# ── State management ──────────────────────────────────────────────────────────

def get_channel_state(channel_id):
    """Get the chapter state for a channel."""
    table = dynamodb.Table(CHAPTERS_TABLE)
    resp = table.get_item(Key={"channel_id": channel_id, "chapter_id": STATE_SK})
    item = resp.get("Item", {})
    return {
        "open_chapter_id": item.get("open_chapter_id", ""),
        "chapter_counter": int(item.get("chapter_counter", 0)),
        "last_processed_sec": float(item.get("last_processed_sec", -1)),
    }


def save_channel_state(channel_id, open_chapter_id, chapter_counter, last_processed_sec):
    table = dynamodb.Table(CHAPTERS_TABLE)
    table.put_item(Item={
        "channel_id": channel_id,
        "chapter_id": STATE_SK,
        "open_chapter_id": open_chapter_id,
        "chapter_counter": chapter_counter,
        "last_processed_sec": Decimal(str(round(last_processed_sec, 3))),
        "updated_at": str(int(time.time())),
    })


# ── Chapter CRUD ──────────────────────────────────────────────────────────────

def get_open_chapter(channel_id, chapter_id):
    """Get the current open chapter."""
    if not chapter_id:
        return None
    table = dynamodb.Table(CHAPTERS_TABLE)
    resp = table.get_item(Key={"channel_id": channel_id, "chapter_id": chapter_id})
    return resp.get("Item")


def create_chapter(channel_id, chapter_id, title, description, start_sec, end_sec, token_details=None):
    table = dynamodb.Table(CHAPTERS_TABLE)
    item = {
        "channel_id": channel_id,
        "chapter_id": chapter_id,
        "title": title,
        "description": description,
        "status": "open",
        "start_sec": Decimal(str(round(start_sec, 3))),
        "end_sec": Decimal(str(round(end_sec, 3))),
        "start_fmt": _fmt_sec(start_sec),
        "end_fmt": _fmt_sec(end_sec),
        "segment_count": 0,
        "created_at": str(int(time.time())),
        "nova_model": NOVA_MODEL,
        "token_details": json.dumps(token_details or {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}),
    }
    table.put_item(Item=item)
    print(f"  Created chapter {chapter_id}: '{title}' [{_fmt_sec(start_sec)}→{_fmt_sec(end_sec)}]")
    return item


def finalize_chapter(channel_id, chapter_id, end_sec, title=None, description=None, segment_count=0):
    table = dynamodb.Table(CHAPTERS_TABLE)
    update_expr = "SET #st = :st, end_sec = :es, end_fmt = :ef, finalized_at = :fa, segment_count = :sc"
    expr_values = {
        ":st": "finalized",
        ":es": Decimal(str(round(end_sec, 3))),
        ":ef": _fmt_sec(end_sec),
        ":fa": str(int(time.time())),
        ":sc": segment_count,
    }
    expr_names = {"#st": "status"}

    if title:
        update_expr += ", title = :t"
        expr_values[":t"] = title
    if description:
        update_expr += ", description = :d"
        expr_values[":d"] = description

    table.update_item(
        Key={"channel_id": channel_id, "chapter_id": chapter_id},
        UpdateExpression=update_expr,
        ExpressionAttributeValues=expr_values,
        ExpressionAttributeNames=expr_names,
    )
    print(f"  Finalized chapter {chapter_id} at {_fmt_sec(end_sec)} ({segment_count} segments)")


def update_chapter_end(channel_id, chapter_id, end_sec, segment_count):
    table = dynamodb.Table(CHAPTERS_TABLE)
    table.update_item(
        Key={"channel_id": channel_id, "chapter_id": chapter_id},
        UpdateExpression="SET end_sec = :es, end_fmt = :ef, segment_count = :sc",
        ExpressionAttributeValues={
            ":es": Decimal(str(round(end_sec, 3))),
            ":ef": _fmt_sec(end_sec),
            ":sc": segment_count,
        },
    )


def _fmt_sec(s):
    if s is None or s < 0:
        return "?"
    s = float(s)
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}"


# ── Fetch segments ────────────────────────────────────────────────────────────

def fetch_segments_after(channel_id, after_sec):
    """Fetch segments with stream_start_sec > after_sec, sorted chronologically."""
    table = dynamodb.Table(ANALYSIS_TABLE)
    cutoff = str(int(time.time()) - LOOKBACK_SEC)
    items = []
    kwargs = {
        "FilterExpression": Attr("channel_id").eq(channel_id) & Attr("timestamp").gte(cutoff),
        "Limit": 200,
    }
    while True:
        resp = table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        if len(items) >= 100 or "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    # Filter to segments after the watermark
    filtered = [i for i in items if float(i.get("stream_start_sec", 0)) > after_sec]
    filtered.sort(key=lambda x: float(x.get("stream_start_sec", 0)))
    return filtered


def build_segment_context(segments):
    """Build a compact context string from segments for Nova."""
    lines = []
    for i, seg in enumerate(segments):
        s0 = float(seg.get("stream_start_sec", 0))
        s1 = float(seg.get("stream_end_sec", 0))
        fsum = seg.get("fused_summary", "")[:200]
        topics = seg.get("audio_topics", [])
        transition = " ⚡TRANSITION" if seg.get("topic_transition") else ""
        tx = seg.get("transcript", "")[:150]
        lines.append(
            f"[{_fmt_sec(s0)}→{_fmt_sec(s1)}]{transition} "
            f"topics={topics} | {fsum}"
        )
        if tx:
            lines.append(f"  transcript: {tx}")
    return "\n".join(lines)


# ── Nova chapter analysis ─────────────────────────────────────────────────────

def analyse_chapter_boundary(segments, open_chapter):
    """Ask Nova if the segments continue the current chapter or start a new one."""
    context = build_segment_context(segments)
    first_sec = float(segments[0].get("stream_start_sec", 0))
    last_sec = float(segments[-1].get("stream_end_sec", 0))

    current_chapter_info = ""
    if open_chapter:
        current_chapter_info = (
            f"Current open chapter: '{open_chapter.get('title') or 'untitled'}'\n"
            f"  Description: {(open_chapter.get('description') or '')[:200]}\n"
            f"  Started at: {open_chapter.get('start_fmt') or '?'}\n"
        )

    prompt = f"""You are a broadcast chapter detector. Analyse these segments and determine
if they continue the current chapter topic or if a new chapter has started.

{current_chapter_info}
=== NEW SEGMENTS ({len(segments)} segments, {_fmt_sec(first_sec)} → {_fmt_sec(last_sec)}) ===
{context}

=== TASK ===
Determine:
1. Do these segments continue the SAME topic as the current chapter, or has a NEW topic started?
2. If same topic: provide an updated title and description for the chapter.
3. If new topic: provide a title and description for the NEW chapter, and a final
   title/description for the chapter being closed.

Output ONLY valid JSON:
{{
  "transition": true or false,
  "current_chapter_update": {{
    "title": "updated title for current/closing chapter",
    "description": "1-2 sentence description"
  }},
  "new_chapter": {{
    "title": "title for new chapter (only if transition=true)",
    "description": "1-2 sentence description (only if transition=true)"
  }},
  "reasoning": "brief explanation"
}}"""

    try:
        resp = bedrock.invoke_model(
            modelId=NOVA_MODEL,
            body=json.dumps({
                "messages": [{"role": "user", "content": [{"text": prompt}]}],
                "inferenceConfig": {"maxTokens": 500, "temperature": 0.1},
            }),
            contentType="application/json",
            accept="application/json",
        )
        resp_body = json.loads(resp["body"].read())
        output = resp_body.get("output")
        if not output:
            print(f"  Nova: no output in response")
            return {"transition": False, "current_chapter_update": {}, "new_chapter": {},
                    "reasoning": "no output", "_token_details": {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}}

        msg = output.get("message")
        if not msg or not msg.get("content"):
            print(f"  Nova: no message content in response")
            return {"transition": False, "current_chapter_update": {}, "new_chapter": {},
                    "reasoning": "no message content", "_token_details": {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}}

        raw = msg["content"][0]["text"].strip()
        clean = raw.lstrip("```json").lstrip("```").rstrip("```").strip()
        result = json.loads(clean)

        usage = resp_body.get("usage", {})
        result["_token_details"] = {
            "model": NOVA_MODEL,
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
        }
        print(f"  Nova: transition={result.get('transition')} | "
              f"tokens_in={result['_token_details']['input_tokens']} "
              f"tokens_out={result['_token_details']['output_tokens']} | "
              f"{result.get('reasoning', '')[:100]}")
        return result
    except json.JSONDecodeError as e:
        print(f"  Nova JSON parse error: {e}")
        return {"transition": False, "current_chapter_update": {}, "new_chapter": {},
                "reasoning": f"JSON parse error: {e}",
                "_token_details": {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}}
    except Exception as e:
        print(f"  Nova error: {e}")
        return {"transition": False, "current_chapter_update": {}, "new_chapter": {},
                "reasoning": f"error: {e}",
                "_token_details": {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}}


# ── Handler ───────────────────────────────────────────────────────────────────

def process_channel(channel_id):
    """Process chapter detection for a channel."""
    state = get_channel_state(channel_id)
    print(f"  State: open={state['open_chapter_id']} counter={state['chapter_counter']} "
          f"last_sec={state['last_processed_sec']:.1f}")

    # Fetch segments after the last processed point
    segments = fetch_segments_after(channel_id, state["last_processed_sec"])
    if len(segments) < MIN_SEGMENTS_FOR_CHAPTER:
        print(f"  Only {len(segments)} new segments, need {MIN_SEGMENTS_FOR_CHAPTER}. Skipping.")
        return

    # Cap segments to avoid exceeding Nova's context — use only the latest batch
    MAX_SEGMENTS_PER_BATCH = 20
    if len(segments) > MAX_SEGMENTS_PER_BATCH:
        print(f"  Capping {len(segments)} segments to latest {MAX_SEGMENTS_PER_BATCH}")
        segments = segments[-MAX_SEGMENTS_PER_BATCH:]

    last_seg_end = float(segments[-1].get("stream_end_sec", 0) or 0)
    first_seg_start = float(segments[0].get("stream_start_sec", 0) or 0)
    print(f"  {len(segments)} segments: {_fmt_sec(first_seg_start)} → {_fmt_sec(last_seg_end)}")

    # Get current open chapter (may be None if state is stale or first run)
    open_chapter = get_open_chapter(channel_id, state["open_chapter_id"])
    print(f"  open_chapter lookup: id={state['open_chapter_id']} found={open_chapter is not None}")
    if state["open_chapter_id"] and not open_chapter:
        print(f"  Open chapter {state['open_chapter_id']} not found (stale state), resetting")
        state["open_chapter_id"] = ""

    # Ask Nova about chapter boundaries
    print(f"  Calling Nova with {len(segments)} segments...")
    analysis = analyse_chapter_boundary(segments, open_chapter)
    print(f"  Nova returned: transition={analysis.get('transition')} keys={list(analysis.keys())}")
    transition = analysis.get("transition", False)
    current_update = analysis.get("current_chapter_update") or {}
    new_chapter_info = analysis.get("new_chapter") or {}
    print(f"  current_update={current_update} new_chapter_info={new_chapter_info}")

    if not open_chapter:
        # First chapter or reset — create it
        state["chapter_counter"] += 1
        chapter_id = f"ch-{state['chapter_counter']:03d}"
        title = current_update.get("title") or new_chapter_info.get("title") or f"Chapter {state['chapter_counter']}"
        desc = current_update.get("description") or new_chapter_info.get("description") or ""
        first_sec = float(segments[0].get("stream_start_sec", 0) or 0)
        print(f"  Creating first chapter: {chapter_id} title='{title}' start={first_sec} end={last_seg_end}")

        create_chapter(channel_id, chapter_id, title, desc, first_sec, last_seg_end, analysis.get("_token_details"))
        save_channel_state(channel_id, chapter_id, state["chapter_counter"], last_seg_end)

    elif transition:
        # Finalize current chapter, start new one
        transition_sec = last_seg_end
        for seg in segments:
            if seg.get("topic_transition"):
                transition_sec = float(seg.get("stream_start_sec", last_seg_end))
                break

        finalize_chapter(
            channel_id, state["open_chapter_id"],
            end_sec=transition_sec,
            title=current_update.get("title"),
            description=current_update.get("description"),
            segment_count=len(segments),
        )

        # Create new chapter
        state["chapter_counter"] += 1
        new_id = f"ch-{state['chapter_counter']:03d}"
        new_title = new_chapter_info.get("title", f"Chapter {state['chapter_counter']}")
        new_desc = new_chapter_info.get("description", "")

        create_chapter(channel_id, new_id, new_title, new_desc, transition_sec, last_seg_end, analysis.get("_token_details"))
        save_channel_state(channel_id, new_id, state["chapter_counter"], last_seg_end)

    else:
        # Same topic — update the open chapter's end time
        update_chapter_end(channel_id, state["open_chapter_id"], last_seg_end, len(segments))
        if current_update.get("title"):
            table = dynamodb.Table(CHAPTERS_TABLE)
            update_expr = "SET title = :t"
            expr_values = {":t": current_update["title"]}
            if current_update.get("description"):
                update_expr += ", description = :d"
                expr_values[":d"] = current_update["description"]
            table.update_item(
                Key={"channel_id": channel_id, "chapter_id": state["open_chapter_id"]},
                UpdateExpression=update_expr,
                ExpressionAttributeValues=expr_values,
            )
        save_channel_state(channel_id, state["open_chapter_id"], state["chapter_counter"], last_seg_end)
        print(f"  Chapter {state['open_chapter_id']} continues → {_fmt_sec(last_seg_end)}")


def lambda_handler(event, context):
    """Process DynamoDB Stream INSERT events for chapter detection."""
    import traceback
    channels = set()

    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        new_image = record.get("dynamodb", {}).get("NewImage")
        if not new_image:
            continue
        item = deserialize(new_image)
        channel_id = item.get("channel_id", "")
        if channel_id and channel_id != "unknown":
            channels.add(channel_id)

    for channel_id in channels:
        print(f"\n=== Chapter detection: {channel_id} ===")
        try:
            process_channel(channel_id)
        except Exception as e:
            print(f"  Error: {e}")
            print(f"  Traceback: {traceback.format_exc()}")

    return {"statusCode": 200}
