"""
Custom tools for TAMS inference Strands agents.

These tools query AgentCore Memory for summaries, facts, and episodes.
"""

import json
from typing import Optional

import boto3
from strands import tool

from config import REGION


@tool
def get_session_summaries(memory_id: str, actor_id: str, query: str = "Summarise the broadcast session") -> str:
    """Retrieve session summaries from AgentCore Memory for a broadcast channel.

    Args:
        memory_id: The AgentCore Memory ID.
        actor_id: The flow/channel ID to query summaries for.
        query: Semantic search query to find relevant summaries.

    Returns:
        JSON string with session summary records.
    """
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    session_id = actor_id  # session == actor in our model

    resp = client.retrieve_memory_records(
        memoryId=memory_id,
        namespace=f"/summaries/{actor_id}/{session_id}/",
        searchCriteria={"searchQuery": query},
    )
    records = resp.get("memoryRecordSummaries", [])

    results = []
    for r in records:
        results.append({
            "record_id": r.get("memoryRecordId", ""),
            "content": r.get("content", {}).get("text", ""),
            "created_at": str(r.get("createdAt", "")),
            "score": r.get("score", 0),
        })

    return json.dumps({"summaries": results, "total": len(results)}, indent=2)


@tool
def get_semantic_facts(memory_id: str, actor_id: str, query: str = "What key facts were discussed?") -> str:
    """Retrieve semantic facts extracted from broadcast analysis.

    Args:
        memory_id: The AgentCore Memory ID.
        actor_id: The flow/channel ID to query facts for.
        query: Semantic search query to find relevant facts.

    Returns:
        JSON string with extracted fact records.
    """
    client = boto3.client("bedrock-agentcore", region_name=REGION)

    resp = client.retrieve_memory_records(
        memoryId=memory_id,
        namespace=f"/facts/{actor_id}/",
        searchCriteria={"searchQuery": query},
    )
    records = resp.get("memoryRecordSummaries", [])

    results = []
    for r in records:
        results.append({
            "record_id": r.get("memoryRecordId", ""),
            "fact": r.get("content", {}).get("text", ""),
            "created_at": str(r.get("createdAt", "")),
            "score": r.get("score", 0),
        })

    return json.dumps({"facts": results, "total": len(results)}, indent=2)


@tool
def get_episodes(memory_id: str, actor_id: str, query: str = "What episodes or topic blocks occurred?") -> str:
    """Retrieve episodic memory — topic blocks, transitions, and scene changes.

    Args:
        memory_id: The AgentCore Memory ID.
        actor_id: The flow/channel ID to query episodes for.
        query: Semantic search query to find relevant episodes.

    Returns:
        JSON string with episode records.
    """
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    session_id = actor_id

    resp = client.retrieve_memory_records(
        memoryId=memory_id,
        namespace=f"/episodes/{actor_id}/{session_id}/",
        searchCriteria={"searchQuery": query},
    )
    records = resp.get("memoryRecordSummaries", [])

    results = []
    for r in records:
        results.append({
            "record_id": r.get("memoryRecordId", ""),
            "episode": r.get("content", {}).get("text", ""),
            "created_at": str(r.get("createdAt", "")),
            "score": r.get("score", 0),
        })

    # Also check reflections
    resp2 = client.retrieve_memory_records(
        memoryId=memory_id,
        namespace=f"/episodes/{actor_id}/",
        searchCriteria={"searchQuery": query},
    )
    reflections = []
    for r in resp2.get("memoryRecordSummaries", []):
        reflections.append({
            "record_id": r.get("memoryRecordId", ""),
            "reflection": r.get("content", {}).get("text", ""),
            "created_at": str(r.get("createdAt", "")),
            "score": r.get("score", 0),
        })

    return json.dumps({
        "episodes": results,
        "reflections": reflections,
        "total_episodes": len(results),
        "total_reflections": len(reflections),
    }, indent=2)


@tool
def get_recent_events(memory_id: str, actor_id: str, max_events: int = 10) -> str:
    """Retrieve recent short-term memory events (raw segment analyses).

    Args:
        memory_id: The AgentCore Memory ID.
        actor_id: The flow/channel ID to query events for.
        max_events: Maximum number of recent events to return.

    Returns:
        JSON string with recent event data.
    """
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    session_id = actor_id

    resp = client.list_events(
        memoryId=memory_id,
        actorId=actor_id,
        sessionId=session_id,
        maxResults=max_events,
    )
    events = resp.get("events", [])

    results = []
    for e in events:
        ts = str(e.get("eventTimestamp", ""))
        user_text = ""
        for p in e.get("payload", []):
            conv = p.get("conversational", {})
            if conv.get("role") == "USER":
                user_text = conv.get("content", {}).get("text", "")
        results.append({
            "event_id": e.get("eventId", ""),
            "timestamp": ts,
            "content": user_text[:500],
        })

    return json.dumps({"events": results, "total": len(results)}, indent=2)


@tool
def list_channels(memory_id: str) -> str:
    """List all broadcast channels (flow IDs) that have data in the system.

    Args:
        memory_id: The AgentCore Memory ID (used for context).

    Returns:
        JSON string with available channel/flow IDs.
    """
    from config import get_actor_ids
    ids = get_actor_ids()
    return json.dumps({"channels": ids, "total": len(ids)}, indent=2)
