"""RefreshCoordinator.snapshot() (admin portal)."""
import threading

import pytest

from backend.runtime import RefreshCoordinator
from backend.sync import NO_PICK_CHECK
from tests.fakes import InMemoryStore


@pytest.fixture
def gated(monkeypatch):
    """Coordinator jobs block until `release(result)`."""
    gate = threading.Event()
    box = {}

    def fake_run_sync(*a, **k):
        gate.wait(5)
        return box["result"]

    def release(result):
        box["result"] = result
        gate.set()

    monkeypatch.setattr("backend.runtime.run_sync", fake_run_sync)
    monkeypatch.setattr("backend.runtime.record_run_extras", lambda *a, **k: None)
    yield release
    gate.set()


def test_snapshot_idle_then_running_then_last(clock, gated):
    coord = RefreshCoordinator(InMemoryStore(now=clock), object(), "p1", now=clock,
                               platform_id=NO_PICK_CHECK)
    assert coord.snapshot() == {"running": False, "mode": None, "since": None, "last": None}
    started = clock()
    job = coord.start("full")
    assert job.started_at == started
    snap = coord.snapshot()
    assert snap == {"running": True, "mode": "full", "since": started.isoformat(),
                    "last": None}
    clock.advance(minutes=3)
    gated({"status": "ok", "mode": "full", "changed": 7, "error": None})
    assert job.done.wait(5)
    snap = coord.snapshot()
    assert snap["running"] is False and snap["mode"] is None and snap["since"] is None
    assert snap["last"] == {"mode": "full", "status": "ok", "changed": 7, "error": None,
                            "finishedAt": clock().isoformat()}


def test_snapshot_last_error_kept_raw(clock, gated):
    coord = RefreshCoordinator(InMemoryStore(now=clock), object(), "p1", now=clock,
                               platform_id=NO_PICK_CHECK)
    job = coord.start("incremental")
    gated({"status": "error", "mode": "incremental", "changed": 0,
           "error": "ACC 500: upstream body text"})
    assert job.done.wait(5)
    last = coord.snapshot()["last"]
    assert last["status"] == "error" and last["error"] == "ACC 500: upstream body text"
    assert last["mode"] == "incremental"
