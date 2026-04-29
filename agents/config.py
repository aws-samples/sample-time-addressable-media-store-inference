"""
Shared configuration for TAMS inference Strands agents.
"""

import os

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
MODEL_ID = os.environ.get("AGENT_MODEL_ID", "us.anthropic.claude-sonnet-4-6")
MEMORY_ID = os.environ.get("MEMORY_ID", "")
DDB_TABLE = os.environ.get("DYNAMODB_TABLE", "tams-inference-chunk-analysis-dev")


def auto_detect_memory_id():
    """Auto-detect the TAMS memory ID if not set."""
    if MEMORY_ID:
        return MEMORY_ID
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    resp = control.list_memories()
    for m in resp.get("memories", []):
        if "tams_inference_memory" in m["id"]:
            return m["id"]
    raise RuntimeError("No TAMS memory found. Set MEMORY_ID env var or deploy memory first.")


def get_actor_ids():
    """Get all flow/channel IDs from DynamoDB."""
    ddb = boto3.resource("dynamodb", region_name=REGION)
    table = ddb.Table(DDB_TABLE)
    ids = set()
    resp = table.scan(Limit=100, ProjectionExpression="channel_id, flow_id")
    for item in resp.get("Items", []):
        cid = item.get("channel_id", "")
        if cid:
            ids.add(cid)
    return list(ids)
