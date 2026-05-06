"""
TAMS Facts Agent — Retrieves and analyses semantic facts from broadcast memory.

Uses AgentCore Memory to fetch extracted facts (key knowledge, entities,
topics, events) and provides intelligent analysis.

Usage:
  python3 -m agents.facts_agent <memory_id> <channel_id> "What key facts were extracted?"
  python3 -m agents.facts_agent <memory_id> <channel_id>
"""

import argparse
import sys

from strands import Agent
from strands.models import BedrockModel

from agents.config import REGION, MODEL_ID
from agents.tools import get_semantic_facts, get_recent_events, list_channels

SYSTEM_PROMPT = """You are a broadcast knowledge analyst for the TAMS Inference system.
You specialise in extracting and presenting key facts from live broadcast analysis.

You have access to AgentCore Memory which stores semantic facts automatically
extracted from real-time broadcast segment analysis. Facts include key topics,
subjects, entities, events, and other knowledge extracted by the AI pipeline.

When answering questions:
1. Use get_semantic_facts with relevant search queries to find matching facts
2. Try multiple queries if the first doesn't return enough results
3. If needed, use get_recent_events to see raw segment data for more context
4. Present facts clearly, grouping related facts together
5. Distinguish between high-confidence and lower-confidence facts

The memory_id is: {memory_id}
The channel/flow ID (actor_id) is: {actor_id}

Always pass these exact values to the tools. Be precise and factual."""


def main():
    parser = argparse.ArgumentParser(description="TAMS Facts Agent")
    parser.add_argument("memory_id", help="AgentCore Memory ID")
    parser.add_argument("channel_id", help="Channel/flow ID to query")
    parser.add_argument("question", nargs="?", default="What key facts were extracted from the broadcast?")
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
        tools=[get_semantic_facts, get_recent_events, list_channels],
    )

    print(f"Memory: {memory_id}")
    print(f"Channel: {actor_id}")
    print(f"Model: {MODEL_ID}")
    print(f"Question: {args.question}\n")

    result = agent(args.question)
    print()


if __name__ == "__main__":
    main()
