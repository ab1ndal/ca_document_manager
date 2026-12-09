"""Per-kind runtime, scheduler jobs and the enable route (submittals plan, Task 7): one
coordinator per (project, kind) with its own slots, lock class and sync state; scheduler jobs
per (project, kind) with their own back-off; `PUT /item-kinds`; `?kind=` on refresh / sync /
sync-runs; the project detail's `kinds`. RFI wiring keeps today's names and arguments."""
from __future__ import annotations

import dataclasses
import threading
import time

import pytest

from backend import runtime as runtime_mod
from backend import sync_submittals as ss
from backend.projects import KindRuntime, ProjectRegistry, ProjectRuntime
from backend.runtime import (FIRST_CRAWL_SLOTS_N, SUBMITTAL_PROFILE_BY_TRIGGER, SYNC_SLOTS,
                             TRIGGERS, RefreshCoordinator)
from backend.scheduler import Scheduler
from backend.sources.submittals import SourceError
from backend.sync import NO_PICK_CHECK
from tests.fakes import InMemoryStore
from tests.test_app import (ADMIN_AUTH, AUTH, BASE, PM_AUTH, P, FakeSync, make)
from tests.test_sync_submittals import NYA_U, FakeSource, rec

PLAT = "proj-1"  # the platform project `tests.test_app.make` registers


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(ss, "_ON_OPEN_CURSOR", {})


def _ok(mode="incremental", **extra):
    return {"status": "ok", "mode": mode, "changed": 0, "error": None, **extra}


class GatedRun:
    """A coordinator `run` (submittal signature) blocked until `release()`; records calls."""

    def __init__(self, result=None):
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.calls: list[dict] = []
        self.result = result

    def __call__(self, source, store, pid, mode, **kw):
        self.calls.append({"source": source, "mode": mode, **kw})
        self.entered.set()
        self.gate.wait(5)
        return self.result or _ok(mode)

    def release(self):
        self.gate.set()


def sub_coord(store, pid=P, *, run=None, source=None, slots=None, **kw):
    return RefreshCoordinator(store, object(), pid, now=store.now, platform_id=NO_PICK_CHECK,
                              kind="submittal", run=run,
                              source_factory=lambda c: source if source is not None else c,
                              slots=slots, **kw)


def enable_env(clock, source=None, *, enable=True, **kw):
    """`make(clock)` whose registry builds submittal sources as `source`; with `enable` the
    kinds are switched on in the store (no route, no automatic sync)."""
    env = make(clock, **kw)
    src = source if source is not None else FakeSource([rec("1", ball=[("user", NYA_U)])])
    env.app.state.registry.source_factory = lambda client: src
    env.src = src
    if enable:
        env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    return env


def put_kinds(env, kinds, headers=ADMIN_AUTH):
    return env.http.put(f"{BASE}/item-kinds", json={"kinds": kinds}, headers=headers)


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def sub_coord_of(env):
    return env.app.state.registry.get(P).kinds["submittal"].sync


def wait_idle(coord, timeout=10.0):
    assert wait_for(lambda: not coord.is_running() and coord.crawl_state() is None, timeout)


# ====================================================================== runtime

def test_runtime_has_rfi_kind_alias(clock):
    sync = FakeSync()
    rt = ProjectRuntime({"id": "A"}, None, None, sync)
    assert set(rt.kinds) == {"rfi"} and rt.kinds["rfi"].sync is sync
    assert rt.kinds["rfi"].views is rt.views and rt.kinds["rfi"].source is None
    env = make(clock)
    real = env.app.state.registry.get(P)
    assert real.kinds["rfi"].views is real.views and real.kinds["rfi"].sync is real.sync


def test_rfi_wiring_compat(clock, monkeypatch):
    sync = FakeSync()
    rt = ProjectRuntime({"id": "A"}, None, None, sync)
    assert rt.kinds["rfi"].sync is sync
    sch = Scheduler(lambda: [rt], InMemoryStore(now=clock), every=600, full_every=86400,
                    now=clock, incremental_hours=None, max_concurrent=2)
    assert sch.tick() == {"A": "started"} and sync.started == ["full"]
    assert sch.max_concurrent == 2 and sch.snapshot()["maxConcurrent"] == 2
    assert sch.caps["rfi"] == 2
    # the RFI coordinator calls the module global run_sync, looked up at call time
    seen = []
    monkeypatch.setattr("backend.runtime.run_sync",
                        lambda *a, **k: seen.append(k["trigger"]) or _ok())
    monkeypatch.setattr("backend.runtime.record_run_extras", lambda *a, **k: None)
    coord = RefreshCoordinator(InMemoryStore(now=clock), object(), "p1", now=clock,
                               platform_id=NO_PICK_CHECK)
    job = coord.start("incremental")
    assert job.done.wait(5) and seen == ["manual"]
    assert set(coord.snapshot()) == {"running", "mode", "since", "last"}
    env = make(clock)
    st = env.app.state
    assert isinstance(st.sync_slots, type(threading.BoundedSemaphore(1)))
    assert st.sync_slots_by_kind["rfi"] is st.sync_slots
    assert st.sync_slots_by_kind["submittal"] is not st.sync_slots
    assert st.registry.sync_slots is st.sync_slots


