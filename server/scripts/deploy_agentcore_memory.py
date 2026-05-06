"""
Deploy AgentCore Memory for TAMS inference.

Creates (or reuses) an AgentCore Memory with semantic, summary, and episodic
strategies. Also creates the IAM execution role if needed.

Usage:
  python3 scripts/deploy_agentcore_memory.py
  python3 scripts/deploy_agentcore_memory.py --uid prod
  python3 scripts/deploy_agentcore_memory.py --delete   # tear down

Outputs the memory ID for use by deploy.sh.
"""

import argparse
import os
import json
import sys
import time

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
MEMORY_NAME_PREFIX = "tams_inference_memory"


def get_or_create_role(uid):
    """Create the IAM role for AgentCore Memory to invoke Bedrock models."""
    iam = boto3.client("iam")
    role_name = f"tams-inference-memory-role-{uid}"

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
        Description="AgentCore Memory execution role for TAMS inference",
    )
    role_arn = resp["Role"]["Arn"]

    # Attach inline policy for Bedrock model invocation
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="BedrockInvokeForMemory",
        PolicyDocument=json.dumps({
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Action": "bedrock:InvokeModel",
                "Resource": "*",
            }],
        }),
    )
    # Wait for role propagation
    print("  Waiting for IAM role propagation...")
    time.sleep(10)
    return role_arn


def delete_role(uid):
    """Delete the IAM role."""
    iam = boto3.client("iam")
    role_name = f"tams-inference-memory-role-{uid}"
    try:
        iam.delete_role_policy(RoleName=role_name, PolicyName="BedrockInvokeForMemory")
        iam.delete_role(RoleName=role_name)
        print(f"  Deleted role: {role_name}")
    except iam.exceptions.NoSuchEntityException:
        print(f"  Role not found: {role_name}")


def find_existing_memory(control_client, uid):
    """Check if a TAMS memory already exists."""
    target_name = f"{MEMORY_NAME_PREFIX}_{uid}"
    resp = control_client.list_memories()
    for mem in resp.get("memories", []):
        if target_name in mem["id"]:
            return mem["id"]
    return None


def create_memory(uid):
    """Create AgentCore Memory with all strategies."""
    control_client = boto3.client("bedrock-agentcore-control", region_name=REGION)

    # Check if already exists
    existing_id = find_existing_memory(control_client, uid)
    if existing_id:
        print(f"  Memory already exists: {existing_id}")
        mem = control_client.get_memory(memoryId=existing_id)
        status = mem["memory"]["status"]
        if status == "ACTIVE":
            return existing_id
        print(f"  Status: {status}, waiting...")

    role_arn = get_or_create_role(uid)
    memory_name = f"{MEMORY_NAME_PREFIX}_{uid}"

    print(f"  Creating AgentCore Memory: {memory_name}")
    resp = control_client.create_memory(
        name=memory_name,
        description=(
            "AgentCore Memory for TAMS inference pipeline. "
            "Session ID = root flow_id (broadcast channel). "
            "Actor ID = sub flow_id (individual stream/feed)."
        ),
        eventExpiryDuration=90,
        memoryExecutionRoleArn=role_arn,
        memoryStrategies=[
            {
                "semanticMemoryStrategy": {
                    "name": "TAMSFactExtractor",
                    "description": "Extracts key facts — topics, subjects, events, content types",
                    "namespaces": ["/facts/{actorId}/"],
                }
            },
            {
                "summaryMemoryStrategy": {
                    "name": "TAMSSessionSummarizer",
                    "description": "Rolling summary of broadcast sessions per channel",
                    "namespaces": ["/summaries/{actorId}/{sessionId}/"],
                }
            },
            {
                "episodicMemoryStrategy": {
                    "name": "TAMSEpisodeTracker",
                    "description": "Tracks episodes — topic blocks, key moments, scene transitions",
                    "namespaces": ["/episodes/{actorId}/{sessionId}/"],
                    "reflectionConfiguration": {
                        "namespaces": ["/episodes/{actorId}/"],
                    },
                }
            },
        ],
    )

    memory_id = resp["memory"]["id"]
    print(f"  Memory created: {memory_id}")

    # Wait for ACTIVE
    print("  Waiting for memory to become ACTIVE...")
    for _ in range(30):
        mem = control_client.get_memory(memoryId=memory_id)
        status = mem["memory"]["status"]
        if status == "ACTIVE":
            print(f"  Memory is ACTIVE")
            return memory_id
        if status == "FAILED":
            reason = mem["memory"].get("failureReason", "unknown")
            print(f"  ERROR: Memory creation FAILED — {reason}")
            sys.exit(1)
        time.sleep(10)

    print("  WARNING: Timed out waiting for ACTIVE status")
    return memory_id


def delete_memory(uid):
    """Delete the AgentCore Memory and IAM role."""
    control_client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    existing_id = find_existing_memory(control_client, uid)

    if existing_id:
        print(f"  Deleting memory: {existing_id}")
        control_client.delete_memory(memoryId=existing_id)
        print("  Waiting for deletion...")
        for _ in range(30):
            try:
                mem = control_client.get_memory(memoryId=existing_id)
                status = mem["memory"]["status"]
                if status == "DELETING":
                    time.sleep(5)
                    continue
            except Exception:
                break
        print("  Memory deleted")
    else:
        print("  No memory found to delete")

    delete_role(uid)


def main():
    parser = argparse.ArgumentParser(description="Deploy AgentCore Memory for TAMS inference")
    parser.add_argument("--uid", default="dev", help="UniqueId suffix (default: dev)")
    parser.add_argument("--delete", action="store_true", help="Delete the memory and role")
    args = parser.parse_args()

    if args.delete:
        print(f"Deleting AgentCore Memory (uid={args.uid})...")
        delete_memory(args.uid)
        return

    print(f"Deploying AgentCore Memory (uid={args.uid})...")
    memory_id = create_memory(args.uid)
    print(f"\nMEMORY_ID={memory_id}")


if __name__ == "__main__":
    main()
