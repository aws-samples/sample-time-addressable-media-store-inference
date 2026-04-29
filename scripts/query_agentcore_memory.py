"""
Query AgentCore Memory — list events, facts, summaries, episodes.

Usage:
  python3 scripts/query_agentcore_memory.py
  python3 scripts/query_agentcore_memory.py --memory-id <id>
  python3 scripts/query_agentcore_memory.py --memory-id <id> --actor-id <flow_id>
  python3 scripts/query_agentcore_memory.py --events-only
  python3 scripts/query_agentcore_memory.py --facts-only
  python3 scripts/query_agentcore_memory.py --summaries-only
"""

import argparse
import os
import json
import re
import sys
import textwrap

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")


def find_memory_id():
    """Auto-detect the TAMS memory ID."""
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    resp = control.list_memories()
    for m in resp.get("memories", []):
        if "tams_inference_memory" in m["id"]:
            return m["id"]
    return None


def find_actor_ids():
    """Scan DynamoDB to find actual channel/flow IDs."""
    ddb = boto3.resource("dynamodb", region_name=REGION)
    table = ddb.Table("tams-inference-chunk-analysis-dev")
    resp = table.scan(Limit=5)
    ids = set()
    for item in resp.get("Items", []):
        cid = item.get("channel_id", "")
        fid = item.get("flow_id", "")
        if cid:
            ids.add(cid)
        if fid and fid != cid:
            ids.add(fid)
    return list(ids)


def parse_segment_header(text):
    """Extract segment metadata from the event text."""
    m = re.match(
        r'\[Segment (\S+) \| ([^\|]+) \| type=(\w+) \| sentiment=(\w+)\]',
        text,
    )
    if m:
        return {
            "segment_id": m.group(1),
            "timerange": m.group(2).strip(),
            "content_type": m.group(3),
            "sentiment": m.group(4),
        }
    return None


def wrap(text, indent=4, width=100):
    """Wrap text with indent."""
    prefix = " " * indent
    return textwrap.fill(text, width=width, initial_indent=prefix, subsequent_indent=prefix)


# ── Short-Term Memory ─────────────────────────────────────────────────────────

def print_short_term_events(data_client, memory_id, actor_id, session_id, max_events=20):
    """List and display raw events (short-term memory) with parsed segment details."""
    print("\n" + "=" * 80)
    print("  SHORT-TERM MEMORY — Recent Segment Events")
    print("=" * 80)
    print(f"  Memory   : {memory_id}")
    print(f"  Actor    : {actor_id}")
    print(f"  Session  : {session_id}")
    print("-" * 80)

    resp = data_client.list_events(
        memoryId=memory_id,
        actorId=actor_id,
        sessionId=session_id,
        maxResults=max_events,
    )
    events = resp.get("events", [])
    print(f"  Total events: {len(events)}\n")

    for i, e in enumerate(events):
        ts = str(e.get("eventTimestamp", ""))[:19]
        event_id = e.get("eventId", "")

        # Extract the USER payload (segment analysis)
        user_text = ""
        assistant_text = ""
        for p in e.get("payload", []):
            conv = p.get("conversational", {})
            role = conv.get("role", "")
            text = conv.get("content", {}).get("text", "")
            if role == "USER":
                user_text = text
            elif role == "ASSISTANT":
                assistant_text = text

        # Parse segment header
        seg = parse_segment_header(user_text)
        if seg:
            print(f"  [{i+1:3d}] {seg['timerange']}")
            print(f"        Segment  : {seg['segment_id']}")
            print(f"        Type     : {seg['content_type']}  |  Sentiment: {seg['sentiment']}")
            print(f"        Time     : {ts}")
        else:
            print(f"  [{i+1:3d}] Event at {ts}")

        # Extract summary, visual, topics, transcript from user text
        lines = user_text.split("\n")
        for line in lines:
            if line.startswith("Summary:"):
                print(wrap(line, indent=8, width=100))
            elif line.startswith("Visual:"):
                print(wrap(line, indent=8, width=100))
            elif line.startswith("Topics:"):
                print(f"        {line}")
            elif line.startswith("TOPIC TRANSITION:"):
                print(f"        *** {line} ***")
            elif line.startswith("Transcript:"):
                print(wrap(line[:200], indent=8, width=100))
        print()