def test_sync_pool_sized_for_all_kinds(clock):
    """The RFI-only pool keeps today's size (3); the first project reading submittals grows it
    to hold an RFI run, a submittal run and a first crawl at once (7)."""
    from backend import app as app_mod
    from backend import db

    assert app_mod.MAX_CONCURRENT_SYNCS == runtime_mod.MAX_CONCURRENT_SYNCS == SYNC_SLOTS["rfi"]
    # 2*3+1 = 7 uncapped, capped at SYNC_POOL_MAX (shared Postgres server)
    assert db.sync_pool_size(sum(SYNC_SLOTS.values()) + FIRST_CRAWL_SLOTS_N) == 7
    assert app_mod.SYNC_POOL_SIZE_ALL_KINDS == runtime_mod.SYNC_POOL_MAX == 5

    class Pool:
        min_size, max_size = 1, db.sync_pool_size(app_mod.MAX_CONCURRENT_SYNCS)
        resized: list = []

        def resize(self, lo, hi):
            self.resized.append((lo, hi))
            self.max_size = hi

    pool = Pool()
    grow = app_mod._grow_pool(pool)
    store = InMemoryStore(now=clock)
    reg = ProjectRegistry(object(), store, store, client_factory=lambda *a: object(),
                          source_factory=lambda c: FakeSource(), grow_sync_pool=grow)
    for pid in ("rfi-only", "subs"):
        store.create_project(pid, pid, "acc", "t")
    reg.get("rfi-only")
    assert pool.resized == [] and pool.max_size == 3
    store.set_item_kinds("subs", ["rfi", "submittal"], "t")
    reg.get("subs")
    reg.invalidate("subs")
    reg.get("subs")
    assert pool.resized == [(1, 5)] and pool.max_size == 5


def test_coordinator_reads_kind_state(clock):
    store = InMemoryStore(now=clock)
    store.start_sync(P, "incremental")
    store.finish_sync(P, "incremental", "ok", {}, [], None, clock())
    rfi_at = clock()
    clock.advance(hours=3)
    store.start_sync(P, "incremental", item_kind="submittal")
    store.finish_sync(P, "incremental", "ok", {}, [], None, clock(), item_kind="submittal")
    rfi = RefreshCoordinator(store, object(), P, now=clock, platform_id=NO_PICK_CHECK)
    sub = sub_coord(store)
    assert sub._synced_at() == clock().isoformat()
    assert rfi._synced_at() == rfi_at.isoformat()
    # the debounce reads the kind's own state: the submittal one started just now
    assert sub._debounced() is not None and rfi._debounced() is None


class Recording:
    """Store proxy recording (name, positional args, keyword names) of every call."""

    def __init__(self, store):
        self._store = store
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        attr = getattr(self._store, name)
        if not callable(attr):
            return attr

        def wrapped(*a, **kw):
            self.calls.append((name, a, tuple(sorted(kw))))
            return attr(*a, **kw)
        return wrapped


def test_rfi_coordinator_calls_todays_store_api(clock, monkeypatch):
    monkeypatch.setattr("backend.runtime.run_sync", lambda *a, **k: _ok())
    monkeypatch.setattr("backend.runtime.record_run_extras", lambda *a, **k: None)
    rec_store = Recording(InMemoryStore(now=clock))
    rfi = RefreshCoordinator(rec_store, object(), P, now=clock, platform_id=NO_PICK_CHECK)
    assert rfi.start("incremental").done.wait(5)
    rfi._debounced()
    rfi._poll(time.monotonic() + 1)
    rfi._synced_at()
    sch = Scheduler(lambda: [], rec_store, every=600, full_every=86400, now=clock)
    sch.full_due(P)
    calls = rec_store.calls
    assert [c for c in calls if c[0] == "try_sync_lock"] == [("try_sync_lock", (P,),
                                                              ("timeout",))]
    states = [c for c in calls if c[0] == "get_sync_state"]
    assert states and all(len(c[1]) == 2 and c[2] == () for c in states)
    assert not [c for c in calls if c[0].startswith("item_")]

    rec_store.calls.clear()
    sub = sub_coord(rec_store, run=lambda *a, **k: _ok())
    assert sub.start("incremental").done.wait(5)
    sub._debounced()
    sub._poll(time.monotonic() + 1)
    sub._synced_at()
    sch.full_due(P, "submittal")
    calls = rec_store.calls
    locks = [c for c in calls if c[0] == "try_sync_lock"]
    assert locks == [("try_sync_lock", (P,), ("kind", "timeout"))]
    states = [c for c in calls if c[0] == "get_sync_state"]
    assert states and all(c[2] == ("item_kind",) for c in states)


