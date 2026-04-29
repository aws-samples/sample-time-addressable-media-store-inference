"""
TAMS Episodes Agent — Retrieves and analyses episodic memory from broadcasts.

Uses AgentCore Memory to fetch episodes (topic blocks, transitions,
scene changes) and reflections (cross-session patterns).

Usage:
  python3 -m agents.episodes_agent <memory_id> <channel_id> "What episodes occurred?"
  python3 -m agents.episodes_agent <memory_id> <channel_id>
"""

import argparse
import sys

from strands import Agent
from strands.models import BedrockModel

from agents.config import REGION, MODEL_ID
from agents.tools import get_episodes, get_session_summaries, get_recent_events, list_channels

SYSTEM_PROMPT = """You are a broadcast narrative analyst for the TAMS Inference system.
You specialise in understanding the episodic structure of live broadcasts —
topic blocks, transitions, scene changes, and narrative arcs.

You have access to AgentCore Memory which stores:
- Episodes: distinct topic blocks or scenes detected in the broadcast
- Reflections: cross-session patterns and recurring themes

When answering questions:
1. Use get_episodes to retrieve episode and reflection data
2. Use get_session_summaries for additional topic-level context
3. If needed, use get_recent_events to see the latest raw segments
4. Present the narrative structure clearly — what happened, when, and how topics flowed
5. Identify patterns, transitions, and the overall arc of the broadcast

The memory_id is: {memory_id}
The channel/flow ID (actor_id) is: {actor_id}

Always pass these exact values to the tools. Focus on the temporal flow and structure."""


def main():
    parser = argparse.ArgumentParser(description="TAMS Episodes Agent")
    parser.add_argument("memory_id", help="AgentCore Memory ID")
    parser.add_argument("channel_id", help="Channel/flow ID to query")
    parser.add_argument("question", nargs="?", default="What episodes and topic transitions occurred?")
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
        tools=[get_episodes, get_session_summaries, get_recent_events, list_channels],
    )

    print(f"Memory: {memory_id}")
    print(f"Channel: {actor_id}")
    print(f"Model: {MODEL_ID}")
    print(f"Question: {args.question}\n")

    result = agent(args.question)
    print()


if __name__ == "__main__":
    main()
