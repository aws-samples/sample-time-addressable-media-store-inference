#!/bin/bash
# package_and_deploy.sh — deploy whisper SageMaker endpoints
#
# Stack name: tams-inference-whisper-<UniqueId>
#
# Usage:
#   export UNIQUE_ID=dev          # required
#   export DEPLOY_TINY=true       # optional, default true
#   export DEPLOY_MEDIUM=true     # optional, default true
#   export DEPLOY_BASE=false      # optional, default false
#   export DEPLOY_SMALL=false     # optional, default false
#   export DEPLOY_LARGE_V3=false  # optional, default false
#   bash sagemaker/package_and_deploy.sh

set -euo pipefail

# Load .env if it exists
if [ -f .env ]; then
  set -a
  source .env
  set +a
fi

UNIQUE_ID="${UNIQUE_ID:?Set UNIQUE_ID in .env or env var}"
STACK_NAME="tams-inference-whisper-${UNIQUE_ID}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
INSTANCE_TYPE="${INSTANCE_TYPE:-ml.g4dn.xlarge}"
CODE_BUCKET="${CODE_BUCKET:-$(aws s3 ls 2>/dev/null | awk '{print $3}' | grep "amazon-sagemaker-.*-${REGION}-" | head -1 || true)}"
if [ -z "${CODE_BUCKET}" ]; then
  ACCT_ID=$(aws sts get-caller-identity --query Account --output text)
  CODE_BUCKET="amazon-sagemaker-${ACCT_ID}-${REGION}"
  echo "Creating SageMaker bucket: ${CODE_BUCKET} in ${REGION}"
  aws s3 mb "s3://${CODE_BUCKET}" --region "${REGION}" 2>/dev/null || true
fi

DEPLOY_TINY="${DEPLOY_TINY:-true}"
DEPLOY_BASE="${DEPLOY_BASE:-false}"
DEPLOY_SMALL="${DEPLOY_SMALL:-false}"
DEPLOY_MEDIUM="${DEPLOY_MEDIUM:-false}"
DEPLOY_LARGE_V3="${DEPLOY_LARGE_V3:-false}"

echo "==> Stack name  : ${STACK_NAME}"
echo "==> UniqueId    : ${UNIQUE_ID}"
echo "==> Region      : ${REGION}"
echo "==> Endpoints   : tiny=${DEPLOY_TINY} base=${DEPLOY_BASE} small=${DEPLOY_SMALL} medium=${DEPLOY_MEDIUM} large-v3=${DEPLOY_LARGE_V3}"
echo ""

# Package inference code
echo "==> Packaging inference.py..."
mkdir -p /tmp/sm_code/code
cp sagemaker/inference.py /tmp/sm_code/code/inference.py
cp sagemaker/requirements.txt /tmp/sm_code/code/requirements.txt
tar -czf sagemaker/code.tar.gz -C /tmp/sm_code code/
aws s3 cp sagemaker/code.tar.gz "s3://${CODE_BUCKET}/whisper-medium/code.tar.gz" --region "${REGION}"
echo "==> Uploaded code.tar.gz"

aws cloudformation deploy \
  --template-file sagemaker-whisper-models.yaml \
  --stack-name "${STACK_NAME}" \
  --region "${REGION}" \
  --capabilities CAPABILITY_NAMED_IAM \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    UniqueId="${UNIQUE_ID}" \
    CodeBucket="${CODE_BUCKET}" \
    SmallInstanceType="${INSTANCE_TYPE}" \
    DeployTiny="${DEPLOY_TINY}" \
    DeployBase="${DEPLOY_BASE}" \
    DeploySmall="${DEPLOY_SMALL}" \
    DeployMedium="${DEPLOY_MEDIUM}" \
    DeployLargeV3="${DEPLOY_LARGE_V3}"

echo ""
echo "==> Deployed: ${STACK_NAME}"
echo "==> Test with:"
echo "    python3 sagemaker/whisper_client.py --file audio.mp3 --model tiny   --stack tams-inference-whisper-${UNIQUE_ID}"
echo "    python3 sagemaker/whisper_client.py --file audio.mp3 --model medium --stack tams-inference-whisper-${UNIQUE_ID}"