def test_submittal_coordinator_holds_class_4_only(clock):
    store = InMemoryStore(now=clock)
    store.create_project(P, "P", "acc", "t")
    run = GatedRun()
    coord = sub_coord(store, run=run)
    job = coord.start("incremental", trigger="scheduled")
    assert run.entered.wait(5)
    try:
        assert (P, "submittal") in store.sync_locks_held
        assert P not in store.sync_locks_held and (P, "rfi") not in store.sync_locks_held
        assert run.calls[0]["lock"] is store.sync_locks_held[(P, "submittal")]
        with store.try_sync_lock(P, timeout=1.0) as rfi_lock:  # the RFI lock is free
            assert rfi_lock is not None
    finally:
        run.release()
    assert job.done.wait(5) and job.result["status"] == "ok"
    assert (P, "submittal") not in store.sync_locks_held


def test_submittal_profile_per_trigger():
    assert set(SUBMITTAL_PROFILE_BY_TRIGGER) == set(TRIGGERS)
    assert SUBMITTAL_PROFILE_BY_TRIGGER["scheduled"] == "background"
    assert SUBMITTAL_PROFILE_BY_TRIGGER["on_open"] == "on_open"
    assert {SUBMITTAL_PROFILE_BY_TRIGGER[t] for t in TRIGGERS
            if t not in ("scheduled", "on_open")} == {"manual"}
    assert set(SUBMITTAL_PROFILE_BY_TRIGGER.values()) <= set(ss.PROFILES)


def test_submittal_slot_never_takes_the_rfi_slot(clock):
    store = InMemoryStore(now=clock)
    store.create_project(P, "P", "acc", "t")
    rfi_slots, sub_slots = threading.BoundedSemaphore(1), threading.BoundedSemaphore(1)
    run = GatedRun()
    coord = sub_coord(store, run=run, slots=sub_slots)
    job = coord.start("incremental")
    assert run.entered.wait(5)
    try:
        assert rfi_slots.acquire(blocking=False)  # untouched
        rfi_slots.release()
        assert sub_coord(store, pid="other", run=run, slots=sub_slots).start("full") is None
    finally:
        run.release()
    assert job.done.wait(5)
    assert sub_slots.acquire(blocking=False)
    sub_slots.release()


def test_rebuild_swaps_submittal_source_when_idle(clock):
    store = InMemoryStore(now=clock)
    built = []
    coord = RefreshCoordinator(store, "client-1", P, now=clock, platform_id="x",
                               kind="submittal", run=GatedRun(),
                               source_factory=lambda c: built.append(c) or ("src", c))
    assert coord.source == ("src", "client-1")
    assert coord.replace_client_if_idle("client-2", "y") is True
    assert coord.source == ("src", "client-2") and coord.platform_id == "y"
    coord._crawl = {"startedAt": None}  # a running first crawl counts like a job
    assert coord.replace_client_if_idle("client-3", "z") is False
    assert coord.source == ("src", "client-2")


# ====================================================================== scheduler

def _kind_runtime(pid, *, sub=True):
    rfi = FakeSync()
    rt = ProjectRuntime({"id": pid}, None, None, rfi)
    if sub:
        rt.kinds["submittal"] = KindRuntime("submittal", None, FakeSync(), None)
    return rt


def _sched(clock, rts, store=None, **kw):
    kw.setdefault("incremental_hours", None)
    store = store or InMemoryStore(now=clock)
    return Scheduler(lambda: list(rts), store, every=600, full_every=86400, now=clock,
                     **kw), store


def test_scheduler_jobs_per_kind(clock):
    rt = _kind_runtime("A")
    sch, _ = _sched(clock, [rt])
    assert sch.tick() == {"A": "started", ("A", "submittal"): "started"}
    rfi, sub = rt.sync, rt.kinds["submittal"].sync
    assert rfi.started == ["full"] and sub.started == ["full"]
    assert sub.triggers == ["scheduled"]
    rfi.finish("error")  # the RFI job backs off ...
    sub.finish("ok")
    out = sch.tick()
    assert out["A"] == "backoff" and out[("A", "submittal")] == "started"  # ... not this one
    assert len(sub.started) == 2


