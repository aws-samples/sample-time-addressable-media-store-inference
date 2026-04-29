"""
live_chunk_processing Lambda — Rolling Context Window + Chapter Detection

Pipeline per chunk:
  1. Download .ts segment
  2. PARALLEL: extract I-frames + Whisper transcription
  3. Analyse chunk with Nova (visual + audio + fused)
  4. Load rolling context (last N chunks + open chapters) from DynamoDB
  5. Send chunk analysis + context to Nova for chapter management:
     - Detect topic continuity / transition
     - Assign chunk to open chapter or start new chapter
     - Freeze chapter if transition detected
     - Evict chunks from context window if their chapter is frozen and not needed
  6. Store: chunk analysis, updated chapters, updated context window

DynamoDB Tables:
  live-chunk-analysis   : one item per chunk (segment_key PK, timestamp SK)
  live-stream-chapters  : one item per chapter (stream_id PK, chapter_id SK)
  live-stream-context   : one item per stream (stream_id PK) — rolling window state

Environment Variables:
  DYNAMODB_TABLE        : live-chunk-analysis
  CHAPTERS_TABLE        : live-stream-chapters
  CONTEXT_TABLE         : live-stream-context
  S3_BUCKET             : mahesh-medialive-output-bucket
  NOVA_MODEL_ID         : us.amazon.nova-2-lite-v1:0
  MAX_IFRAMES           : 5
  TRANSCRIBE_MODE       : whisper | transcribe
  CONTEXT_WINDOW_SIZE   : 5  (max chunks kept in rolling context)
"""

import base64
import json
import os
import subprocess  # nosec B404 — required for ffmpeg I-frame extraction
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import boto3

# ── Clients ───────────────────────────────────────────────────────────────────
s3       = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
bedrock  = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION", "us-east-1"))

# ── Config ────────────────────────────────────────────────────────────────────
FFMPEG       = "/opt/tmp/runtime-layer/bin/ffmpeg"
FFPROBE      = "/opt/tmp/runtime-layer/bin/ffmpeg"
TABLE        = os.environ.get("DYNAMODB_TABLE", "live-chunk-analysis")
CHAPTERS_TBL = os.environ.get("CHAPTERS_TABLE", "live-stream-chapters")
CONTEXT_TBL  = os.environ.get("CONTEXT_TABLE", "live-stream-context")
BUCKET       = os.environ.get("S3_BUCKET", "mahesh-medialive-output-bucket")
NOVA_MODEL   = os.environ.get("NOVA_MODEL_ID", "us.amazon.nova-2-lite-v1:0")
MAX_FRAMES   = int(os.environ.get("MAX_IFRAMES", "5"))
TRANSCRIBE_MODE = os.environ.get("TRANSCRIBE_MODE", "transcribe").lower()
TX_PREFIX    = os.environ.get("TRANSCRIBE_PREFIX", "transcribe-output")
TX_TIMEOUT   = int(os.environ.get("TRANSCRIBE_TIMEOUT", "60"))
CONTEXT_SIZE = int(os.environ.get("CONTEXT_WINDOW_SIZE", "5"))
ENABLE_CHAPTERS = os.environ.get("ENABLE_CHAPTERS", "false").lower() == "true"

# ── Module-level S3 key (set per invocation) ──────────────────────────────────
_current_s3_key = ""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fmt_sec(seconds):
    """Format seconds as HH:MM:SS.mmm for readability."""
    if seconds is None:
        return "?"
    s = float(seconds)
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}"


# ── Step 1: Download ──────────────────────────────────────────────────────────

def download_segment(bucket, key, path):
    print(f"Downloading s3://{bucket}/{key}")
    s3.download_file(bucket, key, path)


# ── Step 2a: Extract I-frames ─────────────────────────────────────────────────

def _validate_path(path):
    """Validate that a path is within the Lambda writable temp area to prevent injection."""
    resolved = os.path.realpath(path)
    tmp_dir = tempfile.gettempdir()  # nosec B108
    if not resolved.startswith(tmp_dir):
        raise ValueError(f"Path must be under {tmp_dir}, got: {resolved}")
    return resolved


