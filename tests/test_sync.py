"""Task 6: sync job (FakeAcc + InMemoryStore only; never live ACC or a real database)."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import timedelta

import pytest

from backend import sync
from backend.conditions import project as cp
from backend.conditions.model import CONDITION_VERSION, CompileError
from backend.errors import AccAuthExpired, AccError
from backend.rfi_columns import parse_ts
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import FakeAcc, InMemoryLock, InMemoryStore, force_conditions_mode

PID = fx.PROJECT_ID
CLOSED_RANGE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\.\.9999-12-31T23:59:59Z$")


# ---------------------------------------------------------------- helpers

def make_env(clock, rfis=()):
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")  # catalog rows need the project
    store.replace_connection(PID, "access", "refresh", 3600, fx.NYA_USER_ID, "NYA")
    acc = FakeAcc(rfis, types=fx.RFI_TYPES, now=clock)
    return store, acc


def other(**kw):
    return fx.make_rfi(assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}], **kw)


def sync_(acc, store, mode, clock, **kw):
    kw.setdefault("expect_platform", NO_PICK_CHECK)
    return run_sync(acc, store, PID, mode, now=clock, **kw)


def searches(acc):
    return [arg for name, arg in acc.calls if name == "search_rfis"]


def window_searches(acc):
    return [b for b in searches(acc) if "updatedAt" in (b.get("filter") or {})
            and "fields" not in b]  # the customAttributes pass is not a window pass


def detail_ids(acc):
    return [arg for name, arg in acc.calls if name == "rfi_detail"]


class WrappedAcc:
    """Delegates to a FakeAcc; tests override individual methods to inject faults."""

    def __init__(self, inner: FakeAcc):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def search_rfis(self, body):
        return self.inner.search_rfis(body)

    def rfi_detail(self, rfi_id):
        return self.inner.rfi_detail(rfi_id)

    def rfi_types(self):
        return self.inner.rfi_types()

    def credentials_version(self):
        return self.inner.credentials_version()


class FailingDetails(WrappedAcc):
    def __init__(self, inner, fail_ids):
        super().__init__(inner)
        self.fail_ids = set(fail_ids)

    def rfi_detail(self, rfi_id):
        if rfi_id in self.fail_ids:
            self.inner.calls.append(("rfi_detail", rfi_id))
            raise AccError(500, "boom")
        return self.inner.rfi_detail(rfi_id)


class LyingWindowTotals(WrappedAcc):
    """Inflates totalResults on the first `times` window passes (updatedAt-filtered searches)."""

    def __init__(self, inner, times):
        super().__init__(inner)
        self.times = times

    def search_rfis(self, body):
        page = self.inner.search_rfis(body)
        if "updatedAt" in body.get("filter", {}) and "fields" not in body and self.times > 0:
            if body.get("offset", 0) == 0:
                self.passes = getattr(self, "passes", 0) + 1
            if self.passes <= self.times:
                page = {**page, "pagination": {**page["pagination"],
                                               "totalResults": page["pagination"]["totalResults"] + 1}}
        return page


# ---------------------------------------------------------------- tests

def test_first_run_full_then_incremental_uses_watermark(clock):
    rfis = [fx.make_rfi() for _ in range(3)]
    store, acc = make_env(clock, rfis)
    t0 = clock()

    first = sync_(acc, store, "incremental", clock)
    assert first["status"] == "ok"
    assert first["mode"] == "full"  # no successful full yet -> full instead
    assert store.all_ids(PID) == {r["id"] for r in rfis}
    assert not window_searches(acc)
    assert store.get_sync_state(PID, "full")["watermark"] == t0
    assert store.get_sync_state(PID, "incremental")["watermark"] == t0

    clock.advance(minutes=10)
    acc.edit(rfis[0]["id"], title="Edited title")
    acc.calls.clear()
    second = sync_(acc, store, "incremental", clock)
    assert second["status"] == "ok"
    assert second["mode"] == "incremental"
    wins = window_searches(acc)
    assert wins and all(b["filter"]["updatedAt"] ==
                        "2026-11-25T11:45:00Z..9999-12-31T23:59:59Z" for b in wins)
    assert store.get_rfi(PID, rfis[0]["id"]).data["title"] == "Edited title"
    assert store.get_sync_state(PID, "incremental")["watermark"] == t0 + timedelta(minutes=10)
    assert store.get_sync_state(PID, "full")["watermark"] == t0  # untouched by incremental


def test_window_uses_closed_range_and_include_hidden(clock):
    store, acc = make_env(clock, [fx.make_rfi() for _ in range(2)])
    sync_(acc, store, "full", clock)
    full_bodies = searches(acc)
    assert full_bodies and all(b["filter"]["includeHidden"] is True for b in full_bodies)
    assert all(b["limit"] == 200 for b in full_bodies)
    assert all(b["sort"] == [{"field": "createdAt", "order": "ASC"}] for b in full_bodies)

    clock.advance(minutes=5, microseconds=123456)
    hidden = fx.make_rfi(_hidden=True, updatedAt=fx.iso(clock()))
    acc.add(hidden)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok"
    bodies = searches(acc)
    assert bodies and all(b["filter"]["includeHidden"] is True for b in bodies)
    assert all(b["limit"] == 200 for b in bodies)
    wins = window_searches(acc)
    assert wins
    for b in wins:
        assert CLOSED_RANGE.match(b["filter"]["updatedAt"]), b["filter"]["updatedAt"]
        assert b["sort"] == [{"field": "updatedAt", "order": "ASC"}]
    assert store.get_rfi(PID, hidden["id"]) is not None
    # the new watermark is run start with sub-second precision; the next window floors it
    acc.calls.clear()
    sync_(acc, store, "incremental", clock)
    assert window_searches(acc)[0]["filter"]["updatedAt"].startswith("2026-11-25T11:50:00Z..")


def test_reconcile_removes_candidate_closed_without_window_hit(clock):
    closed = fx.make_rfi()
    reassigned = fx.make_rfi()
    deleted = fx.make_rfi()
    kept = fx.make_rfi()
    store, acc = make_env(clock, [closed, reassigned, deleted, kept])
    sync_(acc, store, "full", clock)
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == {r["id"] for r in
                                                       (closed, reassigned, deleted, kept)}

    # changes in ACC that do NOT bump updatedAt (or lag beyond the window overlap)
    acc.edit(closed["id"], bump=False, status="closed")
    acc.edit(reassigned["id"], bump=False,
             assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    acc.delete(deleted["id"])
    clock.advance(hours=1)
    acc.calls.clear()

    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok"
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == {kept["id"]}
    assert store.get_rfi(PID, closed["id"]).data["status"] == "closed"
    assert store.get_rfi(PID, reassigned["id"]).data["assignedTo"][0]["id"] == fx.OTHER_USER_ID
    assert store.get_rfi(PID, deleted["id"]).deleted_at is not None
    assert set(detail_ids(acc)) >= {closed["id"], reassigned["id"], deleted["id"]}
    recon = [b for b in searches(acc) if "assignedTo" in b["filter"]]
    assert recon and all(b["filter"]["assignedTo"] == [fx.NYA_USER_ID]
                         and b["filter"]["status"] == ["open", "openRev1", "openRev2"]
                         and b["filter"]["includeHidden"] is True for b in recon)


def test_reconcile_picks_up_assignment_without_updatedAt_change(clock):
    rfi = other()
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == set()

    acc.edit(rfi["id"], bump=False, assignedTo=[{"id": fx.NYA_USER_ID, "type": "user"}])
    clock.advance(hours=1)
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok"
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == {rfi["id"]}
    assert store.get_rfi(PID, rfi["id"]).became_candidate_at == clock()


def test_details_only_for_open_and_retried_from_open_without_detail(clock):
    open1, open2 = fx.make_rfi(), fx.make_rfi()
    closed1 = other(status="closed")  # never with NYA: not in the closed-detail queue
    store, acc = make_env(clock, [open1, open2, closed1])

    flaky = FailingDetails(acc, {open2["id"]})
    sync_(flaky, store, "full", clock)
    assert set(detail_ids(acc)) == {open1["id"], open2["id"]}  # never the closed one
    assert store.get_rfi(PID, closed1["id"]).has_detail is False
    assert store.get_rfi(PID, open1["id"]).has_detail is True
    assert store.open_without_detail(PID) == [open2["id"]]

    clock.advance(minutes=10)
    acc.edit(open1["id"], title="changed")
    acc.edit(closed1["id"], title="changed too")
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok"
    # open window row + the open row still missing its detail; not the closed window row
    assert sorted(detail_ids(acc)) == sorted([open1["id"], open2["id"]])
    assert store.get_rfi(PID, open2["id"]).has_detail is True
    assert store.open_without_detail(PID) == []


def test_detail_failure_keeps_search_row_and_warns(clock):
    good, bad = fx.make_rfi(), fx.make_rfi()
    store, acc = make_env(clock, [good, bad])
    res = sync_(FailingDetails(acc, {bad["id"]}), store, "full", clock)
    assert res["status"] == "warning"
    assert any(bad["id"] in w for w in res["warnings"])
    row = store.get_rfi(PID, bad["id"])
    assert row is not None and row.deleted_at is None and row.has_detail is False
    assert "draftResponses" not in row.data  # search shape (+ the customAttributes pass) only
    assert store.get_rfi(PID, good["id"]).has_detail is True
    st = store.get_sync_state(PID, "full")
    assert st["status"] == "warning" and st["error"] is None
    assert any(bad["id"] in w for w in st["warnings"])


def test_incremental_count_mismatch_retries_then_keeps_watermark(clock):
    rfis = [fx.make_rfi() for _ in range(3)]
    store, acc = make_env(clock, rfis)
    sync_(acc, store, "full", clock)
    t0 = clock()

    # never verifies -> max_attempts passes, watermark kept, warning
    clock.advance(minutes=10)
    acc.edit(rfis[0]["id"], title="x")
    liar = LyingWindowTotals(acc, times=99)
    acc.calls.clear()
    res = sync_(liar, store, "incremental", clock, max_attempts=3)
    assert res["status"] == "warning"
    assert liar.passes == 3
    assert len([b for b in window_searches(acc) if b["offset"] == 0]) == 3
    assert store.get_sync_state(PID, "incremental")["watermark"] == t0
    assert store.get_rfi(PID, rfis[0]["id"]).data["title"] == "x"  # rows still stored
    assert any("count" in w for w in res["warnings"])

    # verifies on the second pass -> watermark advances, no warning
    clock.advance(minutes=10)
    liar2 = LyingWindowTotals(acc, times=1)
    res2 = sync_(liar2, store, "incremental", clock, max_attempts=3)
    assert res2["status"] == "ok"
    assert liar2.passes == 2
    assert store.get_sync_state(PID, "incremental")["watermark"] == clock()


def test_shifted_paging_does_not_false_delete(clock):
    rfis = [fx.make_rfi(status="closed") for _ in range(250)]
    store, acc = make_env(clock, rfis)
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    ordered = sorted(rfis, key=lambda r: (r["createdAt"], r["id"]))
    skipped = ordered[200]  # moves to offset 199 when the oldest row disappears mid-paging

    clock.advance(hours=1)
    acc.shift_on_page(1)
    acc.calls.clear()
    res = sync_(acc, store, "full", clock)
    victim, added = acc.shift_events[0]
    assert res["status"] == "ok"  # totals matched, so the pass looked verified
    assert store.get_rfi(PID, skipped["id"]).deleted_at is None  # no false deletion
    assert skipped["id"] in detail_ids(acc)  # confirmed by a detail call
    assert store.get_rfi(PID, added) is not None  # the row added mid-paging is stored
    assert store.get_rfi(PID, victim).deleted_at is None  # seen on page 0; next full fixes it
    assert res["counts"]["deleted"] == 0

    clock.advance(hours=1)
    res3 = sync_(acc, store, "full", clock)
    assert res3["status"] == "ok"
    assert store.get_rfi(PID, victim).deleted_at is not None
    assert store.get_rfi(PID, skipped["id"]).deleted_at is None


def test_mass_missing_quarantined(clock):
    rfis = [fx.make_rfi(status="closed") for _ in range(40)]
    store, acc = make_env(clock, rfis)
    sync_(acc, store, "full", clock)

    # a few real deletions are confirmed and applied
    for r in rfis[:3]:
        acc.delete(r["id"])
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok"
    assert res["counts"]["deleted"] == 3
    assert all(store.get_rfi(PID, r["id"]).deleted_at is not None for r in rfis[:3])

    # many missing at once -> quarantine: nothing deleted, no detail storm, warning
    for r in rfis[3:28]:
        acc.delete(r["id"])
    acc.calls.clear()
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning"
    assert "reconciliation quarantined: 25 missing" in res["warnings"]
    assert all(store.get_rfi(PID, r["id"]).deleted_at is None for r in rfis[3:28])
    assert detail_ids(acc) == []


def test_previously_open_now_closed_found_by_full(clock):
    rfi = other()  # not a candidate, so candidate reconciliation cannot see it
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.edit(rfi["id"], bump=False, status="closed")
    clock.advance(hours=1)

    sync_(acc, store, "incremental", clock)
    assert store.get_rfi(PID, rfi["id"]).data["status"] == "open"  # incremental cannot see it

    clock.advance(hours=1)
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok"
    assert store.get_rfi(PID, rfi["id"]).data["status"] == "closed"
    assert rfi["id"] not in store.open_without_detail(PID)


def test_lock_held_skips(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    with store.try_sync_lock(PID) as held:
        assert held is not None
        res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "skipped"
    assert acc.calls == []
    assert store.get_sync_state(PID, "full") is None
    assert store.get_sync_state(PID, "incremental") is None
    # released afterwards -> runs
    assert sync_(acc, store, "full", clock)["status"] == "ok"


def test_expect_platform_rechecked_under_lock(clock):
    """A sync whose client was built for another platform project, or whose project stopped
    being syncable after the gate, writes nothing once it holds the lock."""
    pid = "pick-1"
    store = InMemoryStore(now=clock)
    store.create_project(pid, "Pick", "acc", "a@nya.com")
    store.replace_connection(pid, "at", "rt", 3600, fx.NYA_USER_ID, "NYA", by="a@nya.com")
    store.set_platform_project(pid, "b.hub", "plat-b", "B", "US", "a@nya.com")
    store.set_connection_user(pid, fx.NYA_USER_ID, "NYA", "", "a@nya.com")  # verified on B
    acc = FakeAcc([fx.make_rfi()], types=fx.RFI_TYPES, now=clock)

    def run(expect):
        return run_sync(acc, store, pid, "full", now=clock, expect_platform=expect)

    for expect in ("plat-a", None):  # client built for another pick / for no pick
        res = run(expect)
        assert (res["status"], res["error"]) == ("skipped", sync.PLATFORM_PICK_CHANGED)
    store.clear_connection_user(pid, "a@nya.com")  # identity gone after the gate
    res = run("plat-b")
    assert (res["status"], res["error"]) == ("skipped", sync.PLATFORM_PICK_CHANGED)
    assert acc.calls == [] and store.list_rfis(pid) == []
    assert store.get_sync_state(pid, "full") is None
    assert store.get_sync_state(pid, "incremental") is None
    with store.try_sync_lock(pid) as held:  # lock released after a skip
        assert held is not None
    store.set_connection_user(pid, fx.NYA_USER_ID, "NYA", "", "a@nya.com")
    assert run("b.plat-b")["status"] == "ok"  # same pick ("b." normalized) runs


def test_fenced_on_credential_change(clock):
    rfis = [fx.make_rfi(status="closed") for _ in range(250)]
    store, acc = make_env(clock, rfis)

    class Reconnects(WrappedAcc):
        def search_rfis(self, body):
            page = self.inner.search_rfis(body)
            self.inner.cred_version += 1  # admin reconnected after the first page
            return page

    res = sync_(Reconnects(acc), store, "full", clock)
    assert res["status"] == "error" and res["error"] == "fenced"
    st = store.get_sync_state(PID, "full")
    assert st["status"] == "error" and st["error"] == "fenced" and st["watermark"] is None
    assert len(store.all_ids(PID)) == 200  # second page never fetched
    assert store.get_sync_state(PID, "incremental") is None

    # a lost lock connection fences too (lock passed in by the caller)
    lock = InMemoryLock()

    class LosesLock(WrappedAcc):
        def search_rfis(self, body):
            page = self.inner.search_rfis(body)
            lock.lost = True
            return page

    res = sync_(LosesLock(acc), store, "full", clock, lock=lock)
    assert res["status"] == "error" and res["error"] == "fenced"


def test_acc_disconnected_recorded(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    sync_(acc, store, "full", clock)
    wm = store.get_sync_state(PID, "incremental")["watermark"]
    creds = store.get_credentials(PID)

    clock.advance(minutes=10)
    acc.fail_with = AccAuthExpired()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "error" and res["error"] == "acc_disconnected"
    st = store.get_sync_state(PID, "incremental")
    assert st["status"] == "error" and st["error"] == "acc_disconnected"
    assert st["watermark"] == wm
    assert store.get_credentials(PID) == creds  # never touched
    assert store.get_acc_identity(PID)["connected"] is True
    assert store.sync_health(PID)["lastError"] == "acc_disconnected"

    # mid-run expiry (detail fetch) is also a disconnect, not a per-id warning
    acc.fail_with = None

    class ExpiresOnDetail(WrappedAcc):
        def rfi_detail(self, rfi_id):
            raise AccAuthExpired()

    res = sync_(ExpiresOnDetail(acc), store, "full", clock)
    assert res["status"] == "error" and res["error"] == "acc_disconnected"


def test_other_exception_recorded_truncated(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    acc.fail_with = RuntimeError("x" * 2000)
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "error"
    assert res["error"] == "x" * 500
    assert store.get_sync_state(PID, "full")["error"] == "x" * 500


def test_types_snapshot_saved(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    sync_(acc, store, "full", clock)
    assert store.get_config(PID, "rfi_types") == fx.RFI_TYPES
    acc.types["new-type"] = "INC 6 - Structural RFI"
    clock.advance(minutes=1)  # a full sync re-reads the types whatever their age
    sync_(acc, store, "full", clock)
    assert store.get_config(PID, "rfi_types")["new-type"] == "INC 6 - Structural RFI"


def test_invalid_mode_rejected(clock):
    store, acc = make_env(clock)
    with pytest.raises(ValueError):
        sync_(acc, store, "weekly", clock)


# ---------------------------------------------------------------- CLI

def test_cli_exit_codes_and_every_loop_survives_errors(monkeypatch, capsys):
    built = []
    monkeypatch.setattr(sync, "_build",
                        lambda project_id: built.append(project_id) or ("acc", "store", None, "plat"))

    results = iter([{"status": "ok"}, {"status": "error", "error": "boom"}])
    monkeypatch.setattr(sync, "run_sync", lambda *a, **k: next(results))
    assert sync.main(["--project", PID, "--mode", "incremental"]) == 0
    assert json.loads(capsys.readouterr().out.strip())["status"] == "ok"
    assert sync.main(["--project", PID, "--mode", "full"]) == 1
    assert built == [PID, PID]
    with pytest.raises(SystemExit):  # the project is required
        sync.main(["--mode", "full"])

    # --every: errors (results or exceptions) are logged and the loop keeps going
    seq = iter([RuntimeError("db down"), {"status": "error", "error": "x"}, {"status": "ok"}])

    def flaky(*a, **k):
        item = next(seq)
        if isinstance(item, Exception):
            raise item
        return item

    class Stop(Exception):
        pass

    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 3:
            raise Stop()

    monkeypatch.setattr(sync, "run_sync", flaky)
    monkeypatch.setattr(sync.time, "sleep", fake_sleep)
    capsys.readouterr()
    with pytest.raises(Stop):
        sync.main(["--project", PID, "--mode", "incremental", "--every", "60"])
    lines = [json.loads(l) for l in capsys.readouterr().out.strip().splitlines()]
    assert [l["status"] for l in lines] == ["error", "error", "ok"]
    assert sleeps == [60, 60, 60]


def _cli_project(clock, platform="plat-b", identified=True):
    pid = "cli-1"
    store = InMemoryStore(now=clock)
    store.create_project(pid, "Cli", "acc", "a@nya.com")
    store.replace_connection(pid, "at", "rt", 3600, None, "", by="a@nya.com")
    store.set_platform_project(pid, "b.hub", platform, "B", "US", "a@nya.com")
    if identified:
        store.set_connection_user(pid, fx.NYA_USER_ID, "NYA", "", "a@nya.com")
    return pid, store, FakeAcc([fx.make_rfi()], types=fx.RFI_TYPES, now=clock)


def test_cli_rechecks_platform_under_lock(monkeypatch, capsys, clock):
    """F3: the CLI client was built for plat-a, the stored pick is now plat-b: skipped,
    nothing written; the next --every pass rebuilds its client for the new pick."""
    pid, store, acc = _cli_project(clock)
    builds = []

    def build(project_id):
        builds.append(project_id)
        platform = "plat-a" if len(builds) == 1 else "plat-b"
        return acc, store, None, platform
    monkeypatch.setattr(sync, "_build", build)

    class Stop(Exception):
        pass

    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 2:
            raise Stop()
    monkeypatch.setattr(sync.time, "sleep", fake_sleep)
    with pytest.raises(Stop):
        sync.main(["--project", pid, "--mode", "full", "--every", "5"])
    lines = [json.loads(l) for l in capsys.readouterr().out.strip().splitlines()]
    assert (lines[0]["status"], lines[0]["error"]) == ("skipped", sync.PLATFORM_PICK_CHANGED)
    assert lines[1]["status"] == "ok"  # rebuilt for plat-b
    assert builds == [pid, pid]


def test_cli_does_not_sync_unverified_setup_project(monkeypatch, capsys, clock):
    """F3: an unverified pick (nobody identified) is never synced by the CLI either, so no
    sync_state row can lock it in."""
    pid, store, acc = _cli_project(clock, identified=False)
    monkeypatch.setattr(sync, "_build", lambda project_id: (acc, store, None, "plat-b"))
    assert sync.main(["--project", pid, "--mode", "full"]) == 0
    res = json.loads(capsys.readouterr().out.strip())
    assert (res["status"], res["error"]) == ("skipped", sync.PLATFORM_PICK_CHANGED)
    assert acc.calls == [] and store.list_rfis(pid) == []
    assert store.get_sync_state(pid, "full") is None


def test_production_callers_always_pass_expect_platform():
    """F3: no default that silently skips the under-lock re-check."""
    import inspect
    from backend.app import RefreshCoordinator
    for fn, name in ((run_sync, "expect_platform"),
                     (RefreshCoordinator.__init__, "platform_id"),
                     (RefreshCoordinator.replace_client_if_idle, "platform_id")):
        param = inspect.signature(fn).parameters[name]
        assert param.default is inspect.Parameter.empty, (fn, name)


# ---------------------------------------------------------------- Task 8b: speed + changed

def test_overlap_does_not_refetch_unchanged_detail(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)  # no rotating open-detail re-reads
    # updated inside the 15-min overlap, so every incremental window keeps returning it
    recent = fx.make_rfi(updatedAt=fx.iso(clock() - timedelta(minutes=1)))
    store, acc = make_env(clock, [recent])
    sync_(acc, store, "full", clock)
    assert store.get_rfi(PID, recent["id"]).has_detail is True

    clock.advance(minutes=5)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok"
    assert recent["id"] in {r["id"] for b in window_searches(acc) for r in
                            acc.search_rfis(b)["results"]}  # it is in the window...
    assert detail_ids(acc) == []  # ...but its stored detail is current: no refetch

    # a real change (newer updatedAt) is fetched again
    clock.advance(minutes=1)
    acc.edit(recent["id"], title="changed")
    acc.calls.clear()
    sync_(acc, store, "incremental", clock)
    assert detail_ids(acc) == [recent["id"]]

    # a row stored without detail is still fetched even when updatedAt is unchanged
    nodetail = fx.make_rfi(updatedAt=fx.iso(clock() - timedelta(minutes=1)))
    acc.add(nodetail)
    flaky = FailingDetails(acc, {nodetail["id"]})
    clock.advance(minutes=1)
    sync_(flaky, store, "incremental", clock)
    assert store.get_rfi(PID, nodetail["id"]).has_detail is False
    clock.advance(minutes=1)
    acc.calls.clear()
    sync_(acc, store, "incremental", clock)
    assert detail_ids(acc) == [nodetail["id"]]
    assert store.get_rfi(PID, nodetail["id"]).has_detail is True


def test_types_snapshot_every_6_hours_and_on_full_syncs(clock):
    assert sync.TYPES_MAX_AGE == timedelta(hours=6)
    store, acc = make_env(clock, [fx.make_rfi()])
    sync_(acc, store, "full", clock)
    assert store.get_config(PID, "rfi_types") == fx.RFI_TYPES
    assert store.get_config(PID, "rfi_types_at") is not None

    def type_calls():
        return [c for c in acc.calls if c[0] == "rfi_types"]

    acc.calls.clear()
    clock.advance(minutes=10)
    sync_(acc, store, "incremental", clock)
    clock.advance(hours=5, minutes=40)
    sync_(acc, store, "incremental", clock)
    assert type_calls() == []  # within 6 h: not refreshed

    clock.advance(minutes=11)  # 6 h 1 min since the snapshot
    sync_(acc, store, "incremental", clock)
    assert len(type_calls()) == 1

    # a full sync always re-reads them, even right after
    acc.calls.clear()
    clock.advance(minutes=1)
    sync_(acc, store, "full", clock)
    assert len(type_calls()) == 1

    # missing snapshot -> always taken, even within the day
    acc.calls.clear()
    store.set_config(PID, "rfi_types", {})
    clock.advance(minutes=1)
    sync_(acc, store, "incremental", clock)
    assert len(type_calls()) == 1
    assert store.get_config(PID, "rfi_types") == fx.RFI_TYPES


def test_changed_count(clock):
    rfis = [fx.make_rfi() for _ in range(3)]
    store, acc = make_env(clock, rfis)
    first = sync_(acc, store, "full", clock)
    assert first["changed"] >= 3
    assert first["counts"]["changed"] == first["changed"]  # persisted with sync_state counts
    assert store.get_sync_state(PID, "full")["counts"]["changed"] == first["changed"]

    clock.advance(minutes=5)
    quiet = sync_(acc, store, "incremental", clock)
    assert quiet["status"] == "ok" and quiet["changed"] == 0

    clock.advance(minutes=5)
    acc.edit(rfis[0]["id"], title="changed")
    one = sync_(acc, store, "incremental", clock)
    assert one["changed"] >= 1

    clock.advance(minutes=5)
    acc.delete(rfis[1]["id"])  # a candidate disappears: reconciliation detail 404 -> deleted
    gone = sync_(acc, store, "incremental", clock)
    assert gone["counts"]["deleted"] == 1
    assert gone["changed"] >= 1

    clock.advance(minutes=5)
    assert sync_(acc, store, "incremental", clock)["changed"] == 0


def test_window_and_candidate_searches_run_concurrently(clock):
    import threading

    store, acc = make_env(clock, [fx.make_rfi()])
    sync_(acc, store, "full", clock)
    both = threading.Barrier(2, timeout=5)

    class NeedsBoth(WrappedAcc):
        def search_rfis(self, body):
            if body.get("offset", 0) == 0 and not getattr(self, "met", False):
                both.wait()  # deadlocks (BrokenBarrierError) unless both searches overlap
                self.met = True
            return self.inner.search_rfis(body)

    clock.advance(minutes=5)
    res = sync_(NeedsBoth(acc), store, "incremental", clock)
    assert res["status"] == "ok", res


def test_incremental_without_full_fallback_skips(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    res = sync_(acc, store, "incremental", clock, allow_full_fallback=False)
    assert res["status"] == "skipped" and res["error"] == "full_sync_required"
    assert res["changed"] == 0
    assert [c for c in acc.calls if c[0] == "search_rfis"] == []
    assert store.get_sync_state(PID, "full") is None


def test_strip_per_user_flags_from_detail():
    detail = {"id": "x", "responses": [{"id": "r1", "text": "t", "isEditable": True}],
              "permittedActions": ["edit"], "draftResponses": [{"id": "d", "isEditable": False}]}
    out = sync.strip_per_user(detail)
    assert out == {"id": "x", "responses": [{"id": "r1", "text": "t"}],
                   "draftResponses": [{"id": "d"}]}
    assert detail["responses"][0]["isEditable"] is True  # input not mutated


# ---------------------------------------------------------------- customAttributes pass

CA = [{"id": "attr-14", "values": ["opt-rebar"]}]


def attribute_searches(acc):
    return [b for b in searches(acc) if "fields" in b]


def test_full_sync_fetches_custom_attributes_for_closed_rfis(clock):
    closed = fx.make_rfi(status="closed", customAttributes=CA, openedAt="2026-01-01T00:00:00.000Z")
    opened = fx.make_rfi(customAttributes=[fx.increment_attr(3)])
    store, acc = make_env(clock, [closed, opened])
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    passes = attribute_searches(acc)
    assert passes and all(b["fields"] == ["id", "customAttributes", "openedAt"] for b in passes)
    assert all(b["filter"]["includeHidden"] is True for b in passes)
    row = store.get_rfi(PID, closed["id"])
    assert row.data["customAttributes"] == CA
    assert row.data["openedAt"] == "2026-01-01T00:00:00.000Z"
    assert row.data["title"] == closed["title"]  # merged, not replaced
    assert store.get_rfi(PID, opened["id"]).data["customAttributes"] == [fx.increment_attr(3)]
    assert res["counts"]["attribute_rows"] == 2
    # a later search-only upsert keeps them
    clock.advance(minutes=5)
    acc.edit(closed["id"], title="renamed")
    assert sync_(acc, store, "incremental", clock)["status"] == "ok"
    row = store.get_rfi(PID, closed["id"])
    assert row.data["title"] == "renamed" and row.data["customAttributes"] == CA


def test_incremental_custom_attributes_window_only(clock):
    a, b = fx.make_rfi(status="closed"), fx.make_rfi(status="closed")
    store, acc = make_env(clock, [a, b])
    sync_(acc, store, "full", clock)
    clock.advance(hours=1)
    acc.edit(b["id"], customAttributes=CA)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    (only,) = attribute_searches(acc)
    assert "updatedAt" in only["filter"] and only["sort"][0]["field"] == "updatedAt"
    assert store.get_rfi(PID, b["id"]).data["customAttributes"] == CA
    assert res["counts"]["attribute_rows"] == 1
    assert res["changed"] >= 1


def test_custom_attributes_pass_failure_is_a_warning(clock):
    r = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [r])

    class NoFields(WrappedAcc):
        def search_rfis(self, body):
            if "fields" in body:
                raise AccError(400, "fields rejected")
            return self.inner.search_rfis(body)

    res = sync_(NoFields(acc), store, "full", clock)
    assert res["status"] == "warning"
    assert any("custom attributes" in w for w in res["warnings"])
    assert store.get_sync_state(PID, "full")["last_success_at"] is not None


def test_lookups_off_skips_folder_and_activity_reads(clock):
    """The on-open refresh must stay fast: it passes lookups=False, so no attachment folders,
    activity logs or location tree are read (the background syncs do that)."""
    rfi = fx.make_rfi(attachmentsCount=1, virtualFolderUrn="urn:f1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    clock.advance(minutes=5)
    acc.edit(rfi["id"], updatedAt=fx.iso(clock()), attachmentsCount=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock, lookups=False)
    assert res["status"] in ("ok", "warning")
    names = {c[0] for c in acc.calls}
    assert not names & {"folder_contents", "rfi_activities", "location_nodes"}, names


# ---------------------------------------------------------------- field discovery (Task 7)

NEW_ATTR = "7c1d2e3f-0000-4a5e-9a59-6a0f3e1c0abc"
NEW_OPT = "7c1d2e3f-1111-4a5e-9a59-6a0f3e1c0abc"


def catalog_keys(store):
    return {f["field_key"]: f for f in store.get_catalog(PID, "rfi")["fields"]}


def test_sync_records_new_custom_field(clock):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    first = sync_(acc, store, "full", clock)
    assert first["status"] == "ok"

    clock.advance(minutes=10)
    acc.edit(rfi["id"], customAttributes=[
        fx.increment_attr(2), {"id": NEW_ATTR, "name": "Area", "values": [NEW_OPT]}])
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok" and res["mode"] == "incremental"
    fields = catalog_keys(store)
    assert fields[NEW_ATTR]["name_sync"] == "Area"
    assert fields[NEW_ATTR]["value_kind"] == "options"
    assert fields[NEW_ATTR]["first_seen_at"] == clock()  # recorded at the run's start
    opts = {(o["field_key"], o["option_id"]) for o in store.get_catalog(PID, "rfi")["options"]}
    assert (NEW_ATTR, NEW_OPT) in opts
    assert res["counts"]["fields_changed"] >= 2


def test_sync_discovery_failure_is_warning(clock, monkeypatch):
    rfis = [fx.make_rfi(customAttributes=[fx.increment_attr(1)]) for _ in range(2)]
    store, acc = make_env(clock, rfis)

    def boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "record_discovered", boom)
    t0 = clock()
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning" and res["error"] is None
    assert "field list not updated" in res["warnings"]
    assert store.all_ids(PID) == {r["id"] for r in rfis}
    assert store.get_sync_state(PID, "full")["watermark"] == t0
    assert store.get_sync_state(PID, "incremental")["watermark"] == t0

    clock.advance(minutes=10)
    acc.edit(rfis[0]["id"], title="x")
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "warning" and "field list not updated" in res["warnings"]
    assert store.get_sync_state(PID, "incremental")["watermark"] == clock()


def test_fenced_run_records_nothing(clock):
    rfis = [fx.make_rfi(status="closed", customAttributes=[fx.increment_attr(1)])
            for _ in range(250)]
    store, acc = make_env(clock, rfis)
    lock = InMemoryLock()

    class LosesLock(WrappedAcc):
        def search_rfis(self, body):
            page = self.inner.search_rfis(body)
            lock.lost = True
            return page

    res = sync_(LosesLock(acc), store, "full", clock, lock=lock)
    assert res["status"] == "error" and res["error"] == "fenced"
    assert store.get_catalog(PID, "rfi") == {"version": 0, "fields": [], "options": []}


def test_fenced_after_lookups_records_nothing(clock, monkeypatch):
    """The lock is lost after every batch passed: discovery is still not recorded."""
    store, acc = make_env(clock, [fx.make_rfi(customAttributes=[fx.increment_attr(1)])])
    lock = InMemoryLock()
    real = sync._Run.lookups

    def lookups_then_lose(self):
        real(self)
        lock.lost = True

    monkeypatch.setattr(sync._Run, "lookups", lookups_then_lose)
    res = sync_(acc, store, "full", clock, lock=lock)
    assert res["status"] == "error" and res["error"] == "fenced"
    assert store.get_catalog(PID, "rfi")["version"] == 0


def test_full_sync_rescans_stored_rfis(clock):
    """A closed RFI whose customAttributes this run does not return (the attributes pass
    fails; closed rows get no detail) still refreshes its fields from the stored data."""
    closed = fx.make_rfi(status="closed",
                         customAttributes=[{"id": NEW_ATTR, "values": ["text value"]}])
    store, acc = make_env(clock, [closed])
    sync_(acc, store, "full", clock)
    first_seen = catalog_keys(store)[NEW_ATTR]["last_seen_at"]

    class NoAttributes(WrappedAcc):
        def search_rfis(self, body):
            if body.get("fields"):
                raise AccError(500, "attributes unavailable")
            return self.inner.search_rfis(body)

    clock.advance(days=1)  # last_seen_at moves at most daily (CATALOG_SEEN_RESOLUTION)
    res = sync_(NoAttributes(acc), store, "full", clock)
    assert res["status"] == "warning"
    assert not any("field list" in w for w in res["warnings"])
    assert catalog_keys(store)[NEW_ATTR]["last_seen_at"] == clock() > first_seen


def test_on_open_refresh_records_discovery(clock):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    clock.advance(minutes=10)
    acc.edit(rfi["id"], customAttributes=[{"id": NEW_ATTR, "values": ["2026-01-02"]}])
    res = sync_(acc, store, "incremental", clock, lookups=False, allow_full_fallback=False)
    assert res["mode"] == "incremental"
    assert catalog_keys(store)[NEW_ATTR]["value_kind"] == "date"


# ---------------------------------------------------------------- project scope (condition builder)

OPEN = ["open", "openRev1", "openRev2"]
BY = "a@nya.com"


def set_scope(store, root, mode=None):
    version = store.get_settings_doc(PID, "scope")["version"]
    store.put_settings_doc(PID, "scope", {"rfi": {"v": CONDITION_VERSION, "kind": "rfi",
                                                  "root": root}}, version, BY)
    if mode is not None:  # a retired mode only through the test helper (the store refuses it)
        force_conditions_mode(store, PID, mode)


def status_in(*values):
    return {"field": "status", "op": "in", "values": list(values)}


def reconcile_searches(acc):
    """Incremental searches that are neither the window, the attributes pass nor the open
    refresh (every open RFI)."""
    return [b for b in searches(acc) if "updatedAt" not in (b.get("filter") or {})
            and "fields" not in b and not is_open_refresh(b)]


def is_open_refresh(body):
    """The background open refresh: every non-terminal status, nothing else."""
    flt = body.get("filter") or {}
    return (set(flt) == {"status", "includeHidden"} and "fields" not in body
            and set(flt["status"]) >= set(sync.REFRESH_STATUSES))


def test_legacy_row_syncs_on_conditions_scope(clock):
    """A row still on the retired legacy mode syncs as conditions: its scope is used (a full
    sync reads the detail of every in-scope non-terminal RFI stored without one), and the
    search bodies are the conditions-mode ones."""
    answered = fx.make_rfi(status="answered")  # non-terminal, not open: no detail by status
    rfis = [fx.make_rfi(), other(), answered, fx.make_rfi(status="closed")]
    store, acc = make_env(clock, rfis)
    set_scope(store, {"all": []}, mode="legacy")  # made without the store API (it refuses)
    assert store.get_project(PID)["conditions_mode"] == "legacy"
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    full = [b for b in searches(acc) if "fields" not in b]
    assert full and all(b["filter"] == {"includeHidden": True} for b in full)
    assert answered["id"] in detail_ids(acc)
    assert answered["id"] in store.scope_ids(PID)

    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["mode"] == "incremental"
    assert reconcile_searches(acc) == [{
        "limit": 200, "offset": 0, "sort": [{"field": "createdAt", "order": "ASC"}],
        "filter": {"status": OPEN, "assignedTo": [fx.NYA_USER_ID], "includeHidden": True}}]


def test_conditions_mode_reconcile_stays_narrow(clock):
    mine = fx.make_rfi()
    goes = fx.make_rfi()
    store, acc = make_env(clock, [mine, goes, other(), fx.make_rfi(status="closed")])
    set_scope(store, {"all": [status_in("open")]}, mode="conditions")
    sync_(acc, store, "full", clock)
    assert len(store.scope_ids(PID)) == 3

    acc.edit(goes["id"], bump=False, status="closed")  # no updatedAt: only reconcile sees it
    clock.advance(hours=1)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert [b["filter"] for b in reconcile_searches(acc)] == [
        {"status": OPEN, "assignedTo": [fx.NYA_USER_ID], "includeHidden": True}]
    assert goes["id"] in detail_ids(acc)
    assert goes["id"] not in store.scope_ids(PID) and mine["id"] in store.scope_ids(PID)


def test_in_scope_written_on_upsert(clock, monkeypatch):
    monkeypatch.setattr(cp, "ensure_scope", lambda *a, **kw: None)  # upserts alone
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [fx.make_rfi(), closed])
    set_scope(store, status_in("closed"))  # legacy mode: materialised all the same
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert store.scope_ids(PID) == {closed["id"]}
    assert store.get_project(PID)["scope_hash"] is None  # no re-scope ran


def test_rescope_at_sync_end_after_scope_change(clock):
    opened = fx.make_rfi()
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [opened, closed])
    set_scope(store, status_in("open"))  # the default scope (NYA_SCOPE) matches every row
    res = sync_(acc, store, "full", clock)
    assert store.scope_ids(PID) == {opened["id"]}
    first_hash = store.get_project(PID)["scope_hash"]
    assert first_hash and res["counts"]["rescoped"] == 0

    set_scope(store, status_in("closed"))
    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock)  # nothing changed in ACC
    assert res["status"] == "ok", res
    assert store.scope_ids(PID) == {closed["id"]}
    assert res["counts"]["rescoped"] == 2
    assert store.get_project(PID)["scope_hash"] not in (None, first_hash)
    row = store.get_rfi(PID, closed["id"])
    assert row.became_candidate_at is None  # rescope keeps it: never "new"


def test_scope_change_mid_run_rescoped_at_end(clock):
    opened = fx.make_rfi()
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [opened, closed])

    class EditsScope(WrappedAcc):
        done = False

        def search_rfis(self, body):
            page = self.inner.search_rfis(body)
            if not self.done:  # the first page was already upserted with the old scope
                self.done = True
                set_scope(store, status_in("closed"))
            return page

    res = sync_(EditsScope(acc), store, "full", clock)
    assert res["status"] == "ok", res
    assert store.scope_ids(PID) == {closed["id"]}
    _fn, h = cp.scope_predicate(store, PID)
    assert store.get_project(PID)["scope_hash"] == h


def test_sync_unusable_scope_falls_back_and_warns(clock, monkeypatch):
    """A scope that does not compile: the fallback rule (open + assigned to the connected
    account) materialises `in_scope`, the run warns, and the reconcile stays narrow."""
    monkeypatch.setattr(cp, "scope_predicate",
                        lambda *a, **kw: CompileError(("bad scope",)))
    opened = fx.make_rfi()
    store, acc = make_env(clock, [opened, other(), fx.make_rfi(status="closed")])
    store.set_conditions_mode(PID, "conditions", BY)
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning"
    assert "scope could not be evaluated" in res["warnings"]
    assert store.scope_ids(PID) == {opened["id"]}
    clock.advance(minutes=10)
    acc.calls.clear()
    sync_(acc, store, "incremental", clock)
    assert [b["filter"] for b in reconcile_searches(acc)] == [
        {"status": OPEN, "assignedTo": [fx.NYA_USER_ID], "includeHidden": True}]


def _assign_entry(published, user):
    return {"id": f"a-{published}", "published": published, "verb": "update",
            "actor": {"id": "ACT1", "displayName": "Ann", "objectType": "user"},
            "differences": [{"propertyName": "assignedTo", "oldValue": [],
                             "newValue": [{"id": user, "type": "user"}]}], "rfi": {}}


def test_received_v2_stored_with_hash(clock, monkeypatch):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    assert sync_(acc, store, "full", clock)["status"] == "ok"

    calls = []
    real = cp.rederive_received
    monkeypatch.setattr(cp, "rederive_received",
                        lambda *a, **kw: calls.append(1) or real(*a, **kw))
    acc.activities[rfi["id"]] = [_assign_entry("2026-03-01T08:00:00Z", fx.NYA_USER_ID),
                                 _assign_entry("2026-02-01T08:00:00Z", fx.NYA_USER_ID)]
    clock.advance(minutes=10)
    acc.edit(rfi["id"], title="re-read")
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert calls
    assert res["counts"]["received_rederived"] == 0  # the crawl stored the current hash
    ctx = cp.context(store, PID)
    want = cp.received_hash(cp.received_definition(store, PID), ctx.tag_sets,
                            ctx.catalog.version, ctx.connection_user_id)
    got = store.get_rfi_derived(PID, [rfi["id"]])[rfi["id"]]
    assert got["receivedAtV2"] == parse_ts("2026-02-01T08:00:00Z")
    assert got["receivedDefHash"] == want
    assert got["receivedAt"] == parse_ts("2026-02-01T08:00:00Z")  # legacy kept


def test_sync_scope_mode_always_conditions(clock, caplog):
    """No mode branch left in the sync: a row still on a retired mode runs on its compiled
    scope (`scoped`), and the retired row is logged at ERROR (served as conditions)."""
    store, acc = make_env(clock, [fx.make_rfi()])
    set_scope(store, status_in("closed"), mode="legacy")
    cp._RETIRED_MODE_LOGGED.discard(PID)
    run = sync._Run(acc, store, PID, "incremental", InMemoryLock(), executor=None, now=clock,
                    max_attempts=sync.DEFAULT_MAX_ATTEMPTS)
    with caplog.at_level("ERROR", logger="backend.conditions.project"):
        run.load_scope()
    assert not hasattr(run, "scope_mode")
    assert run.scoped and run.scope_fn is not None
    assert any("retired conditions mode" in r.getMessage() for r in caplog.records)


def test_sync_reconcile_uses_scope_not_candidates(clock):
    """With a usable scope, `in_scope` follows the scope, not the fallback (candidate) rule:
    an RFI assigned to someone else but in scope is in, an open RFI assigned to NYA but out of
    scope is out; the reconcile's ACC search stays narrow (open + assigned, R4)."""
    mine = fx.make_rfi()
    theirs = other(status="closed")
    store, acc = make_env(clock, [mine, theirs])
    set_scope(store, status_in("closed"))
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    assert store.scope_ids(PID) == {theirs["id"]}
    clock.advance(minutes=10)
    acc.calls.clear()
    assert sync_(acc, store, "incremental", clock)["status"] == "ok"
    assert [b["filter"] for b in reconcile_searches(acc)] == [
        {"status": OPEN, "assignedTo": [fx.NYA_USER_ID], "includeHidden": True}]
    assert store.scope_ids(PID) == {theirs["id"]}


