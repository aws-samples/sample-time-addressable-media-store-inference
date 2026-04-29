"""
TAMS Inference Agents — AgentCore Runtime HTTP entrypoint.

Deploys all three agents (summary, facts, episodes) as a single
AgentCore Runtime service. The agent type is selected via the
'agent' field in the payload.

Payload format:
  {
    "agent": "summary" | "facts" | "episodes",
    "memory_id": "<agentcore-memory-id>",
    "channel_id": "<flow-id>",
    "prompt": "What topics were discussed?"
  }

Local test:
  python3 agents/runtime_app.py
  curl -X POST http://localhost:8080/invocations \
    -H "Content-Type: application/json" \
    -d '{"agent":"summary","memory_id":"...","channel_id":"...","prompt":"Summarise the session"}'
"""

import os

from strands import Agent
from strands.models import BedrockModel
from bedrock_agentcore.runtime import BedrockAgentCoreApp

from tools import (
    get_session_summaries,
    get_semantic_facts,
    get_episodes,
    get_recent_events,
    list_channels,
)

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
MODEL_ID = os.environ.get("AGENT_MODEL_ID", "us.anthropic.claude-sonnet-4-6")

SYSTEM_PROMPT = """You are a broadcast intelligence analyst for the TAMS Inference system.
You analyse live broadcast streams using AgentCore Memory which stores real-time
segment analysis data — summaries, semantic facts, episodes, and raw events.

You have these tools:
- get_session_summaries: Retrieve topic-level session summaries
- get_semantic_facts: Retrieve extracted knowledge and facts
- get_episodes: Retrieve episodic memory (topic blocks, transitions, reflections)
- get_recent_events: Retrieve recent raw segment analysis events
- list_channels: List available broadcast channels

Based on the user's question, decide which tools to call. You can call multiple
tools to build a comprehensive answer. For example:
- "Summarise the session" → get_session_summaries + get_recent_events
- "What facts were extracted?" → get_semantic_facts
- "What topic transitions happened?" → get_episodes + get_session_summaries
- "Tell me everything" → all tools

The memory_id is: {memory_id}
The channel/flow ID (actor_id) is: {channel_id}
Always pass these exact values to the tools."""

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload):
    """TAMS broadcast intelligence agent."""
    memory_id = payload.get("memory_id", "")
    channel_id = payload.get("channel_id", "")
    prompt = payload.get("prompt", "Summarise the broadcast session")

    if not memory_id:
        return {"error": "memory_id is required"}
    if not channel_id:
        return {"error": "channel_id is required"}

    model = BedrockModel(model_id=MODEL_ID, region_name=REGION)

    agent = Agent(
        model=model,
        system_prompt=SYSTEM_PROMPT.format(
            memory_id=memory_id,
            channel_id=channel_id,
        ),
        tools=[
            get_session_summaries,
            get_semantic_facts,
            get_episodes,
            get_recent_events,
            list_channels,
        ],
    )

    result = agent(prompt)

    return {
        "channel_id": channel_id,
        "memory_id": memory_id,
        "response": result.message,
    }


if __name__ == "__main__":
    app.run()
