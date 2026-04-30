# TAMS Inference

Real-time AI inference pipeline for [Time-Addressable Media Store (TAMS)](https://github.com/bbc/tams) live broadcast streams. Automatically analyses video segments as they arrive — extracting I-frames, transcribing speech, running multimodal AI analysis, and detecting key moments.

## What it does

When a live broadcast stream is ingested into TAMS, each new segment triggers a webhook that kicks off an inference pipeline:

1. **Speech-to-Text** — Whisper (via SageMaker) transcribes the audio
2. **Visual Analysis** — I-frames are extracted and analysed with Amazon Nova
3. **Fused Understanding** — Audio + visual are combined into a unified analysis (content type, sentiment, topic transitions, scene descriptions)
4. **Key Moments Detection** — DynamoDB Streams trigger a second agent that identifies notable moments across segments
5. **Query Interface** — Ask natural language questions about the broadcast via the `/agent/qa` endpoint

## Architecture

### Reference Architecture

![Live video intelligence with TAMS and agentic AI](misc/tams-reference-architecture.png)

The end-to-end flow:

1. **AWS Elemental MediaLive** ingests live video feeds and creates media segments for downstream processing.
2. An **AWS Step Functions** state machine orchestrates media segment ingestion into Time Addressable Media Store (TAMS), using **Amazon SQS** to buffer processing tasks and **AWS Lambda** to execute them.
3. **TAMS** is an open-source API specification designed around storing small chunks of media in object storage and presenting it via an API that enables content-centric workflows. This enables live video and audio feeds to be ingested using **Amazon S3** storage and made available to other systems for media processing while the ingest is still underway.
4. A serverless, event-driven workflow built on **Amazon API Gateway**, **SQS**, and **Lambda** triggers after each new media segment is written to the TAMS store.
5. Models hosted in **Amazon Bedrock** and **Amazon SageMaker** perform visual, audio, and fused multi-modal analysis on each segment.
6. Continuous multi-modal understanding of segments is pushed to **Amazon Bedrock AgentCore Memory**. Agents built using the **Strands Agents** framework, deployed on **Amazon Bedrock AgentCore Runtime**, leverage this memory to generate recaps, key moments, summarization, and interactive Q&A experiences throughout the live event.

### Inference Pipeline Detail

![TAMS Inference Pipeline](misc/tams-infer-arc.png)

### Components

| Component | Description |
|---|---|
| **API Gateway** | HTTP API with Lambda authoriser (x-api-key). Routes: `/webhook`, `/agent/qa`, `/agent/moments`, `/agent/segments` |
| **SQS FIFO Queue** | Ordered event processing per flow_id with DLQ |
| **Segment Processor Lambda** | Downloads segment, extracts I-frames (ffmpeg), calls Whisper (SageMaker) + Nova (Bedrock) in parallel |
| **Key Moments Agent Lambda** | Triggered by DynamoDB Streams on topic transitions, detects key moments using Nova |
| **Segment Analysis Agent Lambda** | Serves GET `/agent/moments` and `/agent/segments` — pure DynamoDB reads |
| **Channel QA Agent Lambda** | Serves POST `/agent/qa` — builds context from segments and answers questions using Nova |
| **SageMaker Whisper Endpoint** | Real-time whisper-tiny (or medium/large) endpoint for speech-to-text |
| **DynamoDB Tables** | `chunk-analysis` (segment results + stream), `key-moments` (detected moments) |

### Data Flow

```
TAMS webhook event
  → API Gateway (x-api-key auth)
    → SQS FIFO Queue (ordered by flow_id)
      → Segment Processor Lambda
        ├── Download segment (presigned URL)
        ├── Extract I-frames (ffmpeg layer)
        ├── Transcribe audio (SageMaker Whisper) ─┐
        └── Analyse with Nova (Bedrock)       ←───┘
          → DynamoDB (chunk-analysis)
            → DynamoDB Stream
              → Key Moments Agent (Nova)
                → DynamoDB (key-moments)
```

## Prerequisites

- AWS CLI configured with appropriate credentials
- [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html) installed
- Python 3.13+
- A running [TAMS](https://github.com/bbc/tams) instance with Cognito authentication
- Amazon Bedrock access enabled for `us.amazon.nova-2-lite-v1:0` in your region

## Installation

### 1. Configure

```bash
cp .env.example .env
# Edit .env with your values
```

`.env` settings:

| Variable | Description |
|---|---|
| `UNIQUE_ID` | Short suffix for all resource names (e.g. `dev`, `prod`) |
| `TAMS_API_ENDPOINT` | Your TAMS API URL |
| `COGNITO_CLIENT_ID` | Cognito User Pool Client ID for TAMS auth |
| `TAMS_USERNAME` | Cognito username for webhook registration |
| `TAMS_PASSWORD` | Cognito password for webhook registration |

### 2. Deploy

```bash
bash deploy.sh
```

This single command:
1. Deploys the SageMaker Whisper endpoint (whisper-tiny by default)
2. Builds and deploys the SAM stack (Lambdas, API Gateway, DynamoDB, SQS)
3. Registers the webhook with TAMS

### 3. Verify

The deploy script outputs all endpoints and the API key:

```
Webhook URL : https://xxx.execute-api.us-east-1.amazonaws.com/prod/webhook
API Key     : <auto-generated>

GET  /agent/segments?channel_ids=<id>   — segment analysis results
GET  /agent/moments?channel_ids=<id>    — detected key moments
POST /agent/qa                          — ask questions about the broadcast
POST /webhook                           — TAMS webhook receiver
```

## Uninstallation

```bash
bash undeploy.sh
```

Removes both the main stack and the SageMaker whisper endpoint stack. Verifies all resources are cleaned up.

## Project Structure

```
.
├── template.yaml                      # Main SAM template (all infrastructure)
├── sagemaker-whisper-models.yaml      # SageMaker whisper endpoints (tiny/base/small/medium/large-v3)
├── deploy.sh                          # One-command deploy (reads .env)
├── undeploy.sh                        # One-command teardown
├── .env.example                       # Configuration template
│
├── lambdas/
│   ├── tams_segment_processor/        # Webhook → SQS → segment analysis pipeline
│   ├── key_moments_agent/             # DynamoDB Stream → key moment detection
│   ├── segment_analysis_agent/        # GET /agent/moments, /agent/segments
│   ├── channel_qa_agent/              # POST /agent/qa (Nova-powered Q&A)
│   └── webhook_authoriser/            # x-api-key Lambda authoriser
│
├── sagemaker/
│   ├── inference.py                   # Custom SageMaker whisper handler
│   ├── whisper_client.py              # Python client + CLI for whisper endpoint
│   ├── package_and_deploy.sh          # Whisper endpoint deploy script
│   └── requirements.txt               # SageMaker container dependencies
│
├── layers/
│   └── ffmpeg/layer.zip               # ffmpeg x86_64 static binary (Lambda layer)
│
├── scripts/
│   ├── register_tams_webhook.py       # Register/list/delete TAMS webhooks
│   └── invoke_with_fresh_url.py       # Test segment processor with live data
│
└── misc/
    └── tams-infer-arc.png             # Architecture diagram
```

## Whisper Models

The SageMaker stack supports multiple Whisper model sizes. Configure in `.env`:

```bash
DEPLOY_TINY=true       # ~39M params, fastest, default
DEPLOY_BASE=false      # ~74M params
DEPLOY_SMALL=false     # ~244M params
DEPLOY_MEDIUM=false    # ~769M params
DEPLOY_LARGE_V3=false  # ~1.5B params, needs ml.g5.xlarge
```

Test any deployed model:

```bash
python3 sagemaker/whisper_client.py --file audio.mp3 --model tiny
python3 sagemaker/whisper_client.py --file audio.mp3 --model medium
python3 sagemaker/whisper_client.py --models tiny medium  # compare side by side
```

## Performance

Typical segment processing times (10.8s audio segment, 4096MB Lambda):

| Step | Time |
|---|---|
| Download segment (~7MB) | ~0.5s |
| Whisper transcription (SageMaker) | ~0.5s |
| I-frame extraction (ffmpeg) | ~0.5s |
| Nova multimodal analysis (Bedrock) | ~5-8s |
| **Total** | **~6-8s** |

## Cost Estimate

Example cost breakdown for processing 1 hour of 720p video content (~10s segments):

![1 Hour Cost Breakdown — 720p Video Content](misc/TAMS-COST.png)

| Component | Metrics | Cost/hour (Nova Lite) | Cost/hour (Claude Sonnet 4.6) |
|---|---|---|---|
| Bedrock Nova (segment analysis — each segment ~10s) | In tokens 456,674 / Out tokens 222,044 | $1.0759 | $4.70 |
| Bedrock Nova (key moments) | Input tokens 285,188 / Output tokens 31,368 | $0.3285 | $1.33 |
| Bedrock Nova (chapters) | Input tokens 14,599 / Output tokens 4,147 | $0.0249 | $0.11 |
| SageMaker Whisper (ml.g4dn.xlarge) | Per hour | $0.7360 | $0.7360 |
| Lambda Compute | | $0.6263 | $0.6263 |
| Other (DDB/SQS/GW) | | $0.0200 | $0.0200 |
| **Total** | | **$2.81** | **$7.52** |

## API Reference

### POST /webhook
TAMS webhook receiver. Authenticated via `x-api-key` header.

### GET /agent/segments?channel_ids=id1,id2
Returns segment analysis results for the given channel IDs.

### GET /agent/moments?channel_ids=id1,id2
Returns detected key moments for the given channel IDs.

### POST /agent/qa
Ask a natural language question about a broadcast channel.

```json
{
  "channel_ids": ["<flow-id>"],
  "question": "What topics were discussed?"
}
```

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the LICENSE file.
