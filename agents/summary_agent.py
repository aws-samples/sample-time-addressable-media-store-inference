"""
TAMS Summary Agent — Retrieves and analyses broadcast session summaries.

Uses AgentCore Memory to fetch session summaries and provides
intelligent analysis of broadcast content.

Usage:
  python3 -m agents.summary_agent <memory_id> <channel_id> "What topics were discussed?"
  python3 -m agents.summary_agent <memory_id> <channel_id>
"""

import argparse
import sys

from strands import Agent
from strands.models import BedrockModel

from agents.config import REGION, MODEL_ID
from agents.tools import get_session_summaries, get_recent_events, list_channels

SYSTEM_PROMPT = """You are a broadcast session summary analyst for the TAMS Inference system.
You analyse live broadcast streams and provide clear, structured summaries.

You have access to AgentCore Memory which stores session summaries extracted from
real-time segment analysis of broadcast content. Each summary contains topic-level
breakdowns of what was discussed in the broadcast.

When answering questions:
1. Use get_session_summaries to retrieve summaries for the channel
2. If needed, use get_recent_events to see the latest raw segment data
3. Synthesise the information into a clear, well-structured response
4. Reference specific topics and timestamps when available
5. Highlight topic transitions and key discussion points

The memory_id is: {memory_id}
The channel/flow ID (actor_id) is: {actor_id}

Always pass these exact values to the tools. Provide actionable, concise summaries."""


def main():
    parser = argparse.ArgumentParser(description="TAMS Summary Agent")
    parser.add_argument("memory_id", help="AgentCore Memory ID")
    parser.add_argument("channel_id", help="Channel/flow ID to query")
    parser.add_argument("question", nargs="?", default="Summarise the broadcast session")
    args = parser.parse_args()

    memory_id = args.memory_id
    actor_id = args.channel_id

    model = BedrockModel(model_id=MODEL_ID, region_name=REGION)

    agent = Agent(
        model=model,
        system_prompt=SYSTEM_PROMPT.format(
            memory_id=memory_id,
            actor_id=actor_id,
        ),
        tools=[get_session_summaries, get_recent_events, list_channels],
    )

    print(f"Memory: {memory_id}")
    print(f"Channel: {actor_id}")
    print(f"Model: {MODEL_ID}")
    print(f"Question: {args.question}\n")

    result = agent(args.question)
    print()


if __name__ == "__main__":
    main()