def test_rescope_failure_is_warning(clock, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("db down")

    store, acc = make_env(clock, [fx.make_rfi()])
    monkeypatch.setattr(store, "rescope", boom)
    monkeypatch.setattr(store, "received_backlog", boom)
    t0 = clock()
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning" and res["error"] is None
    assert res["warnings"] == ["scope, NYA marks and received dates not refreshed"]
    assert store.get_sync_state(PID, "full")["watermark"] == t0
    assert store.get_sync_state(PID, "incremental")["watermark"] == t0


def test_fenced_run_does_not_rescope(clock, monkeypatch):
    store, acc = make_env(clock, [fx.make_rfi()])
    lock = InMemoryLock()
    real = sync._Run.lookups
    called = []

    def lookups_then_lose(self):
        real(self)
        lock.lost = True

    monkeypatch.setattr(sync._Run, "lookups", lookups_then_lose)
    monkeypatch.setattr(cp, "ensure_scope", lambda *a, **kw: called.append("scope"))
    monkeypatch.setattr(cp, "rederive_received", lambda *a, **kw: called.append("received"))
    res = sync_(acc, store, "full", clock, lock=lock)
    assert res["status"] == "error" and res["error"] == "fenced"
    assert called == []
    assert store.get_project(PID)["scope_hash"] is None


# ---------------------------------------------------------------- fix round 1

def put_tag_sets(store, sets):
    version = store.get_settings_doc(PID, "tag_sets:rfi")["version"]
    store.put_settings_doc(PID, "tag_sets:rfi", sets, version, BY)


def tag_set(word):
    return {"id": "phase", "name": "Phase", "word": word, "values": {"from": 1, "to": 6},
            "misspellings": []}


TAG_LEAF = {"field": "title", "op": "has_tag", "tag": "phase", "match": "any", "values": [3]}


class MidRun(WrappedAcc):
    """Runs `action` once, after the first search page of the run was upserted."""

    def __init__(self, inner, action):
        super().__init__(inner)
        self.action = action

    def search_rfis(self, body):
        page = self.inner.search_rfis(body)
        if self.action is not None:
            action, self.action = self.action, None
            action()
        return page


def count_calls(monkeypatch, store, name):
    calls = []
    real = getattr(store, name)
    monkeypatch.setattr(store, name, lambda *a, **kw: calls.append(a) or real(*a, **kw))
    return calls


def test_mid_run_tag_set_change_rescoped_at_end(clock):
    inc = fx.make_rfi(status="closed", title="Door INC 3 detail")
    ph = fx.make_rfi(status="closed", title="Door PH 3 detail")
    store, acc = make_env(clock, [inc, ph])
    put_tag_sets(store, [tag_set("INC")])
    set_scope(store, TAG_LEAF)
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    assert store.scope_ids(PID) == {inc["id"]}

    clock.advance(minutes=10)
    acc.edit(inc["id"], question="touched")  # the window has a page to upsert
    res = sync_(MidRun(acc, lambda: put_tag_sets(store, [tag_set("PH")])), store,
                "incremental", clock)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert store.scope_ids(PID) == {ph["id"]}
    assert res["counts"]["rescoped"] == 2


def test_incremental_mid_run_scope_change_rescoped_at_end(clock):
    opened = fx.make_rfi()
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [opened, closed])
    sync_(acc, store, "full", clock)
    clock.advance(minutes=10)
    acc.edit(opened["id"], question="touched")
    res = sync_(MidRun(acc, lambda: set_scope(store, status_in("closed"))), store,
                "incremental", clock)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert store.scope_ids(PID) == {closed["id"]}


