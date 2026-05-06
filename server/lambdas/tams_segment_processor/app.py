"""
tams_segment_processor Lambda

Triggered by mahesh-tams-webhook-consumer-processor SQS queue.
Receives TAMS flows/segments_added events, downloads the segment via
presigned URL, runs visual (iframe) + audio (Whisper) + fused (Nova) analysis,
and stores results in live-chunk-analysis DynamoDB table.

Event structure:
  {
    "event_type": "flows/segments_added",
    "event": {
      "flow_id": "<channel_id>",
      "segments": [{
        "get_urls": [
          {"url": "...", "presigned": true, "label": "aws...s3.presigned:tams"},
          {"url": "...", "label": "aws...s3:tams"}
        ],
        "object_id": "<segment_id>",
        "timerange": "[43:200000000_54:0)"
      }]
    }
  }

Timerange format: [seconds:nanoseconds_seconds:nanoseconds)
  e.g. [43:200000000_54:0) = 43.2s → 54.0s  (duration = 10.8s)
"""

import base64
import json
import os
import re
import subprocess  # nosec B404 — required for ffmpeg I-frame extraction
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import boto3

# ── Clients ───────────────────────────────────────────────────────────────────
dynamodb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
bedrock  = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))

# ── Config ────────────────────────────────────────────────────────────────────
# ffmpeg path — static paths only, no user input
_FFMPEG_PATHS = ["/opt/bin/ffmpeg", "/opt/tmp/runtime-layer/bin/ffmpeg"]
FFMPEG = next((p for p in _FFMPEG_PATHS if os.path.exists(p)), "/opt/bin/ffmpeg")
TABLE        = os.environ.get("DYNAMODB_TABLE", "live-chunk-analysis")
NOVA_MODEL   = os.environ.get("NOVA_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
MAX_FRAMES   = 3  # max I-frames to extract per segment
TRANSCRIBE_MODE = os.environ.get("TRANSCRIBE_MODE", "whisper").lower()


# ── Timerange parser ──────────────────────────────────────────────────────────

TIMERANGE_RE = re.compile(
    r'^(?P<si>\[|\()?'
    r'(?:(?P<ss>-?(?:0|[1-9][0-9]*)):(?P<sn>0|[1-9][0-9]{0,8}))?'
    r'(?:_(?:(?P<es>-?(?:0|[1-9][0-9]*)):(?P<en>0|[1-9][0-9]{0,8}))?)?'
    r'(?P<ei>\]|\))?$'
)

def parse_timerange(tr):
    """
    Parse TAMS timerange string into (start_sec, end_sec, duration_sec).
    e.g. "[43:200000000_54:0)" → (43.2, 54.0, 10.8)
    Returns (None, None, 0) for empty/infinite ranges.
    """
    if not tr or tr in ("()", "[]", "(]", "[)", "_", ""):
        return None, None, 0.0

    m = TIMERANGE_RE.match(tr.strip())
    if not m:
        return None, None, 0.0

    def to_sec(s, n):
        if s is None:
            return None
        sec = int(s) + int(n or 0) / 1_000_000_000
        return round(sec, 9)

    start = to_sec(m.group("ss"), m.group("sn"))
    end   = to_sec(m.group("es"), m.group("en"))
    dur   = round(end - start, 9) if start is not None and end is not None else 0.0
    return start, end, dur


def fmt_sec(s):
    if s is None:
        return "?"
    s = float(s)
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{sec:06.3f}"


# ── Download segment via presigned URL ────────────────────────────────────────

def download_segment(presigned_url, local_path):
    """Download segment from presigned S3 URL to /tmp."""
    if not presigned_url.startswith("https://"):
        raise ValueError(f"Only HTTPS URLs allowed, got: {presigned_url[:50]}")
    local_path = _validate_path(local_path)
    print(f"Downloading segment from presigned URL...")
    urllib.request.urlretrieve(presigned_url, local_path)  # nosec B310 # nosemgrep: dynamic-urllib-use-detected
    size = os.path.getsize(local_path)
    print(f"Downloaded {size} bytes → {local_path}")
    return size


def get_presigned_url(segment):
    """Extract the presigned URL from segment get_urls."""
    for u in segment.get("get_urls", []):
        if u.get("presigned"):
            return u["url"]
    # Fallback to first URL
    urls = segment.get("get_urls", [])
    return urls[0]["url"] if urls else None


# ── Extract I-frames with timestamps ─────────────────────────────────────────

def _validate_path(path):
    """Validate that a path is within the Lambda writable temp area to prevent injection."""
    resolved = os.path.realpath(path)
    tmp_dir = tempfile.gettempdir()  # nosec B108
    if not resolved.startswith(tmp_dir):
        raise ValueError(f"Path must be under {tmp_dir}, got: {resolved}")
    return resolved


def extract_iframes_jpeg(ts_path, out_dir):
    """Extract I-frames as JPEG + capture their PTS timestamps via ffprobe."""
    ts_path = _validate_path(ts_path)
    out_dir = _validate_path(out_dir)
    # Get PTS of every I-frame using ffprobe
    probe_cmd = [
        FFMPEG, "-v", "quiet", "-select_streams", "v:0",
        "-show_frames", "-show_entries", "frame=pict_type,best_effort_timestamp_time",
        "-of", "json", ts_path,
    ]
    # Use ffprobe-style via ffmpeg -f lavfi workaround — just use ffmpeg showinfo filter
    pts_cmd = [
        FFMPEG, "-i", ts_path,
        "-vf", "select='eq(pict_type\\,I)',showinfo",
        "-vsync", "vfr", "-frames:v", str(MAX_FRAMES),
        "-f", "null", "-"
    ]
    pts_result = subprocess.run(  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args
        pts_cmd, capture_output=True, text=True, timeout=60
    )

    # Parse PTS from showinfo stderr: "pts_time:X.XXX"
    pts_times = []
    for line in pts_result.stderr.splitlines():
        if "pts_time:" in line:
            try:
                pts = float(line.split("pts_time:")[1].split()[0])
                pts_times.append(round(pts, 3))
            except Exception:  # nosec B110 — best-effort PTS parsing; non-critical if a single frame timestamp fails
                pass

    # Extract the actual JPEG frames
    out_pattern = os.path.join(out_dir, "frame_%03d.jpg")
    cmd = [FFMPEG, "-y", "-i", ts_path,
           "-vf", f"select='eq(pict_type\\,I)',scale=320:-1",
           "-vsync", "vfr", "-frames:v", str(MAX_FRAMES), "-q:v", "8", out_pattern]
    subprocess.run(  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args
        cmd, capture_output=True, text=True, timeout=60
    )

    frames = []
    for i, fname in enumerate(sorted(f for f in os.listdir(out_dir) if f.endswith(".jpg"))):
        with open(os.path.join(out_dir, fname), "rb") as f:
            frames.append({
                "b64": base64.b64encode(f.read()).decode("utf-8"),
                "pts": pts_times[i] if i < len(pts_times) else None,
                "index": i,
            })

    print(f"Extracted {len(frames)} I-frames with PTS: {[f['pts'] for f in frames]}")
    return frames


# ── Whisper transcription via SageMaker endpoint ──────────────────────────────

WHISPER_ENDPOINT = os.environ.get("WHISPER_ENDPOINT", "tams-inference-whisper-tiny-dev")
_sm_runtime = boto3.client("sagemaker-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))


def transcribe_whisper_local(presigned_url_or_path, segment_id=None, flow_id=None):
    """
    Invoke the whisper SageMaker endpoint with a presigned URL.
    Returns (transcript, timed_segments, words).
    """
    t0 = time.time()
    payload = json.dumps({"presigned_url": presigned_url_or_path})

    try:
        resp = _sm_runtime.invoke_endpoint(
            EndpointName=WHISPER_ENDPOINT,
            ContentType="application/json",
            Accept="application/json",
            Body=payload.encode("utf-8"),
        )
        raw = json.loads(resp["Body"].read())

        # Unwrap HF DLC list wrapper: ["<json_string>"]
        if isinstance(raw, list):
            raw = raw[0]
        if isinstance(raw, str):
            raw = json.loads(raw)

        transcript = raw.get("text", "")
        segments   = raw.get("segments", [])
        words      = raw.get("words", [])
        elapsed    = time.time() - t0
        print(f"[whisper-sagemaker] {elapsed:.1f}s | {len(segments)} segs | "
              f"{len(words)} words | endpoint={WHISPER_ENDPOINT} | {transcript[:100]}")
        return transcript, segments, words

    except Exception as e:
        print(f"[whisper-sagemaker] Error: {e}")
        return "", [], []


# ── Nova analysis ─────────────────────────────────────────────────────────────

def analyse_with_nova(frames, transcript, segment_id, duration, start_sec=0.0):
    """
    frames: list of {"b64": str, "pts": float|None, "index": int}
    start_sec: absolute stream start time for this segment (for frame timestamps)
    """
    content = []
    frame_time_hints = []
    for f in frames:
        content.append({"image": {"format": "jpeg", "source": {"bytes": f["b64"]}}})
        abs_time = round((start_sec or 0) + (f["pts"] or 0), 3)
        frame_time_hints.append(f"frame_{f['index']+1}: pts={f['pts']}s abs_time={abs_time}s")

    tx_section = f'\n\nAudio transcript:\n"{transcript}"' if transcript else "\n\n(No audio transcript)"
    frame_hint_text = "\n".join(frame_time_hints)

    content.append({"text": f"""Analyse {len(frames)} I-frames from a live TV/broadcast segment ({duration:.1f}s).
Segment: {segment_id}
Segment start time in stream: {start_sec:.3f}s

Frame timestamps (PTS within segment → absolute stream time):
{frame_hint_text}
{tx_section}

Return valid JSON with exactly this structure:
{{
  "visual_understanding": {{
    "scene_description": "Overall scene description across all frames",
    "content_type": "news/sport/entertainment/documentary/advertisement/podcast/other",
    "key_subjects": ["person or object names"],
    "visual_sentiment": "positive/neutral/negative",
    "quality_issues": "any technical issues or none",
    "visual_confidence": 0.0,
    "frames": [
      {{
        "frame_index": 1,
        "pts_sec": 0.0,
        "abs_time_sec": 0.0,
        "description": "What is visible in this specific frame",
        "scene_change": true,
        "subjects": ["..."],
        "text_on_screen": "any visible text/captions/lower-thirds or empty string"
      }}
    ]
  }},
  "audio_understanding": {{
    "transcript_summary": "...",
    "speaker_count": 0,
    "audio_sentiment": "positive/neutral/negative",
    "key_topics": ["..."],
    "audio_confidence": 0.0
  }},
  "fused_understanding": {{
    "summary": "Combined narrative fusing visual and audio",
    "content_type": "news/sport/entertainment/documentary/advertisement/podcast/other",
    "overall_sentiment": "positive/neutral/negative",
    "notable_events": "...",
    "alignment": "aligned/misaligned",
    "fused_confidence": 0.0,
    "topic_transition": false,
    "topic_transition_reason": "explain if a topic/scene change was detected, else empty string"
  }}
}}

For frames[].scene_change set true if this frame looks visually different from the previous frame (cut/transition detected)."""})

    payload = {
        "messages": [{"role": "user", "content": content}],
        "inferenceConfig": {"maxTokens": 1000, "temperature": 0.2}
    }
    try:
        resp = bedrock.invoke_model(
            modelId=NOVA_MODEL, body=json.dumps(payload),
            contentType="application/json", accept="application/json",
        )
        resp_body = json.loads(resp["body"].read())
        text = resp_body["output"]["message"]["content"][0]["text"]
        analysis = json.loads(text.strip().strip("```json").strip("```").strip())
        fused = analysis.get("fused_understanding", {})
        frame_count = len(analysis.get("visual_understanding", {}).get("frames", []))

        # Extract token usage
        usage = resp_body.get("usage", {})
        token_details = {
            "model": NOVA_MODEL,
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
        }
        print(f"Nova: {fused.get('content_type')} | {fused.get('overall_sentiment')} | "
              f"transition={fused.get('topic_transition')} | frames_analysed={frame_count} | "
              f"tokens_in={token_details['input_tokens']} tokens_out={token_details['output_tokens']}")
        analysis["_token_details"] = token_details
        return analysis
    except Exception as e:
        print(f"Nova error: {e}")
        return {"error": str(e), "_token_details": {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0}}


# ── Save to DynamoDB ──────────────────────────────────────────────────────────

def save_to_dynamodb(channel_id, segment_id, flow_id, timerange,
                     start_sec, end_sec, duration, size,
                     transcript, tx_segments, tx_words, analysis, tx_mode,
                     inference_duration_sec=0.0):
    table = dynamodb.Table(TABLE)
    visual = analysis.get("visual_understanding", {})
    audio  = analysis.get("audio_understanding", {})
    fused  = analysis.get("fused_understanding", {})

    # Sanitise frames list — strip b64 image data, keep metadata only
    raw_frames = visual.get("frames", [])
    visual_frames = []
    for f in raw_frames:
        visual_frames.append({
            "frame_index":   f.get("frame_index", 0),
            "pts_sec":       str(round(float(f.get("pts_sec", 0)), 3)),
            "abs_time_sec":  str(round(float(f.get("abs_time_sec", 0)), 3)),
            "description":   f.get("description", ""),
            "scene_change":  bool(f.get("scene_change", False)),
            "subjects":      f.get("subjects", []),
            "text_on_screen": f.get("text_on_screen", ""),
        })

    item = {
        "segment_key":        f"{channel_id}/{segment_id}",
        "timestamp":          str(int(time.time())),
        "channel_id":         channel_id,
        "flow_id":            flow_id,
        "segment_id":         segment_id,
        "stream_id":          channel_id,
        "chunk_idx":          0,
        "chapter_id":         "chapters-disabled",
        "bucket":             "tams",
        "size_bytes":         Decimal(str(size)),
        "duration_seconds":   Decimal(str(round(duration, 3))),
        "iframe_count":       len(raw_frames),
        "tams_timerange":     timerange,
        "stream_start_sec":   Decimal(str(round(start_sec, 3))) if start_sec is not None else Decimal("0"),
        "stream_end_sec":     Decimal(str(round(end_sec, 3)))   if end_sec   is not None else Decimal("0"),
        "stream_start_fmt":   fmt_sec(start_sec),
        "stream_end_fmt":     fmt_sec(end_sec),
        "transcribe_mode":    tx_mode,
        "transcribe_ref":     tx_mode,
        "transcript":         transcript or "",
        # Timed transcript — segment-level and word-level (empty list if not available)
        "transcript_segments": json.dumps(tx_segments) if tx_segments else "[]",
        "transcript_words":    json.dumps(tx_words)    if tx_words    else "[]",
        "nova_model":         NOVA_MODEL,
        "analysis_raw":       json.dumps(analysis),
        # Visual — top-level fields
        "visual_scene":       visual.get("scene_description", ""),
        "visual_content_type": visual.get("content_type", "unknown"),
        "visual_subjects":    visual.get("key_subjects", []),
        "visual_sentiment":   visual.get("visual_sentiment", "unknown"),
        "visual_quality":     visual.get("quality_issues", ""),
        "visual_confidence":  Decimal(str(visual.get("visual_confidence", 0))),
        # Per-frame analysis
        "visual_frames":      visual_frames,
        # Audio
        "audio_summary":      audio.get("transcript_summary", ""),
        "audio_topics":       audio.get("key_topics", []),
        "audio_sentiment":    audio.get("audio_sentiment", "unknown"),
        "audio_speakers":     audio.get("speaker_count", 0),
        "audio_confidence":   Decimal(str(audio.get("audio_confidence", 0))),
        # Fused
        "fused_summary":      fused.get("summary", ""),
        "fused_content_type": fused.get("content_type", "unknown"),
        "fused_sentiment":    fused.get("overall_sentiment", "unknown"),
        "fused_events":       fused.get("notable_events", ""),
        "fused_alignment":    fused.get("alignment", "unknown"),
        "fused_confidence":   Decimal(str(fused.get("fused_confidence", 0))),
        "topic_transition":   bool(fused.get("topic_transition", False)),
        "topic_transition_reason": fused.get("topic_transition_reason", ""),
        "inference_duration_sec": Decimal(str(round(inference_duration_sec, 2))),
        "token_details": json.dumps(analysis.get("_token_details", {"model": NOVA_MODEL, "input_tokens": 0, "output_tokens": 0})),
    }
    table.put_item(Item=item)
    print(f"Saved: channel={channel_id} segment={segment_id} "
          f"timerange={timerange} [{fmt_sec(start_sec)}→{fmt_sec(end_sec)}] "
          f"frames={len(visual_frames)} transition={item['topic_transition']} "
          f"fused={item['fused_content_type']}/{item['fused_sentiment']}")


# ── Handler ───────────────────────────────────────────────────────────────────

def process_segment(flow_id, segment):
    """Process a single TAMS segment."""
    segment_id    = segment.get("object_id", "unknown")
    timerange     = segment.get("timerange", "")
    presigned_url = get_presigned_url(segment)

    if not presigned_url:
        print(f"No URL found for segment {segment_id}")
        return

    inference_start = time.time()

    # Parse timerange for start/end times
    start_sec, end_sec, duration = parse_timerange(timerange)
    print(f"Segment {segment_id} | timerange={timerange} | "
          f"[{fmt_sec(start_sec)}→{fmt_sec(end_sec)}] duration={duration:.3f}s")

    with tempfile.TemporaryDirectory() as tmpdir:
        ts_path    = os.path.join(tmpdir, f"{segment_id}.ts")
        frames_dir = os.path.join(tmpdir, "frames")
        os.makedirs(frames_dir)

        size = download_segment(presigned_url, ts_path)

        with ThreadPoolExecutor(max_workers=2) as pool:
            future_frames = pool.submit(extract_iframes_jpeg, ts_path, frames_dir)
            future_tx     = pool.submit(transcribe_whisper_local, presigned_url)
            frames        = future_frames.result()
            tx_result     = future_tx.result()

    # Unpack transcript — supports both old (str) and new (str, segs, words) return
    if isinstance(tx_result, tuple):
        transcript, tx_segments, tx_words = tx_result
    else:
        transcript, tx_segments, tx_words = tx_result, [], []

    analysis = analyse_with_nova(frames, transcript, segment_id, duration,
                                 start_sec=start_sec or 0.0)

    inference_duration = round(time.time() - inference_start, 2)
    print(f"Inference complete in {inference_duration}s for segment {segment_id}")

    save_to_dynamodb(
        channel_id=flow_id,
        segment_id=segment_id,
        flow_id=flow_id,
        timerange=timerange,
        start_sec=start_sec,
        end_sec=end_sec,
        duration=duration,
        size=size,
        transcript=transcript,
        tx_segments=tx_segments,
        tx_words=tx_words,
        analysis=analysis,
        tx_mode=TRANSCRIBE_MODE,
        inference_duration_sec=inference_duration,
    )


FLOWS_TABLE = os.environ.get("FLOWS_TABLE", "tams-inference-flows-dev")


def process_flow_created(flow_event):
    """Store flow metadata in DynamoDB only if it has a flow_collection."""
    flow = flow_event.get("flow", {})
    flow_id = flow.get("id", "")
    source_id = flow.get("source_id", "")
    label = flow.get("label", "")
    description = flow.get("description", "")
    format_ = flow.get("format", "")
    flow_collection = flow.get("flow_collection", [])
    created = flow.get("created", "")

    if not flow_id:
        print("flows/created: no flow_id, skipping")
        return

    if not flow_collection:
        print(f"flows/created: flow_id={flow_id} has no flow_collection, skipping")
        return

    table = dynamodb.Table(FLOWS_TABLE)
    item = {
        "flow_id": flow_id,
        "source_id": source_id,
        "label": label,
        "description": description,
        "format": format_,
        "flow_collection": flow_collection,
        "created": created,
        "created_at": str(int(time.time())),
    }
    table.put_item(Item=item)
    print(f"flows/created: stored flow_id={flow_id} label={label} format={format_} collection={len(flow_collection)} items")


def is_registered_flow(flow_id):
    """Check if a flow_id exists in the flows table (as a parent or in any flow_collection)."""
    table = dynamodb.Table(FLOWS_TABLE)
    try:
        # Check if it's a direct parent flow
        resp = table.get_item(Key={"flow_id": flow_id}, ProjectionExpression="flow_id")
        if "Item" in resp:
            return True
        # Check if it's in any flow's flow_collection
        scan_resp = table.scan(ProjectionExpression="flow_id, flow_collection")
        for item in scan_resp.get("Items", []):
            for sub in item.get("flow_collection", []):
                if sub.get("id") == flow_id:
                    return True
        return False
    except Exception:
        return False


def lambda_handler(event, context):
    """
    Triggered by SQS (webhook queue).
    Handles:
      - flows/created → store flow metadata (if label contains 'tams-inference')
      - flows/segments_added → segment analysis (only for registered flows)
    """
    for record in event.get("Records", []):
        try:
            body = json.loads(record["body"])
            event_type = body.get("event_type", "")

            print(f"TAMS event: {event_type} | {json.dumps(body)}")

            if event_type == "flows/created":
                process_flow_created(body.get("event", {}))
                continue

            if event_type != "flows/segments_added":
                print(f"Skipping event_type={event_type}")
                continue

            tams_event = body.get("event", {})
            flow_id    = tams_event.get("flow_id", "unknown")

            if not is_registered_flow(flow_id):
                print(f"Flow {flow_id} not registered in flows table, skipping")
                continue

            segments = tams_event.get("segments", [])
            print(f"TAMS event: {event_type} | flow_id={flow_id} | segments={len(segments)}")

            for segment in segments:
                process_segment(flow_id, segment)

        except Exception as e:
            print(f"Error processing record: {e}")
            raise

    return {"statusCode": 200}
