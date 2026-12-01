"""Task 6: sync job (FakeAcc + InMemoryStore only; never live ACC or a real database)."""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest

from backend import sync
from backend.errors import AccAuthExpired, AccError
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import FakeAcc, InMemoryLock, InMemoryStore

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
    closed1 = fx.make_rfi(status="closed")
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
    clock.advance(minutes=61)  # Task 8b: the types snapshot refreshes at most hourly
    sync_(acc, store, "incremental", clock)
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

def test_overlap_does_not_refetch_unchanged_detail(clock):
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


def test_types_snapshot_hourly(clock):
    store, acc = make_env(clock, [fx.make_rfi()])
    sync_(acc, store, "full", clock)
    assert store.get_config(PID, "rfi_types") == fx.RFI_TYPES
    assert store.get_config(PID, "rfi_types_at") is not None

    def type_calls():
        return [c for c in acc.calls if c[0] == "rfi_types"]

    acc.calls.clear()
    clock.advance(minutes=10)
    sync_(acc, store, "incremental", clock)
    clock.advance(minutes=40)
    sync_(acc, store, "incremental", clock)
    assert type_calls() == []  # within the hour: not refreshed

    clock.advance(minutes=11)  # 61 min since the snapshot
    sync_(acc, store, "incremental", clock)
    assert len(type_calls()) == 1

    # missing snapshot -> always taken, even within the hour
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

    clock.advance(hours=1)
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
