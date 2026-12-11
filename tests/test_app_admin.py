"""Admin API module (`backend/app_admin.py`): the moved health/metrics routes and the sync run
history routes (Admins only)."""
from __future__ import annotations

import inspect
from datetime import datetime, timezone

import pytest

from backend import app as app_mod
from tests.test_app import (ADMIN_AUTH, AUTH, PM_AUTH, PRINCIPAL_AUTH, P, _second_project,
                            full_sync, make)

RUNS = "/api/admin/sync-runs"


@pytest.fixture
def env(clock):
    return make(clock)


def _run(store, pid=P, kind="incremental", status="ok", changed=1, **kw):
    rid = store.begin_sync_run(pid, kind, kw.get("trigger", "scheduled"), "2.0.0-test")
    if status != "running":
        store.finish_sync_run(rid, status, changed, {"changed": changed}, kw.get("warnings", []),
                              kw.get("error"), {"total": 5})
        store.set_sync_run_acc(rid, 3, {"GET /x": 3})
    return rid


def test_admin_routes_moved_behave_the_same(env, clock):
    full_sync(env, clock)
    for path in ("/api/admin/health", "/api/admin/metrics"):
        assert env.http.get(path).status_code == 401
        for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
            assert env.http.get(path, headers=headers).status_code == 403
        assert env.http.get(path, headers=ADMIN_AUTH).status_code == 200
    body = env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()
    (proj,) = [p for p in body["projects"] if p["id"] == P]
    assert proj["syncable"] is True and "conditionsMode" in proj and "highlightSource" in proj


def test_public_health_still_aggregates_after_move(env, clock):
    full_sync(env, clock)
    other = _second_project(env.store, "gone-1", status="active")
    env.store.start_sync(other, "full")
    env.store.finish_sync(other, "full", "ok", {}, [], None, clock())
    body = env.http.get("/api/health").json()
    assert body["db"] is True and body["disconnected"] == 1 and body["stale"] is True
    assert body["lastFullSuccessAt"] == clock().isoformat()


def test_syncable_health_is_module_level():
    from backend.api_deps import syncable_health
    assert callable(syncable_health)
    assert "def _syncable_health" not in inspect.getsource(app_mod)


def test_sync_runs_requires_admin(env):
    for path in (RUNS, f"{RUNS}/summary", f"{RUNS}/1"):
        assert env.http.get(path).status_code == 401
        for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
            assert env.http.get(path, headers=headers).status_code == 403, path


def test_sync_runs_admin_gets_200(env):
    rid = _run(env.store)
    for path in (RUNS, f"{RUNS}/summary", f"{RUNS}/{rid}"):
        assert env.http.get(path, headers=ADMIN_AUTH).status_code == 200, path


def test_sync_runs_lists_newest_first_with_project_names_and_next_cursor(env, clock):
    ids = []
    for _ in range(3):
        clock.advance(minutes=1)
        ids.append(_run(env.store))
    r = env.http.get(f"{RUNS}?limit=2", headers=ADMIN_AUTH).json()
    assert [x["id"] for x in r["runs"]] == [ids[2], ids[1]] and r["next"] == ids[1]
    assert r["runs"][0]["projectName"] == "Test project"
    assert r["runs"][0]["durationMs"] == 0 and r["runs"][0]["accCalls"] == 3
    r2 = env.http.get(f"{RUNS}?limit=2&before={r['next']}", headers=ADMIN_AUTH).json()
    assert [x["id"] for x in r2["runs"]] == [ids[0]] and r2["next"] is None
    only = env.http.get(f"{RUNS}?project={P}&kind=full", headers=ADMIN_AUTH).json()
    assert only == {"runs": [], "next": None}


def test_sync_runs_list_has_no_jsonb_detail_and_detail_route_has_it(env):
    rid = _run(env.store, warnings=["w1"])
    (row,) = env.http.get(RUNS, headers=ADMIN_AUTH).json()["runs"]
    assert row["warningCount"] == 1
    for k in ("counts", "warnings", "durationsMs", "acc"):
        assert k not in row
    detail = env.http.get(f"{RUNS}/{rid}", headers=ADMIN_AUTH).json()
    assert detail["warnings"] == ["w1"] and detail["counts"] == {"changed": 1}
    assert detail["durationsMs"] == {"total": 5} and detail["acc"] == {"GET /x": 3}
    assert env.http.get(f"{RUNS}/{rid + 99}", headers=ADMIN_AUTH).status_code == 404


