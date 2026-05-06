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

![TAMS Inference Pipeline](server/misc/tams-infer-arc.png)

The end-to-end flow:

1. **AWS Elemental MediaLive** ingests live video feeds and creates media segments for downstream processing.
2. An **AWS Step Functions** state machine orchestrates media segment ingestion into Time Addressable Media Store (TAMS), using **Amazon SQS** to buffer processing tasks and **AWS Lambda** to execute them.
3. **TAMS** is an open-source API specification designed around storing small chunks of media in object storage and presenting it via an API that enables content-centric workflows. This enables live video and audio feeds to be ingested using **Amazon S3** storage and made available to other systems for media processing while the ingest is still underway.
4. A serverless, event-driven workflow built on **Amazon API Gateway**, **SQS**, and **Lambda** triggers after each new media segment is written to the TAMS store.
5. Models hosted in **Amazon Bedrock** and **Amazon SageMaker** perform visual, audio, and fused multi-modal analysis on each segment.
6. Continuous multi-modal understanding of segments is pushed to **Amazon Bedrock AgentCore Memory**. Agents built using the **Strands Agents** framework, deployed on **Amazon Bedrock AgentCore Runtime**, leverage this memory to generate recaps, key moments, summarization, and interactive Q&A experiences throughout the live event.

## Project Structure

```
.
├── deploy.sh                          # One-command deploy (server + client)
├── undeploy.sh                        # One-command teardown (server + client)
│
├── server/                            # TAMS Inference Server
│   ├── template.yaml                  # Main SAM template (all infrastructure)
│   ├── sagemaker-whisper-models.yaml  # SageMaker whisper endpoints
│   ├── .env.example                   # Server configuration template
│   ├── lambdas/                       # Lambda functions
│   ├── agents/                        # Bedrock AgentCore agents (Strands)
│   ├── sagemaker/                     # Whisper model inference
│   ├── layers/                        # Lambda layers (ffmpeg)
│   ├── scripts/                       # Utility scripts
│   └── misc/                          # Architecture diagrams
│
├── client/                            # TAMS Inference Client (React)
│   ├── src/
│   │   ├── views/MLInference/         # Segment analysis, key moments, chapters, chat
│   │   ├── views/Settings/            # Server endpoint configuration
│   │   ├── hooks/                     # API hooks (SWR-based)
│   │   └── components/                # Shared UI components
│   ├── package.json
│   ├── vite.config.js
│   └── .env.template                  # Client configuration template
│
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

## Prerequisites

- AWS CLI configured with appropriate credentials
- [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html) installed
- Python 3.13+
- Node.js 18+
- Amazon Bedrock access enabled for `us.amazon.nova-2-lite-v1:0` in your region
- **[TAMS API](https://github.com/awslabs/time-addressable-media-store)** deployed — the core Time Addressable Media Store backend
- **[TAMS Tools](https://github.com/aws-samples/time-addressable-media-store-tools)** deployed — provides the UI for managing flows, ingestion, and webhook registration

## Getting Started

### Step 1: Deploy TAMS API and TAMS Tools

Follow the instructions in the respective repositories to deploy:
1. [TAMS API](https://github.com/awslabs/time-addressable-media-store) — the media store backend
2. [TAMS Tools](https://github.com/aws-samples/time-addressable-media-store-tools) — the management UI and ingestion pipelines

### Step 2: Deploy TAMS Inference (Server + Client)

```bash
bash deploy.sh
```

This deploys the inference server (SAM stack, SageMaker, DynamoDB) and the client (Amplify). On completion it outputs:
- **Server API** — the inference API base URL
- **Client URL** — the Amplify-hosted client URL
- **Webhook URL** — the endpoint to register with TAMS
- **API Key** — the `x-api-key` for authenticating with the inference server

### Step 3: Register the Webhook via TAMS Tools

Open the **TAMS Tools** UI and navigate to **Webhooks**. Register a new webhook with:
- **URL** — the Webhook URL from the deploy output
- **API Key Header** — `x-api-key`
- **API Key Value** — the API Key from the deploy output
- **Events** — select `flows/created` and `flows/segments_added`

![Webhook Registration](server/misc/webhook-registration.png)

This tells TAMS to notify the inference server whenever new flows are created or segments are added.

### Step 4: Start Ingesting and View Inferences

1. Use TAMS Tools to ingest a live stream (HLS, MediaLive, or MediaConvert)
2. Open the **TAMS Inference Client** URL from the deploy output
3. Navigate to **ML Inference** — registered flows appear automatically
4. Select a flow to view segment analysis, key moments, chapters, and chat with the AI agent

## Deploy

A single command deploys the entire system — server infrastructure (SAM), SageMaker endpoints, and the client (Amplify):

```bash
bash deploy.sh
```

This will:
1. Deploy SageMaker Whisper endpoints
2. Deploy AgentCore Memory
3. Build and deploy the SAM stack (Lambdas, API Gateway, DynamoDB, SQS)
4. Build the React client with the server's webhook URL and API key baked in
5. Deploy the client to AWS Amplify

On completion, the script outputs:
- **Server API** — the inference API base URL
- **Client URL** — the Amplify-hosted client URL
- **API Key** — the x-api-key for authenticating with the server

### Configuration

Create `server/.env` before deploying:

```bash
cp server/.env.example server/.env
# Edit server/.env with your values
```

Required settings:

| Variable | Description |
|---|---|
| `UNIQUE_ID` | Short suffix for all resource names (e.g. `dev`, `prod`) |
| `TAMS_API_ENDPOINT` | Your TAMS API URL |

## Undeploy

```bash
bash undeploy.sh
```

Removes the SAM stack, SageMaker endpoints, AgentCore Memory, and the Amplify client app.

## Server

The inference server is a serverless AWS application that processes TAMS media segments in real time. See [`server/README.md`](server/README.md) for details.

### Components

| Component | Description |
|---|---|
| **API Gateway** | HTTP API with Lambda authoriser (x-api-key). Routes: `/webhook`, `/agent/*` |
| **SQS FIFO Queue** | Ordered event processing with DLQ |
| **Segment Processor Lambda** | Downloads segment, extracts I-frames (ffmpeg), calls Whisper + Nova in parallel |
| **Key Moments Agent Lambda** | Triggered by DynamoDB Streams, detects key moments using Nova |
| **Chapter Agent Lambda** | Triggered by DynamoDB Streams, generates chapter breakdowns |
| **Segment Analysis Agent Lambda** | Serves GET `/agent/moments`, `/agent/segments`, `/agent/chapters`, `/agent/flows` |
| **Channel QA Agent Lambda** | Serves POST `/agent/qa` — answers questions using Nova |
| **SageMaker Whisper Endpoint** | Real-time whisper-tiny (or medium/large) for speech-to-text |
| **DynamoDB Tables** | `chunk-analysis`, `key-moments`, `chapters`, `flows` |

## Client

React web application deployed to AWS Amplify. See [`client/README.md`](client/README.md) for details.

Features:
- **ML Inference Dashboard** — View registered flows, segment analysis, key moments, chapters
- **Agent Chat** — Ask natural language questions about broadcast content
- **Settings** — Configure server endpoint directly from the UI

For local development:
```bash
cd client
npm install
npm run dev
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

### GET /agent/flows
Returns all registered flows from the inference pipeline.

### GET /agent/segments?channel_ids=id1,id2
Returns segment analysis results for the given channel IDs.

### GET /agent/moments?channel_ids=id1,id2
Returns detected key moments for the given channel IDs.

### GET /agent/chapters?channel_ids=id1,id2
Returns auto-generated chapters for the given channel IDs.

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
