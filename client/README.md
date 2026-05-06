# TAMS Inference Client

React-based web client for interacting with the TAMS inference pipeline. Provides webhook registration and ML inference visualization (segment analysis, key moments, chapters, and agent chat).

## Features

- **Webhook Registration** — Register, edit, and manage TAMS webhook endpoints
- **ML Inference Dashboard** — View real-time segment analysis results
- **Key Moments** — Browse automatically detected key moments with confidence scores
- **Chapters** — View auto-generated chapter breakdowns
- **Agent Chat** — Ask natural language questions about broadcast content

## Prerequisites

- Node.js 18+
- A running [TAMS](https://github.com/bbc/tams) instance with OIDC authentication
- A deployed TAMS Inference Server (see `../server/`)

## Setup

```bash
cp .env.template .env.local
# Edit .env.local with your values
npm install
npm run dev
```

## Configuration

| Variable | Description |
|---|---|
| `VITE_APP_TAMS_API_ENDPOINT` | Your TAMS API URL |
| `VITE_APP_OIDC_AUTHORITY` | OIDC provider authority URL |
| `VITE_APP_OIDC_CLIENT_ID` | OIDC client ID |
| `VITE_APP_OIDC_REDIRECT_URI` | Redirect URI (default: `http://localhost:5173`) |
| `VITE_APP_INFERENCE_WEBHOOK_URL` | Inference server webhook URL |
| `VITE_APP_INFERENCE_API_KEY` | Inference server API key |

## Build

```bash
npm run build
```

Output is in `dist/` — deploy to any static hosting (S3 + CloudFront, Amplify, etc.).