def test_sync_reads_every_stored_rfi_once(clock, monkeypatch):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi, other()])
    sync_(acc, store, "full", clock)
    clock.advance(minutes=10)
    acc.edit(rfi["id"], title="changed")
    calls = count_calls(monkeypatch, store, "list_rfis")
    res = sync_(acc, store, "incremental", clock)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert len(calls) == 0  # default scope / received: no value lists, no full read


# ---------------------------------------------------------------- final review: latency

def test_legacy_default_sync_reads_no_stored_rfis(clock, monkeypatch):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    clock.advance(minutes=10)
    acc.edit(rfi["id"], title="changed")
    calls = count_calls(monkeypatch, store, "list_rfis")
    res = sync_(acc, store, "incremental", clock, lookups=False, allow_full_fallback=False)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert calls == []


def test_scope_on_discipline_builds_value_lists(clock, monkeypatch):
    rfi = fx.make_rfi(discipline=["Electrical"])
    store, acc = make_env(clock, [rfi, fx.make_rfi(discipline=["Plumbing"])])
    set_scope(store, {"field": "discipline", "op": "in", "values": ["Electrical"]})
    calls = count_calls(monkeypatch, store, "list_rfis")
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert calls  # the scope's Discipline options are the stored values
    assert store.scope_ids(PID) == {rfi["id"]}


