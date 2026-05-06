"""Get latest segment from TAMS, generate presigned URL, invoke Lambda.

Reads configuration from .env or environment variables:
  COGNITO_CLIENT_ID, TAMS_USERNAME, TAMS_PASSWORD, TAMS_API_ENDPOINT
"""
import json
import os
import time
import urllib.request

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")


def get_tams_token():
    """Get Cognito AccessToken from environment credentials."""
    client_id = os.environ.get("COGNITO_CLIENT_ID")
    username = os.environ.get("TAMS_USERNAME")
    password = os.environ.get("TAMS_PASSWORD")
    if not all([client_id, username, password]):
        raise RuntimeError("Set COGNITO_CLIENT_ID, TAMS_USERNAME, TAMS_PASSWORD env vars")
    auth = boto3.client("cognito-idp", region_name=REGION)
    resp = auth.initiate_auth(
        AuthFlow="USER_PASSWORD_AUTH",
        ClientId=client_id,
        AuthParameters={"USERNAME": username, "PASSWORD": password},
    )
    return resp["AuthenticationResult"]["AccessToken"]


def get_latest_segment(tams_api, flow_id, token):
    """Fetch the latest segment from TAMS."""
    url = f"{tams_api}/flows/{flow_id}/segments?limit=1&reverse=true"
    if not url.startswith("https://"):
        raise ValueError(f"Only HTTPS URLs allowed: {url[:50]}")
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:  # nosec B310 # nosemgrep: dynamic-urllib-use-detected
        return json.loads(r.read())


def get_presigned_url(seg):
    """Extract or generate a presigned URL for the segment."""
    for u in seg.get("get_urls", []):
        if u.get("presigned"):
            return u["url"]
    # Generate from S3 path
    for u in seg.get("get_urls", []):
        if "s3" in u.get("label", ""):
            raw_url = u["url"]
            host_path = raw_url.replace("https://", "")
            parts = host_path.split("/", 1)
            bucket = parts[0].split(".s3.")[0]
            key = parts[1] if len(parts) > 1 else ""
            s3 = boto3.client("s3", region_name=REGION)
            presigned = s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600
            )
            print(f"Generated presigned URL for s3://{bucket}/{key}")
            return presigned
    return None


def main():
    tams_api = os.environ.get("TAMS_API_ENDPOINT")
    flow_id = os.environ.get("TAMS_FLOW_ID", "78596c09-fd52-467d-8822-50cd54d0d136")
    if not tams_api:
        raise RuntimeError("Set TAMS_API_ENDPOINT env var")

    token = get_tams_token()
    segments = get_latest_segment(tams_api, flow_id, token)
    seg = segments[0]
    object_id = seg.get("object_id", "unknown")
    timerange = seg.get("timerange", "")
    presigned_url = get_presigned_url(seg)

    if not presigned_url:
        raise RuntimeError("No presigned URL found for segment")

    print(f"Segment  : {object_id}")
    print(f"Timerange: {timerange}")
    print(f"URL      : {presigned_url[:80]}...")

    tams_event = {
        "event_type": "flows/segments_added",
        "event": {
            "flow_id": flow_id,
            "segments": [{
                "get_urls": [{"url": presigned_url, "presigned": True}],
                "object_id": object_id,
                "timerange": timerange,
            }],
        },
    }
    sqs_event = {"Records": [{"body": json.dumps(tams_event)}]}

    print("\nInvoking tams-inference-segment-processor-dev...")
    lam = boto3.client("lambda", region_name=REGION)
    t0 = time.time()
    resp = lam.invoke(
        FunctionName="tams-inference-segment-processor-dev",
        InvocationType="RequestResponse",
        Payload=json.dumps(sqs_event),
    )
    elapsed = round(time.time() - t0, 2)
    result = json.loads(resp["Payload"].read())

    print(f"\nTotal    : {elapsed}s")
    print(f"Error    : {resp.get('FunctionError')}")
    print(f"Response : {json.dumps(result)[:200]}")


if __name__ == "__main__":
    main()
