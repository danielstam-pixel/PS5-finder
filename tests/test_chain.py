import importlib.util
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "other_waiting_run", Path(__file__).resolve().parent.parent / ".github" / "other_waiting_run.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def run(i, status, created="2026-11-30T11:55:00Z"):
    return {"id": i, "status": status, "created_at": created}


def test_phantom_queued_count_does_not_stop_chain():
    # What GitHub actually returned on 30-11: total_count 1, empty list.
    assert mod.other_waiting_run({"total_count": 1, "workflow_runs": []}, "1", NOW) == ""


def test_real_waiting_run_takes_over():
    data = {"workflow_runs": [run(1, "in_progress"), run(2, "pending")]}
    assert mod.other_waiting_run(data, "1", NOW) == "2"


def test_own_run_and_finished_runs_ignored():
    data = {"workflow_runs": [run(1, "queued"), run(3, "completed")]}
    assert mod.other_waiting_run(data, "1", NOW) == ""


def test_stale_waiting_run_ignored():
    data = {"workflow_runs": [run(2, "queued", "2026-11-30T10:00:00Z")]}
    assert mod.other_waiting_run(data, "1", NOW) == ""
