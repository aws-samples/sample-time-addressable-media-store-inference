"""
whisper_client.py — Python client for the whisper-medium SageMaker endpoint.

Usage examples
--------------
# Transcribe a local file
python whisper_client.py --file audio.mp3

# Transcribe from a presigned S3 URL
python whisper_client.py --url "https://bucket.s3.amazonaws.com/audio.mp3?..."

# Transcribe from S3 URI (requires endpoint role to have S3 read)
python whisper_client.py --s3 s3://my-bucket/audio/clip.wav

# Translate to English
python whisper_client.py --file audio.mp3 --task translate --language fr

# Use a different endpoint name
python whisper_client.py --file audio.mp3 --endpoint my-whisper-endpoint
"""

import argparse
import base64
import json
import sys
import time
from datetime import datetime

import boto3


# ── Core invoke function ──────────────────────────────────────────────────────

def transcribe_file(
    file_path: str,
    endpoint_name: str = "whisper-medium-inference",
    language: str = None,
    task: str = "transcribe",
    region: str = "us-east-1",
) -> dict:
    """
    Transcribe a local audio file via the SageMaker endpoint.

    Args:
        file_path:     Path to local audio file (mp3, wav, ogg, flac, etc.)
        endpoint_name: SageMaker endpoint name
        language:      ISO language code e.g. "en", "fr" — None = auto-detect
        task:          "transcribe" or "translate" (translate → English)
        region:        AWS region

    Returns:
        dict with keys: text, language, task, segments, duration_seconds
    """
    with open(file_path, "rb") as f:
        audio_bytes = f.read()

    payload = {"audio_base64": base64.b64encode(audio_bytes).decode("utf-8")}
    if language:
        payload["language"] = language
    payload["task"] = task

    return _invoke(endpoint_name, payload, region)


def transcribe_presigned_url(
    presigned_url: str,
    endpoint_name: str = "whisper-medium-inference",
    language: str = None,
    task: str = "transcribe",
    region: str = "us-east-1",
) -> dict:
    """
    Transcribe audio from a presigned S3 URL.
    The endpoint downloads the audio server-side — no local download needed.
    """
    payload = {"presigned_url": presigned_url, "task": task}
    if language:
        payload["language"] = language
    return _invoke(endpoint_name, payload, region)


def transcribe_s3(
    s3_uri: str,
    endpoint_name: str = "whisper-medium-inference",
    language: str = None,
    task: str = "transcribe",
    region: str = "us-east-1",
) -> dict:
    """
    Transcribe audio directly from an S3 URI (s3://bucket/key).
    Requires the SageMaker execution role to have s3:GetObject on the bucket.
    """
    payload = {"s3_uri": s3_uri, "task": task}
    if language:
        payload["language"] = language
    return _invoke(endpoint_name, payload, region)


def transcribe_bytes(
    audio_bytes: bytes,
    endpoint_name: str = "whisper-medium-inference",
    language: str = None,
    task: str = "transcribe",
    region: str = "us-east-1",
) -> dict:
    """
    Transcribe raw audio bytes — useful when you already have the audio in memory.
    Sends as base64-encoded JSON.
    """
    payload = {
        "audio_base64": base64.b64encode(audio_bytes).decode("utf-8"),
        "task": task,
    }
    if language:
        payload["language"] = language
    return _invoke(endpoint_name, payload, region)


# ── Internal invoke ───────────────────────────────────────────────────────────

def _invoke(endpoint_name: str, payload: dict, region: str) -> dict:
    client = boto3.client("sagemaker-runtime", region_name=region)

    start_dt = datetime.now()
    start_ts = time.time()
    print(f"  Start : {start_dt.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}")

    response = client.invoke_endpoint(
        EndpointName=endpoint_name,
        ContentType="application/json",
        Accept="application/json",
        Body=json.dumps(payload).encode("utf-8"),
    )

    end_dt  = datetime.now()
    elapsed = round(time.time() - start_ts, 3)
    print(f"  End   : {end_dt.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}")
    print(f"  Duration : {elapsed}s")

    body = response["Body"].read()
    parsed = json.loads(body)

    # The HF DLC wraps output in a list with one element per batch item.
    # Each element may itself be a JSON string. Unwrap fully.
    if isinstance(parsed, list):
        parsed = parsed[0]
    if isinstance(parsed, str):
        parsed = json.loads(parsed)

    parsed["_client_latency_s"] = elapsed
    parsed["_call_start"] = start_dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    parsed["_call_end"]   = end_dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return parsed


