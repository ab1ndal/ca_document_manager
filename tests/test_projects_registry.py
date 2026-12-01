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
    assert reg.get("p1") is not a


def test_get_rebuilds_after_update_keeps_running_coordinator():
    reg, store, calls = make()
    add(store, "p1")
    old = reg.get("p1")
    store.now.advance(seconds=1)
    store.update_project("p1", {"name": "Renamed"}, "t")
    idle = reg.get("p1")
    assert idle is not old and idle.project["name"] == "Renamed"
    assert idle.client is not old.client
    assert idle.sync.client is idle.client  # idle coordinator is repointed at the new client

    gate = threading.Event()
    idle.sync._job = type("J", (), {"done": gate})()  # a running job
    assert idle.sync.is_running()
    store.now.advance(seconds=1)
    store.update_project("p1", {"name": "Again"}, "t")
    new = reg.get("p1")
    assert new is not idle and new.project["name"] == "Again"
    assert new.sync is idle.sync
    assert new.sync.client is idle.client  # untouched while running
    idle.sync._job = None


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
