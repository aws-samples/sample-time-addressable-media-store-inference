#!/bin/bash
# deploy.sh — deploy the complete tams-inference system
#
# Deploys:
#   1. SageMaker whisper endpoints (sagemaker-whisper-models.yaml)
#   2. AgentCore Memory
#   3. Main inference pipeline (template.yaml via SAM)
#   4. Client to AWS Amplify
#
# Usage:
#   export UNIQUE_ID=dev
#   bash deploy.sh

set -euo pipefail

# Load .env if it exists
if [ -f server/.env ]; then
  echo "Loading server/.env..."
  set -a
  source server/.env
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
echo "==> [1/4] Deploying SageMaker whisper endpoints..."
(cd server && bash sagemaker/package_and_deploy.sh)
echo ""

# ── Step 2: Deploy AgentCore Memory ──────────────────────────────────────
echo "==> [2/4] Deploying AgentCore Memory..."
MEMORY_OUTPUT=$(cd server && python3 scripts/deploy_agentcore_memory.py --uid "${UNIQUE_ID}")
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

# ── Step 3: Build and deploy main SAM stack ──────────────────────────────
echo "==> [3/4] Building and deploying main stack: ${STACK_NAME}"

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

sam build --template server/template.yaml --build-dir server/.aws-sam/build --no-cached 2>&1 | grep -E "Building|Succeeded|Failed|Error"

sam deploy \
  --template-file server/.aws-sam/build/template.yaml \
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

# ── Step 4: Deploy Client to Amplify ─────────────────────────────────────
echo ""
echo "==> [4/4] Deploying client to AWS Amplify..."

CLIENT_DIR="$(cd "$(dirname "$0")/client" && pwd)"
AMPLIFY_APP_NAME="tams-inference-client-${UNIQUE_ID}"

# Get webhook URL from stack outputs
WEBHOOK_URL=$(aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --query 'Stacks[0].Outputs[?OutputKey==`WebhookUrl`].OutputValue' \
  --output text)

# Check if Amplify app exists
AMPLIFY_APP_ID=$(aws amplify list-apps --region "${REGION}" \
  --query "apps[?name=='${AMPLIFY_APP_NAME}'].appId" --output text 2>/dev/null || echo "")

if [ -z "${AMPLIFY_APP_ID}" ]; then
  echo "    Creating Amplify app: ${AMPLIFY_APP_NAME}"
  AMPLIFY_APP_ID=$(aws amplify create-app \
    --name "${AMPLIFY_APP_NAME}" \
    --region "${REGION}" \
    --platform WEB \
    --environment-variables "VITE_APP_INFERENCE_WEBHOOK_URL=${WEBHOOK_URL},VITE_APP_INFERENCE_API_KEY=${API_KEY_VALUE}" \
    --query 'app.appId' --output text)

  aws amplify create-branch \
    --app-id "${AMPLIFY_APP_ID}" \
    --branch-name main \
    --region "${REGION}" \
    --stage PRODUCTION >/dev/null
else
  echo "    Amplify app exists: ${AMPLIFY_APP_ID}"
  aws amplify update-app \
    --app-id "${AMPLIFY_APP_ID}" \
    --region "${REGION}" \
    --environment-variables "VITE_APP_INFERENCE_WEBHOOK_URL=${WEBHOOK_URL},VITE_APP_INFERENCE_API_KEY=${API_KEY_VALUE}" >/dev/null
fi

# Build client with server config baked in
echo "    Building client..."
cat > "${CLIENT_DIR}/.env.production" <<EOF
VITE_APP_INFERENCE_WEBHOOK_URL=${WEBHOOK_URL}
VITE_APP_INFERENCE_API_KEY=${API_KEY_VALUE}
EOF
(cd "${CLIENT_DIR}" && npm ci --silent && npm run build --silent)

# Package and deploy
echo "    Deploying to Amplify..."
(cd "${CLIENT_DIR}/dist" && zip -qr /tmp/tams-inference-client-deploy.zip .)

DEPLOY_RESULT=$(aws amplify create-deployment \
  --app-id "${AMPLIFY_APP_ID}" \
  --branch-name main \
  --region "${REGION}" \
  --output json)

JOB_ID=$(echo "${DEPLOY_RESULT}" | python3 -c "import json,sys; print(json.load(sys.stdin)['jobId'])")
UPLOAD_URL=$(echo "${DEPLOY_RESULT}" | python3 -c "import json,sys; print(json.load(sys.stdin)['zipUploadUrl'])")

curl -s -T /tmp/tams-inference-client-deploy.zip "${UPLOAD_URL}" >/dev/null

aws amplify start-deployment \
  --app-id "${AMPLIFY_APP_ID}" \
  --branch-name main \
  --job-id "${JOB_ID}" \
  --region "${REGION}" >/dev/null

# Wait for deployment
echo "    Waiting for deployment..."
for i in $(seq 1 30); do
  STATUS=$(aws amplify get-job --app-id "${AMPLIFY_APP_ID}" --branch-name main --job-id "${JOB_ID}" --region "${REGION}" --query 'job.summary.status' --output text 2>/dev/null)
  if [ "${STATUS}" = "SUCCEED" ]; then
    break
  elif [ "${STATUS}" = "FAILED" ]; then
    echo "    ERROR: Amplify deployment failed!"
    break
  fi
  sleep 5
done

CLIENT_URL="https://main.${AMPLIFY_APP_ID}.amplifyapp.com"
echo "    Client deployed: ${CLIENT_URL}"
rm -f /tmp/tams-inference-client-deploy.zip

echo ""
echo "================================================"
echo "  Deploy complete!"
echo ""
echo "  Server API : ${WEBHOOK_URL%/webhook}"
echo "  Client URL : ${CLIENT_URL}"
echo "  API Key    : ${API_KEY_VALUE}"
echo ""
echo "  To register webhook with TAMS, run:"
echo "    python3 scripts/register_tams_webhook.py --uid ${UNIQUE_ID} \\"
echo "      --tams-api <TAMS_API_ENDPOINT> \\"
echo "      --cognito-client-id <COGNITO_CLIENT_ID> \\"
echo "      --username <USERNAME> --password <PASSWORD>"
echo "================================================"
