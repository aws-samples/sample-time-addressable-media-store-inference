#!/bin/bash
# agents/deploy.sh — Configure and deploy TAMS inference agents to AgentCore Runtime
#
# Deploys summary, facts, and episodes agents as a single AgentCore Runtime
# with HTTP endpoint. Uses direct code deploy (no Docker needed).
#
# Usage:
#   bash agents/deploy.sh          # configure + deploy
#   bash agents/deploy.sh --status # check status
#   bash agents/deploy.sh --invoke # test invoke
#   bash agents/deploy.sh --destroy # tear down

set -euo pipefail

AGENT_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT_NAME="tams_inference_agents"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"

# Load .env from project root if it exists
if [ -f "${AGENT_DIR}/../.env" ]; then
  set -a
  source "${AGENT_DIR}/../.env"
  set +a
fi

# ── Commands ──────────────────────────────────────────────────────────────

case "${1:-deploy}" in

  --status)
    echo "==> Checking agent status..."
    agentcore status
    exit 0
    ;;

  --invoke)
    MEMORY_ID="${2:?Usage: deploy.sh --invoke <memory_id> <channel_id> [prompt]}"
    CHANNEL_ID="${3:?Usage: deploy.sh --invoke <memory_id> <channel_id> [prompt]}"
    PROMPT="${4:-Summarise the broadcast session}"

    echo "==> Invoking agent..."
    echo "    Memory:  ${MEMORY_ID}"
    echo "    Channel: ${CHANNEL_ID}"
    echo "    Prompt:  ${PROMPT}"
    echo ""

    agentcore invoke "{\"memory_id\":\"${MEMORY_ID}\",\"channel_id\":\"${CHANNEL_ID}\",\"prompt\":\"${PROMPT}\"}"
    exit 0
    ;;

  --destroy)
    echo "==> Destroying agent runtime..."
    agentcore destroy
    exit 0
    ;;

  deploy|*)
    ;;
esac

# ── Configure ─────────────────────────────────────────────────────────────

echo "================================================"
echo "  TAMS Inference Agents — AgentCore Runtime"
echo "  Agent : ${AGENT_NAME}"
echo "  Region: ${REGION}"
echo "================================================"
echo ""

echo "==> [1/2] Configuring agent..."
agentcore configure \
  -e runtime_app.py \
  -n "${AGENT_NAME}" \
  -r "${REGION}" \
  -ni \
  -dt direct_code_deploy \
  --runtime PYTHON_3_11 \
  -rf requirements.txt \
  --disable-memory

echo ""

# ── Deploy ────────────────────────────────────────────────────────────────

echo "==> [2/2] Deploying to AgentCore Runtime..."
agentcore deploy

echo ""
echo "================================================"
echo "  Deploy complete!"
echo ""
echo "  Check status:"
echo "    bash agents/deploy.sh --status"
echo ""
echo "  Test invoke:"
echo "    bash agents/deploy.sh --invoke <memory_id> <channel_id>"
echo "    bash agents/deploy.sh --invoke <memory_id> <channel_id> \"What facts were extracted?\""
echo ""
echo "  Example:"
echo "    bash agents/deploy.sh --invoke tams_inference_memory_dev-zhAk6135WT 1d5ad6ce-3882-48fe-aa5c-fc5875ce872b"
echo ""
echo "  Or use the Python invoke script:"
echo "    python3 agents/invoke.py <memory_id> <channel_id> \"Your question here\""
echo ""
echo "  Destroy:"
echo "    bash agents/deploy.sh --destroy"
echo "================================================"