def extract_iframes_jpeg(ts_path, out_dir):
    """Extract I-frames as JPEG + capture their PTS timestamps via ffmpeg showinfo."""
    ts_path = _validate_path(ts_path)
    out_dir = _validate_path(out_dir)
    pts_cmd = [
        FFMPEG, "-i", ts_path,
        "-vf", "select='eq(pict_type\\,I)',showinfo",
        "-vsync", "vfr", "-frames:v", str(MAX_FRAMES),
        "-f", "null", "-"
    ]
    pts_result = subprocess.run(pts_cmd, capture_output=True, text=True, timeout=60)  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args

    pts_times = []
    for line in pts_result.stderr.splitlines():
        if "pts_time:" in line:
            try:
                pts = float(line.split("pts_time:")[1].split()[0])
                pts_times.append(round(pts, 3))
            except Exception:  # nosec B110 — best-effort PTS parsing; non-critical if a single frame timestamp fails
                pass

    # Get segment duration from ffprobe
    probe_cmd = [FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", ts_path]
    probe = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=30)  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args
    duration = 10.0
    try:
        duration = float(json.loads(probe.stdout).get("format", {}).get("duration", 10))
    except Exception:  # nosec B110 — fallback to default duration if ffprobe output is unparseable
        pass

    out_pattern = os.path.join(out_dir, "frame_%03d.jpg")
    cmd = [FFMPEG, "-y", "-i", ts_path,
           "-vf", f"select='eq(pict_type\\,I)',scale=640:-1",
           "-vsync", "vfr", "-frames:v", str(MAX_FRAMES), "-q:v", "3", out_pattern]
    subprocess.run(cmd, capture_output=True, text=True, timeout=60)  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args

    frames = []
    for i, fname in enumerate(sorted(f for f in os.listdir(out_dir) if f.endswith(".jpg"))):
        with open(os.path.join(out_dir, fname), "rb") as f:
            frames.append({
                "b64":   base64.b64encode(f.read()).decode("utf-8"),
                "pts":   pts_times[i] if i < len(pts_times) else None,
                "index": i,
            })

    print(f"Extracted {len(frames)} I-frames (duration={duration:.1f}s) PTS={[f['pts'] for f in frames]}")
    return frames, duration


# ── Step 2b: Transcription ────────────────────────────────────────────────────