# ── Integration helper for tams_segment_processor ────────────────────────────

class WhisperSageMakerClient:
    """
    Drop-in replacement for the live_chunk_whisper Lambda call used in
    tams_segment_processor and live_chunk_processing.

    Usage:
        client = WhisperSageMakerClient()
        transcript, segments, words = client.transcribe_presigned(presigned_url)
    """

    def __init__(
        self,
        endpoint_name: str = "whisper-medium-inference",
        region: str = "us-east-1",
        language: str = None,
    ):
        self.endpoint_name = endpoint_name
        self.region = region
        self.language = language

    def transcribe_presigned(self, presigned_url: str) -> tuple[str, list, list]:
        """
        Returns (transcript: str, segments: list, words: list)
        matching the interface of live_chunk_whisper Lambda.
        """
        result = transcribe_presigned_url(
            presigned_url,
            endpoint_name=self.endpoint_name,
            language=self.language,
            region=self.region,
        )
        transcript = result.get("text", "")
        segments   = result.get("segments", [])
        # whisper-medium doesn't return word-level timestamps by default
        words      = []
        return transcript, segments, words

    def transcribe_bytes(self, audio_bytes: bytes) -> tuple[str, list, list]:
        result = transcribe_bytes(
            audio_bytes,
            endpoint_name=self.endpoint_name,
            language=self.language,
            region=self.region,
        )
        return result.get("text", ""), result.get("segments", []), []


# ── CLI ───────────────────────────────────────────────────────────────────────

def _print_result(result: dict):
    text        = result.get("text", "")
    language    = result.get("language", "?")
    task        = result.get("task", "?")
    duration    = result.get("duration_seconds")
    infer_time  = result.get("inference_time_s")
    latency     = result.get("_client_latency_s")
    segments    = result.get("segments", [])
    words       = result.get("words", [])

    rtf = round(infer_time / duration, 3) if infer_time and duration else None

    print(f"\n{'='*60}")
    print(f"  TRANSCRIPT")
    print(f"{'='*60}")
    print(text)

    print(f"\n  ── Timing ───────────────────────────────────────────────")
    print(f"  Call start       : {result.get('_call_start', '?')}")
    print(f"  Call end         : {result.get('_call_end', '?')}")
    print(f"  Round-trip       : {f'{latency:.3f}s' if latency else 'unknown'}  (incl. network + serialisation)")
    print(f"  Inference time   : {f'{infer_time:.3f}s' if infer_time else 'unknown'}  (server-side whisper)")
    print(f"  Audio duration   : {f'{duration:.2f}s' if duration else 'unknown'}")
    print(f"  Real-time factor : {f'{rtf:.3f}x' if rtf else 'unknown'}  (lower = faster; <1.0 = faster than real-time)")

    print(f"\n  ── Details ──────────────────────────────────────────────")
    print(f"  Language  : {language}")
    print(f"  Task      : {task}")
    print(f"  Segments  : {len(segments)}")

    if segments:
        print(f"\n  ── Segments ─────────────────────────────────────────────")
        for s in segments[:20]:
            start = f"{s['start']:.2f}s" if s.get("start") is not None else "?"
            end   = f"{s['end']:.2f}s"   if s.get("end")   is not None else "?"
            print(f"  [{start} → {end}] {s['text']}")
        if len(segments) > 20:
            print(f"  ... and {len(segments) - 20} more segments")

    words = result.get("words", [])
    if words:
        print(f"\n  ── Word Timestamps ({len(words)} words) ─────────────────────")
        for w in words[:50]:
            start = f"{w['start']:.3f}s" if w.get("start") is not None else "?"
            end   = f"{w['end']:.3f}s"   if w.get("end")   is not None else "?"
            print(f"  [{start} → {end}]  {w['word']}")
        if len(words) > 50:
            print(f"  ... and {len(words) - 50} more words")
    print()


