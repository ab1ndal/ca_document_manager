"""View pre-warm across a restart: the recently requested groups are kept in the project's
config (never a view input), so the first pass of a new process rebuilds what people used
before it, not only the entry point."""
from __future__ import annotations

import threading

import pytest

from backend import views as views_mod
from backend.store import PREWARM_RECENT_KEY
from backend.views import GroupPrewarmer, ViewService
from tests.test_views_cache import _small_store
from tests.test_views_conditions import ALICE, P
from tests.test_views_prewarm import BuildSpy


@pytest.fixture(autouse=True)
def _fresh_cache():
    views_mod.GROUP_CACHE.clear()
    yield
    views_mod.GROUP_CACHE.clear()


class Wall:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _svc(store, pw):
    return ViewService(store, P, prewarm=pw)


def _restart(store, **kw):
    """A new process: empty group cache, a new pre-warmer and service on the same database."""
    views_mod.GROUP_CACHE.clear()
    pw = GroupPrewarmer(debounce=0, **kw)
    svc = _svc(store, pw)
    pw.register(svc)  # what the registry does when it builds the project's runtime
    return pw, svc


def test_requested_groups_survive_a_restart(monkeypatch):
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed", fields="title")
    svc.get_view_rows("inc-3", ALICE, group="all")
    assert pw.wait_saved(P)
    saved = store.get_config(P, PREWARM_RECENT_KEY)
    assert [g["group"] for g in saved["groups"]] == ["closed", "all"]

    wall.t += 600  # deployed ten minutes later
    pw2, svc2 = _restart(store, wall=wall)
    spy = BuildSpy(monkeypatch)
    assert pw2.kick(P) and pw2.wait_idle(P)
    # the entry point first, then the restored groups, most recent first
    assert spy.calls == ["with_nya", "all", "closed"]
    before = len(spy.calls)
    svc2.get_view_rows("inc-3", ALICE, group="closed", fields="title")
    assert len(spy.calls) == before  # the first request after the restart is a hit


def test_stored_groups_expire_by_their_stored_time_landing_kept(monkeypatch):
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall, max_age=3600)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, fields="title")  # a default group: the landing
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert pw.wait_saved(P)

    wall.t += 4 * 3600  # restarted after a quiet night
    pw2, _ = _restart(store, wall=wall, max_age=3600)
    spy = BuildSpy(monkeypatch)
    assert pw2.kick(P) and pw2.wait_idle(P)
    assert "closed" not in spy.calls  # too old
    assert P in pw2._landing  # the landing group is kept past max_age
    assert pw2._landing[P][1].fields == ["title"] and "with_nya" in spy.calls
    assert not pw2._recent


def test_memory_newer_than_stored_wins_and_order_kept(monkeypatch):
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert pw.wait_saved(P)
    wall.t += 60
    pw2, svc2 = _restart(store, wall=wall)
    svc2.get_view_rows("inc-3", ALICE, group="all")  # requested in the new process first
    assert pw2.wait_saved(P)
    groups = [g["group"] for g in store.get_config(P, PREWARM_RECENT_KEY)["groups"]]
    assert groups == ["closed", "all"]  # the restored one kept, behind the newer request


def test_saving_never_moves_the_view_generation():
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall)
    svc = _svc(store, pw)
    gen = store.view_generation(P)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert pw.wait_saved(P)
    assert store.get_config(P, PREWARM_RECENT_KEY)
    assert store.view_generation(P) == gen


def test_unchanged_list_writes_the_same_value():
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert pw.wait_saved(P)
    first = store.get_config(P, PREWARM_RECENT_KEY)
    wall.t += 20  # same minute as stored (times in whole minutes)
    assert pw.kick(P) and pw.wait_idle(P) and pw.wait_saved(P)
    assert store.get_config(P, PREWARM_RECENT_KEY) == first


@pytest.mark.parametrize("value", [
    "junk", {"v": 1}, {"v": 1, "groups": "x"},
    {"v": 1, "groups": [{"view": 3}, {"view": "inc-3", "group": "nope", "at": 1},
                        {"view": "inc-3", "group": "closed", "at": "yesterday"},
                        {"view": "inc-3", "group": "closed", "at": 1, "fields": [1]}]},
])
def test_damaged_stored_value_ignored(monkeypatch, value):
    store = _small_store()
    store.set_config(P, PREWARM_RECENT_KEY, value)
    pw, _ = _restart(store)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == ["with_nya"]  # the entry point only; nothing raised


