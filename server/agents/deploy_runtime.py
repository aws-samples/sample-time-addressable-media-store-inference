"""
Deploy TAMS Inference Agents to AgentCore Runtime.

Creates an AgentCore Runtime with HTTP endpoint for invoking
the summary, facts, and episodes agents.

Usage:
  python3 agents/deploy_runtime.py
  python3 agents/deploy_runtime.py --delete
  python3 agents/deploy_runtime.py --status
"""

import argparse
import os
import json
import sys
import time

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
RUNTIME_NAME = "tams_inference_agents"
ACCOUNT_ID = boto3.client("sts").get_caller_identity()["Account"]


def get_or_create_role():
    """Create IAM role for AgentCore Runtime."""
    iam = boto3.client("iam")
    role_name = "tams-inference-agentcore-runtime-role"

    try:
        resp = iam.get_role(RoleName=role_name)
        print(f"  Role exists: {role_name}")
        return resp["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        pass

    print(f"  Creating role: {role_name}")
    trust = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
            "Action": "sts:AssumeRole",
        }],
    }
    resp = iam.create_role(
        RoleName=role_name,
        AssumeRolePolicyDocument=json.dumps(trust),
        Description="AgentCore Runtime role for TAMS inference agents",
    )
    role_arn = resp["Role"]["Arn"]

    # Attach policies for Bedrock, AgentCore Memory, DynamoDB
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="TAMSAgentPermissions",
        PolicyDocument=json.dumps({
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": "bedrock:InvokeModel",
                    "Resource": "*",
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "bedrock-agentcore:CreateEvent",
                        "bedrock-agentcore:ListEvents",
                        "bedrock-agentcore:RetrieveMemoryRecords",
                    ],
                    "Resource": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT_ID}:memory/*",
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "dynamodb:Scan",
                        "dynamodb:Query",
                        "dynamodb:GetItem",
                    ],
                    "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT_ID}:table/tams-inference-*",
                },
            ],
        }),
    )
    print("  Waiting for IAM role propagation...")
    time.sleep(10)
    return role_arn


def find_existing_runtime(client):
    """Find existing TAMS runtime."""
    resp = client.list_agent_runtimes()
    for rt in resp.get("runtimeSummaries", []):
        if RUNTIME_NAME in rt.get("agentRuntimeName", ""):
            return rt
    return None


def deploy():
    """Deploy agents to AgentCore Runtime using starter toolkit."""
    print("Deploying TAMS Inference Agents to AgentCore Runtime...\n")

    role_arn = get_or_create_role()
    client = boto3.client("bedrock-agentcore-control", region_name=REGION)

    existing = find_existing_runtime(client)
    if existing:
        print(f"  Runtime already exists: {existing.get('agentRuntimeId', '?')}")
        print(f"  Status: {existing.get('status', '?')}")
        print(f"\n  Use --delete to remove it first, or --status to check.")
        return

    print(f"\n  To deploy, use the AgentCore CLI:")
    print(f"    cd agents")
    print(f"    agentcore configure --entrypoint runtime_app.py")
    print(f"    agentcore launch")
    print(f"\n  Or deploy manually with Docker (see agents/README.md)")
    print(f"\n  Role ARN: {role_arn}")


def status():
    """Check runtime status."""
    client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    existing = find_existing_runtime(client)
    if existing:
        rt_id = existing.get("agentRuntimeId", "?")
        detail = client.get_agent_runtime(agentRuntimeId=rt_id)
        rt = detail.get("agentRuntime", detail)
        print(f"Runtime: {rt.get('agentRuntimeName', '?')}")
        print(f"ID: {rt_id}")
        print(f"Status: {rt.get('status', '?')}")
        print(f"ARN: {rt.get('agentRuntimeArn', '?')}")
        print(f"Created: {rt.get('createdAt', '?')}")
    else:
        print("No TAMS inference runtime found.")


def delete():
    """Delete the runtime."""
    client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    existing = find_existing_runtime(client)
    if not existing:
        print("No runtime found to delete.")
        return

    rt_id = existing.get("agentRuntimeId", "")
    print(f"Deleting runtime: {rt_id}")
    client.delete_agent_runtime(agentRuntimeId=rt_id)
    print("Deleted.")

    # Clean up role
    iam = boto3.client("iam")
    role_name = "tams-inference-agentcore-runtime-role"
    try:
        iam.delete_role_policy(RoleName=role_name, PolicyName="TAMSAgentPermissions")
        iam.delete_role(RoleName=role_name)
        print(f"Deleted role: {role_name}")
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description="Deploy TAMS agents to AgentCore Runtime")
    parser.add_argument("--delete", action="store_true", help="Delete the runtime")
    parser.add_argument("--status", action="store_true", help="Check runtime status")
    args = parser.parse_args()

    if args.delete:
        delete()
    elif args.status:
        status()
    else:
        deploy()


if __name__ == "__main__":
    main()