def test_bare_catalog_keeps_hashes():
    from backend.conditions.fields import with_value_lists
    from backend.catalog import load_catalog
    store = InMemoryStore()
    store.create_project(PID, "Project", "acc", "a@nya.com")
    bare = load_catalog(store, PID)
    assert with_value_lists(bare, []).version == bare.version
    plain = cp.context(store, PID, only_for=[cp.scope_condition(store.get_project(PID))])
    full = cp.context(store, PID)
    defn = cp.received_definition(store, PID)
    assert cp.received_hash(defn, plain.tag_sets, plain.catalog.version,
                            plain.connection_user_id) == cp.received_hash(
        defn, full.tag_sets, full.catalog.version, full.connection_user_id)


def test_received_rederive_limit_on_open_vs_background(clock, monkeypatch):
    store, acc = make_env(clock, [fx.make_rfi()])
    limits = []
    real = cp.rederive_received
    monkeypatch.setattr(cp, "rederive_received",
                        lambda s, p, limit=2000, ctx=None: limits.append(limit)
                        or real(s, p, limit, ctx=ctx))
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock, lookups=False, allow_full_fallback=False)
    assert res["status"] == "ok", res
    clock.advance(minutes=10)
    assert sync_(acc, store, "incremental", clock)["status"] == "ok"
    # the first sync sets the involvement hash: every received date re-derived (None)
    assert limits == [None, sync.ON_OPEN_REDERIVE_LIMIT, sync.REDERIVE_LIMIT]
    assert sync.ON_OPEN_REDERIVE_LIMIT == 200 and sync.REDERIVE_LIMIT == 2000


