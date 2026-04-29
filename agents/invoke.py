"""
Invoke TAMS inference agent on AgentCore Runtime.

Usage:
  python3 agents/invoke.py <memory_id> <channel_id> [prompt]

Examples:
  python3 agents/invoke.py tams_inference_memory_dev-zhAk6135WT 1d5ad6ce-3882-48fe-aa5c-fc5875ce872b
  python3 agents/invoke.py <mem_id> <ch_id> "What topics were discussed?"
  python3 agents/invoke.py <mem_id> <ch_id> "What key facts were extracted?"
  python3 agents/invoke.py <mem_id> <ch_id> "What topic transitions happened?"
"""

import argparse
import os
import json
import sys

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
RUNTIME_NAME = "tams_inference_agents"


def find_runtime_arn():
    client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    resp = client.list_agent_runtimes()
    for rt in resp.get("agentRuntimes", []):
        if RUNTIME_NAME in rt.get("agentRuntimeName", ""):
            return rt.get("agentRuntimeArn", "")
    return None


def main():
    parser = argparse.ArgumentParser(description="Invoke TAMS inference agent")
    parser.add_argument("memory_id", help="AgentCore Memory ID")
    parser.add_argument("channel_id", help="Channel/flow ID")
    parser.add_argument("prompt", nargs="?", default="Summarise the broadcast session")
    args = parser.parse_args()

    arn = find_runtime_arn()
    if not arn:
        print("ERROR: No TAMS agent runtime found. Deploy first with: bash agents/deploy.sh")
        sys.exit(1)

    payload = json.dumps({
        "memory_id": args.memory_id,
        "channel_id": args.channel_id,
        "prompt": args.prompt,
    })

    print(f"Runtime: {arn}")
    print(f"Channel: {args.channel_id}")
    print(f"Prompt: {args.prompt}\n")

    client = boto3.client("bedrock-agentcore", region_name=REGION)
    resp = client.invoke_agent_runtime(
        agentRuntimeArn=arn,
        runtimeSessionId="tams-invoke-" + "x" * 25,
        payload=payload,
    )

    body = json.loads(resp["response"].read())
    print(json.dumps(body, indent=2))


if __name__ == "__main__":
    main()