def test_unreadable_store_never_overwrites(monkeypatch, caplog):
    store = _small_store()
    store.set_config(P, PREWARM_RECENT_KEY, {"v": 1, "groups": [
        {"view": "inc-3", "group": "closed", "fields": None, "at": 1}]})
    pw, svc = _restart(store)

    real = store.get_config

    def broken(pid, key):
        if key == PREWARM_RECENT_KEY:
            raise RuntimeError("db down")
        return real(pid, key)
    monkeypatch.setattr(store, "get_config", broken)
    svc.get_view_rows("inc-3", ALICE, group="all")
    assert pw.wait_saved(P)
    monkeypatch.undo()
    assert store.get_config(P, PREWARM_RECENT_KEY)["groups"][0]["group"] == "closed"
    assert "recents not read" in caplog.text


def test_persist_off_writes_nothing():
    store = _small_store()
    pw = GroupPrewarmer(debounce=0, persist=False)
    svc = _svc(store, pw)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert pw.wait_saved(P)
    assert pw.kick(P) and pw.wait_idle(P)
    assert store.get_config(P, PREWARM_RECENT_KEY) is None


def test_overflowing_stored_time_skips_only_that_record(monkeypatch):
    store = _small_store()
    wall = Wall()
    store.set_config(P, PREWARM_RECENT_KEY, {"v": 1, "groups": [
        {"view": "inc-3", "group": "all", "fields": None, "at": 10 ** 400},
        {"view": "inc-3", "group": "closed", "fields": None, "at": wall.t - 60}]})
    pw, _ = _restart(store, wall=wall)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == ["with_nya", "closed"]


def test_a_pass_during_a_slow_restore_waits_for_its_merge(monkeypatch):
    """A save thread restoring (slow read) while the startup pass starts: the pass must see
    the stored groups, never an empty half-restored state."""
    store = _small_store()
    wall = Wall()
    store.set_config(P, PREWARM_RECENT_KEY, {"v": 1, "groups": [
        {"view": "inc-3", "group": "closed", "fields": None, "at": wall.t - 60}]})
    pw, svc = _restart(store, wall=wall)
    real = store.get_config
    gate, reading = threading.Event(), threading.Event()

    def slow(pid, key):
        if key == PREWARM_RECENT_KEY:
            reading.set()
            assert gate.wait(10)
        return real(pid, key)
    monkeypatch.setattr(store, "get_config", slow)
    saver = threading.Thread(target=pw._restore, args=(P, svc))
    saver.start()
    assert reading.wait(5)
    out = {}
    passer = threading.Thread(target=lambda: out.setdefault("todo", pw._todo(P)))
    passer.start()
    passer.join(0.2)
    assert passer.is_alive()  # waits for the restore in flight
    gate.set()
    saver.join(5)
    passer.join(5)
    assert "closed" in [k[2] for k, _, _ in out["todo"]]


def test_writes_are_serialised_no_group_lost(monkeypatch):
    """A write in flight while another group is requested: the newer list is written after
    it (one writer per project), so the stored list ends with both groups."""
    store = _small_store()
    wall = Wall()
    pw = GroupPrewarmer(debounce=0, wall=wall)
    svc = _svc(store, pw)
    real = store.set_config
    gate, writing = threading.Event(), threading.Event()
    first = [True]

    def slow(pid, key, value):
        if key == PREWARM_RECENT_KEY and first[0]:
            first[0] = False
            writing.set()
            assert gate.wait(10)
        return real(pid, key, value)
    monkeypatch.setattr(store, "set_config", slow)
    svc.get_view_rows("inc-3", ALICE, group="closed")
    assert writing.wait(5)
    svc.get_view_rows("inc-3", ALICE, group="all")  # while the first write is blocked
    assert pw.kick(P) and pw.wait_idle(P)  # a pass ends meanwhile: goes through the writer
    gate.set()
    assert pw.wait_saved(P)
    groups = [g["group"] for g in store.get_config(P, PREWARM_RECENT_KEY)["groups"]]
    assert sorted(groups) == ["all", "closed"]


def test_prewarm_records_from_previous_version_still_parse(monkeypatch):
    """Records stored by the version before the legacy mode and the highlight shadow were
    retired (with `"shadow": true` and every key it wrote) still parse (the shadow field is
    ignored) and are rebuilt after the restart."""
    rec = {"view": "inc-3", "group": "closed", "fields": ["title", "status"], "admin": False,
           "upn": "", "savedQuery": True, "shadow": True, "at": 1_800_000_000 - 60,
           "landing": False}
    parsed = views_mod._parse_record(rec)
    assert parsed is not None
    assert parsed[0:3] == ("inc-3", "closed", ["title", "status"]) and parsed[4] is True
    assert parsed[5] == 1_800_000_000 - 60 and len(parsed) == 7
    store = _small_store()
    wall = Wall()
    store.set_config(P, PREWARM_RECENT_KEY, {"v": 1, "groups": [
        {**rec, "fields": None, "at": wall.t - 60}]})
    pw, _ = _restart(store, wall=wall)
    spy = BuildSpy(monkeypatch)
    assert pw.kick(P) and pw.wait_idle(P)
    assert spy.calls == ["with_nya", "closed"]