# ---------------------------------------------------------------- names from activity history

REMOVED_OPT = "7c1d2e3f-2222-4a5e-9a59-6a0f3e1c0abc"


def _name_entry(published, field_name, option_name):
    return {"id": f"n-{published}", "published": published, "verb": "update",
            "differences": [{"customAttributeId": NEW_ATTR, "propertyName": field_name + " ",
                             "oldValue": [],
                             "newValue": [{"name": option_name, "id": REMOVED_OPT}]}],
            "rfi": {"customAttributes": [{"id": NEW_ATTR, "values": [REMOVED_OPT]}]}}


def test_crawl_names_removed_field_from_history(clock):
    rfi = fx.make_rfi(customAttributes=[{"id": NEW_ATTR, "values": [REMOVED_OPT]}])
    store, acc = make_env(clock, [rfi])
    acc.activities[rfi["id"]] = [_name_entry("2026-03-01T00:00:00Z", "CCD Status", "Area 4"),
                                 _name_entry("2026-04-01T00:00:00Z", "02 - CCD Status",
                                             "Area 10")]
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert catalog_keys(store)[NEW_ATTR]["name_sync"] == "02 - CCD Status"
    opts = {(o["field_key"], o["option_id"]): o for o in store.get_catalog(PID, "rfi")["options"]}
    assert opts[(NEW_ATTR, REMOVED_OPT)]["name_sync"] == "Area 10"
    assert res["counts"]["names_from_history"] == 2


