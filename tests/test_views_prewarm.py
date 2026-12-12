"""View pre-warm: after a sync run or a write, the recently requested groups are rebuilt in
the background so the next request is a cache hit; bursts coalesce, failures never
propagate, and one key is never built twice at once."""
from __future__ import annotations

import threading

import pytest

from backend import views as views_mod
from backend.app import RefreshCoordinator
from backend.errors import NotFound
from backend.views import GroupPrewarmer, ViewService
from tests.test_app import ADMIN_AUTH, AUTH, BASE, NO_PICK_CHECK, make
from tests.test_app_conditions import conditions
from tests.test_views_cache import _small_store, _stable
from tests.test_views_conditions import ALICE, BOB, P


@pytest.fixture(autouse=True)
def _fresh_cache():
    views_mod.GROUP_CACHE.clear()
    yield
    views_mod.GROUP_CACHE.clear()


class BuildSpy:
    """Counts (and optionally blocks / fails) `ViewService._build_group`."""

    def __init__(self, monkeypatch):
        self.calls: list[str | None] = []
        self.views: list[str] = []  # the view id of each build
        self.gate: threading.Event | None = None
        self.started = threading.Event()
        self.fail = 0  # how many of the next builds raise
        real = ViewService._build_group
        spy = self

        def wrapped(svc, view, user, terms, fields, ctx, cctx, **kw):
            spy.calls.append(kw.get("group"))
            spy.views.append(view["id"])
            spy.started.set()
            if spy.gate is not None:
                assert spy.gate.wait(10)
            if spy.fail:
                spy.fail -= 1
                raise RuntimeError("boom")
            return real(svc, view, user, terms, fields, ctx, cctx, **kw)
        monkeypatch.setattr(ViewService, "_build_group", wrapped)


def _write(store):
    """A sync-like RFI write: moves the view generation."""
    rid = next(r.data["id"] for r in store.view_rows(P, None))
    data = store.get_rfi(P, rid).data
    store.upsert_detail_rows(P, [{**data, "title": data["title"] + " (edited)"}])


def _svc(store, prewarm):
    return ViewService(store, P, prewarm=prewarm)