def test_sync_runs_rejects_unknown_kind_and_project(env):
    r = env.http.get(f"{RUNS}?kind=bogus", headers=ADMIN_AUTH)
    assert (r.status_code, r.json()) == (400, {"error": "invalid_kind"})
    assert env.http.get(f"{RUNS}?project=nope-1", headers=ADMIN_AUTH).status_code == 404


def test_sync_runs_summary_daily_changed_for_full_runs(env, clock):
    _run(env.store, kind="full", changed=7)
    _run(env.store, kind="incremental", changed=2)
    _run(env.store, kind="incremental", status="error", changed=None, error="boom")
    body = env.http.get(f"{RUNS}/summary?days=14", headers=ADMIN_AUTH).json()
    assert body["days"] == 14 and body["tz"] == "America/Los_Angeles"
    by_kind = {r["kind"]: r for r in body["rows"]}
    assert by_kind["full"]["changed"] == 7 and by_kind["full"]["runs"] == 1
    assert by_kind["incremental"]["runs"] == 2 and by_kind["incremental"]["errors"] == 1
    assert by_kind["incremental"]["changed"] is None
    assert by_kind["full"]["projectName"] == "Test project"
    for bad in (0, 31):
        assert env.http.get(f"{RUNS}/summary?days={bad}",
                            headers=ADMIN_AUTH).status_code == 422


def test_sync_runs_summary_not_taken_as_run_id(env):
    assert "rows" in env.http.get(f"{RUNS}/summary", headers=ADMIN_AUTH).json()
    assert env.http.get(f"{RUNS}/abc", headers=ADMIN_AUTH).status_code == 422


def test_sync_runs_marks_running_without_heartbeat_as_stopped(env, clock):
    env.store.start_sync(P, "full")
    _run(env.store, kind="full", status="running")
    clock.advance(seconds=121)
    (row,) = env.http.get(RUNS, headers=ADMIN_AUTH).json()["runs"]
    assert row["status"] == "running" and row["stopped"] is True


def test_sync_runs_long_full_run_with_fresh_heartbeat_not_stopped(env, clock):
    env.store.start_sync(P, "full")
    _run(env.store, kind="full", status="running")
    clock.advance(minutes=10)
    env.store.heartbeat(P, "full")
    (row,) = env.http.get(RUNS, headers=ADMIN_AUTH).json()["runs"]
    assert row["stopped"] is False and row["durationMs"] is None


def test_sync_runs_never_shows_platform_project_ids(env, clock):
    pid = "pick-1"
    _second_project(env.store, pid)
    env.store.set_platform_project(pid, "b.hub", "plat-a", "Tower A", "US", "admin@nya.com")
    first = _run(env.store, pid=pid)
    env.store.set_platform_project(pid, "b.hub", "plat-b", "Tower B", "US", "admin@nya.com")
    second = _run(env.store, pid=pid)
    r = env.http.get(f"{RUNS}?project={pid}", headers=ADMIN_AUTH)
    names = {x["id"]: x["platformProjectName"] for x in r.json()["runs"]}
    assert names == {first: "Earlier platform project", second: "Tower B"}
    detail = env.http.get(f"{RUNS}/{first}", headers=ADMIN_AUTH).text
    for raw in ("plat-a", "plat-b"):
        assert raw not in r.text and raw not in detail


def test_sync_runs_reads_never_move_view_generation(env):
    _run(env.store)
    g = env.store.view_generation(P)
    for path in (RUNS, f"{RUNS}/summary", f"{RUNS}/1"):
        env.http.get(path, headers=ADMIN_AUTH)
    assert env.store.view_generation(P) == g