def test_crawl_history_names_failure_is_warning(clock, monkeypatch):
    from backend import history_names

    rfi = fx.make_rfi(customAttributes=[{"id": NEW_ATTR, "values": [REMOVED_OPT]}])
    store, acc = make_env(clock, [rfi])
    acc.activities[rfi["id"]] = [_name_entry("2026-03-01T00:00:00Z", "Area", "Area 4")]

    def boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(history_names, "apply", boom)
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning" and res["error"] is None
    assert "field names from activity history not updated" in res["warnings"]
    assert catalog_keys(store)[NEW_ATTR]["name_sync"] is None


# ---------------------------------------------------------------- closed RFIs in the views (Task 7)

def nya_co(**kw):
    """Open, assigned to someone else, NYA co-reviewer."""
    return other(coReviewers=[{"id": fx.NYA_USER_ID, "type": "user"}], **kw)


def derived(store, rid):
    return store.get_rfi_derived(PID, [rid])[rid]


def test_upserts_pass_involved_coreviewer_marks(clock, monkeypatch):
    co, mine, theirs = nya_co(), fx.make_rfi(), other()
    store, acc = make_env(clock, [co, mine, theirs])
    seen = []
    for name in ("upsert_search_rows", "upsert_detail_rows"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda *a, _real=real, **kw:
                            seen.append(kw.get("involved")) or _real(*a, **kw))
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert seen and all(fn is not None for fn in seen)
    got = derived(store, co["id"])
    assert got["nyaFirstSeenAt"] is not None and got["nyaSeenSource"] == "current"
    assert got["viewGroup"] == 1
    assert derived(store, mine["id"])["viewGroup"] == 1
    assert derived(store, theirs["id"])["nyaFirstSeenAt"] is None
    assert derived(store, theirs["id"])["viewGroup"] == 2