def _extract_wav(ts_path, wav_path):
    ts_path = _validate_path(ts_path)
    wav_path = _validate_path(wav_path)
    cmd = [FFMPEG, "-y", "-i", ts_path, "-vn",
           "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_path]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)  # nosec B603 # nosemgrep: dangerous-subprocess-use-audit, dangerous-subprocess-use-tainted-env-args
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg audio extract failed: {result.stderr[-200:]}")


def transcribe_whisper(s3_key):
    lam = boto3.client("lambda", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    t0  = time.time()
    resp = lam.invoke(
        FunctionName="live_chunk_whisper",
        InvocationType="RequestResponse",
        Payload=json.dumps({"bucket": BUCKET, "key": s3_key}),
    )
    result = json.loads(resp["Payload"].read())
    if result.get("statusCode") != 200:
        print(f"[whisper] Error: {result}")
        return "", [], [], "whisper-tiny-error"
    transcript = result.get("transcript", "")
    segments   = result.get("segments", [])
    words      = result.get("words", [])
    print(f"[whisper] {time.time()-t0:.1f}s | {len(segments)} segs | {len(words)} words | {transcript[:100]}")
    return transcript, segments, words, "whisper-tiny-container"


def transcribe_aws(ts_path, job_name):
    transcribe_client = boto3.client("transcribe", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    wav_path = ts_path.replace(".ts", ".wav")
    _extract_wav(ts_path, wav_path)
    audio_key = f"{TX_PREFIX}/audio/{job_name}.wav"
    s3.upload_file(wav_path, BUCKET, audio_key)
    transcribe_client.start_transcription_job(
        TranscriptionJobName=job_name,
        Media={"MediaFileUri": f"s3://{BUCKET}/{audio_key}"},
        MediaFormat="wav", LanguageCode="en-US",
        OutputBucketName=BUCKET,
        OutputKey=f"{TX_PREFIX}/results/{job_name}.json",
    )
    print(f"[transcribe] Job started: {job_name}")
    deadline = time.time() + TX_TIMEOUT
    while time.time() < deadline:
        resp = transcribe_client.get_transcription_job(TranscriptionJobName=job_name)
        status = resp["TranscriptionJob"]["TranscriptionJobStatus"]
        if status == "COMPLETED":
            obj = s3.get_object(Bucket=BUCKET, Key=f"{TX_PREFIX}/results/{job_name}.json")
            text = json.loads(obj["Body"].read())["results"]["transcripts"][0]["transcript"]
            print(f"[transcribe] Done | {text[:120]}")
            return text, job_name
        elif status == "FAILED":
            return "", job_name
        time.sleep(5)  # nosec - intentional polling delay for Transcribe job # nosemgrep: arbitrary-sleep
    return "", job_name


def get_transcript(ts_path, job_name, s3_key):
    if TRANSCRIBE_MODE == "whisper":
        transcript, tx_segments, tx_words, ref = transcribe_whisper(s3_key)
        return transcript, tx_segments, tx_words, ref
    text, ref = transcribe_aws(ts_path, job_name)
    return text, [], [], ref


# ── Step 3: Nova chunk analysis (visual + audio + fused) ─────────────────────

def analyse_chunk_with_nova(frames, transcript, segment_key, duration, chunk_start_sec=0.0):
    """
    frames: list of {"b64": str, "pts": float|None, "index": int}
    chunk_start_sec: absolute stream start time for this chunk
    """
    content = []
    frame_time_hints = []
    for f in frames:
        content.append({"image": {"format": "jpeg", "source": {"bytes": f["b64"]}}})
        abs_time = round(chunk_start_sec + (f["pts"] or 0), 3)
        frame_time_hints.append(f"frame_{f['index']+1}: pts={f['pts']}s abs_time={abs_time}s")

    tx_section = f'\n\nAudio transcript:\n"{transcript}"' if transcript else "\n\n(No audio transcript)"
    frame_hint_text = "\n".join(frame_time_hints)

    content.append({"text": f"""Analyse {len(frames)} I-frames from a live TV segment ({duration:.1f}s).
Segment: {os.path.basename(segment_key)}
Segment start time in stream: {chunk_start_sec:.3f}s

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
        "inferenceConfig": {"maxTokens": 1500, "temperature": 0.2}
    }
    try:
        resp = bedrock.invoke_model(
            modelId=NOVA_MODEL, body=json.dumps(payload),
            contentType="application/json", accept="application/json",
        )
        text = json.loads(resp["body"].read())["output"]["message"]["content"][0]["text"]
        analysis = json.loads(text.strip().strip("```json").strip("```").strip())
        fused = analysis.get("fused_understanding", {})
        frame_count = len(analysis.get("visual_understanding", {}).get("frames", []))
        print(f"Chunk analysis: {fused.get('content_type')} | {fused.get('overall_sentiment')} | "
              f"transition={fused.get('topic_transition')} | frames={frame_count}")
        return analysis
    except Exception as e:
        print(f"Nova chunk error: {e}")
        return {"error": str(e)}


# ── Step 4: Load rolling context ──────────────────────────────────────────────

def load_context(stream_id):
    """Load rolling context window state for this stream."""
    table = dynamodb.Table(CONTEXT_TBL)
    resp = table.get_item(Key={"stream_id": stream_id})
    item = resp.get("Item", {})
    return {
        "stream_id":              stream_id,
        "chunk_window":           item.get("chunk_window", []),
        "open_chapters":          item.get("open_chapters", []),
        "frozen_chapters":        item.get("frozen_chapters", []),
        "chapter_counter":        int(item.get("chapter_counter", 0)),
        "stream_elapsed_seconds": float(item.get("stream_elapsed_seconds", 0)),
        "total_chunks":           int(item.get("total_chunks", 0)),  # true sequential counter
    }


def load_open_chapters(stream_id):
    """Load open (non-frozen) chapters for context."""
    table = dynamodb.Table(CHAPTERS_TBL)
    resp = table.query(
        KeyConditionExpression="stream_id = :s",
        FilterExpression="#st = :open",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":s": stream_id, ":open": "open"},
    )
    return resp.get("Items", [])


# ── Step 5: Nova chapter management ──────────────────────────────────────────

def manage_chapters_with_nova(chunk_analysis, context, segment_key, chunk_idx):
    """
    Send chunk analysis + rolling context to Nova.
    Nova decides:
      - Does this chunk continue an existing chapter or start a new one?
      - Should any open chapter be frozen (topic transition detected)?
      - What is the chapter title/description so far?
    """
    fused = chunk_analysis.get("fused_understanding", {})
    visual = chunk_analysis.get("visual_understanding", {})
    audio = chunk_analysis.get("audio_understanding", {})

    # Build context summary for Nova
    window_summary = []
    for c in context["chunk_window"][-CONTEXT_SIZE:]:
        window_summary.append(
            f"  Chunk {c['chunk_idx']} ({c['segment_key']}): "
            f"{c['content_type']} | {c['fused_summary'][:100]}"
        )

    chapter_summary = []
    for ch in context["open_chapters"]:
        chapter_summary.append(
            f"  Chapter {ch['chapter_id']} [{ch['status']}]: "
            f"'{ch.get('title','untitled')}' — chunks {ch.get('chunk_ids',[])} — "
            f"{ch.get('description','')[:100]}"
        )

    frozen_summary = []
    for ch in context["frozen_chapters"][-3:]:  # last 3 frozen for context
        frozen_summary.append(
            f"  Chapter {ch['chapter_id']} [FROZEN]: "
            f"'{ch.get('title','untitled')}' — {ch.get('description','')[:80]}"
        )

    prompt = f"""You are a live broadcast chapter manager. A new chunk has arrived.

=== NEW CHUNK ===
Chunk index   : {chunk_idx}
Segment       : {os.path.basename(segment_key)}
Content type  : {fused.get('content_type','unknown')}
Fused summary : {fused.get('summary','')}
Visual scene  : {visual.get('scene_description','')[:150]}
Audio topics  : {audio.get('key_topics',[])}
Alignment     : {fused.get('alignment','unknown')}

=== ROLLING CONTEXT WINDOW (last {CONTEXT_SIZE} chunks) ===
{chr(10).join(window_summary) if window_summary else '  (empty — first chunk)'}

=== OPEN CHAPTERS (being built) ===
{chr(10).join(chapter_summary) if chapter_summary else '  (none yet)'}

=== RECENTLY FROZEN CHAPTERS ===
{chr(10).join(frozen_summary) if frozen_summary else '  (none yet)'}

=== INSTRUCTIONS ===
Based on the new chunk and context:
1. Decide if this chunk CONTINUES an existing open chapter or STARTS a new one
2. Decide if any open chapter should be FROZEN (topic has clearly transitioned away)
3. Update chapter title and description based on accumulated chunks
4. Identify which chunks are NO LONGER needed in the context window
   (chunks whose chapter is frozen AND no future chapter will reference them)

Return valid JSON:
{{
  "chunk_chapter_assignment": "chapter_id of the chapter this chunk belongs to (or 'new' to start one)",
  "new_chapter_title": "title if starting new chapter, else null",
  "new_chapter_description": "brief description if new, else null",
  "chapters_to_freeze": ["chapter_id", ...],
  "chapter_updates": {{
    "chapter_id": {{
      "title": "updated title",
      "description": "updated description based on all chunks so far"
    }}
  }},
  "chunks_to_evict": [chunk_idx, ...],
  "reasoning": "brief explanation of decisions"
}}"""

    payload = {
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": {"maxTokens": 512, "temperature": 0.1}
    }
    try:
        resp = bedrock.invoke_model(
            modelId=NOVA_MODEL, body=json.dumps(payload),
            contentType="application/json", accept="application/json",
        )
        text = json.loads(resp["body"].read())["output"]["message"]["content"][0]["text"]
        decision = json.loads(text.strip().strip("```json").strip("```").strip())
        print(f"Chapter decision: assign={decision.get('chunk_chapter_assignment')} | "
              f"freeze={decision.get('chapters_to_freeze')} | "
              f"evict={decision.get('chunks_to_evict')}")
        return decision
    except Exception as e:
        print(f"Nova chapter error: {e}")
        return {
            "chunk_chapter_assignment": "new",
            "new_chapter_title": f"Chapter {context['chapter_counter']+1}",
            "new_chapter_description": fused.get("summary", ""),
            "chapters_to_freeze": [],
            "chapter_updates": {},
            "chunks_to_evict": [],
            "reasoning": f"fallback due to error: {e}",
        }


# ── Step 6: Persist everything ────────────────────────────────────────────────

def save_chunk_analysis(segment_key, bucket, size, duration, iframe_count,
                        transcript, tx_segments, tx_words, analysis, tx_ref,
                        chunk_idx, stream_id, chapter_id,
                        stream_start_sec, stream_end_sec, channel_id="unknown",
                        inference_duration_sec=0.0):
    table = dynamodb.Table(TABLE)
    visual = analysis.get("visual_understanding", {})
    audio  = analysis.get("audio_understanding", {})
    fused  = analysis.get("fused_understanding", {})

    # Sanitise per-frame list — keep metadata, no b64 image data
    raw_frames = visual.get("frames", [])
    visual_frames = []
    for f in raw_frames:
        visual_frames.append({
            "frame_index":    f.get("frame_index", 0),
            "pts_sec":        str(round(float(f.get("pts_sec", 0)), 3)),
            "abs_time_sec":   str(round(float(f.get("abs_time_sec", 0)), 3)),
            "description":    f.get("description", ""),
            "scene_change":   bool(f.get("scene_change", False)),
            "subjects":       f.get("subjects", []),
            "text_on_screen": f.get("text_on_screen", ""),
        })

    item = {
        "segment_key":        segment_key,
        "timestamp":          str(int(time.time())),
        "stream_id":          stream_id,
        "channel_id":         channel_id,
        "chunk_idx":          chunk_idx,
        "chapter_id":         chapter_id,
        "bucket":             bucket,
        "size_bytes":         Decimal(str(size)),
        "duration_seconds":   Decimal(str(round(duration, 3))),
        "iframe_count":       len(raw_frames),
        "transcribe_mode":    TRANSCRIBE_MODE,
        "transcribe_ref":     tx_ref or "skipped",
        "transcript":         transcript or "",
        "transcript_segments": json.dumps(tx_segments) if tx_segments else "[]",
        "transcript_words":    json.dumps(tx_words)    if tx_words    else "[]",
        "nova_model":         NOVA_MODEL,
        "analysis_raw":       json.dumps(analysis),
        "stream_start_sec":   Decimal(str(round(stream_start_sec, 3))),
        "stream_end_sec":     Decimal(str(round(stream_end_sec, 3))),
        "stream_start_fmt":   _fmt_sec(stream_start_sec),
        "stream_end_fmt":     _fmt_sec(stream_end_sec),
        # Visual — top-level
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
    }
    table.put_item(Item=item)
    print(f"Chunk saved: {segment_key} | channel={channel_id} | chapter={chapter_id} | "
          f"frames={len(visual_frames)} | transition={item['topic_transition']} | "
          f"inference={inference_duration_sec}s | fused={item['fused_content_type']}/{item['fused_sentiment']}")


def save_chapter(stream_id, chapter_id, title, description, chunk_ids, status,
                 frozen_at=None, start_time=None, end_time=None,
                 stream_start_sec=None, stream_end_sec=None):
    table = dynamodb.Table(CHAPTERS_TBL)
    item = {
        "stream_id":   stream_id,
        "chapter_id":  chapter_id,
        "title":       title,
        "description": description,
        "chunk_ids":   chunk_ids,
        "status":      status,
        "created_at":  str(int(time.time())),
    }
    if start_time:
        item["start_time"] = start_time
    if end_time:
        item["end_time"] = end_time
    if stream_start_sec is not None:
        item["stream_start_sec"] = Decimal(str(round(stream_start_sec, 3)))
        item["stream_start_fmt"]  = _fmt_sec(stream_start_sec)
    if stream_end_sec is not None:
        item["stream_end_sec"] = Decimal(str(round(stream_end_sec, 3)))
        item["stream_end_fmt"]  = _fmt_sec(stream_end_sec)
    if frozen_at:
        item["frozen_at"] = frozen_at
    table.put_item(Item=item)
    start_fmt = _fmt_sec(stream_start_sec) if stream_start_sec is not None else "?"
    end_fmt   = _fmt_sec(stream_end_sec)   if stream_end_sec   is not None else "?"
    print(f"Chapter saved: {chapter_id} [{status}] '{title}' "
          f"stream=[{start_fmt} → {end_fmt}] chunks={chunk_ids}")


def save_context(context):
    """Save rolling context, converting all floats to Decimal for DynamoDB."""
    def _to_decimal(obj):
        if isinstance(obj, float):
            return Decimal(str(round(obj, 3)))
        if isinstance(obj, dict):
            return {k: _to_decimal(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_to_decimal(i) for i in obj]
        return obj

    table = dynamodb.Table(CONTEXT_TBL)
    context["chunk_window"] = context["chunk_window"][-CONTEXT_SIZE:]
    table.put_item(Item=_to_decimal({
        "stream_id":              context["stream_id"],
        "chunk_window":           context["chunk_window"],
        "open_chapters":          context["open_chapters"],
        "frozen_chapters":        context["frozen_chapters"][-5:],
        "chapter_counter":        context["chapter_counter"],
        "total_chunks":           context.get("total_chunks", 0),
        "stream_elapsed_seconds": context.get("stream_elapsed_seconds", 0),
        "updated_at":             str(int(time.time())),
    }))


# ── Main handler ──────────────────────────────────────────────────────────────

def lambda_handler(event, context):
    global _current_s3_key

    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key    = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        size   = record["s3"]["object"].get("size", 0)

        _current_s3_key = key
        print(f"S3 event: {record['eventName']} | {key} | {size} bytes | mode={TRANSCRIBE_MODE}")

        channel_id = key.split("/")[0] if "/" in key else "unknown"
        stream_id  = "/".join(key.split("/")[:-1]) or "default-stream"
        job_name   = f"tams-{os.path.basename(key).replace('.ts','')}-{int(time.time())}"[:200]

        inference_start = time.time()

        with tempfile.TemporaryDirectory() as tmpdir:
            ts_path    = os.path.join(tmpdir, "segment.ts")
            frames_dir = os.path.join(tmpdir, "frames")
            os.makedirs(frames_dir)

            download_segment(bucket, key, ts_path)

            # Parallel: iframe extraction + transcription
            with ThreadPoolExecutor(max_workers=2) as pool:
                future_frames = pool.submit(extract_iframes_jpeg, ts_path, frames_dir)
                future_tx     = pool.submit(get_transcript, ts_path, job_name, key)
                frames, duration = future_frames.result()
                transcript, tx_segments, tx_words, tx_ref = future_tx.result()

        # Step 3: Analyse chunk — need chunk_start_sec for frame abs_time
        # When chapters disabled, start_sec is 0; when enabled, load context first
        if ENABLE_CHAPTERS:
            ctx = load_context(stream_id)
            chunk_idx = ctx["total_chunks"]
            ctx["total_chunks"] += 1

            stream_elapsed = float(ctx.get("stream_elapsed_seconds", 0))
            chunk_start_sec = stream_elapsed
            chunk_end_sec   = stream_elapsed + duration
            ctx["stream_elapsed_seconds"] = chunk_end_sec
            print(f"Stream time: {chunk_start_sec:.3f}s → {chunk_end_sec:.3f}s (duration={duration:.1f}s)")
        else:
            chunk_idx       = 0
            chapter_id      = "chapters-disabled"
            chunk_start_sec = 0.0
            chunk_end_sec   = duration

        chunk_analysis = analyse_chunk_with_nova(frames, transcript, key, duration,
                                                 chunk_start_sec=chunk_start_sec)

        # Step 4-6: Chapter management (only when ENABLE_CHAPTERS=true)
        if ENABLE_CHAPTERS:
            decision = manage_chapters_with_nova(chunk_analysis, ctx, key, chunk_idx)
            chunk_wall_time  = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            assigned_chapter = decision.get("chunk_chapter_assignment", "new")
            chapter_id       = None

            if assigned_chapter == "new":
                ctx["chapter_counter"] += 1
                chapter_id = f"ch-{ctx['chapter_counter']:03d}"
                new_chapter = {
                    "chapter_id":       chapter_id,
                    "title":            decision.get("new_chapter_title", f"Chapter {ctx['chapter_counter']}"),
                    "description":      decision.get("new_chapter_description", ""),
                    "chunk_ids":        [chunk_idx],
                    "status":           "open",
                    "start_time":       chunk_wall_time,
                    "end_time":         chunk_wall_time,
                    "stream_start_sec": chunk_start_sec,
                    "stream_end_sec":   chunk_end_sec,
                }
                ctx["open_chapters"].append(new_chapter)
                save_chapter(stream_id, chapter_id,
                             new_chapter["title"], new_chapter["description"],
                             [chunk_idx], "open",
                             start_time=chunk_wall_time, end_time=chunk_wall_time,
                             stream_start_sec=chunk_start_sec, stream_end_sec=chunk_end_sec)
            else:
                chapter_id = assigned_chapter
                for ch in ctx["open_chapters"]:
                    if ch["chapter_id"] == chapter_id:
                        ch["chunk_ids"].append(chunk_idx)
                        ch["end_time"] = chunk_wall_time
                        ch["stream_end_sec"] = chunk_end_sec
                        updates = decision.get("chapter_updates", {}).get(chapter_id, {})
                        if updates.get("title"):       ch["title"] = updates["title"]
                        if updates.get("description"): ch["description"] = updates["description"]
                        save_chapter(stream_id, chapter_id,
                                     ch["title"], ch["description"], ch["chunk_ids"], "open",
                                     start_time=ch.get("start_time"), end_time=chunk_wall_time,
                                     stream_start_sec=ch.get("stream_start_sec", 0),
                                     stream_end_sec=chunk_end_sec)
                        break

            for ch_id, updates in decision.get("chapter_updates", {}).items():
                if ch_id == chapter_id: continue
                for ch in ctx["open_chapters"]:
                    if ch["chapter_id"] == ch_id:
                        if updates.get("title"):       ch["title"] = updates["title"]
                        if updates.get("description"): ch["description"] = updates["description"]
                        save_chapter(stream_id, ch_id, ch["title"], ch["description"],
                                     ch["chunk_ids"], "open")

            frozen_now = decision.get("chapters_to_freeze", [])
            still_open = []
            for ch in ctx["open_chapters"]:
                if ch["chapter_id"] in frozen_now:
                    ch["status"] = "frozen"
                    ch["frozen_at"] = str(int(time.time()))
                    ch["end_time"] = chunk_wall_time
                    ch["stream_end_sec"] = chunk_end_sec
                    ctx["frozen_chapters"].append(ch)
                    save_chapter(stream_id, ch["chapter_id"], ch["title"],
                                 ch["description"], ch["chunk_ids"], "frozen",
                                 frozen_at=ch["frozen_at"],
                                 start_time=ch.get("start_time"), end_time=chunk_wall_time,
                                 stream_start_sec=ch.get("stream_start_sec", 0),
                                 stream_end_sec=chunk_end_sec)
                    print(f"Chapter frozen: {ch['chapter_id']} '{ch['title']}' "
                          f"[{_fmt_sec(ch.get('stream_start_sec',0))} → {_fmt_sec(chunk_end_sec)}]")
                else:
                    still_open.append(ch)
            ctx["open_chapters"] = still_open

            evict_set = set(decision.get("chunks_to_evict", []))
            if evict_set:
                before = len(ctx["chunk_window"])
                ctx["chunk_window"] = [c for c in ctx["chunk_window"]
                                       if c["chunk_idx"] not in evict_set]
                print(f"Evicted {before - len(ctx['chunk_window'])} chunks from context window")

            fused = chunk_analysis.get("fused_understanding", {})
            ctx["chunk_window"].append({
                "chunk_idx":        chunk_idx,
                "segment_key":      key,
                "chapter_id":       chapter_id,
                "content_type":     fused.get("content_type", "unknown"),
                "fused_summary":    fused.get("summary", "")[:200],
                "timestamp":        str(int(time.time())),
                "wall_time":        chunk_wall_time,
                "stream_start_sec": chunk_start_sec,
                "stream_end_sec":   chunk_end_sec,
            })
            save_context(ctx)
            print(f"Done: chunk={chunk_idx} chapter={chapter_id} "
                  f"open={[c['chapter_id'] for c in ctx['open_chapters']]} "
                  f"frozen={[c['chapter_id'] for c in ctx['frozen_chapters']]} "
                  f"window={len(ctx['chunk_window'])}")
        else:
            print(f"Chapters disabled (ENABLE_CHAPTERS=false) | duration={duration:.1f}s")

        inference_duration = round(time.time() - inference_start, 2)
        print(f"Inference complete in {inference_duration}s for {key}")

        # Step 6: Save chunk analysis
        save_chunk_analysis(key, bucket, size, duration, len(frames),
                            transcript, tx_segments, tx_words, chunk_analysis, tx_ref,
                            chunk_idx, stream_id, chapter_id,
                            chunk_start_sec, chunk_end_sec, channel_id,
                            inference_duration_sec=inference_duration)

    return {"statusCode": 200}