def test_after_a_write_recent_groups_rebuilt_and_next_request_hits(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    spy = BuildSpy(monkeypatch)
    svc.get_view_rows("inc-3", ALICE, group="closed", fields="title")
    svc.get_view_rows("inc-3", ALICE)  # default group
    assert len(spy.calls) == 2
    _write(store)
    assert pw.kick(P) is True
    assert pw.wait_idle(P)
    assert sorted(spy.calls[2:]) == ["closed", "with_nya"]  # rebuilt in the background
    before = len(spy.calls)
    hit = svc.get_view_rows("inc-3", ALICE, group="closed", fields="title")
    svc.get_view_rows("inc-3", BOB)  # another user: same built group, own per-user state
    assert len(spy.calls) == before  # both cache hits
    # nothing changed since: a kick builds nothing
    pw.kick(P)
    assert pw.wait_idle(P)
    assert len(spy.calls) == before
    views_mod.GROUP_CACHE.clear()  # the pre-warmed result is what a cold build gives
    assert _stable(svc.get_view_rows("inc-3", ALICE, group="closed", fields="title")) == \
        _stable(hit)


def test_no_recent_groups_no_thread():
    pw = GroupPrewarmer(debounce=0)
    assert pw.kick(P) is False
    assert pw.threads_started == 0


def test_burst_of_writes_one_prewarm(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    spy = BuildSpy(monkeypatch)
    spy.gate = threading.Event()
    _write(store)
    pw.kick(P)
    assert spy.started.wait(5)
    for _ in range(5):  # more writes while the pre-warm builds
        _write(store)
        pw.kick(P)
    spy.gate.set()
    assert pw.wait_idle(P)
    assert pw.threads_started == 1
    assert pw.passes == 2  # the running pass + one more for the whole burst
    assert len(spy.calls) == 2  # the stale build is superseded by one at the newest gen
    before = len(spy.calls)
    svc.get_view_rows("inc-3", ALICE)
    assert len(spy.calls) == before


class FakeMonotonic:
    """The pre-warmer's debounce clock, moved by the test only: whether kicks coalesce no
    longer depends on how fast the test thread runs (the thread still sleeps in real time,
    then re-reads this clock)."""

    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_debounce_coalesces_kicks_before_the_pass(monkeypatch):
    store = _small_store()
    clock = FakeMonotonic()
    pw = GroupPrewarmer(debounce=0.2, monotonic=clock)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    spy = BuildSpy(monkeypatch)
    _write(store)
    for _ in range(4):  # all within the debounce: the clock has not moved
        pw.kick(P)
    clock.t += 0.2
    assert pw.wait_idle(P)
    assert pw.threads_started == 1 and pw.passes == 1 and len(spy.calls) == 1


def test_prewarm_failure_is_logged_not_raised(monkeypatch, caplog):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    spy = BuildSpy(monkeypatch)
    spy.fail = 2
    _write(store)
    assert pw.kick(P) is True
    assert pw.wait_idle(P)
    assert len(spy.calls) == 2  # one failing group never stops the others
    assert "pre-warm of view inc-3" in caplog.text
    # requests still build normally and the pre-warmer still works
    svc.get_view_rows("inc-3", ALICE)
    _write(store)
    assert pw.kick(P) and pw.wait_idle(P)


def test_deleted_view_dropped_from_recents(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)

    def gone(self, view_id, user):
        raise NotFound()
    monkeypatch.setattr(ViewService, "_own_view", gone)
    _write(store)
    pw.kick(P)
    assert pw.wait_idle(P)
    assert pw.kick(P) is False  # forgotten


def test_request_waits_for_a_build_in_flight(monkeypatch):
    store = _small_store()
    svc = _svc(store, None)
    spy = BuildSpy(monkeypatch)
    spy.gate = threading.Event()
    out = {}
    first = threading.Thread(target=lambda: out.setdefault(
        "a", svc.get_view_rows("inc-3", ALICE)))
    first.start()
    assert spy.started.wait(5)
    second = threading.Thread(target=lambda: out.setdefault(
        "b", svc.get_view_rows("inc-3", BOB)))
    second.start()
    second.join(0.2)
    assert second.is_alive()  # waiting on the first build, not building its own
    spy.gate.set()
    first.join(5)
    second.join(5)
    assert len(spy.calls) == 1
    assert out["a"]["counts"]["items"] == out["b"]["counts"]["items"]


def test_waiter_builds_itself_when_the_build_fails(monkeypatch):
    store = _small_store()
    svc = _svc(store, None)
    spy = BuildSpy(monkeypatch)
    spy.gate = threading.Event()
    spy.fail = 1  # only the first build fails
    errors = []

    def failing():
        try:
            svc.get_view_rows("inc-3", ALICE)
        except RuntimeError as e:
            errors.append(e)
    first = threading.Thread(target=failing)
    first.start()
    assert spy.started.wait(5)
    out = {}
    second = threading.Thread(target=lambda: out.setdefault(
        "b", svc.get_view_rows("inc-3", BOB)))
    second.start()
    second.join(0.2)
    spy.gate.set()
    first.join(5)
    second.join(5)
    assert errors and "b" in out and len(spy.calls) == 2


def test_recents_capped_most_recent_kept():
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, max_keys=2)
    svc = _svc(store, pw)
    for g in ("with_nya", "closed", "all"):
        svc.get_view_rows("inc-3", ALICE, group=g)
    assert [k[2] for k in pw._recent] == ["closed", "all"]


def test_recents_expire():
    store = _small_store()
    t = [0.0]
    pw = GroupPrewarmer(debounce=0, max_age=60, monotonic=lambda: t[0])
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed")  # not the default group: expires
    t[0] = 61
    pw.kick(P)
    assert pw.wait_idle(P)
    assert pw.kick(P) is False


def test_coordinator_calls_hook_after_the_sync(clock):
    env = make(clock)
    free = []

    def hook():
        with env.store.try_sync_lock(P) as lock:  # the run's lock is already released
            free.append(lock is not None)
    coord = RefreshCoordinator(env.store, env.acc, P, now=clock, platform_id=NO_PICK_CHECK,
                               on_finished=hook)
    assert coord.run("incremental") is not None
    assert free == [True]
    boom = RefreshCoordinator(env.store, env.acc, P, now=clock, platform_id=NO_PICK_CHECK,
                              on_finished=lambda: 1 / 0)
    assert boom.run("incremental") is not None  # a failing hook never breaks the sync


@pytest.fixture
def penv(clock, monkeypatch):
    monkeypatch.setenv("VIEW_PREWARM", "1")
    env = conditions(make(clock))
    pw = env.app.state.registry.prewarm
    pw.debounce = pw.write_debounce = 0
    return env, pw


def test_app_sync_run_prewarms_requested_groups(penv, monkeypatch):
    env, pw = penv
    assert env.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).status_code == 200
    spy = BuildSpy(monkeypatch)
    _write(env.store)
    env.coord.on_finished()  # as after a sync run that wrote
    assert pw.wait_idle(P)
    # the entry point (first shared view) and the requested group
    assert spy.calls == ["with_nya", "with_nya"] and sorted(spy.views) == ["inc-1", "inc-3"]
    assert env.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).status_code == 200
    assert len(spy.calls) == 2  # the user's request was a hit


