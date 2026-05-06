"""
key_moments_agent Lambda

Triggered by DynamoDB Streams on live-chunk-analysis (INSERT only).

Strategy:
  - A topic block is CLOSED when a segment with topic_transition=True arrives.
  - We identify the closed block (segments from last transition → this transition).
  - We check a state record in live-key-moments (PK=channel_id, SK="__state__")
    to see the last processed block end time.
  - We only analyse segments AFTER the last processed block end — i.e. the
    incremental content since the last freeze.
  - After saving moments, we update __state__ with the new processed_up_to_sec.
  - This guarantees:
      * Each closed block is processed exactly once
      * Only new/incremental content is ever analysed
      * Existing moments are passed as context so Nova never repeats them
      * No overlap in the timeline
"""

import hashlib
import json
import os
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeDeserializer

dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
bedrock  = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))

ANALYSIS_TABLE = os.environ.get("ANALYSIS_TABLE", "live-chunk-analysis")
MOMENTS_TABLE  = os.environ.get("MOMENTS_TABLE", "live-key-moments")
NOVA_MODEL     = os.environ.get("NOVA_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
LOOKBACK_SEC   = int(os.environ.get("LOOKBACK_SEC", "7200"))  # 2h history

STATE_SK = "__state__"   # special sort key for the per-channel state record

_deserializer = TypeDeserializer()


def deserialize(record):
    return {k: _deserializer.deserialize(v) for k, v in record.items()}


def moment_id(channel_id, start_sec):
    key = f"{channel_id}:{round(float(start_sec), 1)}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


# ── State management ──────────────────────────────────────────────────────────

def get_channel_state(channel_id):
    """
    Returns the state record for this channel.
    processed_up_to_sec: the stream_end_sec of the last fully-processed block.
    """
    table = dynamodb.Table(MOMENTS_TABLE)
    resp  = table.get_item(Key={"channel_id": channel_id, "moment_id": STATE_SK})
    item  = resp.get("Item", {})
    return {
        "processed_up_to_sec":       float(item.get("processed_up_to_sec", -1)),
        "processed_up_to_timestamp": int(item.get("processed_up_to_timestamp", 0)),
    }


def save_channel_state(channel_id, processed_up_to_sec, processed_up_to_timestamp=0):
    table = dynamodb.Table(MOMENTS_TABLE)
    table.put_item(Item={
        "channel_id":                  channel_id,
        "moment_id":                   STATE_SK,
        "processed_up_to_sec":         Decimal(str(round(processed_up_to_sec, 3))),
        "processed_up_to_timestamp":   processed_up_to_timestamp,
        "updated_at":                  str(int(time.time())),
    })
    print(f"  State updated: processed_up_to_sec={processed_up_to_sec:.1f}s "
          f"ts={processed_up_to_timestamp}")


# ── Fetch segments ────────────────────────────────────────────────────────────

def fetch_all_segments(channel_id):
    """Fetch all segments for this channel in the last LOOKBACK_SEC, sorted by wall-clock timestamp."""
    table  = dynamodb.Table(ANALYSIS_TABLE)
    cutoff = str(int(time.time()) - LOOKBACK_SEC)
    items, kwargs = [], {
        "FilterExpression": "channel_id = :c AND #ts >= :t",
        "ExpressionAttributeNames": {"#ts": "timestamp"},
        "ExpressionAttributeValues": {":c": channel_id, ":t": cutoff},
    }
    while True:
        resp = table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    # Detect if stream_start_sec is reliable (not all 0)
    start_secs = [float(i.get("stream_start_sec", 0)) for i in items]
    all_zero = len(set(round(s, 1) for s in start_secs)) <= 1

    if all_zero:
        # Fall back to wall-clock ordering
        items.sort(key=lambda x: int(x.get("timestamp", 0)))
        print(f"  Using wall-clock ordering (stream_start_sec unreliable)")
    else:
        items.sort(key=lambda x: float(x.get("stream_start_sec", 0)))

    return items, all_zero


def extract_incremental_block(all_segments, transition_item, state, all_zero):
    """
    Extract segments that belong to the closed topic block.
    Uses timestamp watermark when stream_start_sec is unreliable (all_zero=True).
    """
    processed_up_to_ts  = state["processed_up_to_timestamp"]
    processed_up_to_sec = state["processed_up_to_sec"]

    trans_ts  = int(transition_item.get("timestamp", 0))
    trans_sec = float(transition_item.get("stream_start_sec", 0))

    # Find transition index
    trans_idx = None
    for i, s in enumerate(all_segments):
        if all_zero:
            if int(s.get("timestamp", 0)) == trans_ts:
                trans_idx = i
                break
        else:
            if abs(float(s.get("stream_start_sec", -999)) - trans_sec) < 1.5:
                trans_idx = i
                break

    if trans_idx is None:
        print(f"  Could not find transition segment")
        return [], trans_ts, trans_sec

    block_end_ts  = int(all_segments[trans_idx].get("timestamp", trans_ts))
    block_end_sec = float(all_segments[trans_idx].get("stream_end_sec",
                          all_segments[trans_idx].get("stream_start_sec", trans_sec)))

    # Collect segments after the watermark up to and including the transition
    block = []
    for s in all_segments[:trans_idx + 1]:
        if all_zero:
            if int(s.get("timestamp", 0)) > processed_up_to_ts:
                block.append(s)
        else:
            if float(s.get("stream_start_sec", 0)) > processed_up_to_sec:
                block.append(s)

    if block:
        print(f"  Incremental block: {len(block)} segments "
              f"(after ts={processed_up_to_ts} / sec={processed_up_to_sec:.1f}s)")
    else:
        print(f"  No new segments after watermark")

    return block, block_end_ts, block_end_sec


# ── Fetch existing moments ────────────────────────────────────────────────────

def fetch_existing_moments(channel_id):
    table = dynamodb.Table(MOMENTS_TABLE)
    resp  = table.query(KeyConditionExpression=Key("channel_id").eq(channel_id))
    items = [i for i in resp.get("Items", []) if i.get("moment_id") != STATE_SK]
    items.sort(key=lambda x: float(x.get("start_sec", 0)))
    return items


# ── Build context ─────────────────────────────────────────────────────────────

def build_block_context(segments):
    """Build rich context including full frame timeline and timed transcript."""
    lines = []
    full_transcript_parts = []

    for i, seg in enumerate(sorted(segments, key=lambda x: int(x.get("timestamp", 0)))):
        s0     = float(seg.get("stream_start_sec", 0))
        s1     = float(seg.get("stream_end_sec", 0))
        ts_wall = int(seg.get("timestamp", 0))
        fsum   = seg.get("fused_summary", "")[:200]
        topics = seg.get("audio_topics", [])
        trans  = " ⚡TRANSITION" if seg.get("topic_transition") else ""
        # Use segment index as time label when stream_start_sec is unreliable
        time_label = f"seg{i}" if s0 == 0.0 else f"{s0:.1f}s→{s1:.1f}s"

        # Use timed transcript segments if available, else flat transcript
        tx_segs_raw = seg.get("transcript_segments", "[]")
        try:
            tx_segs = json.loads(tx_segs_raw) if isinstance(tx_segs_raw, str) else tx_segs_raw
        except Exception:
            tx_segs = []

        if tx_segs:
            for ts in tx_segs:
                abs_start = round(s0 + float(ts.get("start") or 0), 2)
                abs_end   = round(s0 + float(ts.get("end") or 0), 2)
                full_transcript_parts.append(f"[{time_label} +{abs_start}s] {ts.get('text','').strip()}")
        else:
            flat = seg.get("transcript", "")
            if flat:
                full_transcript_parts.append(f"[{time_label}] {flat}")

        # All frames
        frame_lines = []
        for f in seg.get("visual_frames", []):
            sc   = " ⚡SCENE_CUT" if f.get("scene_change") else ""
            txt  = f.get("text_on_screen", "")
            desc = f.get("description", "")[:80]
            frame_lines.append(
                f"    @{f.get('abs_time_sec','?')}s{sc}: {desc}"
                + (f' | text: "{txt}"' if txt else "")
            )

        line = (f"[{time_label}]{trans}\n"
                f"  summary: {fsum}\n"
                f"  topics: {topics}")
        if frame_lines:
            line += "\n  frames:\n" + "\n".join(frame_lines)
        lines.append(line)

    context = "\n\n".join(lines)
    full_transcript = "\n".join(full_transcript_parts) if full_transcript_parts else "(no transcript)"
    return context, full_transcript


def build_existing_moments_context(moments):
    if not moments:
        return "  (none yet)"
    return "\n".join(
        (
            f"  [{float(m.get('start_sec',0)):.1f}s→{float(m.get('end_sec',0)):.1f}s] "
            + f"{m.get('moment_type','')} — {m.get('title','')}"
        )
        for m in moments
    )


# ── Nova detection ────────────────────────────────────────────────────────────

def detect_moments_for_block(channel_id, block, existing_moments):
    block_start  = float(block[0].get("stream_start_sec", 0))
    block_end    = float(block[-1].get("stream_end_sec", 0))
    block_dur    = block_end - block_start
    context, full_transcript = build_block_context(block)
    existing_ctx = build_existing_moments_context(existing_moments)

    prompt = f"""You are a broadcast content analyst. A topic block has just been FROZEN.
Analyse the complete block below — segments, frame-level cuts, and full transcript — to identify key moments.

Channel: {channel_id}
Block: {block_start:.1f}s → {block_end:.1f}s  (duration: {block_dur:.1f}s, {len(block)} segments)

=== FULL TRANSCRIPT (chronological) ===
{full_transcript}

=== SEGMENT + FRAME ANALYSIS ===
{context}

=== ALREADY DETECTED MOMENTS — DO NOT REPEAT OR OVERLAP ===
{existing_ctx}

=== TASK ===
Using the transcript AND frame data together, identify 1–3 genuinely significant key moments.

Key rules:
1. start_sec and end_sec must be PRECISE — use frame abs_time_sec or transcript timestamps
   to pinpoint the exact moment, NOT just the segment boundaries.
   A moment can be as short as a few seconds if a frame cut or statement is the trigger.
   A moment can span multiple segments if the event continues across them.
2. Do NOT default to the full block start/end — be precise.
3. Do NOT overlap with already-detected moments.
4. Confidence must be >= 0.75.
5. If nothing is genuinely notable, return an empty array.
6. Prioritise: scene cuts with new subjects, key statements in transcript,
   text-on-screen graphics, emotional peaks, speaker introductions.

Moment types:
- notable_event   : key statement, announcement, significant reaction
- speaker_change  : new speaker/guest introduced
- highlight       : emotionally significant or memorable moment
- scene_cut       : major visual transition identified from frame data
- text_on_screen  : important lower-third or graphic

Output ONLY valid JSON, no prose:
{{
  "key_moments": [
    {{
      "moment_type": "notable_event|speaker_change|highlight|scene_cut|text_on_screen",
      "title": "Short title max 60 chars",
      "description": "1-2 sentences. Reference specific transcript words or frame timestamps.",
      "start_sec": 0.0,
      "end_sec": 0.0,
      "confidence": 0.0,
      "evidence": "cite the specific transcript excerpt or frame timestamp that triggered this"
    }}
  ]
}}"""

    resp = bedrock.invoke_model(
        modelId=NOVA_MODEL,
        body=json.dumps({
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": 800, "temperature": 0.1},
        }),
        contentType="application/json",
        accept="application/json",
    )
    resp_body = json.loads(resp["body"].read())
    raw = resp_body["output"]["message"]["content"][0]["text"].strip()

    usage = resp_body.get("usage", {})
    token_details = {
        "model": NOVA_MODEL,
        "input_tokens": usage.get("inputTokens", 0),
        "output_tokens": usage.get("outputTokens", 0),
    }
    print(f"Nova (tokens_in={token_details['input_tokens']} tokens_out={token_details['output_tokens']})")
    print(f"Nova (last 500): ...{raw[-500:]}")

    try:
        clean = raw.lstrip("```json").lstrip("```").rstrip("```").strip()
        moments = json.loads(clean).get("key_moments", [])

        for m in moments:
            m["start_sec"] = max(block_start, min(float(m.get("start_sec", block_start)), block_end))
            m["end_sec"]   = max(m["start_sec"] + 1, min(float(m.get("end_sec", block_end)), block_end))
            m["_token_details"] = token_details

        return moments
    except Exception as e:
        print(f"Parse error: {e} | raw: {raw[:300]}")
        return []


# ── Save moment ───────────────────────────────────────────────────────────────

def save_moment(channel_id, moment, existing_ids):
    table = dynamodb.Table(MOMENTS_TABLE)
    mid   = moment_id(channel_id, moment["start_sec"])

    if mid in existing_ids:
        print(f"  Duplicate {mid}, skipping")
        return False

    item = {
        "channel_id":  channel_id,
        "moment_id":   mid,
        "moment_type": moment.get("moment_type", "highlight"),
        "title":       moment.get("title", "")[:120],
        "description": moment.get("description", ""),
        "start_sec":   Decimal(str(round(float(moment.get("start_sec", 0)), 3))),
        "end_sec":     Decimal(str(round(float(moment.get("end_sec", 0)), 3))),
        "confidence":  Decimal(str(round(float(moment.get("confidence", 0)), 3))),
        "evidence":    moment.get("evidence", ""),
        "detected_at": str(int(time.time())),
        "nova_model":  NOVA_MODEL,
        "token_details": json.dumps(moment.get("_token_details", {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0})),
    }

    try:
        table.put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(moment_id)",
        )
        print(f"  ✓ [{float(item['start_sec']):.1f}s→{float(item['end_sec']):.1f}s] "
              f"{item['moment_type']} — {item['title']}")
        return True
    except dynamodb.meta.client.exceptions.ConditionalCheckFailedException:
        print(f"  Conditional check failed for {mid}")
        return False


