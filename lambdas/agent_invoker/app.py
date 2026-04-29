"""
agent_invoker Lambda — Invokes the TAMS inference agent on AgentCore Runtime.

API Gateway routes:
  POST /agent/ask  — Ask any question about a broadcast channel

Request body:
  {
    "channel_id": "<flow-id>",
    "prompt": "What topics were discussed?"
  }

The Lambda looks up the AgentCore Runtime ARN and Memory ID automatically,
then invokes the unified agent which picks the right tools based on the prompt.
"""

import json
import os

import boto3

REGION = os.environ.get("AWS_REGION", "us-east-1")
RUNTIME_ARN = os.environ.get("AGENT_RUNTIME_ARN", "")
MEMORY_ID = os.environ.get("MEMORY_ID", "")

_agentcore_client = boto3.client("bedrock-agentcore", region_name=REGION)

HEADERS = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}


def lambda_handler(event, context):
    # Parse request
    if "body" in event:
        body = json.loads(event["body"]) if isinstance(event["body"], str) else event["body"]
    else:
        body = event

    channel_id = body.get("channel_id") or body.get("channel_ids", [""])[0]
    prompt = body.get("prompt") or body.get("question", "Summarise the broadcast session")

    if not channel_id:
        return {
            "statusCode": 400,
            "headers": HEADERS,
            "body": json.dumps({"error": "channel_id is required"}),
        }

    if not RUNTIME_ARN:
        return {
            "statusCode": 500,
            "headers": HEADERS,
            "body": json.dumps({"error": "AGENT_RUNTIME_ARN not configured"}),
        }

    if not MEMORY_ID:
        return {
            "statusCode": 500,
            "headers": HEADERS,
            "body": json.dumps({"error": "MEMORY_ID not configured"}),
        }

    # Build payload for the AgentCore Runtime agent
    payload = json.dumps({
        "memory_id": MEMORY_ID,
        "channel_id": channel_id,
        "prompt": prompt,
    })

    print(f"Invoking agent: channel={channel_id} prompt={prompt[:100]}")

    try:
        resp = _agentcore_client.invoke_agent_runtime(
            agentRuntimeArn=RUNTIME_ARN,
            runtimeSessionId=f"lambda-{context.aws_request_id}" if context else "lambda-local",
            payload=payload,
        )

        result = json.loads(resp["response"].read())
        print(f"Agent response received")

        # Extract the text from the agent response
        response_msg = result.get("response", {})
        content = response_msg.get("content", [])
        answer = content[0].get("text", "") if content else str(response_msg)

        return {
            "statusCode": 200,
            "headers": HEADERS,
            "body": json.dumps({
                "answer": answer,
                "channel_id": channel_id,
                "prompt": prompt,
            }),
        }

    except Exception as e:
        print(f"Agent invocation error: {e}")
        return {
            "statusCode": 500,
            "headers": HEADERS,
            "body": json.dumps({"error": str(e)}),
        }