def test_app_write_route_kicks_prewarm(penv, monkeypatch):
    env, pw = penv
    body = env.http.get(f"{BASE}/views/inc-3/rows", headers=ADMIN_AUTH).json()
    row = (body["review"] + body["items"])[0]
    spy = BuildSpy(monkeypatch)
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=ADMIN_AUTH,
                      json={"rfiId": row["id"], "decision": "rejected",
                            "expectedVersion": row["decisionVersion"],
                            "signature": row["signature"]})
    assert r.status_code == 200, r.text
    assert pw.wait_idle(P)
    assert sorted(spy.views) == ["inc-1", "inc-3"]  # the entry point + the requested group
    got = env.http.get(f"{BASE}/views/inc-3/rows", headers=ADMIN_AUTH).json()
    assert len(spy.calls) == 2  # hit
    assert row["id"] in {x["id"] for x in got["rejected"]}
    # a refused write (4xx) and a read-only POST kick nothing
    passes = pw.passes
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=ADMIN_AUTH,
                      json={"rfiId": row["id"], "decision": "bogus"})
    assert r.status_code >= 400
    env.http.post(f"{BASE}/views/inc-3/seen", headers=ADMIN_AUTH,
                  json={"cutoff": "2026-01-01T00:00:00Z"})
    assert pw.wait_idle(P) and pw.passes == passes


def test_prewarm_off_by_env(clock):
    env = make(clock)  # conftest: VIEW_PREWARM=0
    assert env.app.state.registry.prewarm is None


# ====================================================================== review fixes (latency)

class GatedFirst:
    """`_build_group` spy whose FIRST build blocks until `gate` is set; later ones run."""

    def __init__(self, monkeypatch):
        self.calls: list[str | None] = []
        self.gate = threading.Event()
        self.started = threading.Event()
        self.mu = threading.Lock()
        real = ViewService._build_group
        spy = self

        def wrapped(svc, view, user, terms, fields, ctx, cctx, **kw):
            with spy.mu:
                spy.calls.append(kw.get("group"))
                first = len(spy.calls) == 1
            if first:
                spy.started.set()
                assert spy.gate.wait(10)
            return real(svc, view, user, terms, fields, ctx, cctx, **kw)
        monkeypatch.setattr(ViewService, "_build_group", wrapped)


