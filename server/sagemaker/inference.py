"""
SageMaker custom inference handler for openai/whisper-medium.

Placed inside code.tar.gz at the root level.
The HuggingFace DLC calls:
  model_fn      — load model once at container startup
  input_fn      — deserialise the incoming request
  predict_fn    — run inference
  output_fn     — serialise the response

Supported request formats
--------------------------
1. JSON with base64-encoded audio:
   {"audio_base64": "<base64>", "language": "en", "task": "transcribe"}

2. JSON with a presigned S3 URL:
   {"presigned_url": "https://...", "language": "en"}

3. Raw audio bytes (Content-Type: audio/mpeg | audio/wav | audio/ogg):
   POST body = raw bytes

Response (JSON)
---------------
{
  "text": "full transcript",
  "language": "en",
  "segments": [{"start": 0.0, "end": 4.2, "text": "..."}, ...],
  "duration_seconds": 42.1
}
"""

import base64
import io
import json
import logging
import os
import tempfile
import time
import urllib.request

import torch

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# ── Model loading ─────────────────────────────────────────────────────────────

def model_fn(model_dir: str):
    """
    Load whisper-medium from HuggingFace Hub (cached in /tmp/hf_cache).
    Returns a dict with the pipeline so predict_fn can use it directly.
    """
    from transformers import pipeline, WhisperProcessor, WhisperForConditionalGeneration

    model_id = os.environ.get("HF_MODEL_ID", "openai/whisper-medium")
    device = 0 if torch.cuda.is_available() else -1
    dtype  = torch.float16 if torch.cuda.is_available() else torch.float32

    logger.info(f"Loading {model_id} on device={device} dtype={dtype}")
    t0 = time.time()

    asr_pipeline = pipeline(
        task="automatic-speech-recognition",
        model=model_id,
        torch_dtype=dtype,
        device=device,
        # Return word-level timestamps
        return_timestamps="word",
        chunk_length_s=30,
        stride_length_s=5,
        generate_kwargs={
            "task": "transcribe",
            "language": None,
        },
    )

    logger.info(f"Model loaded in {time.time() - t0:.1f}s")
    return {"pipeline": asr_pipeline}


# ── Input deserialisation ─────────────────────────────────────────────────────

def input_fn(request_body, content_type: str = "application/json"):
    """
    Parse the incoming request into a dict:
      {
        "audio_bytes": bytes,
        "language": str | None,
        "task": "transcribe" | "translate"
      }
    """
    content_type = content_type.lower().split(";")[0].strip()

    # ── Raw audio bytes ───────────────────────────────────────────────────────
    if content_type in ("audio/mpeg", "audio/mp3", "audio/wav",
                        "audio/ogg", "audio/flac", "audio/webm",
                        "application/octet-stream"):
        return {"audio_bytes": request_body, "language": None, "task": "transcribe"}

    # ── JSON payload ──────────────────────────────────────────────────────────
    if isinstance(request_body, (bytes, bytearray)):
        request_body = request_body.decode("utf-8")

    body = json.loads(request_body)

    audio_bytes = None

    if "audio_base64" in body:
        audio_bytes = base64.b64decode(body["audio_base64"])

    elif "presigned_url" in body:
        url = body["presigned_url"]
        if not url.startswith("https://"):
            raise ValueError(f"Only HTTPS presigned URLs allowed, got: {url[:50]}")
        logger.info(f"Downloading audio from presigned URL...")
        with urllib.request.urlopen(url, timeout=30) as resp:  # nosec B310 # nosemgrep: dynamic-urllib-use-detected
            audio_bytes = resp.read()
        logger.info(f"Downloaded {len(audio_bytes)} bytes")

    elif "s3_uri" in body:
        # s3://bucket/key  — requires the SageMaker role to have S3 read access
        import boto3
        s3 = boto3.client("s3")
        uri = body["s3_uri"]
        bucket, key = uri.replace("s3://", "").split("/", 1)
        buf = io.BytesIO()
        s3.download_fileobj(bucket, key, buf)
        audio_bytes = buf.getvalue()
        logger.info(f"Downloaded {len(audio_bytes)} bytes from {uri}")

    else:
        raise ValueError("Request must contain one of: audio_base64, presigned_url, s3_uri, or raw audio bytes")

    return {
        "audio_bytes": audio_bytes,
        "language":    body.get("language"),       # e.g. "en", "fr" — None = auto
        "task":        body.get("task", "transcribe"),  # "transcribe" | "translate"
    }


# ── Inference ─────────────────────────────────────────────────────────────────

def predict_fn(input_data: dict, model: dict):
    """
    Run whisper-medium on the audio bytes.
    Returns a dict with text, language, segments, duration.
    """
    asr = model["pipeline"]
    audio_bytes: bytes = input_data["audio_bytes"]
    language:    str   = input_data.get("language")
    task:        str   = input_data.get("task", "transcribe")

    # Write audio to a temp file — transformers pipeline accepts file paths
    suffix = ".audio"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(audio_bytes)
        f.flush()
        tmp_path = f.name

    try:
        t0 = time.time()

        generate_kwargs = {"task": task}
        if language:
            generate_kwargs["language"] = language

        result = asr(
            tmp_path,
            generate_kwargs=generate_kwargs,
            return_timestamps=True,
        )

        elapsed = round(time.time() - t0, 2)
        logger.info(f"Inference complete in {elapsed}s | text[:100]={result['text'][:100]}")

    finally:
        os.unlink(tmp_path)

    # Word-level timestamps come back in result["chunks"] when return_timestamps="word"
    words = []
    segments = []
    current_segment_words = []
    current_segment_start = None

    for chunk in result.get("chunks", []):
        ts   = chunk.get("timestamp", (None, None))
        text = chunk.get("text", "").strip()
        start = round(float(ts[0]), 3) if ts[0] is not None else None
        end   = round(float(ts[1]), 3) if ts[1] is not None else None

        words.append({"word": text, "start": start, "end": end})

        # Group words into sentence-like segments (split on sentence-ending punctuation)
        if current_segment_start is None:
            current_segment_start = start
        current_segment_words.append(text)

        if text.endswith((".", "?", "!", ",")) or len(current_segment_words) >= 10:
            segments.append({
                "start": current_segment_start,
                "end":   end,
                "text":  " ".join(current_segment_words),
            })
            current_segment_words = []
            current_segment_start = None

    # Flush any remaining words as a final segment
    if current_segment_words:
        last_end = words[-1]["end"] if words else None
        segments.append({
            "start": current_segment_start,
            "end":   last_end,
            "text":  " ".join(current_segment_words),
        })

    duration = words[-1]["end"] if words and words[-1]["end"] is not None else None

    return {
        "text":             result.get("text", "").strip(),
        "language":         language or "auto-detected",
        "task":             task,
        "segments":         segments,
        "words":            words,
        "duration_seconds": duration,
        "inference_time_s": elapsed,
    }


# ── Output serialisation ──────────────────────────────────────────────────────

def output_fn(prediction: dict, accept: str = "application/json"):
    return json.dumps(prediction), "application/json"
