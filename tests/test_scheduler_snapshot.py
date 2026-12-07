"""Scheduler.snapshot() and request_clear_backoff() (admin portal)."""
from backend.projects import ProjectRuntime
from backend.runtime import SyncJob
from backend.scheduler import Scheduler
from tests.fakes import InMemoryStore


class FakeSync:
    """Coordinator stand-in: `start` never blocks; the test finishes jobs explicitly."""

    def __init__(self):
        self.running = False
        self.job = None

    def is_running(self) -> bool:
        return self.running

    def start(self, mode: str, trigger: str = "manual"):
        self.running = True
        self.job = SyncJob(mode)
        return self.job

    def finish(self, status: str = "ok") -> None:
        if self.running:
            self.job.result = {"status": status, "mode": self.job.mode, "changed": 0,
                               "error": "boom" if status == "error" else None}
            self.running = False
            self.job.done.set()


def make(clock, *pids):
    rts = {pid: ProjectRuntime({"id": pid}, None, None, FakeSync()) for pid in pids}
    sch = Scheduler(lambda: list(rts.values()), InMemoryStore(now=clock), every=600,
                    full_every=86400, now=clock, incremental_hours=None, max_concurrent=4)
    return sch, rts


def two_failures(sch, rts, pid="A"):
    """started, error -> backoff (1), started, error -> backoff: failures 2, 1 tick left."""
    assert sch.tick()[pid] == "started"
    rts[pid].sync.finish("error")
    assert sch.tick()[pid] == "backoff"
    assert sch.tick()[pid] == "started"
    rts[pid].sync.finish("error")
    assert sch.tick()[pid] == "backoff"


def test_snapshot_reports_last_tick_results(clock):
    sch, rts = make(clock, "A", "B")
    snap = sch.snapshot()
    assert snap["lastTickAt"] is None and snap["projects"] == {}
    assert snap["enabled"] is True and snap["every"] == 600 and snap["fullEvery"] == 86400
    assert snap["maxConcurrent"] == 4 and snap["incrementalHours"] is None
    assert snap["fullHours"] == [1, 5]
    sch.tick()
    snap = sch.snapshot()
    assert snap["lastTickAt"] == clock().isoformat()
    assert snap["projects"] == {
        "A": {"result": "started", "failures": 0, "skipTicks": 0, "clearRequested": False},
        "B": {"result": "started", "failures": 0, "skipTicks": 0, "clearRequested": False}}
    assert sch.tick() == {"A": "running", "B": "running"}
    assert sch.snapshot()["projects"]["A"]["result"] == "running"


def test_snapshot_reports_backoff_failures_and_skip(clock):
    sch, rts = make(clock, "A", "B")
    two_failures(sch, rts)
    a = sch.snapshot()["projects"]["A"]
    assert a == {"result": "backoff", "failures": 2, "skipTicks": 1, "clearRequested": False}


def test_snapshot_drops_projects_no_longer_syncable(clock):
    sch, rts = make(clock, "A", "B")
    two_failures(sch, rts, "B")
    assert sch.request_clear_backoff("B") == 2
    del rts["B"]
    sch.tick()
    assert set(sch.snapshot()["projects"]) == {"A"}
    assert "B" not in sch._clear_requested and "B" not in sch._jobs


def test_request_clear_backoff_applies_next_tick(clock):
    sch, rts = make(clock, "A")
    two_failures(sch, rts)
    assert sch.request_clear_backoff("A") == 2
    assert sch.snapshot()["projects"]["A"]["clearRequested"] is True
    assert sch.tick()["A"] == "started"  # would have been "backoff" without the clear
    a = sch.snapshot()["projects"]["A"]
    assert a["failures"] == 0 and a["skipTicks"] == 0 and a["clearRequested"] is False


def test_clear_backoff_survives_failed_job_finishing_same_tick(clock):
    sch, rts = make(clock, "A")
    two_failures(sch, rts)
    sch.tick()  # last back-off tick
    assert sch.tick()["A"] == "started"  # a scheduled job runs
    rts["A"].sync.finish("error")  # it fails ...
    assert sch.request_clear_backoff("A") == 2  # (failures as of the last tick)
    out = sch.tick()  # ... harvested by this tick, then the clear is applied
    assert out["A"] == "started"
    assert sch.snapshot()["projects"]["A"]["failures"] == 0


def test_clear_backoff_ignores_job_running_at_request(clock):
    sch, rts = make(clock, "A")
    two_failures(sch, rts)
    sch.tick()
    assert sch.tick()["A"] == "started"  # job running at the request
    assert sch.request_clear_backoff("A") == 2
    assert sch.tick()["A"] == "running"  # clear applied; the job still runs
    assert sch.snapshot()["projects"]["A"]["failures"] == 0
    rts["A"].sync.finish("error")  # errors after the clear: not folded into failures
    assert sch.tick()["A"] == "started"
    assert sch.snapshot()["projects"]["A"]["failures"] == 0
    rts["A"].sync.finish("error")  # a later job counts again
    assert sch.tick()["A"] == "backoff"
    assert sch.snapshot()["projects"]["A"]["failures"] == 1


def test_request_clear_backoff_unknown_project_returns_zero(clock):
    sch, rts = make(clock, "A")
    sch.tick()
    assert sch.request_clear_backoff("nope") == 0
    assert sch.request_clear_backoff("A") == 0  # no back-off: nothing requested
    assert sch._clear_requested == {}


def test_snapshot_is_a_copy(clock):
    sch, rts = make(clock, "A")
    two_failures(sch, rts)
    snap = sch.snapshot()
    snap["projects"]["A"]["failures"] = 99
    snap["projects"]["B"] = {}
    snap["fullHours"].append(9)
    again = sch.snapshot()
    assert again["projects"]["A"]["failures"] == 2 and "B" not in again["projects"]
    assert again["fullHours"] == [1, 5]
    assert sch._state["A"].failures == 2