def test_scheduler_backs_off_submittal_error(clock):
    rt = _kind_runtime("A")
    sch, store = _sched(clock, [rt])
    rfi, sub = rt.sync, rt.kinds["submittal"].sync
    sch.tick()
    rfi.finish("ok")
    sub.finish("error")
    out = sch.tick()
    assert out[("A", "submittal")] == "backoff" and out["A"] == "started"  # RFI not delayed
    rfi.finish("ok")
    out = sch.tick()
    assert out[("A", "submittal")] == "started" and out["A"] == "started"
    sub.finish("warning")  # a warning resets the back-off
    rfi.finish("ok")
    sch.tick()
    assert sch._state[("A", "submittal")].failures == 0
    # a first full ending `warning` counts as a success: no full due outside the window
    store.start_sync("A", "full", item_kind="submittal")
    store.finish_sync("A", "full", "warning", {}, ["search_count_mismatch",
                                                   "nya_company_unknown"], None, clock(),
                      item_kind="submittal")
    clock.advance(hours=4)  # 08:00 PT: outside the 01-05 full window
    assert sch.full_due("A", "submittal") is False
    assert sch.full_due("A") is True  # RFI reads its own (empty) state


def test_scheduler_caps_per_kind(clock):
    a, b = _kind_runtime("A"), _kind_runtime("B")
    sch, _ = _sched(clock, [a, b], max_concurrent=1, caps=SYNC_SLOTS)
    out = sch.tick()
    # one RFI and one submittal run at once, never one kind capped by the other
    assert sorted(v for k, v in out.items() if isinstance(k, str)) == ["capped", "started"]
    assert sorted(v for k, v in out.items() if isinstance(k, tuple)) == ["capped", "started"]


def test_scheduler_snapshot_kinds_submap(clock):
    rt = _kind_runtime("A")
    sch, _ = _sched(clock, [rt, _kind_runtime("B", sub=False)])
    sch.tick()
    snap = sch.snapshot()
    assert snap["projects"]["A"]["result"] == "started"
    assert snap["projects"]["A"]["kinds"]["submittal"] == {
        "result": "started", "failures": 0, "skipTicks": 0, "clearRequested": False}
    assert "kinds" not in snap["projects"]["B"]
    rt.kinds["submittal"].sync.finish("error")
    sch.tick()
    assert sch.request_clear_backoff("A") == 0  # RFI has no failures
    assert sch.request_clear_backoff("A", "submittal") == 1
    snap = sch.snapshot()
    assert snap["projects"]["A"]["kinds"]["submittal"]["clearRequested"] is True
    assert snap["projects"]["A"]["clearRequested"] is False


# ====================================================================== routes

def test_project_json_item_kinds(clock):
    env = make(clock)
    assert env.http.get(BASE, headers=AUTH).json()["itemKinds"] == ["rfi"]
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    assert env.http.get(BASE, headers=AUTH).json()["itemKinds"] == ["rfi", "submittal"]


def test_refresh_kind_default_rfi(clock):
    env = make(clock)
    rt = env.app.state.registry.get(P)
    calls = []
    rt.sync.refresh = lambda max_wait: calls.append("rfi") or {"done": True, "changed": 0,
                                                               "syncedAt": None}
    r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    assert r.status_code == 200 and calls == ["rfi"]
    r = env.http.post(f"{BASE}/views/refresh?kind=submittal", headers=AUTH)
    assert r.status_code == 404 and r.json() == {"error": "kind_not_enabled"}
    r = env.http.post(f"{BASE}/views/refresh?kind=bogus", headers=AUTH)
    assert r.status_code == 400 and r.json() == {"error": "invalid_kind"}
    r = env.http.post(f"{BASE}/sync?kind=submittal", headers=ADMIN_AUTH)
    assert r.status_code == 404 and r.json() == {"error": "kind_not_enabled"}
    assert calls == ["rfi"]


def test_enable_requires_admin(clock):
    env = enable_env(clock, enable=False)
    for headers in (AUTH, PM_AUTH):
        assert put_kinds(env, ["rfi", "submittal"], headers).status_code == 403
    assert env.store.get_project(P).get("item_kinds") in (None, ["rfi"])
    assert env.src.calls == 0


@pytest.mark.parametrize("ball,known", [(("user", "U-OTHER"), True),
                                         (("company", "C-9"), False)])