def test_slow_build_one_fallback_waiters_do_not_stampede(monkeypatch):
    """Waiters wait a short request budget for a build in flight; then exactly one of them
    builds it too and the others take that result (no duplicate builds)."""
    monkeypatch.setattr(views_mod, "GROUP_BUILD_WAIT_SECONDS", 0.2)
    store = _small_store()
    svc = _svc(store, None)
    spy = GatedFirst(monkeypatch)
    out = {}
    first = threading.Thread(target=lambda: out.setdefault(
        "a", svc.get_view_rows("inc-3", ALICE)), daemon=True)
    first.start()
    assert spy.started.wait(5)
    waiters = [threading.Thread(target=lambda i=i: out.setdefault(
        i, svc.get_view_rows("inc-3", BOB)), daemon=True) for i in range(4)]
    for t in waiters:
        t.start()
    for t in waiters:
        t.join(5)
    assert not any(t.is_alive() for t in waiters)  # served while the first still hangs
    assert len(spy.calls) == 2  # the hung build + one fallback, never one per waiter
    assert all(out[i]["counts"]["items"] == out[0]["counts"]["items"] for i in range(4))
    spy.gate.set()
    first.join(5)
    assert len(spy.calls) == 2


def test_retired_highlight_source_with_rules_is_noted_and_prewarmed(monkeypatch):
    """Groups that used to be uncacheable (legacy highlights compared with the rules) are
    cached, noted and pre-warmed like any other now that the shadow is gone."""
    from tests.fakes import force_highlight_source

    store = _small_store()
    force_highlight_source(store, P, "legacy")
    store.create_highlight_rule(P, "rfi", name="Open", color="red", by="t", condition={
        "v": 1, "kind": "rfi", "root": {"all": [
            {"field": "status", "op": "in", "values": ["open"]}]}})
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    spy = BuildSpy(monkeypatch)
    _write(store)
    assert pw.kick(P) is True and pw.wait_idle(P)
    assert spy.calls == ["with_nya"]


def test_prewarm_waits_for_request_builds(monkeypatch):
    """A pre-warm never starts a group build while a request build is in progress."""
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)  # noted: with_nya
    _write(store)
    spy = GatedFirst(monkeypatch)
    req = threading.Thread(target=lambda: svc.get_view_rows("inc-3", ALICE, group="closed"),
                           daemon=True)
    req.start()
    assert spy.started.wait(5)
    assert views_mod.FOREGROUND_BUILDS.active == 1
    assert pw.kick(P)
    assert not pw.wait_idle(P, timeout=0.4)  # held back by the request build
    assert spy.calls == ["closed"]
    spy.gate.set()
    req.join(5)
    assert pw.wait_idle(P)
    assert spy.calls == ["closed", "with_nya"]
    assert views_mod.FOREGROUND_BUILDS.active == 0


