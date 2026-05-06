"""
Purge all events and memory records from AgentCore Memory.

Deletes:
  - Short-term memory (raw events) per actor/session
  - Long-term memory records (facts, summaries, episodes, reflections)

Usage:
  python3 scripts/purge_agentcore_memory.py
  python3 scripts/purge_agentcore_memory.py --memory-id <id>
  python3 scripts/purge_agentcore_memory.py --dry-run    # show what would be deleted
"""

import argparse
import os
import sys
import time

import boto3

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")


def find_memory_id():
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    resp = control.list_memories()
    for m in resp.get("memories", []):
        if "tams_inference_memory" in m["id"]:
            return m["id"]
    return None


def find_actor_ids():
    ddb = boto3.resource("dynamodb", region_name=REGION)
    table = ddb.Table("tams-inference-chunk-analysis-dev")
    ids = set()
    kwargs = {"Limit": 200, "ProjectionExpression": "channel_id, flow_id"}
    while True:
        resp = table.scan(**kwargs)
        for item in resp.get("Items", []):
            cid = item.get("channel_id", "")
            fid = item.get("flow_id", "")
            if cid:
                ids.add(cid)
            if fid and fid != cid:
                ids.add(fid)
        if "LastEvaluatedKey" not in resp or len(ids) >= 20:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return list(ids)


def get_memory_strategies(memory_id):
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    mem = control.get_memory(memoryId=memory_id)["memory"]
    return mem.get("strategies", [])


def purge_short_term(data_client, memory_id, actor_id, session_id, dry_run=False):
    """Delete all short-term events for an actor/session."""
    deleted = 0
    seen_ids = set()
    while True:
        resp = data_client.list_events(
            memoryId=memory_id,
            actorId=actor_id,
            sessionId=session_id,
            maxResults=100,
        )
        events = resp.get("events", [])
        if not events:
            break

        # Deduplicate — API may return same page repeatedly
        new_events = [e for e in events if e.get("eventId", "") not in seen_ids]
        if not new_events:
            break

        for e in new_events:
            event_id = e.get("eventId", "")
            if not event_id:
                continue
            seen_ids.add(event_id)
            if dry_run:
                pass  # skip verbose output
            else:
                try:
                    data_client.delete_event(
                        memoryId=memory_id,
                        actorId=actor_id,
                        sessionId=session_id,
                        eventId=event_id,
                    )
                except Exception as ex:
                    print(f"    Error deleting event {event_id}: {ex}")
            deleted += 1

        if deleted % 50 == 0 and deleted > 0:
            print(f"    ... {deleted} events so far")

    return deleted


def purge_long_term(data_client, memory_id, namespace, query, dry_run=False):
    """Delete all long-term memory records in a namespace.

    Uses multiple diverse search queries and loops until no records are returned,
    because retrieve_memory_records is semantic search and a single query may not
    surface all records.
    """
    # Broad set of queries to maximise coverage of the semantic search index
    search_queries = [
        query,
        "all content everything",
        "broadcast podcast news sport discussion",
        "technology AI machine learning cloud",
        "people speakers subjects events moments",
        "summary analysis description scene visual",
        "topics transitions changes highlights",
        "application implementation deployment system",
        "data information facts preferences patterns",
        "time start end duration segment",
    ]

    seen_ids = set()
    deleted = 0
    max_passes = 3  # retry full query set up to 3 times

    for pass_num in range(max_passes):
        found_new = False
        for sq in search_queries:
            try:
                resp = data_client.retrieve_memory_records(
                    memoryId=memory_id,
                    namespace=namespace,
                    searchCriteria={"searchQuery": sq},
                )
                records = resp.get("memoryRecordSummaries", [])

                for r in records:
                    record_id = r.get("memoryRecordId", "")
                    if not record_id or record_id in seen_ids:
                        continue
                    seen_ids.add(record_id)
                    found_new = True
                    if dry_run:
                        text = r.get("content", {}).get("text", "")[:80]
                        print(f"    [dry-run] Would delete record {record_id}: {text}...")
                    else:
                        try:
                            data_client.delete_memory_record(
                                memoryId=memory_id,
                                memoryRecordId=record_id,
                            )
                        except Exception as ex:
                            if "not found" not in str(ex).lower():
                                print(f"    Error deleting record {record_id}: {ex}")
                    deleted += 1

            except Exception as e:
                pass  # namespace may not exist yet

        if not found_new:
            break  # no new records found in any query — we're done

    return deleted


def main():
    parser = argparse.ArgumentParser(description="Purge all AgentCore Memory events and records")
    parser.add_argument("--memory-id", help="AgentCore Memory ID (auto-detected if omitted)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted without deleting")
    args = parser.parse_args()

    memory_id = args.memory_id or find_memory_id()
    if not memory_id:
        print("ERROR: No TAMS memory found.")
        sys.exit(1)

    print(f"Memory ID: {memory_id}")
    print(f"Mode: {'DRY RUN' if args.dry_run else 'DELETE'}")
    print()

    if not args.dry_run:
        confirm = input("This will permanently delete ALL events and memory records. Continue? [y/N] ")
        if confirm.lower() != "y":
            print("Aborted.")
            return

    actor_ids = find_actor_ids()
    if not actor_ids:
        print("No actor IDs found in DynamoDB.")
        sys.exit(0)
    print(f"Actor IDs: {actor_ids}\n")

    data_client = boto3.client("bedrock-agentcore", region_name=REGION)
    total_events = 0
    total_records = 0

    for actor_id in actor_ids:
        session_id = actor_id
        print(f"=== Actor: {actor_id} ===\n")

        # 1. Short-term events
        print("  Purging short-term events...")
        count = purge_short_term(data_client, memory_id, actor_id, session_id, args.dry_run)
        print(f"  Short-term events: {count}")
        total_events += count

        # 2. Semantic facts
        print("  Purging semantic facts...")
        count = purge_long_term(
            data_client, memory_id,
            namespace=f"/facts/{actor_id}/",
            query="all topics subjects events facts information",
            dry_run=args.dry_run,
        )
        print(f"  Semantic facts: {count}")
        total_records += count

        # 3. Session summaries
        print("  Purging session summaries...")
        count = purge_long_term(
            data_client, memory_id,
            namespace=f"/summaries/{actor_id}/{session_id}/",
            query="all summaries topics sessions broadcast",
            dry_run=args.dry_run,
        )
        print(f"  Session summaries: {count}")
        total_records += count

        # 4. Episodes
        print("  Purging episodes...")
        count = purge_long_term(
            data_client, memory_id,
            namespace=f"/episodes/{actor_id}/{session_id}/",
            query="all episodes topic blocks transitions",
            dry_run=args.dry_run,
        )
        print(f"  Episodes: {count}")
        total_records += count

        # 5. Reflections
        print("  Purging reflections...")
        count = purge_long_term(
            data_client, memory_id,
            namespace=f"/episodes/{actor_id}/",
            query="all patterns themes reflections",
            dry_run=args.dry_run,
        )
        print(f"  Reflections: {count}")
        total_records += count
        print()

    action = "Would delete" if args.dry_run else "Deleted"
    print(f"{'=' * 50}")
    print(f"  {action} {total_events} short-term events")
    print(f"  {action} {total_records} long-term records")
    print(f"{'=' * 50}")


if __name__ == "__main__":
    main()