# ── Long-Term Memory: Semantic Facts ──────────────────────────────────────────

def print_semantic_facts(data_client, memory_id, actor_id):
    """Retrieve and display semantic facts."""
    namespace = f"/facts/{actor_id}/"

    print("\n" + "=" * 80)
    print("  LONG-TERM MEMORY — Semantic Facts (extracted knowledge)")
    print("=" * 80)
    print(f"  Namespace : {namespace}")
    print("-" * 80)

    try:
        resp = data_client.retrieve_memory_records(
            memoryId=memory_id,
            namespace=namespace,
            searchCriteria={"searchQuery": "What topics, subjects, events, and key information were discussed?"},
        )
        records = resp.get("memoryRecordSummaries", [])
        print(f"  Total facts: {len(records)}\n")

        for i, r in enumerate(records):
            text = r.get("content", {}).get("text", "(empty)")
            created = str(r.get("createdAt", ""))[:19]
            score = r.get("score", 0)
            record_id = r.get("memoryRecordId", "")[:20]
            strategy = r.get("memoryStrategyId", "")

            print(f"  [{i+1:3d}] Fact  (score={score:.3f}  created={created})")
            print(wrap(text, indent=8, width=100))
            print()

    except Exception as e:
        print(f"  Error: {e}\n")


# ── Long-Term Memory: Session Summaries ───────────────────────────────────────

def print_session_summaries(data_client, memory_id, actor_id, session_id):
    """Retrieve and display session summaries with topic breakdowns."""
    namespace = f"/summaries/{actor_id}/{session_id}/"

    print("\n" + "=" * 80)
    print("  LONG-TERM MEMORY — Session Summaries (topic-level)")
    print("=" * 80)
    print(f"  Namespace : {namespace}")
    print("-" * 80)

    try:
        resp = data_client.retrieve_memory_records(
            memoryId=memory_id,
            namespace=namespace,
            searchCriteria={"searchQuery": "Summarise all topics discussed in this broadcast session"},
        )
        records = resp.get("memoryRecordSummaries", [])
        print(f"  Total summary records: {len(records)}\n")

        for i, r in enumerate(records):
            raw_text = r.get("content", {}).get("text", "(empty)")
            created = str(r.get("createdAt", ""))[:19]
            score = r.get("score", 0)
            record_type = r.get("metadata", {}).get(
                "x-amz-agentcore-memory-recordType", {}
            ).get("stringValue", "?")

            print(f"  [{i+1:3d}] Summary  (score={score:.3f}  type={record_type}  created={created})")
            print(f"        {'─' * 60}")

            # Parse <topic> blocks if present
            topics = re.findall(
                r'<topic name="([^"]+)">\s*(.*?)\s*</topic>',
                raw_text,
                re.DOTALL,
            )
            if topics:
                for t_name, t_body in topics:
                    print(f"        Topic: {t_name}")
                    body = t_body.strip().replace("\n", " ")
                    print(wrap(body[:400], indent=12, width=100))
                    print()
            else:
                # No topic tags — print raw
                print(wrap(raw_text[:600], indent=8, width=100))
                print()

    except Exception as e:
        print(f"  Error: {e}\n")


# ── Long-Term Memory: Episodes ────────────────────────────────────────────────

