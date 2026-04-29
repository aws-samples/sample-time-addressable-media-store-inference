#!/bin/bash
# deploy.sh — deploy the complete tams-inference system
#
# Deploys:
#   1. SageMaker whisper endpoints (sagemaker-whisper-models.yaml)
#   2. Main inference pipeline (template.yaml via SAM)
#   3. Registers webhook with TAMS
#
# Usage:
#   export UNIQUE_ID=dev
#   bash deploy.sh

set -euo pipefail

# Load .env if it exists
if [ -f .env ]; then
  echo "Loading .env..."
  set -a
  source .env
  set +a
fi

UNIQUE_ID="${UNIQUE_ID:?Set UNIQUE_ID in .env or env var}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
STACK_NAME="tams-inference-${UNIQUE_ID}"

# Prompt for TAMS endpoint only if not set (needed for SAM stack parameter)
if [ -z "${TAMS_API_ENDPOINT:-}" ]; then
  read -p "TAMS API endpoint (e.g. https://xxx.execute-api.us-east-1.amazonaws.com/Prod): " TAMS_API_ENDPOINT
fi

echo "================================================"
echo "  tams-inference full deploy"
echo "  UniqueId : ${UNIQUE_ID}"
echo "  Region   : ${REGION}"
echo "================================================"
echo ""

# ── Step 1: Deploy SageMaker whisper endpoints ───────────────────────────
echo "==> [1/3] Deploying SageMaker whisper endpoints..."
bash sagemaker/package_and_deploy.sh
echo ""

# ── Step 1b: Deploy AgentCore Memory ─────────────────────────────────────
echo "==> [2/3] Deploying AgentCore Memory..."
MEMORY_OUTPUT=$(python3 scripts/deploy_agentcore_memory.py --uid "${UNIQUE_ID}")
echo "${MEMORY_OUTPUT}"
MEMORY_ID=$(echo "${MEMORY_OUTPUT}" | grep "^MEMORY_ID=" | cut -d= -f2)
if [ -n "${MEMORY_ID}" ]; then
  echo "    AgentCore Memory ID: ${MEMORY_ID}"
  MEMORY_PARAM="AgentCoreMemoryId=${MEMORY_ID}"
else
  echo "    AgentCore Memory not deployed, memory-writer disabled"
  MEMORY_PARAM=""
fi
echo ""

# ── Step 2: Build and deploy main SAM stack ──────────────────────────────
echo "==> [3/3] Building and deploying main stack: ${STACK_NAME}"

# Fetch AgentCore Runtime ARN (if deployed)
RUNTIME_ARN=$(python3 -c "
import boto3
client = boto3.client('bedrock-agentcore-control', region_name='${REGION}')
resp = client.list_agent_runtimes()
for rt in resp.get('agentRuntimes', []):
    if 'tams_inference_agents' in rt.get('agentRuntimeName', ''):
        print(rt['agentRuntimeArn'])
        break
" 2>/dev/null || echo "")
if [ -n "${RUNTIME_ARN}" ]; then
  echo "    AgentCore Runtime ARN: ${RUNTIME_ARN}"
  RUNTIME_PARAM="AgentRuntimeArn=${RUNTIME_ARN}"
else
  echo "    AgentCore Runtime not found, agent-invoker disabled"
  RUNTIME_PARAM=""
fi

sam build --template template.yaml --no-cached 2>&1 | grep -E "Building|Succeeded|Failed|Error"

sam deploy \
  --template-file .aws-sam/build/template.yaml \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --capabilities CAPABILITY_NAMED_IAM \
  --no-fail-on-empty-changeset \
  --resolve-s3 \
  --parameter-overrides UniqueId="${UNIQUE_ID}" TamsEndpoint="${TAMS_API_ENDPOINT}" ${MEMORY_PARAM} ${RUNTIME_PARAM}

echo ""
echo "==> Outputs:"
aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --query 'Stacks[0].Outputs[*].{Key:OutputKey,Value:OutputValue}' \
  --output table

# Fetch and display the API key
SECRET_ARN=$(aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --query 'Stacks[0].Outputs[?OutputKey==`WebhookApiKeySecretArn`].OutputValue' \
  --output text)

if [ -n "${SECRET_ARN}" ]; then
  API_KEY_VALUE=$(aws secretsmanager get-secret-value \
    --secret-id "${SECRET_ARN}" \
    --region "${REGION}" \
    --query 'SecretString' --output text | python3 -c "import json,sys; print(json.load(sys.stdin)['apiKey'])")
  echo ""
  echo "==> Webhook API Key: ${API_KEY_VALUE}"
fi

# ── Step 3: Register webhook with TAMS ───────────────────────────────────
# Webhook registration is now a manual step — run separately:
#   python3 scripts/register_tams_webhook.py \
#     --uid "${UNIQUE_ID}" --tams-api "<TAMS_API>" \
#     --cognito-client-id "<CLIENT_ID>" --username "<USER>" --password "<PASS>"

echo ""
echo "================================================"
echo "  Deploy complete!"
echo ""
echo "  To register webhook with TAMS, run:"
echo "    python3 scripts/register_tams_webhook.py --uid ${UNIQUE_ID} \\"
echo "      --tams-api <TAMS_API_ENDPOINT> \\"
echo "      --cognito-client-id <COGNITO_CLIENT_ID> \\"
echo "      --username <USERNAME> --password <PASSWORD>"
echo "================================================"