def _utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_summary_counts_pacific_day(env, clock):
    clock.set(_utc(2026, 11, 26, 7, 30))  # 23:30 PT on 11-25
    _run(env.store, kind="full", changed=4)
    clock.set(_utc(2026, 11, 26, 18, 0))
    body = env.http.get(f"{RUNS}/summary?days=2", headers=ADMIN_AUTH).json()
    assert [(r["day"], r["kind"]) for r in body["rows"]] == [("2026-11-25", "full")]
    assert body["since"].startswith("2026-11-25T00:00:00-08:00")
    clock.advance(days=2)
    assert env.http.get(f"{RUNS}/summary?days=1", headers=ADMIN_AUTH).json()["rows"] == []


# ---------------------------------------------------------------- a project's own sync history

PROJECT_RUNS = f"/api/projects/{P}/sync-runs"


def test_project_sync_runs_for_pm_and_admin_not_staff(env, clock):
    ids = []
    for _ in range(3):
        clock.advance(minutes=1)
        ids.append(_run(env.store))
    assert env.http.get(PROJECT_RUNS).status_code == 401
    assert env.http.get(PROJECT_RUNS, headers=AUTH).status_code == 403  # Staff
    r = env.http.get(f"{PROJECT_RUNS}?limit=2", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["id"] for x in body["runs"]] == [ids[2], ids[1]] and body["next"] == ids[1]
    run = body["runs"][0]
    assert set(run) == {"id", "kind", "trigger", "status", "startedAt", "finishedAt",
                        "durationMs", "changed", "warningCount", "stopped", "error"}
    assert env.http.get(PROJECT_RUNS, headers=ADMIN_AUTH).status_code == 200
    assert env.http.get(f"{PROJECT_RUNS}?kind=bogus", headers=PM_AUTH).status_code == 400


def test_project_sync_runs_raw_error_text_for_admins_only(env):
    raw = "ACC 500 at https://developer.api.autodesk.com/x?project=b473ef72"
    _run(env.store, status="error", error=raw)
    (pm_run,) = env.http.get(PROJECT_RUNS, headers=PM_AUTH).json()["runs"]
    assert pm_run["status"] == "error" and pm_run["error"] == "sync_failed"
    (admin_run,) = env.http.get(PROJECT_RUNS, headers=ADMIN_AUTH).json()["runs"]
    assert admin_run["error"] == raw


def test_project_sync_runs_are_only_the_projects_own(env):
    other = _second_project(env.store, "other-1", status="active")
    _run(env.store, pid=other)
    assert env.http.get(PROJECT_RUNS, headers=PM_AUTH).json() == {"runs": [], "next": None}


# ====================================================================== document kinds (Task 7)

def test_admin_submittal_backoff_shows_and_clears(env, clock):
    from backend.projects import KindRuntime, ProjectRuntime
    from backend.scheduler import Scheduler
    from tests.test_app import FakeSync

    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    rt = ProjectRuntime({"id": P}, None, None, FakeSync())
    rt.kinds["submittal"] = KindRuntime("submittal", None, FakeSync(), None)
    sch = Scheduler(lambda: [rt], env.store, every=600, full_every=86400, now=clock,
                    incremental_hours=None)
    env.app.state.scheduler = sch
    sch.tick()
    rt.sync.finish("error")
    rt.kinds["submittal"].sync.finish("error")
    sch.tick()

    status = env.http.get(f"/api/admin/projects/{P}/status", headers=ADMIN_AUTH).json()
    assert status["kinds"]["submittal"]["scheduler"]["failures"] == 1
    assert status["scheduler"]["failures"] == 1 and "health" in status["kinds"]["submittal"]
    overview = env.http.get("/api/admin/overview", headers=ADMIN_AUTH).json()
    (row,) = [r for r in overview["projects"] if r["id"] == P]
    assert row["kinds"]["submittal"]["scheduler"]["result"] == "backoff"

    r = env.http.post(f"/api/admin/projects/{P}/backoff/clear?kind=submittal",
                      headers=ADMIN_AUTH)
    assert r.json() == {"cleared": True, "failures": 1}
    snap = sch.snapshot()["projects"][P]
    assert snap["kinds"]["submittal"]["clearRequested"] is True
    assert snap["clearRequested"] is False and snap["failures"] == 1  # RFI untouched
    audit = [a for a in env.store.list_audit(P) if a["action"] == "sync_backoff_cleared"]
    assert audit[0]["detail"] == {"failures": 1, "itemKind": "submittal"}

    r = env.http.post(f"/api/admin/projects/{P}/backoff/clear", headers=ADMIN_AUTH)
    assert r.json() == {"cleared": True, "failures": 1}  # without kind: RFI only
    audit = [a for a in env.store.list_audit(P) if a["action"] == "sync_backoff_cleared"]
    assert {"failures": 1} in [a["detail"] for a in audit]
    assert env.http.post(f"/api/admin/projects/{P}/backoff/clear?kind=bogus",
                         headers=ADMIN_AUTH).status_code == 400