def test_enable_company_unknown_only_matters_with_companies(clock, monkeypatch, ball, known):
    """Task 0: the source can't tell NYA's company (Admin reads refused), yet at UCSF every
    party is a person: no setup note then; a company on the first page keeps the note."""
    src = FakeSource([rec("1", ball=[ball])], company_known=False)
    env = enable_env(clock, src, enable=False)
    run = GatedRun(_ok("full"))
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 200, r.text
    assert r.json()["companyKnown"] is known
    run.release()


def test_enable_submittals_checks_read(clock, monkeypatch):
    env = enable_env(clock, enable=False)
    env.src.list_error = SourceError("not_supported", status=404)
    audit_before = len(env.store.list_audit(P))
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 409 and r.json() == {"error": "submittals_unavailable"}
    env.src.list_error = SourceError("forbidden", status=403)
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 409 and r.json() == {"error": "submittals_forbidden"}
    assert env.store.get_project(P).get("item_kinds") in (None, ["rfi"])
    # only the two read checks are audited (setup flow Task 3); nothing switched on
    actions = [a["action"] for a in env.store.list_audit(P)]  # newest first
    assert len(actions) == audit_before + 2
    assert actions[:2] == ["item_kind_checked", "item_kind_checked"]
    assert env.store.get_config(P, "item_kind_check:submittal")["code"] == "submittals_forbidden"
    assert env.store.list_views(P, "submittal", None) == []

    env.src.list_error = None
    run = GatedRun(_ok("full"))
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["syncStarted"] is True and body["companyKnown"] is True
    assert body["presetCreated"] is True and body["kinds"] == ["rfi", "submittal"]
    assert run.entered.wait(5)
    assert run.calls[0]["mode"] == "full" and run.calls[0]["profile"] == "manual"
    run.release()
    actions = [a["action"] for a in env.store.list_audit(P)]
    assert "item_kinds_set" in actions
    req = [a for a in env.store.list_audit(P) if a["action"] == "sync_requested"]
    assert req[0]["detail"] == {"mode": "full", "started": True, "itemKind": "submittal"}
    wait_idle(sub_coord_of(env))


def test_enable_when_not_syncable_stores_unchecked(clock):
    """Setup flow Task 3: stored without a read check (`checkPending`), no sync."""
    env = enable_env(clock, enable=False)
    assert env.http.post(f"{BASE}/connection/disconnect", headers=ADMIN_AUTH).status_code == 200
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 200 and r.json()["checkPending"] is True
    assert r.json()["syncStarted"] is False
    assert env.src.calls == 0


def test_enable_creates_all_submittals_preset(clock, monkeypatch, caplog):
    run = GatedRun(_ok("full"))
    run.release()
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env = enable_env(clock, enable=False)

    def shared():
        return [v for v in env.store.list_views(P, "submittal", None) if v["visibility"] == "shared"]

    assert put_kinds(env, ["rfi", "submittal"]).json()["presetCreated"] is True
    (view,) = shared()
    assert view["name"] == "All submittals" and view["base_filter"] is None
    assert view["filter"]["kind"] == "submittal"
    wait_idle(sub_coord_of(env))
    assert put_kinds(env, ["rfi"]).json()["kinds"] == ["rfi"]
    assert len(shared()) == 1  # disabling keeps every view
    assert put_kinds(env, ["rfi", "submittal"]).json()["presetCreated"] is True
    assert len(shared()) == 1  # re-enable: the one already there counts as present
    wait_idle(sub_coord_of(env))

    # a forced store error: presetCreated false and a log line, the kind still switched on
    env2 = enable_env(clock, enable=False)
    real = env2.store.create_views_atomic

    def broken(pid, kind, *a, **k):
        if kind == "submittal":
            raise RuntimeError("boom")
        return real(pid, kind, *a, **k)

    env2.store.create_views_atomic = broken
    with caplog.at_level("ERROR"):
        body = put_kinds(env2, ["rfi", "submittal"]).json()
    assert body["presetCreated"] is False and body["kinds"] == ["rfi", "submittal"]
    assert "All submittals view could not be created" in caplog.text
    wait_idle(sub_coord_of(env2))


def test_enable_resolves_without_restart(clock, monkeypatch):
    run = GatedRun(_ok("full"))
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env = enable_env(clock, enable=False)
    assert put_kinds(env, ["rfi", "submittal"]).status_code == 200
    assert run.entered.wait(5)
    asked = sub_coord_of(env)
    assert asked.is_running()  # the coordinator asked for the full run ...
    r = env.http.post(f"{BASE}/views/refresh?kind=submittal", headers=AUTH)
    assert r.status_code == 200  # ... resolves on the next request, no restart
    assert env.app.state.registry.get(P).kinds["submittal"].sync is asked  # ... and stays
    run.release()
    wait_idle(asked)


