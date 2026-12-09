import threading
import time

import pytest

from backend.errors import NotFound
from backend.projects import ProjectRegistry
from tests.fakes import FakeClock, InMemoryStore


class FakeClient:
    def __init__(self, settings, store, project_id, platform_project_id):
        self.project_id = project_id
        self.platform_project_id = platform_project_id


def make(store=None, factory=None):
    store = store or InMemoryStore(FakeClock())
    calls = []

    def default_factory(*a):
        calls.append(a)
        return FakeClient(*a)

    reg = ProjectRegistry(object(), store, InMemoryStore(), client_factory=factory or default_factory)
    return reg, store, calls


def add(store, pid, *, platform="acc-1", status="setup", connected=True, user="u1"):
    store.create_project(pid, pid.upper(), "acc", "t")
    store.update_project(pid, {"status": status}, "t")
    if platform:  # update_project can't set connector settings; the fake exposes the row
        store._projects[pid]["connector_settings"] = {"project_id": platform}
    if connected:
        store.replace_connection(pid, "at", "rt", 3600, user, "N")


def test_get_unknown_raises_not_found():
    reg, _, _ = make()
    with pytest.raises(NotFound):
        reg.get("nope")


def test_get_caches_runtime():
    reg, store, calls = make()
    add(store, "p1")
    a = reg.get("p1")
    assert reg.get("p1") is a
    assert len(calls) == 1
    assert calls[0][2:] == ("p1", "acc-1")
    assert a.project["id"] == "p1" and a.views.project_id == "p1"
    reg.invalidate("p1")
    b = reg.get("p1")
    assert b is not a and len(calls) == 2  # rebuilt with a new client
    assert b.sync is a.sync  # still one coordinator per project
    assert reg.get("p1") is b
    reg.invalidate("nope")  # unknown: no-op


@pytest.fixture
def blocked_sync(monkeypatch):
    """Make coordinator jobs block until released, so a job is genuinely running."""
    gate = threading.Event()
    monkeypatch.setattr("backend.runtime.run_sync", lambda *a, **k: gate.wait(5) and {"status": "ok"})
    yield gate
    gate.set()


def test_get_rebuilds_after_update_idle_swaps_client():
    reg, store, _ = make()
    add(store, "p1")
    old = reg.get("p1")
    store.now.advance(seconds=1)
    store.update_project("p1", {"name": "Renamed"}, "t")
    new = reg.get("p1")
    assert new is not old and new.project["name"] == "Renamed"
    assert new.sync is old.sync
    assert new.client is not old.client and new.sync.client is new.client


def test_get_rebuilds_after_update_keeps_running_coordinator(blocked_sync):
    reg, store, _ = make()
    add(store, "p1")
    old = reg.get("p1")
    job = old.sync.start("incremental")
    assert job is not None and old.sync.is_running()
    store.now.advance(seconds=1)
    store.update_project("p1", {"name": "Again"}, "t")
    new = reg.get("p1")
    assert new is not old and new.sync is old.sync
    assert new.sync.client is old.client  # old client kept while running
    blocked_sync.set()
    job.done.wait(5)
    again = reg.get("p1")
    assert again is new and again.sync.client is again.client  # deferred swap retried


def test_replace_client_if_idle(blocked_sync):
    reg, store, _ = make()
    add(store, "p1")
    co = reg.get("p1").sync
    first = co.client
    assert co.replace_client_if_idle("c2", "p1") is True and co.client == "c2"
    job = co.start("incremental")
    assert co.replace_client_if_idle("c3", "p1") is False and co.client == "c2"
    blocked_sync.set()
    job.done.wait(5)
    assert first is not co.client


def test_syncable_isolates_failures():
    def factory(settings, store, pid, plat):
        if pid == "bad":
            raise RuntimeError("boom")
        return FakeClient(settings, store, pid, plat)

    reg, store, _ = make(factory=factory)
    add(store, "bad")
    add(store, "good")
    assert [r.project["id"] for r in reg.syncable()] == ["good"]