def test_admin_overview_without_submittals_has_no_kinds(env):
    overview = env.http.get("/api/admin/overview", headers=ADMIN_AUTH).json()
    (row,) = [r for r in overview["projects"] if r["id"] == P]
    assert "kinds" not in row
    status = env.http.get(f"/api/admin/projects/{P}/status", headers=ADMIN_AUTH).json()
    assert "kinds" not in status and "kinds" not in status["coordinator"]


# ====================================================================== live (cell locks)

@pytest.fixture
def lenv(clock):
    """test_app_live's env: conditions mode, the NYA column "Hot" listed on INC 3."""
    from tests import fixtures as fx
    from tests.test_app_internal import VOID, col, conditions, list_on

    e = conditions(make(clock, views=False, rfis=[*fx.real_rfis(), VOID]))
    col(e)
    list_on(e, "inc-3", "nya:hot")
    return e


def _live_health(http) -> dict:
    r = http.get("/api/admin/health", headers=ADMIN_AUTH)
    assert r.status_code == 200, r.text
    return r.json()["live"]


def test_admin_health_live_without_hub(env):
    """No lifespan: the disabled hub. Every key is there, the counts are zero."""
    body = _live_health(env.http)
    assert body == {"enabled": False, "listener": "stopped", "lastNotifyAgoS": None,
                    "subscribers": 0, "perProject": {}, "events1h": 0, "resyncs1h": 0,
                    "overflow1h": 0, "enrichFailures1h": 0, "presenceEntries": 0,
                    "presenceIn1h": 0, "presenceOut1h": 0, "presenceDropped1h": 0,
                    "locksActive": 0,
                    "notifyQueueUsage": None}


def test_admin_health_live_counts_streams_locks_and_events(lenv, clock, monkeypatch):
    from fastapi.testclient import TestClient
    from tests.test_app_live import Live, acquire, open_stream

    from backend import app_live
    monkeypatch.setattr(app_live, "PING_SECONDS", 0.05)
    with TestClient(lenv.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            assert acquire(c).status_code == 200
            s.until("lock")
            clock.advance(seconds=3)
            body = _live_health(c)
    assert body["enabled"] is True and body["listener"] == "listening"
    assert body["subscribers"] == 1 and body["perProject"] == {P: 1}
    assert body["locksActive"] == 1 and body["events1h"] >= 1
    assert body["lastNotifyAgoS"] == 3
    assert body["resyncs1h"] == 0 and body["overflow1h"] == 0
    assert body["notifyQueueUsage"] is None  # Postgres only


def test_admin_health_live_presence_counters(lenv):
    from fastapi.testclient import TestClient
    from tests.test_app_live import post_presence

    with TestClient(lenv.app) as c:
        assert post_presence(c).status_code == 204
        body = _live_health(c)
    assert body["presenceEntries"] == 1 and body["presenceIn1h"] == 1
    assert body["presenceOut1h"] == 0 and body["presenceDropped1h"] == 0


def test_admin_health_live_part_failure_is_contained(env, monkeypatch):
    """A failing lock count never fails the health answer."""
    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(env.store, "cell_lock_health", boom)
    body = _live_health(env.http)
    assert body["locksActive"] is None and body["notifyQueueUsage"] is None
    assert body["subscribers"] == 0


def test_admin_health_live_kill_switch(env):
    import dataclasses

    from tests.test_app import SETTINGS
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    assert _live_health(env.http)["enabled"] is False