def print_episodes(data_client, memory_id, actor_id, session_id):
    """Retrieve and display episodic memory."""
    namespace = f"/episodes/{actor_id}/{session_id}/"

    print("\n" + "=" * 80)
    print("  LONG-TERM MEMORY — Episodes (topic blocks & transitions)")
    print("=" * 80)
    print(f"  Namespace : {namespace}")
    print("-" * 80)

    try:
        resp = data_client.retrieve_memory_records(
            memoryId=memory_id,
            namespace=namespace,
            searchCriteria={"searchQuery": "What episodes, topic blocks, or scene transitions occurred?"},
        )
        records = resp.get("memoryRecordSummaries", [])
        print(f"  Total episodes: {len(records)}\n")

        for i, r in enumerate(records):
            text = r.get("content", {}).get("text", "(empty)")
            created = str(r.get("createdAt", ""))[:19]
            score = r.get("score", 0)
            record_type = r.get("metadata", {}).get(
                "x-amz-agentcore-memory-recordType", {}
            ).get("stringValue", "?")

            print(f"  [{i+1:3d}] Episode  (score={score:.3f}  type={record_type}  created={created})")
            print(wrap(text[:500], indent=8, width=100))
            print()

    except Exception as e:
        print(f"  Error: {e}\n")

    # Also check reflections
    ref_namespace = f"/episodes/{actor_id}/"
    print(f"  --- Reflections (cross-session) ---")
    print(f"  Namespace : {ref_namespace}")
    try:
        resp = data_client.retrieve_memory_records(
            memoryId=memory_id,
            namespace=ref_namespace,
            searchCriteria={"searchQuery": "What patterns or recurring themes appear?"},
        )
        records = resp.get("memoryRecordSummaries", [])
        print(f"  Total reflections: {len(records)}\n")
        for i, r in enumerate(records):
            text = r.get("content", {}).get("text", "(empty)")
            created = str(r.get("createdAt", ""))[:19]
            score = r.get("score", 0)
            print(f"  [{i+1:3d}] Reflection  (score={score:.3f}  created={created})")
            print(wrap(text[:400], indent=8, width=100))
            print()
    except Exception as e:
        print(f"  Reflections error: {e}\n")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Query AgentCore Memory for TAMS inference")
    parser.add_argument("--memory-id", help="AgentCore Memory ID (auto-detected if omitted)")
    parser.add_argument("--actor-id", help="Actor ID / flow_id (auto-detected if omitted)")
    parser.add_argument("--events-only", action="store_true", help="Show only short-term events")
    parser.add_argument("--facts-only", action="store_true", help="Show only semantic facts")
    parser.add_argument("--summaries-only", action="store_true", help="Show only session summaries")
    parser.add_argument("--episodes-only", action="store_true", help="Show only episodes")
    parser.add_argument("--max-events", type=int, default=20, help="Max short-term events to show")
    args = parser.parse_args()

    show_all = not (args.events_only or args.facts_only or args.summaries_only or args.episodes_only)

    memory_id = args.memory_id or find_memory_id()
    if not memory_id:
        print("ERROR: No TAMS memory found. Deploy first.")
        sys.exit(1)

    # Get memory details
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    mem = control.get_memory(memoryId=memory_id)["memory"]
    print(f"\n{'=' * 80}")
    print(f"  TAMS Inference — AgentCore Memory Report")
    print(f"{'=' * 80}")
    print(f"  Memory ID   : {memory_id}")
    print(f"  Name        : {mem.get('name', '?')}")
    print(f"  Status      : {mem.get('status', '?')}")
    print(f"  Created     : {str(mem.get('createdAt', ''))[:19]}")
    print(f"  Event TTL   : {mem.get('eventExpiryDuration', '?')} days")
    strategies = mem.get("strategies", [])
    print(f"  Strategies  : {len(strategies)}")
    for s in strategies:
        print(f"    - {s.get('name', '?')} ({s.get('type', '?')}) [{s.get('status', '?')}]")
        ns = s.get("namespaces", [])
        if ns:
            print(f"      namespaces: {ns}")

    # Find actor IDs
    if args.actor_id:
        actor_ids = [args.actor_id]
    else:
        actor_ids = find_actor_ids()
        if not actor_ids:
            print("\nNo segments found in DynamoDB — nothing to query.")
            sys.exit(0)

    print(f"\n  Actor IDs   : {actor_ids}")

    data_client = boto3.client("bedrock-agentcore", region_name=REGION)

    for actor_id in actor_ids:
        session_id = actor_id

        if show_all or args.events_only:
            print_short_term_events(data_client, memory_id, actor_id, session_id, args.max_events)

        if show_all or args.facts_only:
            print_semantic_facts(data_client, memory_id, actor_id)

        if show_all or args.summaries_only:
            print_session_summaries(data_client, memory_id, actor_id, session_id)

        if show_all or args.episodes_only:
            print_episodes(data_client, memory_id, actor_id, session_id)

    print(f"\n{'=' * 80}")
    print(f"  Report complete.")
    print(f"{'=' * 80}\n")


if __name__ == "__main__":
    main()