def test_rfi_refresh_runs_during_submittal_sync(clock, monkeypatch):
    run = GatedRun(_ok("incremental"))
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    rfi_runs = []
    monkeypatch.setattr("backend.runtime.run_sync",
                        lambda *a, **k: rfi_runs.append(k["trigger"]) or _ok())
    monkeypatch.setattr("backend.runtime.record_run_extras", lambda *a, **k: None)
    env = enable_env(clock)
    sub = sub_coord_of(env)
    job = sub.start("incremental", trigger="scheduled")
    assert run.entered.wait(5)
    try:
        r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
        assert r.status_code == 200 and r.json()["done"] is True
        assert wait_for(lambda: not env.coord.is_running())
        assert env.http.post(f"{BASE}/sync", json={"mode": "full"},
                             headers=ADMIN_AUTH).json() == {"started": True}
        assert wait_for(lambda: len(rfi_runs) == 2)
        assert wait_for(lambda: not env.coord.is_running())
        sch = Scheduler(env.app.state.registry.syncable, env.store, every=600,
                        full_every=86400, now=clock, incremental_hours=None,
                        caps=SYNC_SLOTS)
        out = sch.tick()
        assert out[P] == "started" and out[(P, "submittal")] == "running"
        assert sub.is_running()
    finally:
        run.release()
    assert job.done.wait(5) and job.result["status"] == "ok"
    assert rfi_runs[:2] == ["on_open", "manual"]


def test_server_submittal_run_not_skipped(clock, monkeypatch):
    real = ss.run_submittal_sync
    profiles = []

    def recording(*a, **k):
        profiles.append((k["trigger"], k["profile"]))
        return real(*a, **k)

    monkeypatch.setattr(ss, "run_submittal_sync", recording)
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env = enable_env(clock)
    sub = sub_coord_of(env)
    sch = Scheduler(env.app.state.registry.syncable, env.store, every=600, full_every=86400,
                    now=clock, incremental_hours=None, caps=SYNC_SLOTS)
    sch.full_due = lambda pid, kind="rfi": False  # an incremental for both kinds
    # the first ever incremental lists everything (no watermark): run it, then the tick's
    first = sub.start("full", trigger="manual")
    assert first.done.wait(10) and first.result["status"] == "ok", first.result
    clock.advance(minutes=5)
    out = sch.tick()
    assert out[(P, "submittal")] == "started"
    job = sch._jobs[(P, "submittal")]
    assert job.done.wait(10) and job.result["status"] == "ok", job.result
    clock.advance(minutes=5)
    r = env.http.post(f"{BASE}/views/refresh?kind=submittal", headers=AUTH)
    assert r.status_code == 200 and r.json()["done"] is True
    wait_idle(sub)
    assert profiles[1:] == [("scheduled", SUBMITTAL_PROFILE_BY_TRIGGER["scheduled"]),
                            ("on_open", SUBMITTAL_PROFILE_BY_TRIGGER["on_open"])]
    runs = env.store.list_sync_runs([P], None, 10, None, item_kind="submittal")
    assert [r["status"] for r in runs] == ["ok", "ok", "ok"]


def test_sync_now_submittal_no_budget(clock, monkeypatch):
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    t0 = clock()
    records = [rec(str(i), ball=[("user", NYA_U)], updated=t0) for i in range(60)]
    src = FakeSource(records)
    env = enable_env(clock, src)
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=PLAT, now=clock)
    assert res["status"] == "ok", res
    clock.advance(days=1)
    src.records = {r.source_id: dataclasses.replace(r, updated_at=clock(), revision=2)
                   for r in records}
    src.calls = 0
    src.log.clear()
    seen = []
    real = ss.run_submittal_sync
    monkeypatch.setattr(ss, "run_submittal_sync",
                        lambda *a, **k: seen.append(k["profile"]) or real(*a, **k))
    sub = sub_coord_of(env)
    assert env.http.post(f"{BASE}/sync?kind=submittal", headers=ADMIN_AUTH).json() == {
        "started": True}
    assert wait_for(lambda: sub.last_finished is not None)
    res = sub.last_finished.result
    assert seen == ["manual"] and res["status"] in ("ok", "warning"), res
    assert src.calls > ss.ON_OPEN_CALL_BUDGET
    assert "budget_stopped" not in (res.get("counts") or {})
    assert src.names("lookups")