def test_unusable_received_rule_falls_back_to_assignee(clock, monkeypatch):
    monkeypatch.setattr(cp, "involvement_predicate",
                        lambda *a, **kw: CompileError(("bad rule",)))
    co, mine = nya_co(), fx.make_rfi()
    store, acc = make_env(clock, [co, mine])
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "warning" and res["error"] is None, res
    assert "received rule could not be evaluated" in res["warnings"]
    assert derived(store, mine["id"])["viewGroup"] == 1  # legacy: assigned to identity user
    assert derived(store, mine["id"])["nyaFirstSeenAt"] is not None
    assert derived(store, co["id"])["viewGroup"] == 2
    assert derived(store, co["id"])["nyaFirstSeenAt"] is None


def test_reconcile_search_stays_open_and_assigned_with_wide_scope(clock):
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [fx.make_rfi(), other(), closed])
    set_scope(store, {"all": []}, mode="conditions")  # every RFI: the hint would list all
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    acc.delete(closed["id"])  # a closed row: the narrow reconcile never lists it
    clock.advance(hours=1)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["mode"] == "incremental" and res["status"] == "ok", res
    assert [b["filter"] for b in reconcile_searches(acc)] == [
        {"status": OPEN, "assignedTo": [fx.NYA_USER_ID], "includeHidden": True}]
    assert closed["id"] not in detail_ids(acc)


def test_reopened_row_detail_refetched_and_retried(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [rfi])
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    assert store.get_rfi(PID, rfi["id"]).has_detail  # marked group 3: detail queue
    assert derived(store, rfi["id"])["viewGroup"] == 3

    clock.advance(hours=1)
    acc.edit(rfi["id"], status="open")
    acc.calls.clear()
    res = sync_(FailingDetails(acc, [rfi["id"]]), store, "incremental", clock)
    assert rfi["id"] in detail_ids(acc) and res["counts"]["detail_failed"] == 1
    got = derived(store, rfi["id"])
    assert got["viewGroup"] == 1 and got["detailStale"] is True

    clock.advance(hours=1)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert rfi["id"] in detail_ids(acc)
    assert derived(store, rfi["id"])["detailStale"] is False


def test_closed_rows_not_detail_fetched_beyond_cap(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 0)
    monkeypatch.setattr(sync, "INCREMENTAL_ACTIVITY_MAX_RFIS", 0)
    closed = [fx.make_rfi(status="closed") for _ in range(130)]
    store, acc = make_env(clock, closed)
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert len(detail_ids(acc)) == sync.DETAIL_DUE_MAX == 60
    assert res["counts"]["detail_due"] == 60
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert len(detail_ids(acc)) == 60 and res["counts"]["detail_due"] == 60
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert len(detail_ids(acc)) == 10
    assert all(store.get_rfi(PID, r["id"]).has_detail for r in closed)


def test_sync_end_applies_rule_change_in_order(clock, monkeypatch):
    from backend.conditions.history import LEGACY_RECEIVED
    co = nya_co()
    store, acc = make_env(clock, [co, fx.make_rfi()])
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    assert derived(store, co["id"])["viewGroup"] == 1

    order = []
    for name in ("rederive_received", "ensure_involvement", "ensure_scope"):
        real = getattr(cp, name)
        monkeypatch.setattr(cp, name, lambda *a, _n=name, _real=real, **kw:
                            order.append((_n, kw.get("limit", "-"))) or _real(*a, **kw))
    version = store.get_settings_doc(PID, "received:rfi")["version"]
    store.put_settings_doc(PID, "received:rfi", LEGACY_RECEIVED, version, BY)
    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert order == [("rederive_received", None), ("ensure_involvement", "-"),
                     ("ensure_scope", "-")]
    assert res["counts"]["regrouped"] == 1 and res["counts"]["marked"] == 0
    assert {"rescoped", "received_rederived"} <= set(res["counts"])
    got = derived(store, co["id"])
    assert got["viewGroup"] == 2 and got["nyaFirstSeenAt"] is not None  # mark is sticky


def test_crawl_reads_group_1_rows_first(clock, monkeypatch):
    monkeypatch.setattr(sync, "FULL_ACTIVITY_MAX_RFIS", 1)
    co = nya_co()  # older, not a legacy candidate, but group 1 (co-reviewer)
    newer = other()
    store, acc = make_env(clock, [co, newer])
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    reads = [arg for name, arg in acc.calls if name == "rfi_activities"]
    assert reads == [co["id"]]