def test_one_prewarm_build_at_a_time_process_wide(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    spy = BuildSpy(monkeypatch)
    _write(store)
    with views_mod.PREWARM_BUILD_SLOT:  # another project's pre-warm is building
        assert pw.kick(P)
        assert not pw.wait_idle(P, timeout=0.3)
        assert spy.calls == []
    assert pw.wait_idle(P)
    assert spy.calls == ["with_nya"]


def test_prewarm_reads_through_its_own_store_request_store_untouched(monkeypatch):
    from tests.test_views_cache import Counting

    inner = _small_store()
    req_store, warm_store = Counting(inner), Counting(inner)
    pw = GroupPrewarmer(debounce=0)
    svc = ViewService(req_store, P, prewarm=pw,
                      prewarm_store=warm_store)
    svc.get_view_rows("inc-3", ALICE)
    spy = BuildSpy(monkeypatch)
    _write(inner)
    req_store.calls.clear()
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == ["with_nya"]
    assert sum(req_store.calls.values()) == 0 and sum(warm_store.calls.values()) > 0
    svc.get_view_rows("inc-3", ALICE)
    assert spy.calls == ["with_nya"]  # the request hit what the pre-warm cached


def test_write_kicks_debounce_longer_than_sync_kicks(monkeypatch):
    store = _small_store()
    clock = FakeMonotonic()
    pw = GroupPrewarmer(debounce=0, write_debounce=0.5, monotonic=clock)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    _write(store)
    assert pw.kick(P, write=True)
    clock.t += 0.25  # half the write debounce: no pass yet, however long we wait
    assert not pw.wait_idle(P, timeout=0.3) and pw.passes == 0
    clock.t += 0.25
    assert pw.wait_idle(P) and pw.passes == 1
    _write(store)
    assert pw.kick(P)  # a sync kick: due now, no clock move needed
    assert pw.wait_idle(P) and pw.passes == 2


# ====================================================================== entry point

def test_entry_point_prewarmed_with_no_recent_groups(monkeypatch):
    """After a restart or a quiet night nothing was requested: a kick still builds the first
    shared view's default group with its saved columns, and the first request (any user,
    the UI's fields) and the views list (condition context) are warm."""
    from tests.test_views_cache import Counting

    inner = _small_store()
    req_store, warm_store = Counting(inner), Counting(inner)
    pw = GroupPrewarmer(debounce=0)
    svc = ViewService(req_store, P, prewarm=pw,
                      prewarm_store=warm_store)
    assert pw.kick(P) is False  # nothing known about the project yet
    pw.register(svc)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) is True and pw.wait_idle(P)
    assert spy.views == ["inc-3"] and spy.calls == ["with_nya"]
    assert not pw._recent  # an entry point is not a recent group
    req_store.calls.clear()
    fields = "customIdentifier,title,question,receivedByNyaAt,nyaReviewDue,dueDate,respondedByNyaAt,status"  # the view's columns
    svc.get_view_rows("inc-3", ALICE, fields=fields)
    assert len(spy.calls) == 1  # the request was a hit
    svc.condition_context()  # GET /views: the Discipline / Category lists
    assert req_store.calls["rfi_rows_versioned"] == 0
    assert req_store.calls["rfi_versions"] == 0


def test_entry_point_of_a_row_on_a_retired_mode_is_prewarmed(monkeypatch):
    """A project row still on the retired legacy mode is served (and so pre-warmed) as
    conditions mode, never skipped."""
    from tests.fakes import force_conditions_mode
    store = _small_store()
    want = ViewService(store, P).entry_groups()
    force_conditions_mode(store, P, "legacy")
    pw = GroupPrewarmer(debounce=0)
    svc = ViewService(store, P, prewarm=pw)
    assert svc.entry_groups() == want and want
    pw.register(svc)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls


def test_prewarm_skips_project_without_views(monkeypatch):
    """A new project starts in conditions mode with no views: the entry point is empty and a
    kick builds nothing (no error)."""
    from tests.fakes import InMemoryStore
    store = InMemoryStore()
    store.create_project(P, "New", "acc", "a@nya.com")
    pw = GroupPrewarmer(debounce=0)
    svc = ViewService(store, P, prewarm=pw)
    assert store.get_project(P)["conditions_mode"] == "conditions"
    assert svc.entry_groups() == []
    pw.register(svc)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == []


def test_last_requested_default_group_kept_past_max_age(monkeypatch):
    store = _small_store()
    t = [0.0]
    pw = GroupPrewarmer(debounce=0, max_age=60, monotonic=lambda: t[0])
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    svc.get_view_rows("inc-3", ALICE)  # the default group: the landing
    t[0] = 3600  # a quiet night
    spy = BuildSpy(monkeypatch)
    _write(store)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == ["with_nya"]  # "closed" expired, the landing did not
    assert not pw._recent