def test_syncable_filters():
    reg, store, _ = make()
    add(store, "good")
    add(store, "archived", status="archived")
    add(store, "noplat", platform=None)
    add(store, "disc")
    store.clear_connection("disc")
    add(store, "nouser", user=None)
    add(store, "active", status="active")
    assert sorted(r.project["id"] for r in reg.syncable()) == ["active", "good"]


def test_concurrent_get_builds_once():
    store = InMemoryStore(FakeClock())
    n = []

    def slow(*a):
        n.append(1)
        time.sleep(0.05)
        return FakeClient(*a)

    reg, _, _ = make(store, slow)
    add(store, "p1")
    out = []
    ts = [threading.Thread(target=lambda: out.append(reg.get("p1"))) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(n) == 1 and all(o is out[0] for o in out)


def test_startup_prewarm_lists_projects_through_the_prewarm_store():
    """Startup must not take request connections: list and identity reads go through the
    pre-warm store, and the listed row is handed to get() (no second project read)."""
    from backend.views import GroupPrewarmer

    store = InMemoryStore(FakeClock())
    add(store, "good")
    calls = []

    class Spy:
        def __getattr__(self, name):
            attr = getattr(store, name)
            if callable(attr):
                def wrapped(*a, **kw):
                    calls.append(name)
                    return attr(*a, **kw)
                return wrapped
            return attr

    pre = Spy()
    reg = ProjectRegistry(object(), store, InMemoryStore(), prewarm_store=pre,
                          client_factory=lambda *a: FakeClient(*a))
    reg.prewarm = GroupPrewarmer(debounce=0)
    request_reads = []
    real_get_project = store.get_project
    store.get_project = lambda pid: request_reads.append(pid) or real_get_project(pid)
    reg.prewarm_all()
    assert "list_projects" in calls and "get_acc_identity" in calls
    # every project read went through the pre-warm store (the spy delegates to the same data),
    # none straight to the request store: the listed row was reused by get()
    assert len(request_reads) == calls.count("get_project")


def test_peek_never_builds():
    from backend.views import GroupPrewarmer
    reg, store, calls = make()
    reg.prewarm = GroupPrewarmer(debounce=0, persist=False)
    add(store, "p1")
    assert reg.peek("p1") is None
    assert reg.peek("nope") is None
    assert reg._runtimes == {} and reg.prewarm._services == {} and calls == []
    rt = reg.get("p1")
    assert reg.peek("p1") is rt
    reg.invalidate("p1")
    assert reg.peek("p1") is rt  # no rebuild on peek, even when stale
    assert len(calls) == 1


def test_kick_prewarm_returns_kick_result():
    from backend.views import GroupPrewarmer
    reg, store, _ = make()
    reg.prewarm = GroupPrewarmer(debounce=0, persist=False)
    add(store, "p1")
    assert reg.kick_prewarm("p1") is False  # nothing registered
    reg.get("p1")
    assert reg.kick_prewarm("p1") is True
    assert reg.prewarm.wait_idle("p1")
    reg.prewarm = None  # VIEW_PREWARM=0
    assert reg.kick_prewarm("p1") is False


def test_syncable_sizes_health_cache_for_projects():
    from backend import views
    reg, store, _ = make()
    old = views.HEALTH_CACHE.max_items
    try:
        for i in range(12):
            add(store, f"p{i}")
        reg.syncable()
        assert views.HEALTH_CACHE.max_items == 24
    finally:
        views.HEALTH_CACHE.max_items = old


# ---------------------------------------------------------------- document kinds (Task 7)

def test_rebuild_keeps_submittal_coordinator(monkeypatch):
    """A rebuild (rename) while a submittal run is held open keeps the one coordinator and
    its old source; once the run ends, the next get() repoints it at the new client."""
    from backend import sync_submittals as ss

    gate, entered = threading.Event(), threading.Event()

    def held_run(*a, **k):
        entered.set()
        gate.wait(5)
        return {"status": "ok", "mode": "incremental", "changed": 0, "error": None}

    monkeypatch.setattr(ss, "run_submittal_sync", held_run)
    store = InMemoryStore(FakeClock())
    reg = ProjectRegistry(object(), store, InMemoryStore(),
                          client_factory=lambda *a: FakeClient(*a),
                          source_factory=lambda client: ("source", client))
    add(store, "p1")
    store.set_item_kinds("p1", ["rfi", "submittal"], "t")
    old = reg.get("p1")
    coord = old.kinds["submittal"].sync
    assert coord.source == ("source", old.client)
    job = coord.start("incremental")
    assert entered.wait(5)
    try:
        store.now.advance(seconds=1)
        store.update_project("p1", {"name": "Renamed"}, "t")
        new = reg.get("p1")
        assert new is not old and new.kinds["submittal"].sync is coord
        assert coord.is_running() and coord.source == ("source", old.client)
        assert new.kinds["submittal"].source == ("source", new.client)  # new per build
    finally:
        gate.set()
    assert job.done.wait(5)
    reg.get("p1")  # the deferred swap
    assert coord.client is new.client and coord.source == ("source", new.client)


def test_disabled_kind_keeps_its_coordinator_out_of_the_runtime():
    store = InMemoryStore(FakeClock())
    reg = ProjectRegistry(object(), store, InMemoryStore(),
                          client_factory=lambda *a: FakeClient(*a),
                          source_factory=lambda client: ("source", client))
    add(store, "p1")
    store.set_item_kinds("p1", ["rfi", "submittal"], "t")
    coord = reg.get("p1").kinds["submittal"].sync
    store.set_item_kinds("p1", ["rfi"], "t")
    assert set(reg.get("p1").kinds) == {"rfi"}
    store.set_item_kinds("p1", ["rfi", "submittal"], "t")
    assert reg.get("p1").kinds["submittal"].sync is coord  # never two per project and kind


def test_syncable_skips_deleted_and_forget_drops_runtime():
    reg, store, _ = make()
    add(store, "good")
    add(store, "gone")
    assert sorted(r.project["id"] for r in reg.syncable()) == ["gone", "good"]
    store.delete_project("gone", "t")
    reg.forget("gone")
    assert [r.project["id"] for r in reg.syncable()] == ["good"]
    assert reg.peek("gone") is None
    with pytest.raises(NotFound):
        reg.get("gone")
    reg.forget("never-built")  # no runtime: nothing to drop, never raises


def test_syncable_forgets_runtimes_of_projects_deleted_elsewhere():
    # another instance deleted it: this registry never saw the DELETE route
    store = InMemoryStore(FakeClock())
    reg = ProjectRegistry(object(), store, InMemoryStore(),
                          client_factory=lambda *a: FakeClient(*a),
                          source_factory=lambda client: ("source", client))
    add(store, "good")
    add(store, "gone")
    store.set_item_kinds("gone", ["rfi", "submittal"], "t")
    assert reg.get("gone").kinds["submittal"].sync is not None
    assert ("gone", "submittal") in reg._kind_coords
    store.delete_project("gone", "t")
    assert [r.project["id"] for r in reg.syncable()] == ["good"]
    assert reg.peek("gone") is None
    assert not any(k[0] == "gone" for k in reg._kind_coords)
    assert reg.peek("good") is not None


def test_forget_drops_the_kind_coordinators():
    store = InMemoryStore(FakeClock())
    reg = ProjectRegistry(object(), store, InMemoryStore(),
                          client_factory=lambda *a: FakeClient(*a),
                          source_factory=lambda client: ("source", client))
    add(store, "p1")
    store.set_item_kinds("p1", ["rfi", "submittal"], "t")
    reg.get("p1")
    reg.forget("p1")
    assert reg._kind_coords == {} and reg.peek("p1") is None