# ---------------------------------------------------------------- D5: a raising received rule

def test_with_nya_now_logs_a_raising_rule_once_per_run(clock, caplog):
    store, acc = make_env(clock)
    run = sync._Run(acc, store, PID, "incremental", InMemoryLock(), executor=None, now=clock,
                    max_attempts=sync.DEFAULT_MAX_ATTEMPTS)

    def broken(_row):
        raise ValueError("rule broke")

    run.involved_fn = broken
    row = fx.make_rfi(status="open")
    with caplog.at_level("WARNING", logger="backend.sync"):
        assert run._with_nya_now(row, fx.NYA_USER_ID) is False  # still "not with NYA"
        assert run._with_nya_now(row, fx.NYA_USER_ID) is False
    logged = [r for r in caplog.records if "received rule failed" in r.getMessage()]
    assert len(logged) == 1 and logged[0].exc_info is not None


# ---------------------------------------------------------------- C4 / C3: loud partial reads

class _CappedAcc(FakeAcc):
    """A FakeAcc whose activity / comment reads say they stopped at the page cap (as
    `AccClient.truncations` does: path template -> count, cumulative per client)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.truncations = Counter({"construction/rfis/v3/projects/{id}/rfis": 4})  # before

    def rfi_activities(self, rfi_id):
        self.truncations["construction/rfis/v3/projects/{id}/rfis/{id}/activities"] += 1
        return super().rfi_activities(rfi_id)

    def rfi_comments(self, rfi_id):
        self.truncations["construction/rfis/v3/projects/{id}/rfis/{id}/comments"] += 1
        return super().rfi_comments(rfi_id)


def test_sync_warns_when_acc_lists_were_cut_at_the_page_limit(clock):
    rfis = [fx.make_rfi(), fx.make_rfi()]
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")
    store.replace_connection(PID, "access", "refresh", 3600, fx.NYA_USER_ID, "NYA")
    acc = _CappedAcc(rfis, types=fx.RFI_TYPES, now=clock)

    res = sync_(acc, store, "full", clock)

    assert res["status"] == "warning"
    cut = [w for w in res["warnings"] if "cut at the page limit" in w]
    assert cut == ["some ACC lists were cut at the page limit (the rest was not read): "
                   "activity logs 2, comments 2"]  # only this run's growth; plain words
    assert res["counts"]["acc_truncated"] == 4
    assert "construction" not in cut[0] and rfis[0]["id"] not in cut[0]


def test_sync_without_new_cuts_adds_no_truncation_warning(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    acc.truncations = Counter({"construction/rfis/v3/projects/{id}/rfis/{id}/activities": 3})
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok" and "acc_truncated" not in res["counts"]


def test_sync_warns_on_unparseable_activity_entries(clock):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    acc.activities[rfi["id"]] = [_assign_entry("2026-03-01T08:00:00Z", fx.NYA_USER_ID),
                                 {"published": "not a time"}, "not an entry"]
    res = sync_(acc, store, "full", clock)
    assert res["counts"]["activity_unparseable"] == 2
    assert ("activity log: 2 entries could not be read (unexpected format) and were left out"
            in res["warnings"])
    assert res["counts"]["activity_rfis"] == 1  # the log itself is still stored


# ---------------------------------------------------------------- sync run history (Task 5)

def test_run_sync_records_run_ok_with_counts_and_durations(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    res = sync_(acc, store, "full", clock, trigger="manual")
    assert res["status"] == "ok" and isinstance(res["runId"], int)
    run = store.get_sync_run(res["runId"])
    assert (run["kind"], run["trigger"], run["status"]) == ("full", "manual", "ok")
    assert run["changed"] == res["changed"] and run["counts"] == res["counts"]
    assert run["durations_ms"]["total"] == res["durations_ms"]["total"]
    assert run["finished_at"] is not None and run["app_version"]
    res2 = sync_(acc, store, "incremental", clock)  # default trigger: cli
    assert store.get_sync_run(res2["runId"])["trigger"] == "cli"


def test_run_sync_records_error_run_with_truncated_error(clock):
    store, acc = make_env(clock, [fx.make_rfi()])

    class Broken(WrappedAcc):
        def rfi_types(self):
            raise RuntimeError("x" * 2000)

    res = sync_(Broken(acc), store, "full", clock)
    assert res["status"] == "error"
    run = store.get_sync_run(res["runId"])
    assert run["status"] == "error" and run["error"] == "x" * sync.MAX_ERROR_LEN


def test_run_sync_skip_records_no_run(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    res = sync_(acc, store, "incremental", clock, allow_full_fallback=False)
    assert (res["status"], res["runId"]) == ("skipped", None)
    res = run_sync(acc, store, PID, "full", now=clock, expect_platform="plat-x")
    assert (res["status"], res["runId"]) == ("skipped", None)
    assert store.list_sync_runs(None, None, 50, None) == []


def test_run_sync_continues_when_begin_sync_run_fails(clock, caplog, monkeypatch):
    import logging
    store, acc = make_env(clock, [fx.make_rfi()])

    def boom(*a):
        raise RuntimeError("history down")

    monkeypatch.setattr(store, "begin_sync_run", boom)
    with caplog.at_level(logging.WARNING, logger="backend.sync"):
        res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok" and res["runId"] is None
    assert any("sync run history: begin failed" in r.getMessage() for r in caplog.records)


def test_run_sync_continues_when_finish_sync_run_fails(clock, caplog, monkeypatch):
    import logging
    store, acc = make_env(clock, [fx.make_rfi()])

    def boom(*a):
        raise RuntimeError("history down")

    monkeypatch.setattr(store, "finish_sync_run", boom)
    with caplog.at_level(logging.WARNING, logger="backend.sync"):
        res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok" and isinstance(res["runId"], int)
    assert store.get_sync_run(res["runId"])["status"] == "running"  # the next begin sweeps it
    assert any("sync run history: finish failed" in r.getMessage() for r in caplog.records)


def test_sync_thread_lines_carry_run_id(clock, caplog):
    import logging
    store, acc = make_env(clock, [fx.make_rfi()])

    class Noisy(WrappedAcc):
        def rfi_types(self):
            logging.getLogger("backend.sync").info("inside the run")
            return self.inner.rfi_types()

    with caplog.at_level(logging.INFO):
        res = sync_(Noisy(acc), store, "full", clock)
    (rec,) = [r for r in caplog.records if r.getMessage() == "inside the run"]
    assert rec.run == res["runId"] is not None
    from backend import obs
    assert obs.sync_run.get() is None  # reset after the run


class StatsAcc(WrappedAcc):
    """Counts each search as an ACC call (as the real client's http layer does)."""

    def __init__(self, inner, pid):
        super().__init__(inner)
        self.pid = pid

    def search_rfis(self, body):
        from backend.acc import stats as acc_stats
        acc_stats.record_call(self.pid, "POST", "https://x/construction/rfis/v3/search", 200)
        return self.inner.search_rfis(body)


def test_cli_sync_records_cli_trigger_and_acc_calls(monkeypatch, capsys, clock):
    pid, store, acc = _cli_project(clock)
    monkeypatch.setattr(sync, "_build", lambda project_id: (StatsAcc(acc, pid), store, None,
                                                            "plat-b"))
    assert sync.main(["--project", pid, "--mode", "full"]) == 0
    res = json.loads(capsys.readouterr().out.strip())
    run = store.get_sync_run(res["runId"])
    assert run["trigger"] == "cli" and run["acc_calls"] >= 1
    assert run["acc_calls"] == sum(run["acc"].values())


def test_cli_full_sync_prunes_old_runs(monkeypatch, capsys, clock):
    pid, store, acc = _cli_project(clock)
    old = store.begin_sync_run(pid, "incremental", "scheduled", None)
    store.finish_sync_run(old, "ok", 0, {}, [], None, {})
    clock.advance(days=91)
    monkeypatch.setattr(sync, "_utcnow", clock)
    monkeypatch.setattr(sync, "_build", lambda project_id: (acc, store, None, "plat-b"))
    assert sync.main(["--project", pid, "--mode", "full"]) == 0
    assert store.get_sync_run(old) is None


def test_cli_sync_error_path_writes_no_acc_numbers(monkeypatch, capsys, clock):
    pid, store, acc = _cli_project(clock)
    calls = []
    monkeypatch.setattr(store, "set_sync_run_acc", lambda *a: calls.append(a))

    def crash(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(sync, "_build", lambda project_id: (acc, store, None, "plat-b"))
    monkeypatch.setattr(sync, "run_sync", crash)
    assert sync.main(["--project", pid, "--mode", "full"]) == 1
    assert calls == [] and json.loads(capsys.readouterr().out.strip())["runId"] is None