def test_entry_point_counts_within_the_cap(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, max_keys=2)
    svc = _svc(store, pw)
    pw.register(svc)
    for g in ("closed", "all", "open_other"):
        svc.get_view_rows("inc-3", ALICE, group=g)
    todo = pw._todo(P)
    assert [k[2] for k, _, _ in todo] == ["with_nya", "open_other"]  # entry first


def test_startup_prewarms_every_syncable_project(clock, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("VIEW_PREWARM", "1")
    env = conditions(make(clock))
    spy = BuildSpy(monkeypatch)
    with TestClient(env.app):  # runs the lifespan (startup)
        t = env.app.state.startup_prewarm
        t.join(10)
        assert not t.is_alive()
        assert env.app.state.registry.prewarm.wait_idle(P)
    assert spy.views == ["inc-1"] and spy.calls == ["with_nya"]
    # the UI: the first shared view of the list, asked with its enabled columns in order
    first = env.http.get(f"{BASE}/views?kind=rfi", headers=AUTH).json()["views"][0]
    keys = [c["key"] for c in sorted(first["columns"], key=lambda c: c["order"])
            if c["enabled"]]
    r = env.http.get(f"{BASE}/views/{first['id']}/rows", headers=AUTH,
                     params={"fields": ",".join(keys)} if keys else None)
    assert r.status_code == 200
    assert len(spy.calls) == 1  # the first request of the day was a hit


def test_startup_prewarm_off_by_env(clock, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import _prewarm_at_startup

    env = conditions(make(clock))  # conftest: VIEW_PREWARM=0
    spy = BuildSpy(monkeypatch)
    with TestClient(env.app):
        assert _prewarm_at_startup(env.app) is None
        assert getattr(env.app.state, "startup_prewarm", None) is None
    assert env.app.state.registry.prewarm_all() == 0
    assert spy.calls == []


@pytest.mark.parametrize("path", [
    "views/inc-1/seen", "views/inc-1/seen/undo", "views/refresh", "sync", "conditions/try",
    "conditions/tags/parse", "audit/export",
    # NYA columns and values, the log layout setting (no view input)
    "views/inc-1/internal-values", "views/inc-1/internal-values/dismiss",
    "views/inc-1/internal-values/carry-forward", "views/inc-1/internal-values/carry-forward/undo",
    "internal-columns/hot", "internal-columns/hot/archive",
    "internal-columns/hot/restore", "log-layouts"])
def test_no_prewarm_routes(path):
    from backend.runtime import _NO_PREWARM
    assert _NO_PREWARM.match(path)


@pytest.mark.parametrize("path", [
    "internal-columns", "views/inc-1/internal-columns/copy",
    "views/inc-1/internal-columns/preset", "views/inc-1", "views/inc-1/decisions"])
def test_view_writing_routes_prewarm(path):
    """These write a view (or decide): the pre-warm kick and `forget_generation` run."""
    from backend.runtime import _NO_PREWARM
    assert not _NO_PREWARM.match(path)


@pytest.mark.parametrize("body,kicked", [
    (b'{"name": "Hot", "type": "text", "scope": "project"}', False),
    (b'{"name": "Hot", "type": "text", "scope": "project", "addTo": ["inc-1"]}', True),
    (b'{"name": "Hot", "addTo": null}', False),
    (b'not json', True),  # unreadable: kick (safe side)
])
def test_create_internal_column_kicks_only_with_add_to(monkeypatch, body, kicked):
    """POST /internal-columns writes a view only with `addTo`: only then the kick and
    `forget_generation` run."""
    import asyncio

    from backend import runtime

    forgot, kicks = [], []
    monkeypatch.setattr(runtime, "forget_generation", forgot.append)

    async def app(scope, receive, send):
        got = b""
        while True:
            msg = await receive()
            got += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    chunks = [{"type": "http.request", "body": body[:5], "more_body": True},
              {"type": "http.request", "body": body[5:], "more_body": False}]

    async def receive():
        return chunks.pop(0)

    async def send(_):
        return None

    mw = runtime.PrewarmOnWrite(app, kicks.append)
    scope = {"type": "http", "method": "POST", "path": f"/api/projects/{P}/internal-columns"}
    asyncio.run(mw(scope, receive, send))
    assert (kicks == [P], forgot == [P]) == (kicked, kicked)


def test_seen_undo_does_not_kick_prewarm(monkeypatch):
    """A 200 POST to .../seen/undo neither kicks the pre-warm nor forgets the generation."""
    import asyncio

    from backend import runtime

    kicks: list[str] = []
    forgot: list[str] = []
    monkeypatch.setattr(runtime, "forget_generation", forgot.append)

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        pass

    mw = runtime.PrewarmOnWrite(app, kicks.append)
    for path, kicked in ((f"/api/projects/{P}/views/inc-1/seen/undo", False),
                         (f"/api/projects/{P}/views/inc-1/seen", False),
                         (f"/api/projects/{P}/views/inc-1/decisions", True)):
        asyncio.run(mw({"type": "http", "method": "POST", "path": path}, receive, send))
        assert (kicks == [P]) is kicked and (forgot == [P]) is kicked, path
        kicks.clear()
        forgot.clear()


# ---------------------------------------------------------------- admin portal stats

def test_prewarm_stats_record_pass(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, wall=lambda: 1234.0)
    svc = _svc(store, pw)
    assert pw.stats() == {"enabled": True, "remembered": 0, "landing": {}, "passes": {}}
    svc.get_view_rows("inc-3", ALICE)  # default group: the landing group
    svc.get_view_rows("inc-3", ALICE, group="closed")
    BuildSpy(monkeypatch)
    _write(store)
    assert pw.kick(P) and pw.wait_idle(P)
    st = pw.stats()
    assert st["enabled"] is True and st["remembered"] == 2 and st["landing"] == {P: True}
    rec = st["passes"][P]
    assert rec["at"] == 1234.0 and rec["built"] == 2 and rec["total"] == 2
    assert rec["ms"] >= 0 and rec["restarted"] == 0 and rec["failures"] == 0
    assert rec["lastFailure"] is None and rec["lastFailureAt"] is None
    rec["built"] = 99  # a copy
    assert pw.stats()["passes"][P]["built"] == 2
    assert views_mod.cache_stats(pw)["prewarm"]["passes"][P]["built"] == 2
    assert views_mod.cache_stats(None)["prewarm"] == {"enabled": False}
    assert set(views_mod.cache_stats()) == {"groups", "rowMemos", "health", "rowSnapshots",
                                            "prewarm"}


def test_prewarm_stats_record_failure_class_only(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, wall=lambda: 99.0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    spy = BuildSpy(monkeypatch)
    spy.fail = 1
    _write(store)
    assert pw.kick(P) and pw.wait_idle(P)
    rec = pw.stats()["passes"][P]
    assert rec["failures"] == 1 and rec["lastFailure"] == "RuntimeError"
    assert rec["lastFailureAt"] == 99.0
    assert rec["built"] == 1 and rec["total"] == 2
    assert "boom" not in repr(pw.stats())  # the message is never stored


def test_prewarm_stats_restart_counted(monkeypatch):
    store = _small_store()
    pw = GroupPrewarmer(debounce=0)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    spy = BuildSpy(monkeypatch)
    spy.gate = threading.Event()
    _write(store)
    pw.kick(P)
    assert spy.started.wait(5)
    _write(store)
    pw.kick(P)  # a newer write while the first group builds: the pass restarts
    spy.gate.set()
    assert pw.wait_idle(P)
    rec = pw.stats()["passes"][P]
    assert rec["restarted"] == 1
    assert rec["total"] == 2  # the pass that ran to the end
