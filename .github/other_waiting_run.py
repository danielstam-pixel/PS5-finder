"""Print the id of another recent ps5-watcher run that is waiting to start
(and will therefore continue the 10-minute chain), or nothing.

Reads the JSON of GET .../actions/workflows/ps5-watcher.yml/runs on stdin;
argv[1] is the current run's id. Only real entries in the list count (the
API's total_count can report phantom queued runs), and only ones created in
the last 30 minutes, so a stale entry can never stop the chain for good.
"""
import json
import sys
from datetime import datetime, timedelta, timezone

WAITING = {"queued", "pending", "waiting", "requested"}


def other_waiting_run(data, own_id, now=None):
    now = now or datetime.now(timezone.utc)
    for run in data.get("workflow_runs") or []:
        if str(run.get("id")) == str(own_id) or run.get("status") not in WAITING:
            continue
        try:
            created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if now - created <= timedelta(minutes=30):
            return str(run["id"])
    return ""


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}  # API hiccup: dispatch anyway rather than break the chain
    print(other_waiting_run(payload, sys.argv[1] if len(sys.argv) > 1 else ""))