# ── Handler ───────────────────────────────────────────────────────────────────

def lambda_handler(event, context):
    """
    Only processes INSERT records where topic_transition=True.
    For each such segment, analyses only the incremental content
    since the last processed block.
    """
    transitions = []

    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        new_image = record.get("dynamodb", {}).get("NewImage")
        if not new_image:
            continue
        item = deserialize(new_image)

        if not item.get("topic_transition"):
            continue

        channel_id = item.get("channel_id", "")
        if not channel_id or channel_id == "unknown":
            continue

        start_sec = float(item.get("stream_start_sec", 0))
        ts        = int(item.get("timestamp", 0))
        transitions.append((channel_id, start_sec, ts, item))
        print(f"Transition: channel={channel_id} at {start_sec:.1f}s ts={ts}")

    if not transitions:
        return {"statusCode": 200}

    seen = set()
    for channel_id, transition_start_sec, transition_ts, transition_item in transitions:
        if channel_id in seen:
            continue
        seen.add(channel_id)

        print(f"\n=== channel={channel_id} transition@{transition_start_sec:.1f}s ===")

        state = get_channel_state(channel_id)
        print(f"  Last processed: sec={state['processed_up_to_sec']:.1f} "
              f"ts={state['processed_up_to_timestamp']}")

        all_segs, all_zero = fetch_all_segments(channel_id)
        print(f"  Total segments: {len(all_segs)} (all_zero={all_zero})")

        block, block_end_ts, block_end_sec = extract_incremental_block(
            all_segs, transition_item, state, all_zero
        )

        if len(block) < 3:
            print(f"  Block too small ({len(block)} segs), advancing state and skipping")
            save_channel_state(channel_id, block_end_sec, block_end_ts)
            continue

        existing = fetch_existing_moments(channel_id)
        existing_ids = {m["moment_id"] for m in existing}
        print(f"  Existing moments: {len(existing)}")

        candidates = detect_moments_for_block(channel_id, block, existing)
        print(f"  Candidates: {len(candidates)}")

        saved = 0
        for m in candidates:
            conf = float(m.get("confidence", 0))
            if conf < 0.75:
                print(f"  Low confidence ({conf:.2f}), skipping: {m.get('title','')}")
                continue
            if save_moment(channel_id, m, existing_ids):
                saved += 1
                existing_ids.add(moment_id(channel_id, m["start_sec"]))

        print(f"  Saved {saved} moments. Advancing state to sec={block_end_sec:.1f} ts={block_end_ts}")
        save_channel_state(channel_id, block_end_sec, block_end_ts)

    return {"statusCode": 200}