def test_first_crawl_lets_incremental_and_refresh_in(clock, monkeypatch):
    monkeypatch.setattr(ss, "SUBMITTAL_CAPS", {**ss.SUBMITTAL_CAPS,
                                               "full": {"detail": 1, "files": 1, "slice": 0}})
    monkeypatch.setattr(ss, "FIRST_CRAWL_BATCH", 1)
    in_yield, resume = threading.Event(), threading.Event()

    def gated_sleep(seconds):
        in_yield.set()
        resume.wait(10)

    real_crawl = ss.first_detail_crawl

    def crawl(*a, **k):
        k["sleep"] = gated_sleep
        return real_crawl(*a, **k)

    monkeypatch.setattr(ss, "first_detail_crawl", crawl)
    src = FakeSource([rec(str(i), ball=[("user", NYA_U)]) for i in range(4)])
    env = enable_env(clock, src, enable=False)
    assert put_kinds(env, ["rfi", "submittal"]).json()["syncStarted"] is True
    sub = sub_coord_of(env)
    assert in_yield.wait(10)  # the crawl read a batch and released the lock
    assert sub.crawl_state() is not None and sub.is_running() is False
    assert sub.snapshot()["firstReadRunning"] is True
    detail = env.http.get(BASE, headers=ADMIN_AUTH).json()
    assert detail["kinds"]["submittal"]["firstReadRunning"] is True
    sch = Scheduler(env.app.state.registry.syncable, env.store, every=600, full_every=86400,
                    now=clock, incremental_hours=None, caps=SYNC_SLOTS)
    clock.advance(minutes=1)
    out = sch.tick()
    assert out[(P, "submittal")] == "started"
    job = sch._jobs[(P, "submittal")]
    assert job.done.wait(10) and job.result["status"] in ("ok", "warning"), job.result
    assert job.result["mode"] == "incremental"
    r = env.http.post(f"{BASE}/views/refresh?kind=submittal", headers=AUTH)
    assert r.status_code == 200 and r.json()["done"] is True
    resume.set()
    wait_idle(sub, 15)
    st = env.store.get_sync_state(P, "full", item_kind="submittal")
    assert st["detail_complete_at"] is not None
    assert sub.snapshot()["firstReadRunning"] is False
    assert sub.snapshot()["firstRead"]["status"] in ("ok", "warning")


def test_sync_status_kind(clock, monkeypatch):
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env = enable_env(clock, enable=False)
    assert "kinds" not in env.http.get(BASE, headers=AUTH).json()  # RFIs only
    before = env.http.get(BASE, headers=ADMIN_AUTH).json()["sync"]
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    env.store.start_sync(P, "full", item_kind="submittal")
    env.store.finish_sync(P, "full", "warning", {}, ["nya_company_unknown"], None, clock(),
                          item_kind="submittal")
    env.store.set_submittal_detail_state(P, detail_complete_at=clock())
    rid = env.store.begin_sync_run(P, "full", "manual", "t", item_kind="submittal")
    env.store.finish_sync_run(rid, "warning", 1, {}, ["nya_company_unknown"], None, {})
    body = env.http.get(BASE, headers=ADMIN_AUTH).json()
    sub = body["kinds"]["submittal"]
    assert sub["detailCompleteAt"] == clock().isoformat()
    assert sub["sourceName"] == "fake"  # the ACC adapter's shows as "ACC" (test below)
    assert sub["running"] is False and sub["firstReadRunning"] is False
    # the setup status line's times (a full warning run counts as a success)
    assert sub["lastFullSuccessAt"] == clock().isoformat()
    assert sub["lastIncrementalSuccessAt"] is None and sub["stale"] is True
    assert body["sync"] == before  # the RFI key is untouched by the submittal run
    # a running submittal run shows here, never as the RFI `sync.running`
    run = GatedRun(_ok("incremental"))
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    sub_coord_of(env).start("incremental")
    assert run.entered.wait(5)
    try:
        body = env.http.get(BASE, headers=ADMIN_AUTH).json()
        assert body["kinds"]["submittal"]["running"] is True and body["sync"]["running"] is False
    finally:
        run.release()
    wait_idle(sub_coord_of(env))
    # a Staff member gets the code word only
    env.store.start_sync(P, "incremental", item_kind="submittal")
    env.store.finish_sync(P, "incremental", "error", {}, [], "ACC 500: body text", None,
                          item_kind="submittal")
    assert env.http.get(BASE, headers=AUTH).json()["kinds"]["submittal"]["lastError"] \
        == "sync_failed"
    assert env.http.get(BASE, headers=ADMIN_AUTH).json()["kinds"]["submittal"][
        "lastError"] == "ACC 500: body text"
    env.store.finish_sync(P, "incremental", "error", {}, [], "detail_failing", None,
                          item_kind="submittal")
    assert env.http.get(BASE, headers=AUTH).json()["kinds"]["submittal"]["lastError"] \
        == "detail_failing"
    # the run list per kind
    runs = env.http.get(f"{BASE}/sync-runs?kind=submittal", headers=PM_AUTH).json()["runs"]
    assert [r["id"] for r in runs] == [rid] and runs[0]["itemKind"] == "submittal"
    rfi_runs = env.http.get(f"{BASE}/sync-runs", headers=PM_AUTH).json()["runs"]
    assert rid not in [r["id"] for r in rfi_runs]


