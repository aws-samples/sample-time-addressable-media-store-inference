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
├── server/                            # TAMS Inference Server
│   ├── template.yaml                  # Main SAM template (all infrastructure)
│   ├── sagemaker-whisper-models.yaml  # SageMaker whisper endpoints
│   ├── deploy.sh                      # One-command deploy (reads .env)
│   ├── undeploy.sh                    # One-command teardown
│   ├── .env.example                   # Configuration template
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
│   │   ├── views/Webhooks/            # Webhook registration & management
│   │   ├── hooks/                     # API hooks (SWR-based)
│   │   └── components/                # Shared UI components
│   ├── package.json
│   ├── vite.config.js
│   └── .env.template                  # Configuration template
│
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md
├── LICENSE
└── README.md
```

## Server

The inference server is a serverless AWS application that processes TAMS media segments in real time. See [`server/`](server/) for full details.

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

### Deploy

```bash
cd server
bash deploy.sh
```

### Undeploy

```bash
cd server
bash undeploy.sh
```

## Client

React web application for interacting with the TAMS inference pipeline. See [`client/`](client/) for full details.

Features:
- **Webhook Registration** — Register and manage TAMS webhook endpoints for the inference server
- **ML Inference Dashboard** — Real-time segment analysis, key moments, chapters, and agent chat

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
