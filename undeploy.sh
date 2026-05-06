#!/bin/bash
# undeploy.sh — tear down the complete tams-inference system
#
# Deletes:
#   1. Main inference pipeline stack (tams-inference-<UniqueId>)
#   2. SageMaker whisper endpoints stack (tams-inference-whisper-<UniqueId>)
#   3. Deregisters webhook from TAMS (optional)
#
# Usage:
#   export UNIQUE_ID=dev
#   bash undeploy.sh

set -euo pipefail

# Load .env if it exists
if [ -f server/.env ]; then
  set -a
  source server/.env
  set +a
fi

UNIQUE_ID="${UNIQUE_ID:?Set UNIQUE_ID in .env or env var}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"

MAIN_STACK="tams-inference-${UNIQUE_ID}"
WHISPER_STACK="tams-inference-whisper-${UNIQUE_ID}"

echo "================================================"
echo "  tams-inference undeploy"
echo "  UniqueId : ${UNIQUE_ID}"
echo "  Region   : ${REGION}"
echo "================================================"
echo ""

# ── Step 1: Delete main stack ────────────────────────────────────────────
echo "==> [1/4] Deleting main stack: ${MAIN_STACK}"
if aws cloudformation describe-stacks --stack-name "${MAIN_STACK}" --region "${REGION}" >/dev/null 2>&1; then
  aws cloudformation delete-stack --stack-name "${MAIN_STACK}" --region "${REGION}"
  echo "    Waiting for deletion..."
  aws cloudformation wait stack-delete-complete --stack-name "${MAIN_STACK}" --region "${REGION}"
  echo "    Deleted."
else
  echo "    Stack not found, skipping."
fi

# ── Step 2: Delete SageMaker whisper stack ───────────────────────────────
echo ""
echo "==> [2/4] Deleting whisper stack: ${WHISPER_STACK}"
if aws cloudformation describe-stacks --stack-name "${WHISPER_STACK}" --region "${REGION}" >/dev/null 2>&1; then
  aws cloudformation delete-stack --stack-name "${WHISPER_STACK}" --region "${REGION}"
  echo "    Waiting for deletion..."
  aws cloudformation wait stack-delete-complete --stack-name "${WHISPER_STACK}" --region "${REGION}"
  echo "    Deleted."
else
  echo "    Stack not found, skipping."
fi

# ── Verify clean ─────────────────────────────────────────────────────────
# ── Step 3: Delete AgentCore Memory ──────────────────────────────────────
echo ""
echo "==> [3/4] Deleting AgentCore Memory..."
(cd server && python3 scripts/deploy_agentcore_memory.py --uid "${UNIQUE_ID}" --delete) 2>&1 || echo "    (skipped)"

# ── Step 4: Delete Amplify client app ────────────────────────────────────
echo ""
echo "==> [4/4] Deleting Amplify client app..."
AMPLIFY_APP_NAME="tams-inference-client-${UNIQUE_ID}"
AMPLIFY_APP_ID=$(aws amplify list-apps --region "${REGION}" \
  --query "apps[?name=='${AMPLIFY_APP_NAME}'].appId" --output text 2>/dev/null || echo "")

if [ -n "${AMPLIFY_APP_ID}" ]; then
  aws amplify delete-app --app-id "${AMPLIFY_APP_ID}" --region "${REGION}"
  echo "    Deleted Amplify app: ${AMPLIFY_APP_NAME} (${AMPLIFY_APP_ID})"
else
  echo "    Amplify app not found, skipping."
fi

echo ""
echo "==> Verification:"
echo -n "    Stacks     : "
aws cloudformation list-stacks --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE \
  --query 'StackSummaries[?contains(StackName, `tams-inference`)].StackName' \
  --output json --region "${REGION}" 2>/dev/null || echo "[]"

echo -n "    Endpoints  : "
aws sagemaker list-endpoints \
  --query 'Endpoints[?contains(EndpointName, `tams-inference`)].EndpointName' \
  --output json --region "${REGION}" 2>/dev/null || echo "[]"

echo -n "    DynamoDB   : "
aws dynamodb list-tables \
  --query 'TableNames[?contains(@, `tams-inference`)]' \
  --output json --region "${REGION}" 2>/dev/null || echo "[]"

echo -n "    Amplify    : "
aws amplify list-apps --region "${REGION}" \
  --query "apps[?contains(name, 'tams-inference')].name" \
  --output json 2>/dev/null || echo "[]"

echo ""
echo "================================================"
echo "  Undeploy complete!"
echo "================================================"