def main():
    parser = argparse.ArgumentParser(description="Whisper SageMaker client")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file",     help="Local audio file path")
    group.add_argument("--url",      help="Presigned S3 URL")
    group.add_argument("--s3",       help="S3 URI (s3://bucket/key)")

    parser.add_argument("--model",    default="medium",
                        choices=["tiny", "base", "small", "medium", "large-v3"],
                        help="Single model to use (default: medium)")
    parser.add_argument("--models",   nargs="+",
                        choices=["tiny", "base", "small", "medium", "large-v3"],
                        help="Run multiple models and compare results side by side")
    parser.add_argument("--stack",    default="tams-inference-whisper",
                        help="Endpoint name prefix (default: tams-inference-whisper). Endpoint = <stack>-<model>-<uid>")
    parser.add_argument("--uid",      default="dev",
                        help="UniqueId suffix (default: dev). Endpoint = <stack>-<model>-<uid>")
    parser.add_argument("--endpoint", default=None,
                        help="Override endpoint name directly (ignores --model/--stack)")
    parser.add_argument("--language", default=None)
    parser.add_argument("--task",     default="transcribe",
                        choices=["transcribe", "translate"])
    parser.add_argument("--region",   default="us-east-1")
    parser.add_argument("--json",     action="store_true",
                        help="Output raw JSON")

    args = parser.parse_args()

    # Resolve which models to run
    model_list = args.models if args.models else [args.model]

    # Resolve endpoint name: explicit override > naming convention
    # CF template names endpoints as: tams-inference-whisper-<model>-<UniqueId>
    # --stack is the prefix before the model name

    # Single model — original behaviour
    if len(model_list) == 1:
        endpoint = args.endpoint or f"{args.stack}-{model_list[0]}-{args.uid}"
        print(f"  Model    : whisper-{model_list[0]}")
        print(f"  Endpoint : {endpoint}")
        try:
            if args.file:
                result = transcribe_file(args.file, endpoint, args.language, args.task, args.region)
            elif args.url:
                result = transcribe_presigned_url(args.url, endpoint, args.language, args.task, args.region)
            else:
                result = transcribe_s3(args.s3, endpoint, args.language, args.task, args.region)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                _print_result(result)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        return

    # Multi-model compare mode
    print(f"\n{'='*60}")
    print(f"  COMPARE MODE — {len(model_list)} models: {', '.join(model_list)}")
    print(f"{'='*60}\n")

    results = {}
    for model in model_list:
        endpoint = f"{args.stack}-{model}-{args.uid}"
        print(f"── whisper-{model} ({endpoint}) ──")
        try:
            if args.file:
                r = transcribe_file(args.file, endpoint, args.language, args.task, args.region)
            elif args.url:
                r = transcribe_presigned_url(args.url, endpoint, args.language, args.task, args.region)
            else:
                r = transcribe_s3(args.s3, endpoint, args.language, args.task, args.region)
            results[model] = r
        except Exception as e:
            print(f"  ERROR: {e}")
            results[model] = {"error": str(e)}
        print()

    if args.json:
        print(json.dumps(results, indent=2))
        return

    # Side-by-side summary table
    print(f"\n{'='*60}")
    print(f"  COMPARISON SUMMARY")
    print(f"{'='*60}")
    print(f"  {'Model':<12} {'Inference':>10} {'Round-trip':>12} {'RTF':>8}  Transcript (first 80 chars)")
    print(f"  {'-'*12} {'-'*10} {'-'*12} {'-'*8}  {'-'*40}")
    for model, r in results.items():
        if "error" in r:
            print(f"  {model:<12}  ERROR: {r['error'][:60]}")
            continue
        infer   = r.get("inference_time_s")
        latency = r.get("_client_latency_s")
        dur     = r.get("duration_seconds")
        rtf     = f"{infer/dur:.3f}x" if infer and dur else "n/a"
        infer_s = f"{infer:.2f}s" if infer else "n/a"
        lat_s   = f"{latency:.2f}s" if latency else "n/a"
        text    = r.get("text", "")[:80].replace("\n", " ")
        print(f"  {model:<12} {infer_s:>10} {lat_s:>12} {rtf:>8}  {text}")
    print()


if __name__ == "__main__":
    main()
