"""`backend.sync_core`: kind-aware sync helpers (lock, run record, batch loop) for non-RFI
kinds, plus the per-kind sync lock and the platform-project rules of the stores (Task 4).
The RFI sync (`backend.sync`) is untouched: these helpers are only called by submittal code."""
from __future__ import annotations

import dataclasses
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest

from backend import sync_core
from tests import fixtures as fx

P = "core-1"
HUB, PLAT_A, PLAT_B = "b.hub-1", "plat-a", "plat-b"
BY = "admin@nya.com"


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


@pytest.fixture
def second_pg_store(pg_store, clock):
    """Another PostgresStore on its own pool against PG_TEST_DB (another session)."""
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    settings = dataclasses.replace(Settings.from_env(require_entra=False),
                                   pg_db=os.environ["PG_TEST_DB"])
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        yield PostgresStore(pool, now=clock, box=SecretBox.from_settings(settings))
    finally:
        pool.close()


def _syncable(store, pid=P, platform=PLAT_A):
    store.create_project(pid, "Core", "acc", BY)
    store.set_platform_project(pid, HUB, platform, "Plat", "US", BY)
    store.replace_connection(pid, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    return pid


def _sub(sid):
    from backend.store import SubmittalUpsert

    updated = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
    data = {"id": sid, "number": None, "numberSort": None, "title": "Doors",
            "state": "in_review", "revision": 0, "specSection": "081113", "package": None,
            "updatedAt": updated.isoformat(), "source": {"name": "acc", "raw": {"id": sid}}}
    return SubmittalUpsert(
        id=sid, data=data, number=None, number_sort=None, title="Doors", state="in_review",
        revision=0, spec_section="081113", package=None, due_date=None,
        required_on_site_date=None, source_updated_at=updated, parties=[], in_scope=True,
        took_part=False, view_group=2, seen_by=[])


# ====================================================================== locks

def test_locks_are_per_kind(store):
    """At most two locks held at once (the Postgres test pool has two connections)."""
    _syncable(store)
    with store.try_sync_lock(P) as rfi:
        assert rfi is not None
        with store.try_sync_lock(P, kind="submittal") as sub:
            assert sub is not None  # the RFI lock never blocks the submittal one
    with store.try_sync_lock(P, kind="submittal") as sub:
        assert sub is not None
        with store.try_sync_lock(P, kind="submittal") as again:
            assert again is None  # a second submittal lock is refused
    with store.try_sync_lock(P, kind="submittal") as sub:  # released
        assert sub is not None
        with store.try_sync_lock(P) as rfi:  # the submittal lock never blocks the RFI one
            assert rfi is not None
    with store.try_sync_lock(P, kind="rfi") as rfi:  # kind="rfi" is today's lock
        assert rfi is not None
        with store.try_sync_lock(P) as other:
            assert other is None
    with pytest.raises(ValueError):
        with store.try_sync_lock(P, kind="nope"):
            pass


def test_fake_lock_keeps_rfi_alias(memory_store):
    """Existing tests read `sync_locks_held[pid]` for the RFI lock: kept as an alias."""
    with memory_store.try_sync_lock(P) as rfi:
        assert memory_store.sync_locks_held[P] is rfi
        assert memory_store.sync_locks_held[(P, "rfi")] is rfi
        with memory_store.try_sync_lock(P, kind="submittal") as sub:
            assert memory_store.sync_locks_held[(P, "submittal")] is sub
            assert memory_store.sync_locks_held[P] is rfi
    assert P not in memory_store.sync_locks_held
    with memory_store.try_sync_lock(P, kind="submittal"):
        assert P not in memory_store.sync_locks_held  # the alias is the RFI lock only
    assert memory_store.sync_locks_held == {}


@pytest.mark.db
def test_pg_locks_are_per_kind_across_sessions(pg_store, second_pg_store):
    with pg_store.try_sync_lock(P) as rfi:
        assert rfi is not None
        with second_pg_store.try_sync_lock(P, kind="submittal") as sub:
            assert sub is not None and sub.alive()
            with pg_store.try_sync_lock(P, kind="submittal") as again:
                assert again is None
        with second_pg_store.try_sync_lock(P) as other:
            assert other is None


def test_lock_classes_distinct():
    from backend import pg_store

    classes = {name: value for name, value in vars(pg_store).items()
               if name.endswith("_LOCK_CLASS")}
    assert len(set(classes.values())) == len(classes), classes
    assert pg_store.SYNC_LOCK_CLASS == 1
    assert pg_store.INITIALS_LOCK_CLASS == 3
    assert pg_store.SUBMITTAL_SYNC_LOCK_CLASS == 4


@pytest.mark.db
def test_submittal_lock_does_not_block_initials(pg_store):
    _syncable(pg_store)
    pg_store.upsert_member(P, "staff@nya.com", "staff", BY, name="Sam Staff", create_firm_person=True)
    done = threading.Event()
    errors: list[BaseException] = []

    def change():
        try:
            pg_store.set_member_initials(P, "staff@nya.com", "QQ", BY)
        except BaseException as e:  # noqa: BLE001 - reported by the assert below
            errors.append(e)
        finally:
            done.set()

    with pg_store.try_sync_lock(P, kind="submittal") as held:
        assert held is not None
        t = threading.Thread(target=change)
        t.start()
        finished = done.wait(10)
    t.join(10)  # the lock is released above, so a blocked change finishes now
    assert finished, "initials change waited for the submittal sync lock"
    assert errors == []
    assert {m["email"]: m["initials"] for m in pg_store.list_members(P)}["staff@nya.com"] == "QQ"


# ====================================================================== platform project

def _repick(store):
    return store.set_platform_project(P, HUB, PLAT_B, "Plat B", "US", BY)


def test_platform_repick_refused_while_submittal_lock_held(store):
    _syncable(store)
    with store.try_sync_lock(P, kind="submittal") as held:
        assert held is not None
        with pytest.raises(ValueError, match="^platform_project_locked$"):
            _repick(store)
    assert _repick(store)["connector_settings"]["project_id"] == PLAT_B


@pytest.mark.parametrize("data", ["submittals", "submittal_sync_state"])
def test_platform_repick_refused_by_submittals(store, clock, data):
    _syncable(store)
    if data == "submittals":
        store.upsert_submittals(P, [_sub("s-1")], now=clock())
    else:
        store.start_sync(P, "full", item_kind="submittal")
    before = store.get_project(P)
    with pytest.raises(ValueError, match="^platform_project_locked$"):
        _repick(store)
    assert store.get_project(P) == before
    # the same platform project may still be renamed
    p = store.set_platform_project(P, HUB, PLAT_A, "Plat A2", "US", BY)
    assert p["connector_settings"]["name"] == "Plat A2"


def test_platform_repick_clears_submittal_lookups_and_kind_state(store, clock):
    _syncable(store)
    _syncable(store, "other-2")
    for pid in (P, "other-2"):
        store.set_submittal_lookups(pid, {"responses": {"r1": "Approved"}}, now=clock())
        store.set_kind_state(pid, "submittal", scope_hash="h1", company_role_known=True)
        store.put_settings_doc(pid, "nya_parties:submittal", [["company", "c1"]], 0, BY)
        store.put_settings_doc(pid, "tag_sets:submittal", {"sets": []}, 0, BY)
    _repick(store)
    assert store.get_submittal_lookups(P) == {}
    state = store.get_kind_state(P, "submittal")
    assert state["scope_hash"] is None and not state["company_role_known"]
    assert store.get_settings_doc(P, "nya_parties:submittal")["value"] is None
    # project settings of the kind that name no platform ids are kept
    assert store.get_settings_doc(P, "tag_sets:submittal")["value"] == {"sets": []}
    # other projects untouched
    assert store.get_submittal_lookups("other-2") != {}
    assert store.get_kind_state("other-2", "submittal")["scope_hash"] == "h1"
    assert store.get_settings_doc("other-2", "nya_parties:submittal")["value"] == [
        ["company", "c1"]]


# ====================================================================== lock helpers

def test_acquire_sync_lock_per_kind_waits_then_gives_up(memory_store):
    sleeps: list[float] = []
    with memory_store.try_sync_lock(P, kind="submittal"):
        # the RFI lock is free: no wait
        cm, held = sync_core.acquire_sync_lock(memory_store, P, sleeps.append, 30, 10)
        assert held is not None and sleeps == []
        cm.__exit__(None, None, None)
        cm, held = sync_core.acquire_sync_lock(memory_store, P, sleeps.append, 30, 10,
                                               kind="submittal")
        assert (cm, held) == (None, None)
        assert sleeps == [10, 10, 10]
    with sync_core.waiting_sync_lock(memory_store, P, sleeps.append, 30, 10,
                                     kind="submittal") as held:
        assert held is not None
        assert (P, "submittal") in memory_store.sync_locks_held
        assert P not in memory_store.sync_locks_held
    assert memory_store.sync_locks_held == {}


def test_rfi_lock_helper_calls_todays_store_signature():
    """For RFIs the helper calls `try_sync_lock(pid, timeout=...)` exactly as today (RFI test
    doubles keep today's signature and must pass unedited)."""
    calls: list[tuple] = []

    class Old:
        @contextmanager
        def try_sync_lock(self, project_id, *, timeout=None):
            calls.append((project_id, timeout))
            yield object()

    with sync_core.waiting_sync_lock(Old(), P, lambda s: None, 1, 1,
                                     checkout_timeout=2.0) as held:
        assert held is not None
    assert calls == [(P, 2.0)]


# ====================================================================== run bookkeeping

class _Lock:
    def __init__(self):
        self.ok = True

    def alive(self):
        return self.ok


def test_run_bookkeeping_per_kind(store, clock):
    _syncable(store)
    rfi = sync_core.RunRecord(store, P, "full", item_kind="rfi", trigger="test")
    sub = sync_core.RunRecord(store, P, "full", item_kind="submittal", trigger="test")
    rfi_id = rfi.begin()
    sub_id = sub.begin()
    assert rfi_id is not None and sub_id is not None and rfi_id != sub_id
    lock = _Lock()
    rfi.guard(lock, lambda: 1, 1)
    sub.guard(lock, lambda: 1, 1)
    watermark = clock()
    r1 = rfi.finish("ok", {"changed": 2, "searched": 5}, [], None, watermark, {"total": 1})
    r2 = sub.finish("ok", {"changed": 1}, [], None, watermark, {"total": 2})
    assert (r1["status"], r1["mode"], r1["runId"], r1["changed"]) == ("ok", "full", rfi_id, 2)
    assert (r2["status"], r2["runId"], r2["changed"]) == ("ok", sub_id, 1)
    runs = {r["id"]: r for r in store.list_sync_runs([P], None, 50, None, item_kind=None)}
    assert runs[rfi_id]["status"] == "ok" and runs[rfi_id]["item_kind"] == "rfi"
    assert runs[sub_id]["status"] == "ok" and runs[sub_id]["item_kind"] == "submittal"
    assert [r["id"] for r in store.list_sync_runs([P], None, 50, None)] == [rfi_id]
    assert [r["id"] for r in store.list_sync_runs([P], None, 50, None,
                                                  item_kind="submittal")] == [sub_id]
    # each kind's state holds only its own run; a verified full restarts the incremental too
    for kind, counts in (("rfi", {"changed": 2, "searched": 5}), ("submittal", {"changed": 1})):
        full = store.get_sync_state(P, "full", item_kind=kind)
        assert full["status"] == "ok" and full["counts"] == counts
        assert full["last_success_at"] is not None
        inc = store.get_sync_state(P, "incremental", item_kind=kind)
        assert inc["watermark"] == watermark


def test_run_bookkeeping_same_kind_interrupts_only_its_kind(store):
    _syncable(store)
    sub_old = sync_core.RunRecord(store, P, "incremental", item_kind="submittal").begin()
    rfi_id = sync_core.RunRecord(store, P, "incremental", item_kind="rfi").begin()
    sub_new = sync_core.RunRecord(store, P, "incremental", item_kind="submittal").begin()
    runs = {r["id"]: r for r in store.list_sync_runs([P], None, 50, None, item_kind=None)}
    assert runs[sub_old]["status"] == "interrupted"
    assert runs[rfi_id]["status"] == "running" and runs[sub_new]["status"] == "running"


def test_run_record_error_and_incremental_watermark(store, clock):
    _syncable(store)
    run = sync_core.RunRecord(store, P, "incremental", item_kind="submittal")
    run.begin()
    out = run.finish("error", {"searched": 1}, ["w1"], "detail_failing", None, {})
    assert (out["status"], out["error"], out["warnings"]) == ("error", "detail_failing", ["w1"])
    st = store.get_sync_state(P, "incremental", item_kind="submittal")
    assert st["status"] == "error" and st["last_success_at"] is None
    assert store.get_sync_state(P, "full", item_kind="submittal") is None
    assert store.get_sync_state(P, "incremental") is None  # the RFI state is untouched


def test_run_record_guard_fences(store):
    _syncable(store)
    run = sync_core.RunRecord(store, P, "full", item_kind="submittal")
    run.begin()
    lock = _Lock()
    run.guard(lock, lambda: 7, 7)
    assert store.get_sync_state(P, "full", item_kind="submittal")["heartbeat_at"] is not None
    with pytest.raises(sync_core.Fenced):
        run.guard(lock, lambda: 8, 7)  # connection changed
    lock.ok = False
    with pytest.raises(sync_core.Fenced):
        run.guard(lock, lambda: 7, 7)  # lock lost


def test_run_record_history_write_failure_never_fails_the_run(memory_store, monkeypatch):
    _syncable(memory_store)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(memory_store, "begin_sync_run", boom)
    run = sync_core.RunRecord(memory_store, P, "full", item_kind="submittal")
    assert run.begin() is None
    assert run.finish("ok", {}, [], None, None, {})["runId"] is None


def test_record_run_extras_per_kind(store, clock):
    _syncable(store)
    sub = sync_core.RunRecord(store, P, "full", item_kind="submittal")
    sub.begin()
    out = sub.finish("ok", {}, [], None, clock(), {})
    seen: list[tuple] = []
    real = store.prune_sync_runs

    def spy(project_id, now, *, item_kind="rfi"):
        seen.append((project_id, item_kind))
        return real(project_id, now, item_kind=item_kind)

    store.prune_sync_runs = spy
    try:
        sync_core.record_run_extras(store, P, out, {"items": 3, "detail": 2},
                                    item_kind="submittal")
    finally:
        del store.prune_sync_runs
    assert seen == [(P, "submittal")]
    run = next(r for r in store.list_sync_runs([P], None, 5, None, item_kind="submittal"))
    assert run["acc_calls"] == 5
    # no run row: nothing written
    sync_core.record_run_extras(store, P, {"runId": None, "mode": "full", "status": "ok"},
                                {"items": 1}, item_kind="submittal")


def test_reused_rfi_helpers_are_the_sync_ones():
    from backend import sync

    assert sync_core.Fenced is sync.Fenced
    assert sync_core._utcnow is sync._utcnow
    assert sync_core.result is sync._result


# ====================================================================== pick + kind

def test_pick_still_valid_disabled_kind(store):
    _syncable(store)
    assert sync_core.pick_still_valid(store, P, PLAT_A) is True
    assert sync_core.pick_still_valid(store, P, PLAT_A, kind="rfi") is True
    assert sync_core.pick_still_valid(store, P, PLAT_A, kind="submittal") is False
    store.set_item_kinds(P, ["rfi", "submittal"], BY)
    assert sync_core.pick_still_valid(store, P, PLAT_A, kind="submittal") is True
    assert sync_core.pick_still_valid(store, P, f"b.{PLAT_A}", kind="submittal") is True
    assert sync_core.pick_still_valid(store, P, PLAT_B, kind="submittal") is False
    store.set_item_kinds(P, ["rfi"], BY)  # disabled mid-run
    assert sync_core.pick_still_valid(store, P, PLAT_A, kind="submittal") is False
    assert sync_core.pick_still_valid(store, P, PLAT_A) is True  # the RFI answer is unchanged
    assert sync_core.pick_still_valid(store, "missing-9", PLAT_A, kind="submittal") is False
    with pytest.raises(ValueError):
        sync_core.pick_still_valid(store, P, PLAT_A, kind="nope")


def test_pick_still_valid_rfi_matches_sync(store):
    from backend import sync

    _syncable(store)
    for plat in (PLAT_A, PLAT_B, f"b.{PLAT_A}"):
        assert sync_core.pick_still_valid(store, P, plat) == sync._pick_still_valid(
            store, P, plat)


# ====================================================================== batch loop

class _Busy:
    @contextmanager
    def __call__(self):
        yield None


@contextmanager
def _free():
    yield object()


def _queue(n):
    return [f"s-{i}" for i in range(n)]


def test_batch_loop_yields_between_batches():
    left = _queue(7)
    sleeps: list[float] = []
    seen: list[list[str]] = []

    def run_batch(ids):
        seen.append(list(ids))
        for i in ids:
            left.remove(i)
        return {"counts": {"read": len(ids)}}

    out = sync_core.batch_loop(lambda: list(left), run_batch, batch=3, yield_seconds=90,
                               lock_factory=_free, sleep=sleeps.append)
    assert seen == [["s-0", "s-1", "s-2"], ["s-3", "s-4", "s-5"], ["s-6"]]
    assert sleeps == [90, 90]
    assert out == {"status": "ok", "batches": 3, "counts": {"read": 7}, "warnings": [],
                   "error": None, "pending": 0}


def test_batch_loop_tries_each_item_once_and_reports_pending():
    left = _queue(4)
    sleeps: list[float] = []

    def run_batch(ids):  # s-1 always fails: stays due
        for i in ids:
            if i != "s-1":
                left.remove(i)
        return {"counts": {"read": len(ids) - ("s-1" in ids), "failed": int("s-1" in ids)},
                "warnings": ["s-1 failed"] if "s-1" in ids else []}

    out = sync_core.batch_loop(lambda: list(left), run_batch, batch=2, yield_seconds=5,
                               lock_factory=_free, sleep=sleeps.append)
    assert out["status"] == "incomplete" and out["pending"] == 1
    assert out["batches"] == 2 and out["counts"] == {"read": 3, "failed": 1}
    assert out["warnings"] == ["s-1 failed"] and sleeps == [5]


def test_batch_loop_lock_busy_stop_and_skip():
    out = sync_core.batch_loop(lambda: _queue(3), lambda ids: {}, batch=2, yield_seconds=1,
                               lock_factory=_Busy(), sleep=lambda s: None)
    assert (out["status"], out["error"], out["batches"], out["pending"]) == (
        "incomplete", "locked", 0, 3)

    left = _queue(6)

    def failing(ids):
        for i in ids:
            left.remove(i)
        return {"status": "error", "error": "detail_failing"}

    out = sync_core.batch_loop(lambda: list(left), failing, batch=2, yield_seconds=1,
                               lock_factory=_free, sleep=lambda s: None)
    assert (out["status"], out["error"], out["batches"]) == ("error", "detail_failing", 1)

    out = sync_core.batch_loop(lambda: _queue(3), lambda ids: {"status": "skipped",
                                                                "error": "kind_disabled"},
                               batch=2, yield_seconds=1, lock_factory=_free,
                               sleep=lambda s: None)
    assert (out["status"], out["error"], out["batches"]) == ("skipped", "kind_disabled", 1)


def test_batch_loop_nothing_due_and_cap():
    out = sync_core.batch_loop(lambda: [], lambda ids: pytest.fail("no batch"), batch=5,
                               yield_seconds=1, lock_factory=_free, sleep=lambda s: None)
    assert out == {"status": "ok", "batches": 0, "counts": {}, "warnings": [], "error": None,
                   "pending": 0}
    ids = iter(range(10 ** 6))
    out = sync_core.batch_loop(lambda: [f"n-{next(ids)}"], lambda b: {}, batch=1,
                               yield_seconds=0, lock_factory=_free, sleep=lambda s: None,
                               max_batches=4)
    assert out["batches"] == 4 and out["status"] == "incomplete"
    with pytest.raises(ValueError):
        sync_core.batch_loop(lambda: [], lambda b: {}, batch=0, yield_seconds=1,
                             lock_factory=_free, sleep=lambda s: None)