def test_acc_source_name_shown_as_acc(clock):
    from backend.app import SOURCE_DISPLAY_NAMES
    from backend.acc.submittals import NAME
    assert SOURCE_DISPLAY_NAMES[NAME] == "ACC"


# ====================================================================== Postgres

def test_pg_both_kinds_hold_lock_and_work(pg_store, clock, monkeypatch):
    """On a sync pool of the size `create_app` grows it to (7): a first-crawl batch holding
    class 4 + a work connection (2 crawl workers calling a source, no pool connection), a
    submittal incremental retrying class 4, and an RFI run that takes class 1 within the
    checkout timeout, writes, and refreshes the ACC token through the same store."""
    from psycopg_pool import ConnectionPool
    from backend.pg_store import PostgresStore

    base = pg_store._pool
    pool = ConnectionPool(base.conninfo, kwargs=base.kwargs, min_size=1,
                          max_size=runtime_mod.SYNC_POOL_SIZE_ALL_KINDS, open=False,
                          timeout=5)
    pool.open()
    try:
        store = PostgresStore(pool, now=clock, box=pg_store._box)
        store.create_project(P, "P", "acc", "t")
        store.set_platform_project(P, "b.hub", PLAT, "Plat", "US", "t")
        store.replace_connection(P, "at", "rt", 3600, NYA_U, "NYA")
        store.set_item_kinds(P, ["rfi", "submittal"], "t")
        held, stop = threading.Event(), threading.Event()
        errors: list = []
        worker_conns: list = []

        def crawl_batch():
            try:
                with store.try_sync_lock(P, timeout=1.0, kind="submittal") as lock:
                    assert lock is not None
                    with pool.connection() as conn, conn.transaction():
                        conn.execute("SELECT 1")
                        workers = [threading.Thread(target=lambda: worker_conns.append(
                            FakeSource().account().user_id)) for _ in range(2)]
                        [w.start() for w in workers]
                        [w.join() for w in workers]
                        held.set()
                        stop.wait(10)
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        waiter_tries = []

        def incremental_waiting():
            while not stop.is_set():
                with store.try_sync_lock(P, timeout=1.0, kind="submittal") as lock:
                    waiter_tries.append(lock is not None)
                time.sleep(0.02)

        threads = [threading.Thread(target=crawl_batch),
                   threading.Thread(target=incremental_waiting)]
        [t.start() for t in threads]
        assert held.wait(10)

        def rfi_run(client, st, pid, mode, *, lock, **k):
            assert lock is not None
            st.start_sync(pid, mode)
            creds = st.get_credentials(pid)
            st.refresh_locked(pid, creds.version, lambda rt: {"access_token": "at2",
                                                             "refresh_token": "rt2",
                                                             "expires_in": 3600})
            st.finish_sync(pid, mode, "ok", {}, [], None, clock())
            return _ok(mode)

        monkeypatch.setattr("backend.runtime.run_sync", rfi_run)
        monkeypatch.setattr("backend.runtime.record_run_extras", lambda *a, **k: None)
        coord = RefreshCoordinator(store, object(), P, now=clock, platform_id=NO_PICK_CHECK)
        t0 = time.monotonic()
        job = coord.start("incremental")
        assert job is not None, "RFI lock not taken within the checkout timeout"
        assert time.monotonic() - t0 < runtime_mod.SYNC_LOCK_CHECKOUT_TIMEOUT + 1
        assert job.done.wait(15)
        assert job.result["status"] == "ok", job.result
        stop.set()
        [t.join(10) for t in threads]
        assert errors == [] and worker_conns == [NYA_U, NYA_U]
        assert waiter_tries and not any(waiter_tries)  # class 4 stayed with the batch
    finally:
        pool.close()


def test_kind_runtime_has_submittal_views(clock):
    """Task 9: the submittal KindRuntime carries its own `ViewService(kind="submittal")`."""
    from backend.views import ViewService

    env = enable_env(clock)
    kr = env.app.state.registry.get(P).kinds["submittal"]
    assert isinstance(kr.views, ViewService) and kr.views.kind == "submittal"
    assert kr.views is not env.app.state.registry.get(P).views
    assert kr.kind == "submittal" and kr.source is env.src
    assert isinstance(kr.sync, RefreshCoordinator) and kr.sync.kind == "submittal"
