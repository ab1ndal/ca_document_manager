"""The submittal sync (`backend.sync_submittals`, plan Task 6): InMemoryStore (and the Postgres
store for the `store`-fixture tests, no -n) + a FakeSubmittalSource defined here. Never live
ACC. RFI state, runs and locks are never touched by a submittal run."""
from __future__ import annotations

import dataclasses
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import submittal_fields, sync_submittals as ss
from backend.sources.submittals import (ItemPage, Party, ReviewStep, ReviewTask, Revision,
                                        SourceAccount, SourceError, SubmittalFile,
                                        SubmittalLookups, record_json)
from tests import fixtures as fx

UTC = timezone.utc
P = "sub-1"
HUB, PLAT = "b.hub-1", "plat-a"
BY = "admin@nya.com"
NYA_U = fx.NYA_USER_ID
NYA_C = "C-NYA"
OTHER_U = "U-OTHER"
T0 = datetime(2026, 11, 20, 9, 30, tzinfo=UTC)


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


@pytest.fixture(autouse=True)
def _fresh_cursor(monkeypatch):
    monkeypatch.setattr(ss, "_ON_OPEN_CURSOR", {})


# ---------------------------------------------------------------- the fake source

def rec(sid: str, *, state="in_review", revision=1, ball=(), updated=T0, number="auto",
        title=None, manager=None, status_label="auto", unmapped=(), received=None):
    """A SubmittalRecord. `ball`: (kind, id[, name]) tuples."""
    parties = tuple(Party(b[0], b[1], b[2] if len(b) > 2 else None) for b in ball)
    return dataclasses.replace(
        ss._EMPTY_RECORD, source="fake", source_id=sid,
        number=f"S-{sid}" if number == "auto" else number, number_sort=sid,
        title=title or f"Item {sid}", state=state,
        status_label=(state.title() if status_label == "auto" else status_label),
        revision=revision, updated_at=updated, ball_in_court=parties,
        manager=Party(*manager) if manager else None, received_from_submitter=received,
        unmapped_filled=tuple(unmapped), raw={"id": sid})


def task(kind, pid, status="completed", *, responded=None):
    return ReviewTask(source_id=f"t-{kind}-{pid}", party=Party(kind, pid), status=status,
                      required=True, response_key=None, response_comment=None,
                      started_at=T0, responded_at=responded, completed_at=None, due_date=None)


def rev(n, tasks=(), *, started=True, step_status="in_progress"):
    step = ReviewStep(source_id=f"st-{n}", number=1, status=step_status,
                      started_at=T0 if started else None, completed_at=None, due_date=None,
                      tasks=tuple(tasks))
    return Revision(number=n, steps=(step,), received_from_submitter=None, returned_at=None,
                    response_key=None, manager=None)


class FakeSource:
    name = "fake"

    def __init__(self, records=(), revisions=None, files=None, *, parties=None,
                 company_known=True, notes=()):
        self.records = {r.source_id: r for r in records}
        self.revs = dict(revisions or {})
        self.file_map = dict(files or {})
        self.by_id: dict = {}
        self.hidden: set[str] = set()
        self.total_extra = 0
        self.acct = SourceAccount(NYA_U, frozenset(parties or {("user", NYA_U)}),
                                  company_known, tuple(notes))
        self.cached = None
        self.lk = SubmittalLookups(party_names={f"company:{NYA_C}": "NYA",
                                                "company:C1": "Company One"})
        self.calls = 0
        self.log: list[tuple] = []
        self.mu = threading.Lock()
        self.list_hook = None
        self.list_error = None
        self.account_error = None
        self.workers = 2
        self.repeat_pages = 0  # k > 0: the plain list repeats its first row k times, hiding
        # the k rows after it (the total stays right: ACC's unsorted paging, check 6)

    def _call(self, name, arg=None):
        with self.mu:
            self.calls += 1
            self.log.append((name, arg))

    def names(self, what):
        return [a for n, a in self.log if n == what]

    def list_items(self, *, updated_from, offset, state=None):
        if state is None:
            self._call("list", updated_from)
        else:
            self._call("list_state", state)
        if self.list_hook:
            self.list_hook()
        if self.list_error:
            raise self.list_error
        rows = [r for sid, r in sorted(self.records.items())
                if sid not in self.hidden
                and (r.state != "void" if state is None
                     else r.state in (state if isinstance(state, tuple) else (state,)))
                and (updated_from is None or (r.updated_at and r.updated_at.date()
                                              >= updated_from))]
        total = len(rows)
        if self.repeat_pages and state is None:  # an unsorted source: rows repeat, some hide
            k = self.repeat_pages
            rows = rows[:1] * (k + 1) + rows[k + 1:]
        page = rows[offset:offset + 50]
        nxt = offset + len(page)
        return ItemPage(tuple(page), total + self.total_extra,
                        nxt if nxt < len(rows) else None)

    def item(self, sid):
        self._call("item", sid)
        if sid in self.by_id:
            v = self.by_id[sid]
            if isinstance(v, Exception):
                raise v
            return v
        return self.records.get(sid)

    def revisions(self, sid, *, known=(), current=None):
        self._call("revisions", sid)
        v = self.revs.get(sid, ())
        if isinstance(v, Exception):
            raise v
        return v

    def files(self, sid):
        self._call("files", sid)
        v = self.file_map.get(sid, ())
        if isinstance(v, Exception):
            raise v
        return v

    def lookups(self):
        self._call("lookups")
        return self.lk

    def account(self, *, refresh=True):
        if not refresh and self.cached is not None:
            return self.cached
        self._call("account")
        if self.account_error:
            raise self.account_error
        self.cached = self.acct
        return self.acct

    def download_url(self, source_id, ref):  # pragma: no cover - not used by the sync
        raise SourceError("not_found")

    def crawl_workers(self, now):
        return self.workers


# ---------------------------------------------------------------- helpers

def env(store, pid=P):
    store.create_project(pid, "Subs", "acc", BY)
    store.set_platform_project(pid, HUB, PLAT, "Plat", "US", BY)
    store.replace_connection(pid, "at", "rt", 3600, NYA_U, "NYA")
    store.set_item_kinds(pid, ["rfi", "submittal"], BY)
    return pid


def sync(source, store, clock, mode="full", **kw):
    kw.setdefault("expect_platform", PLAT)
    return ss.run_submittal_sync(source, store, P, mode, now=clock, **kw)


def derived(store, sid):
    return store.get_submittal_derived(P, sid) or {}


def marked(store, sid):
    return derived(store, sid).get("nya_first_seen_at") is not None


def group(store, sid):
    return derived(store, sid).get("view_group")


def sub_state(store, mode="full"):
    return store.get_sync_state(P, mode, item_kind="submittal") or {}


# ====================================================================== full sync

def test_full_sync_inserts_and_marks(store, clock):
    env(store)
    src = FakeSource(
        [rec("1", ball=[("user", NYA_U)]), rec("2", ball=[("user", OTHER_U)]),
         rec("3", ball=[("user", OTHER_U)])],
        revisions={"2": (rev(1, [task("company", NYA_C)]),)},
        parties={("user", NYA_U), ("company", NYA_C)})
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    assert res["mode"] == "full" and res["counts"]["inserted"] == 3
    assert marked(store, "1") and group(store, "1") == 1
    assert derived(store, "1")["nya_seen_source"] == "list"
    assert marked(store, "2") and group(store, "2") == 2  # reviewed (done): open, with others
    assert derived(store, "2")["nya_seen_source"] == "detail"
    assert not marked(store, "3")
    assert store.item_group_counts(P, "submittal") == {1: 1, 2: 1, 3: 0}
    # the RFI state and runs are untouched
    assert store.get_sync_state(P, "full") is None
    assert store.list_sync_runs([P], None, 50, None) == []
    assert [r["item_kind"] for r in store.list_sync_runs([P], None, 50, None,
                                                         item_kind=None)] == ["submittal"]


def test_company_ball_in_court_sets_mark(store, clock):
    env(store)
    src = FakeSource([rec("1", ball=[("company", NYA_C)]), rec("2", ball=[("role", "R9")])],
                     parties={("user", NYA_U), ("company", NYA_C)})
    assert sync(src, store, clock)["status"] == "ok"
    assert marked(store, "1") and group(store, "1") == 1
    assert derived(store, "1")["nya_seen_by"] == [f"account:company:{NYA_C}"]
    assert not marked(store, "2")


def test_missing_from_list_read_by_id(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec(s, ball=[("user", NYA_U)]) for s in "ABCDE"])
    assert sync(src, store, clock)["status"] == "ok"
    src.hidden = {"B", "C"}
    src.by_id = {"B": rec("B", state="void"), "C": None}
    clock.advance(hours=1)
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    b, c = store.get_submittal(P, "B"), store.get_submittal(P, "C")
    assert b.state == "void" and b.ignored and b.deleted_at is None
    assert c.deleted_at is not None
    assert res["counts"]["deleted"] == 1 and res["counts"]["void"] == 1
    # over the cap: nothing read, nothing deleted, a warning with the count
    src.hidden = {"B", "C", "D", "E"}
    src.log.clear()
    res = sync(src, store, clock, by_id_cap=0)
    assert res["status"] == "warning" and "missing_unread:2" in res["warnings"]
    assert store.get_submittal(P, "D").deleted_at is None
    assert src.names("item") == []
    # stored void items missing from the list are never read by id
    voids = [rec(f"v{i:03d}") for i in range(150)]
    src2 = FakeSource(voids)
    store2_pid = "sub-2"
    env(store, store2_pid)
    assert ss.run_submittal_sync(src2, store, store2_pid, "full", expect_platform=PLAT,
                                 now=clock)["status"] == "ok"
    for r in voids:
        src2.records[r.source_id] = dataclasses.replace(r, state="void")
    assert ss.run_submittal_sync(src2, store, store2_pid, "full", expect_platform=PLAT,
                                 now=clock, by_id_cap=200)["status"] == "ok"
    assert all(store.get_submittal(store2_pid, r.source_id).state == "void" for r in voids)
    src2.log.clear()
    res = ss.run_submittal_sync(src2, store, store2_pid, "full", expect_platform=PLAT,
                                now=clock)
    assert res["status"] == "ok" and not any(w.startswith("missing_unread")
                                             for w in res["warnings"])
    assert src2.names("item") == []


def test_incremental_without_watermark_runs_full(store, clock):
    env(store)
    src = FakeSource([rec("1")])
    res = sync(src, store, clock, mode="incremental")
    assert res["status"] == "ok" and res["mode"] == "full"
    assert src.names("list") == [None]
    assert sub_state(store, "incremental")["watermark"] == T0
    # on open never runs a full one
    store2 = "sub-3"
    env(store, store2)
    res = ss.run_submittal_sync(src, store, store2, "incremental", expect_platform=PLAT,
                                now=clock, profile="on_open")
    assert (res["status"], res["error"]) == ("skipped", ss.FULL_SYNC_REQUIRED)


def test_count_mismatch_no_deletes(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("A"), rec("B")])
    assert sync(src, store, clock)["status"] == "ok"
    src.hidden = {"B"}
    src.total_extra = 1
    src.log.clear()
    res = sync(src, store, clock)
    assert res["status"] == "warning" and ss.SEARCH_COUNT_MISMATCH in res["warnings"]
    assert store.get_submittal(P, "B").deleted_at is None
    assert src.names("item") == ["B"]  # the item the short list missed is read by id
    assert sub_state(store)["last_success_at"] is not None


def test_repeated_rows_deduped_and_recovered(memory_store, clock):
    """Task 0 check 6: an unsorted list repeats rows across pages and so hides others. The run
    keeps each id once and lists state by state for the hidden ones: nothing is dropped."""
    store = memory_store
    env(store)
    src = FakeSource([rec(f"{i:04d}", state="in_review" if i % 2 else "closed")
                      for i in range(120)])
    src.repeat_pages = 5  # the first row 6 times, rows 1-5 never listed
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    assert res["counts"]["list_repeats"] == 5 and res["counts"]["list_recovered"] == 5
    assert res["counts"]["listed"] == 120
    assert all(store.get_submittal(P, f"{i:04d}") is not None for i in range(120))
    assert {"in_review", "closed"} <= set(src.names("list_state"))
    assert src.names("item") == []  # nothing left to read by id


def test_short_list_keeps_incremental_watermark(memory_store, clock):
    """Still short after the recovery: a warning, and an incremental run keeps its watermark
    so the window is listed again (never a silently skipped change)."""
    store = memory_store
    env(store)
    wm = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    src = FakeSource([rec("1", updated=wm)])
    assert sync(src, store, clock)["status"] == "ok"
    src.records["2"] = rec("2", updated=wm + timedelta(hours=5))
    src.total_extra = 1
    res = sync(src, store, clock, mode="incremental", profile="manual")
    assert res["status"] == "warning" and ss.SEARCH_COUNT_MISMATCH in res["warnings"]
    assert store.get_submittal(P, "2") is not None  # what was listed is stored
    assert sub_state(store, "incremental")["watermark"] == wm
    src.total_extra = 0
    assert sync(src, store, clock, mode="incremental", profile="manual")["status"] == "ok"
    assert sub_state(store, "incremental")["watermark"] == wm + timedelta(hours=5)


def test_short_full_list_holds_watermark_and_reads_missing(memory_store, clock):
    """A full run still short after the recovery keeps the incremental watermark (no newer
    stamp skips the items the list missed) and reads the missed stored items by id."""
    store = memory_store
    env(store)
    wm = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    src = FakeSource([rec("A", updated=wm), rec("B", updated=wm)])
    assert sync(src, store, clock)["status"] == "ok"
    assert sub_state(store, "incremental")["watermark"] == wm
    src.records["A"] = rec("A", updated=wm + timedelta(hours=5))
    src.records["B"] = rec("B", updated=wm, title="Changed by id")
    src.hidden = {"B"}
    src.total_extra = 1
    src.log.clear()
    res = sync(src, store, clock)
    assert res["status"] == "warning" and ss.SEARCH_COUNT_MISMATCH in res["warnings"]
    assert src.names("item") == ["B"]
    assert store.get_submittal(P, "B").title == "Changed by id"
    assert sub_state(store, "incremental")["watermark"] == wm


def test_recovery_with_item_created_mid_run_counts_as_complete(memory_store, clock):
    """Recovery can add an item created after the first total was read: more than the total
    is complete, so an incremental run moves its watermark on."""
    store = memory_store
    env(store)
    wm = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    src = FakeSource([rec(f"{i:04d}", updated=wm) for i in range(120)])
    assert sync(src, store, clock)["status"] == "ok"
    newer = wm + timedelta(hours=2)
    src.records = {sid: rec(sid, updated=newer) for sid in src.records}
    src.repeat_pages = 5

    def created_mid_run():
        if src.names("list_state") and "9999" not in src.records:
            src.records["9999"] = rec("9999", updated=newer)
    src.list_hook = created_mid_run
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="manual")
    assert res["status"] == "ok", res
    assert ss.SEARCH_COUNT_MISMATCH not in res["warnings"]
    assert res["counts"]["list_recovered"] == 6
    assert store.get_submittal(P, "9999") is not None
    assert sub_state(store, "incremental")["watermark"] == newer


def test_full_run_lists_void_items(memory_store, clock):
    """S2 holds (`filter[stateId]=void` lists void items): a full run pages the void list and
    marks stored items void without reading them by id; never-stored void items stay out."""
    store = memory_store
    env(store)
    src = FakeSource([rec("A"), rec("B")])
    assert sync(src, store, clock)["status"] == "ok"
    src.records["B"] = dataclasses.replace(src.records["B"], state="void")
    src.records["Z"] = rec("Z", state="void")
    src.log.clear()
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    assert "void" in src.names("list_state")
    assert store.get_submittal(P, "B").state == "void"
    assert store.get_submittal(P, "Z") is None
    assert src.names("item") == []
    assert res["counts"]["void_listed"] == 2 and res["counts"]["void"] == 1


def test_incremental_window_and_watermark(memory_store, clock):
    store = memory_store
    env(store)
    wm = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
    src = FakeSource([rec("1", updated=wm), rec("2", updated=wm - timedelta(days=9))])
    assert sync(src, store, clock)["status"] == "ok"
    assert sub_state(store, "incremental")["watermark"] == wm
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="manual")
    assert res["status"] == "ok" and res["mode"] == "incremental"
    assert src.names("list")[0] == date(2026, 12, 3)
    src.list_error = RuntimeError("boom")
    res = sync(src, store, clock, mode="incremental", profile="manual")
    assert res["status"] == "error"
    assert sub_state(store, "incremental")["watermark"] == wm


def test_unchanged_sync_keeps_generation(store, clock):
    env(store)
    src = FakeSource([rec("1", ball=[("user", NYA_U)]), rec("2")],
                     revisions={"2": (rev(1, [task("user", NYA_U)]),)},
                     files={"1": (SubmittalFile("f1", "a.pdf", "submission", 1, True, False,
                                                T0),)})
    assert sync(src, store, clock)["status"] == "ok"
    gen = store.view_generation(P, "submittal")
    versions = store.item_versions(P, "submittal")
    clock.advance(minutes=10)
    res = sync(src, store, clock)
    assert res["status"] == "ok" and res["counts"].get("changed", 0) == 0, res
    assert store.view_generation(P, "submittal") == gen
    assert store.item_versions(P, "submittal") == versions


# ====================================================================== open pass + slice

def _open_pass_env(store, clock):
    env(store)
    old = T0 - timedelta(days=30)
    x = rec("X", ball=[("user", OTHER_U)], updated=old, manager=("user", NYA_U))
    y = rec("Y", updated=T0)
    src = FakeSource([x, y])
    assert sync(src, store, clock)["status"] == "ok"
    assert marked(store, "X") and group(store, "X") == 2
    return src, x


def test_open_pass_follows_ball_without_updated_at(store, clock):
    src, x = _open_pass_env(store, clock)
    src.records["X"] = dataclasses.replace(x, ball_in_court=(Party("user", NYA_U),))
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert group(store, "X") == 1
    # back to others, then on open within the budget
    src.records["X"] = x
    assert sync(src, store, clock, mode="incremental", profile="background")["status"] == "ok"
    assert group(store, "X") == 2
    src.records["X"] = dataclasses.replace(x, ball_in_court=(Party("user", NYA_U),))
    before = src.calls
    res = sync(src, store, clock, mode="incremental", profile="on_open")
    assert res["status"] == "ok", res
    assert group(store, "X") == 1
    assert src.calls - before <= ss.ON_OPEN_CALL_BUDGET
    # a quiet open pass moves nothing
    gen = store.view_generation(P, "submittal")
    assert sync(src, store, clock, mode="incremental", profile="background")["status"] == "ok"
    assert store.view_generation(P, "submittal") == gen


def test_open_pass_lists_open_states_only(store, clock):
    src, x = _open_pass_env(store, clock)
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert src.names("list_state") == [ss.OPEN_PASS_STATES]  # never the whole list
    assert len(src.names("list")) == 1 and src.names("list")[0] is not None  # the window
    assert not src.names("item")
    assert "open_filter_fallback" not in res["counts"]


def test_open_pass_reads_by_id_a_stored_open_item_closed_quietly(store, clock):
    src, x = _open_pass_env(store, clock)
    # closed in the source without a move of updatedAt: not in the window, not in the open list
    src.records["X"] = dataclasses.replace(x, state="closed")
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert src.names("item") == ["X"] and res["counts"]["open_by_id"] == 1
    assert group(store, "X") == 3 and store.get_submittal(P, "X").state == "closed"
    src.log.clear()  # stored closed now: never read again
    assert sync(src, store, clock, mode="incremental", profile="background")["status"] == "ok"
    assert not src.names("item")


def test_open_pass_by_id_gone_or_private_left_to_the_full_run(memory_store, clock):
    store = memory_store
    src, x = _open_pass_env(store, clock)
    src.hidden.add("X")
    src.by_id["X"] = None  # deleted
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert res["counts"]["open_by_id_gone"] == 1
    assert "X" in store.submittal_live_ids(P)  # step 5 of the full run marks it deleted
    src.by_id["X"] = SourceError("failed", status=500)
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "warning" and "open_read_failed:1" in res["warnings"]
    src.by_id["X"] = SourceError("forbidden", status=403)
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["counts"]["open_by_id_forbidden"] == 1 and res["counts"]["inaccessible"] == 1
    assert store.get_submittal(P, "X").inaccessible_at is not None
    src.log.clear()  # marked private: later open passes skip it (never toward the cap)
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert not src.names("item") and "open_by_id" not in res["counts"]


def test_open_pass_by_id_stops_on_rate_limit(memory_store, clock):
    store = memory_store
    env(store)
    old = T0 - timedelta(days=30)
    recs = [rec(f"Q{i}", ball=[("user", OTHER_U)], updated=old, manager=("user", NYA_U))
            for i in range(3)]
    src = FakeSource(recs + [rec("Y", updated=T0)])  # Y moves the watermark past them
    assert sync(src, store, clock)["status"] == "ok"
    for r in recs:  # all three closed quietly
        src.records[r.source_id] = dataclasses.replace(r, state="closed")
    src.by_id["Q1"] = SourceError("rate_limited", status=429)
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert ss.OPEN_PASS_RATE_LIMITED in res["warnings"]
    assert src.names("item") == ["Q0", "Q1"]  # stopped at the 429, Q2 never tried
    assert res["counts"]["open_by_id"] == 2
    assert group(store, "Q0") == 3  # the read before the 429 is kept
    assert store.get_submittal(P, "Q2").state != "closed"


def test_open_pass_by_id_guards_between_reads(memory_store, clock, monkeypatch):
    store = memory_store
    src, x = _open_pass_env(store, clock)
    src.records["X"] = dataclasses.replace(x, state="closed")
    calls = []
    real = ss._Run.guard

    def guard(self):
        calls.append([n for n, _ in src.log].count("item"))
        return real(self)
    monkeypatch.setattr(ss._Run, "guard", guard)
    src.log.clear()
    assert sync(src, store, clock, mode="incremental", profile="background")["status"] == "ok"
    assert 0 in calls and 1 in calls  # before the first by-id read and before writing it


def test_open_pass_too_many_missing_lists_everything(memory_store, clock, monkeypatch):
    store = memory_store
    src, x = _open_pass_env(store, clock)
    monkeypatch.setattr(ss, "OPEN_MISSING_BY_ID_CAP", 0)
    src.records["X"] = dataclasses.replace(x, state="closed")
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert res["counts"]["open_filter_fallback"] == 1
    assert None in src.names("list") and not src.names("item")  # the whole list instead
    assert group(store, "X") == 3


def test_open_pass_short_open_list_lists_everything(memory_store, clock):
    store = memory_store
    src, x = _open_pass_env(store, clock)

    class Short(FakeSource):
        def list_items(self, *, updated_from, offset, state=None):
            page = super().list_items(updated_from=updated_from, offset=offset, state=state)
            if isinstance(state, tuple):  # the open list says one more than it holds
                return dataclasses.replace(page, total=page.total + 1)
            return page
    short = Short(list(src.records.values()))
    short.records["X"] = dataclasses.replace(x, ball_in_court=(Party("user", NYA_U),))
    res = sync(short, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert res["counts"]["open_filter_fallback"] == 1 and None in short.names("list")
    assert group(store, "X") == 1


def test_open_pass_without_the_filter_lists_everything(memory_store, clock, monkeypatch):
    store = memory_store
    src, x = _open_pass_env(store, clock)
    monkeypatch.setattr(ss, "OPEN_STATE_FILTER_PROVED", False)
    src.records["X"] = dataclasses.replace(x, ball_in_court=(Party("user", NYA_U),))
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok", res
    assert not src.names("list_state") and None in src.names("list")
    assert group(store, "X") == 1


def test_run_durations_name_each_step(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(3))
    full = sync(src, store, clock)
    assert {"lookups", "load_stored", "list", "upsert", "void_list", "by_id", "detail",
            "files", "total"} <= set(full["durations_ms"]), full["durations_ms"]
    inc = sync(src, store, clock, mode="incremental", profile="background")
    assert {"lookups", "load_stored", "list", "upsert", "open_pass", "detail", "files",
            "total"} <= set(inc["durations_ms"]), inc["durations_ms"]
    assert all(isinstance(v, int) and v >= 0 for v in inc["durations_ms"].values())


def test_list_pages_fetched_in_parallel_same_records(memory_store, clock):
    store = memory_store
    env(store)
    threads: set[str] = set()

    class Slow(FakeSource):
        def list_items(self, **kw):
            with self.mu:
                threads.add(threading.current_thread().name)
            time.sleep(0.01)
            return super().list_items(**kw)
    src = Slow(_many(420))
    res = sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)
    assert res["status"] == "ok" and res["counts"]["listed"] == 420
    assert len(store.submittal_live_ids(P)) == 420
    assert any(t.startswith("page-ahead") for t in threads)
    assert len(src.names("list")) == 9  # each page once


def test_list_pages_one_at_a_time_under_a_call_budget(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(300))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    src.records = {sid: dataclasses.replace(r, updated_at=T0 + timedelta(days=2))
                   for sid, r in src.records.items()}
    threads: set[str] = set()
    src.list_hook = lambda: threads.add(threading.current_thread().name)
    clock.advance(days=3)
    res = sync(src, store, clock, mode="incremental", profile="on_open")
    assert res["counts"].get("budget_stopped") or res["status"] == "ok"
    assert threads == {threading.current_thread().name}


def test_open_slice_rereads_detail_when_task_changes(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("X", ball=[("user", OTHER_U)]), rec("Y", ball=[("user", NYA_U)])],
                     revisions={"X": (rev(1, [task("user", OTHER_U, "in_progress")]),)})
    assert sync(src, store, clock)["status"] == "ok"
    assert not marked(store, "X")
    src.revs["X"] = (rev(1, [task("user", NYA_U, "in_progress")]),)
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok"
    assert marked(store, "X") and group(store, "X") == 1


# ====================================================================== kinds side by side

def test_concurrent_kinds_both_ok(memory_store, clock):
    from backend.sync import NO_PICK_CHECK, run_sync
    from tests.fakes import FakeAcc

    store = memory_store
    env(store)
    entered, release = threading.Event(), threading.Event()

    def hook():
        if not entered.is_set():
            entered.set()
            assert release.wait(10)

    src = FakeSource([rec("1", ball=[("user", NYA_U)])])
    src.list_hook = hook
    out = {}
    t = threading.Thread(target=lambda: out.update(sub=sync(src, store, clock)))
    t.start()
    assert entered.wait(10)
    acc = FakeAcc([fx.make_rfi()], types=fx.RFI_TYPES, now=clock)
    rfi = run_sync(acc, store, P, "full", now=clock, expect_platform=NO_PICK_CHECK)
    release.set()
    t.join(10)
    assert rfi["status"] == "ok" and out["sub"]["status"] == "ok"
    runs = store.list_sync_runs([P], None, 50, None, item_kind=None)
    assert {(r["item_kind"], r["status"]) for r in runs} == {("rfi", "ok"),
                                                              ("submittal", "ok")}
    assert all(not r.get("stopped") for r in runs)
    assert [r["id"] for r in store.list_sync_runs([P], None, 50, None)] == [rfi["runId"]]
    assert store.get_sync_state(P, "full")["status"] == "ok"
    assert sub_state(store)["status"] == "ok"


def test_lock_busy_skips(store, clock):
    env(store)
    src = FakeSource([rec("1")])
    with store.try_sync_lock(P, kind="submittal") as held:
        assert held is not None
        res = sync(src, store, clock)
        assert res["status"] == "skipped" and src.calls == 0
    with store.try_sync_lock(P) as rfi:  # the RFI lock was never taken
        assert rfi is not None
    assert sub_state(store) == {}


def test_lock_passed_in_is_used(memory_store, clock, monkeypatch):
    store = memory_store
    env(store)
    src = FakeSource([rec("1")])
    with store.try_sync_lock(P, kind="submittal") as held:
        calls = []
        real = store.try_sync_lock
        monkeypatch.setattr(store, "try_sync_lock",
                            lambda *a, **k: calls.append(k) or real(*a, **k))
        res = sync(src, store, clock, lock=held, trigger="scheduled")
        assert res["status"] == "ok" and calls == []
        monkeypatch.setattr(store, "try_sync_lock", real)
        assert sync(src, store, clock)["status"] == "skipped"
    runs = store.list_sync_runs([P], None, 50, None, item_kind="submittal")
    assert runs[-1]["trigger"] == "scheduled"


def test_disabled_kind_or_changed_pick_skips(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1")])
    res = sync(src, store, clock, expect_platform="plat-b")
    assert (res["status"], res["error"]) == ("skipped", ss.PLATFORM_PICK_CHANGED)
    store.set_item_kinds(P, ["rfi"], BY)
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("skipped", ss.PLATFORM_PICK_CHANGED)
    assert src.calls == 0 and sub_state(store) == {}


# ====================================================================== warnings + errors

def test_company_unknown_warns(memory_store, clock):
    """An unknown NYA company matters only when a company / role takes part in an item."""
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("company", "C9")])], company_known=False,
                     notes=("nya_company_unknown", "admin_users_forbidden"))
    res = sync(src, store, clock)
    assert res["status"] == "warning"
    assert res["warnings"].count(ss.NYA_COMPANY_UNKNOWN) == 1
    # A11: the Admin read is refused to a consultant account: counted, never a warning
    assert "admin_users_forbidden" not in res["warnings"]
    assert res["counts"]["admin_users_forbidden"] == 1
    assert store.get_kind_state(P, "submittal")["company_role_known"] is False
    store.put_settings_doc(P, "nya_parties:submittal", [["company", "C1"]], 0, BY)
    res = sync(src, store, clock)
    assert ss.NYA_COMPANY_UNKNOWN not in res["warnings"]


def test_company_unknown_silent_when_every_party_is_a_person(memory_store, clock):
    """UCSF (Task 0 check 10): every ball-in-court party and review task is a person, so
    matching the connected account is enough: no warning, no notice (stored known)."""
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("user", OTHER_U)]), rec("2", ball=[("user", NYA_U)])],
                     revisions={"1": (rev(1, [task("user", OTHER_U)]),)},
                     company_known=False, notes=("nya_company_unknown",
                                                 "admin_users_forbidden"))
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    assert store.get_kind_state(P, "submittal")["company_role_known"] is True
    assert marked(store, "2") and not marked(store, "1")


def test_unknown_state_warns(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", state="unknown", status_label="Weird", ball=[("user", NYA_U)]),
                      rec("2", state="unknown", status_label="Weird")])
    res = sync(src, store, clock)
    assert res["status"] == "warning"
    assert res["warnings"].count("unknown_state:Weird") == 1
    assert store.get_submittal(P, "1").state == "unknown"
    assert group(store, "1") == 2  # never dropped: open, with others


def test_unmapped_source_field_warns(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", unmapped=("brandNewField",)),
                      rec("2", unmapped=("brandNewField",))])
    res = sync(src, store, clock)
    assert res["status"] == "warning"
    assert res["warnings"].count("unmapped_source_field:brandNewField") == 1
    assert store.get_submittal(P, "1") is not None


def test_detail_403_marks_inaccessible_once(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("user", NYA_U)])],
                     revisions={"1": SourceError("forbidden", status=403)})
    assert sync(src, store, clock)["status"] == "ok"
    first = store.get_submittal(P, "1").inaccessible_at
    assert first is not None and store.get_submittal(P, "1").ignored
    assert group(store, "1") is None
    clock.advance(hours=1)
    res = sync(src, store, clock)
    assert res["status"] == "ok" and res["counts"].get("detail_failed", 0) == 0
    assert store.get_submittal(P, "1").inaccessible_at == first
    src.revs["1"] = ()  # readable again: the mark is cleared by the next read
    assert sync(src, store, clock)["status"] == "ok"
    assert store.get_submittal(P, "1").inaccessible_at is None and group(store, "1") == 1


def test_detail_failing_stops(memory_store, clock):
    store = memory_store
    env(store)
    items = [rec(f"{i:02d}") for i in range(20)]
    src = FakeSource(items, revisions={r.source_id: SourceError("failed", status=500)
                                       for r in items})
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("error", ss.DETAIL_FAILING)
    assert sub_state(store, "incremental").get("watermark") is None
    assert sub_state(store)["last_success_at"] is None


def test_error_status_words(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1")])
    src.account_error = SourceError("not_supported", status=404)
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("error", ss.SUBMITTALS_UNAVAILABLE)
    src.account_error = SourceError("forbidden", status=403)
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("error", ss.SUBMITTALS_FORBIDDEN)
    runs = store.list_sync_runs([P], None, 50, None, item_kind="submittal")
    assert {r["status"] for r in runs} <= {"ok", "warning", "error", "skipped", "incomplete"}
    assert not {"partial", "failed"} & {r["status"] for r in runs}


def test_first_full_warning_counts_as_success(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("A"), rec("B", ball=[("company", "C9")])], company_known=False)
    src.total_extra = 3
    res = sync(src, store, clock)
    assert res["status"] == "warning"
    assert {ss.SEARCH_COUNT_MISMATCH, ss.NYA_COMPANY_UNKNOWN} <= set(res["warnings"])
    assert sub_state(store)["last_success_at"] is not None
    assert store.get_submittal(P, "A").deleted_at is None


# ====================================================================== detail crawls

def test_revisions_404_checks_by_id(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("A"), rec("B")],
                     revisions={"A": SourceError("not_found", status=404),
                                "B": SourceError("not_found", status=404)})
    src.by_id = {"A": None, "B": rec("B", state="void")}
    res = sync(src, store, clock)
    assert res["status"] == "ok", res
    assert store.get_submittal(P, "A").deleted_at is not None
    assert store.get_submittal(P, "B").state == "void"
    assert res["counts"].get("detail_failed", 0) == 0


def test_past_revision_reviewer_marks(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=1, ball=[("user", OTHER_U)])],
                     revisions={"1": (rev(0, [task("company", NYA_C)]),
                                      rev(1, [task("user", OTHER_U, "in_progress")]))},
                     parties={("user", NYA_U), ("company", NYA_C)})
    assert sync(src, store, clock)["status"] == "ok"
    d = derived(store, "1")
    assert d["nya_first_seen_at"] is not None and d["nya_seen_source"] == "detail"
    assert d["view_group"] == 2
    src.records["1"] = rec("1", revision=1, state="closed", ball=[])
    assert sync(src, store, clock)["status"] == "ok"
    assert group(store, "1") == 3


def test_received_responded_only_for_marked(memory_store, clock):
    store = memory_store
    env(store)
    responded = T0 + timedelta(days=2)
    src = FakeSource([rec("1"), rec("2")],
                     revisions={"1": (rev(1, [task("user", NYA_U, responded=responded)]),),
                                "2": (rev(1, [task("user", OTHER_U, responded=responded)]),)})
    assert sync(src, store, clock)["status"] == "ok"
    assert derived(store, "1")["received_at"] == T0
    assert derived(store, "1")["responded_at"] == responded
    assert derived(store, "2")["received_at"] is None


def test_crawl_workers_never_touch_store(memory_store, clock):
    store = memory_store
    env(store)
    items = [rec(f"{i:02d}") for i in range(20)]
    src = FakeSource(items, revisions={r.source_id: (rev(1, [task("user", NYA_U)]),)
                                       for r in items},
                     files={r.source_id: (SubmittalFile("f", "a.pdf", "submission", 1, True,
                                                        False, T0),) for r in items})
    src.workers = 3
    main = threading.get_ident()
    seen = set()

    class Recorder:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            attr = getattr(self._inner, name)
            if not callable(attr):
                return attr

            def call(*a, **k):
                seen.add((name, threading.get_ident()))
                return attr(*a, **k)
            return call

    worker_threads = set()
    real_rev = src.revisions

    def revisions(sid, *, known=(), current=None):
        worker_threads.add(threading.get_ident())
        return real_rev(sid, known=known, current=current)
    src.revisions = revisions
    res = ss.run_submittal_sync(src, Recorder(store), P, "full", expect_platform=PLAT,
                                now=clock)
    assert res["status"] == "ok" and res["counts"]["detail_read"] == 20
    assert main not in worker_threads  # the source was called from workers
    assert {t for _, t in seen} == {main}


def test_quiet_background_incremental_keeps_caches(store, clock):
    env(store)
    items = [rec(f"{i}", ball=[("user", NYA_U)] if i % 2 else [("user", OTHER_U)])
             for i in range(6)]
    src = FakeSource(items, revisions={r.source_id: (rev(1, [task("user", NYA_U,
                                                                  "in_progress")]),)
                                       for r in items},
                     files={r.source_id: (SubmittalFile("f", "a.pdf", "submission", 1, True,
                                                        False, T0),) for r in items})
    assert sync(src, store, clock)["status"] == "ok"
    assert sync(src, store, clock, mode="incremental", profile="background")["status"] == "ok"
    gen = store.view_generation(P, "submittal")
    versions = store.item_versions(P, "submittal")
    clock.advance(minutes=10)
    res = sync(src, store, clock, mode="incremental", profile="background")
    assert res["status"] == "ok"
    assert res["counts"].get("detail_read", 0) > 0  # the slice re-read them
    assert store.view_generation(P, "submittal") == gen
    assert store.item_versions(P, "submittal") == versions


# ====================================================================== caps + profiles

def _many(n, **kw):
    return [rec(f"{i:04d}", **kw) for i in range(n)]


def test_incremental_caps_before_first_read(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(300))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    assert src.names("revisions") == []
    assert store.get_sync_state(P, "full", item_kind="submittal")["detail_complete_at"] is None
    for profile in ("background", "manual", "on_open"):
        caps = ss.SUBMITTAL_CAPS[profile]
        src.log.clear()
        res = sync(src, store, clock, mode="incremental", profile=profile)
        assert res["status"] == "ok", (profile, res)
        assert 0 < len(src.names("revisions")) <= caps["detail"] + caps["slice"], profile
        assert len(src.names("files")) <= caps["files"]


def test_manual_profile_no_budget(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(300))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    src.log.clear()
    before = src.calls
    res = sync(src, store, clock, mode="incremental", profile="manual")
    assert res["status"] == "ok" and "budget_stopped" not in res["counts"]
    assert src.calls - before > ss.ON_OPEN_CALL_BUDGET
    assert src.names("lookups") and src.names("account")
    assert len(src.names("list")) == 6  # the window
    assert src.names("list_state") == [ss.OPEN_PASS_STATES] * 6  # the open states' pass


def test_on_open_call_budget(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(300))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    src.log.clear()
    before = src.calls
    res = sync(src, store, clock, mode="incremental", profile="on_open")
    assert res["status"] == "ok", res
    assert res["counts"].get("budget_stopped") == 1
    assert src.calls - before <= ss.ON_OPEN_CALL_BUDGET
    assert src.names("lookups") == [] and src.names("account") == []


# ====================================================================== backfill + first crawl

def test_backfill_detail_batches_and_resumes(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(5))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    sleeps = []
    res = ss.backfill_submittal_details(src, store, P, expect_platform=PLAT, batch=2,
                                        yield_seconds=7, max_batches=1, now=clock,
                                        sleep=sleeps.append)
    assert res["status"] == "incomplete" and res["pending"] == 3
    assert len(src.names("revisions")) == 2 and sleeps == []
    res = ss.backfill_submittal_details(src, store, P, expect_platform=PLAT, batch=2,
                                        yield_seconds=7, now=clock, sleep=sleeps.append)
    assert res["status"] == "ok" and res["pending"] == 0 and res["batches"] == 2
    assert sleeps == [7]
    assert len(src.names("revisions")) == 5
    assert sub_state(store)["detail_complete_at"] is not None


def test_first_full_sync_reads_all_detail(memory_store, clock, monkeypatch):
    store = memory_store
    env(store)
    monkeypatch.setitem(ss.SUBMITTAL_CAPS, "full", {"detail": 600, "files": 600, "slice": 40})
    src = FakeSource(_many(700))
    res = sync(src, store, clock)
    assert res["status"] == "ok"
    first = len(src.names("revisions"))
    assert 600 <= first <= 600 + 40  # the cap (+ the open slice)
    assert sub_state(store)["detail_complete_at"] is None
    free_during_yield = []

    def sleep(_s):
        with store.try_sync_lock(P, kind="submittal") as held:
            free_during_yield.append(held is not None)

    src.log.clear()
    out = ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock, sleep=sleep)
    batches = -(-(700 - first) // 25)
    assert out["status"] == "ok" and out["batches"] == batches
    assert len(src.names("revisions")) == 700 - first
    assert free_during_yield == [True] * (batches - 1)
    assert sub_state(store)["detail_complete_at"] is not None
    src.log.clear()
    clock.advance(days=1)
    assert sync(src, store, clock)["status"] == "ok"
    assert len(src.names("revisions")) <= 40  # the slice only
    assert ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock) is None


def test_uncapped_detail_once_per_day(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource(_many(30))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    with store.try_sync_lock(P, kind="submittal"):
        out = ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock,
                                    sleep=lambda s: None, lock_wait=0)
    assert out["status"] == "incomplete"
    st = sub_state(store)
    assert st["detail_complete_at"] is None
    assert st["uncapped_detail_on"] == ss.pacific_date(clock())
    assert ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock) is None
    clock.advance(days=1)
    out = ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock,
                                sleep=lambda s: None)
    assert out["status"] == "ok"
    assert sub_state(store)["detail_complete_at"] is not None


def test_failing_item_still_completes_first_read(memory_store, clock):
    store = memory_store
    env(store)
    items = _many(29) + [rec("bad", ball=[("user", NYA_U)])]
    src = FakeSource(items, revisions={"bad": SourceError("failed", status=500)})
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    out = ss.first_detail_crawl(src, store, P, expect_platform=PLAT, now=clock,
                                sleep=lambda s: None)
    assert out["status"] == "warning", out
    assert "detail_failing_items:1" in out["warnings"]
    assert ss._exit_code(out) == 0
    assert sub_state(store)["detail_complete_at"] is not None
    assert store.item_health(P, "submittal")["detail_failing"] == 1
    assert "bad" in store.submittal_detail_due(P, limit=100, open_slice=0, now=clock())


# ====================================================================== parties + names

def test_sync_stores_account_parties(store, clock, monkeypatch):
    env(store)
    src = FakeSource([rec("1", ball=[("company", "C1")])],
                     parties={("user", NYA_U), ("company", "C1")})
    assert sync(src, store, clock)["status"] == "ok"
    state = store.get_kind_state(P, "submittal")
    assert state["account_parties"] == [{"kind": "company", "id": "C1"},
                                        {"kind": "user", "id": NYA_U}]
    assert state["company_role_known"] is True
    gen = store.view_generation(P, "submittal")
    results = []
    real = store.set_kind_state

    def spy(*a, **k):
        out = real(*a, **k)
        results.append((k, out))
        return out
    monkeypatch.setattr(store, "set_kind_state", spy)
    assert sync(src, store, clock)["status"] == "ok"
    assert results and all(out is False for _, out in results)
    monkeypatch.delattr(store, "set_kind_state")
    assert store.view_generation(P, "submittal") == gen


def test_party_hash_change_rederives_at_sync_start(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("company", "C1")])])
    res = sync(src, store, clock)
    assert not marked(store, "1")
    src.acct = dataclasses.replace(src.acct, parties=frozenset({("user", NYA_U),
                                                                ("company", "C1")}))
    src.hidden = {"1"}  # not listed: only the re-derivation can mark it
    res = sync(src, store, clock, mode="incremental", profile="manual", open_pass=False)
    assert res["counts"].get("rederived", 0) > 0
    assert marked(store, "1") and group(store, "1") == 1
    res = sync(src, store, clock, mode="incremental", profile="manual", open_pass=False)
    assert "rederived" not in res["counts"]


def test_rederive_marks_closed_item_from_stored_revisions(store, clock):
    env(store)
    src = FakeSource([rec("1", state="closed", ball=[])],
                     revisions={"1": (rev(1, [task("company", "C1")]),)})
    assert sync(src, store, clock)["status"] == "ok"
    assert not marked(store, "1")
    nya = frozenset({("user", NYA_U), ("company", "C1")})
    out = ss.rederive_submittals(store, P, nya=nya, setup_parties=frozenset({("company", "C1")}),
                                 scope_pred=ss.all_in_scope, now=clock)
    assert out["marked"] == 1
    assert marked(store, "1") and group(store, "1") == 3
    assert derived(store, "1")["nya_seen_by"] == ["setup:company:C1"]
    # removing the setup party unmarks only what it alone marked
    out = ss.rederive_submittals(store, P, nya=frozenset({("user", NYA_U)}),
                                 setup_parties=frozenset(), scope_pred=ss.all_in_scope,
                                 now=clock, removed_setup=frozenset({("company", "C1")}))
    assert out["unmarked"] == 1 and not marked(store, "1")


def test_company_name_learned_from_users():
    def ball(cid, *users):
        return [{"role": "ball", "kind": "company", "id": cid}] + [
            {"role": "ball", "kind": "user", "id": u} for u in users]
    people = {"u1": "HBW", "u2": "HBW", "u3": "Acme"}
    one = {"a": ball("C1", "u1")}
    companies, _, warnings = ss.build_party_names(one, people, {}, {})
    assert "C1" not in companies and "unnamed_companies:1" in warnings
    two = {"a": ball("C1", "u1"), "b": ball("C1", "u2")}
    companies, _, warnings = ss.build_party_names(two, people, {}, {})
    assert companies["C1"] == {"name": "HBW", "source": "learned"}
    assert not warnings
    three = {**two, "c": ball("C1", "u3")}
    companies, _, warnings = ss.build_party_names(three, people, {}, {})
    assert "C1" not in companies
    assert "company_name_conflict:1" in warnings


def test_company_payload_name_wins():
    parties = {"a": [{"role": "ball", "kind": "company", "id": "C1", "name": "Payload Co"},
                     {"role": "ball", "kind": "user", "id": "u1"}],
               "b": [{"role": "ball", "kind": "company", "id": "C1"},
                     {"role": "ball", "kind": "user", "id": "u2"}]}
    companies, _, _ = ss.build_party_names(parties, {"u1": "HBW", "u2": "HBW"},
                                           {"company:C1": "Admin Co"}, {})
    assert companies["C1"] == {"name": "Payload Co", "source": "payload"}
    companies, roles, _ = ss.build_party_names(
        {"a": [{"role": "ball", "kind": "role", "id": "R1"}]}, {},
        {"company:C2": "Admin Co", "role:R1": "Architect"}, {})
    assert companies["C2"]["source"] == "admin" and roles["R1"]["name"] == "Architect"


def test_sync_learns_company_names(memory_store, clock):
    store = memory_store
    env(store)
    store.merge_people(P, {"u1": "Ann", "u2": "Bob"}, "export",
                       companies={"u1": "HBW", "u2": "HBW"})
    src = FakeSource([rec("1", ball=[("company", "C7"), ("user", "u1")]),
                      rec("2", ball=[("company", "C7"), ("user", "u2")]),
                      rec("3", ball=[("company", "C8")])])
    res = sync(src, store, clock)
    assert "unnamed_companies:1" in res["warnings"]
    names = store.get_submittal_lookups(P)["company_names"]
    assert names["C7"] == {"name": "HBW", "source": "learned"} and "C8" not in names


# ====================================================================== fields

def test_builtin_field_types():
    from backend.conditions.model import OPERATORS

    keys = [f["key"] for f in submittal_fields.BUILTIN_FIELDS]
    assert len(keys) == len(set(keys))
    for f in submittal_fields.BUILTIN_FIELDS:
        assert f["type"] in submittal_fields.FIELD_TYPES, f
        assert f["type"] != "array[object]"
        assert f["name"] and "label" not in f
        assert f["value_kind"] in OPERATORS, f
    by = {f["key"]: f for f in submittal_fields.BUILTIN_FIELDS}
    assert by["description"]["type"] == "string"
    assert {by[k]["type"] for k in ("ballInCourt", "reviewers", "watchers")} == {"partylist"}
    for k in ("state", "type", "response", "specSection", "package"):
        assert by[k]["value_kind"] == "options"
    for k in ("revision", "daysHeld", "attachmentsCount", "leadTimeDays"):
        assert by[k]["value_kind"] == "number"


def test_party_fields_are_text_kind():
    by = {f["key"]: f for f in submittal_fields.BUILTIN_FIELDS}
    for k in ("ballInCourt", "reviewers", "watchers", "manager", "subcontractor"):
        assert by[k]["value_kind"] == "text"


def test_every_record_key_has_a_field():
    import json
    from pathlib import Path

    from backend.acc.submittals import record_from_acc
    from backend.sources.submittals import RECORD_ONLY_KEYS

    payload = json.loads((Path(__file__).parent / "fixtures" / "submittals" / "item.json")
                         .read_text(encoding="utf-8"))
    data = record_json(record_from_acc(payload))
    missing = [k for k, v in data.items() if v not in (None, [], {})
               and k not in RECORD_ONLY_KEYS and k not in submittal_fields.BUILTIN_KEYS]
    assert missing == []
    for k in ("receivedFromSubmitter", "respondedAt", "watchers", "createdAt"):
        assert k in submittal_fields.BUILTIN_KEYS
    # every record key (filled or not) has a field
    assert set(data) - set(RECORD_ONLY_KEYS) <= submittal_fields.BUILTIN_KEYS


# ====================================================================== CLI

@contextmanager
def _cli(monkeypatch, store, source):
    from backend.acc import submittals as acc_submittals

    rates = []
    monkeypatch.setattr(acc_submittals, "set_process_rate", rates.append)
    monkeypatch.setattr(ss, "_open", lambda pid: (store, None, lambda: (source, PLAT)))
    yield rates


def test_cli_exit_codes(memory_store, clock, monkeypatch):
    from backend.acc import submittals as acc_submittals

    store = memory_store
    monkeypatch.setattr(ss.sync_core, "_utcnow", clock)
    src = FakeSource([rec("1")])
    with _cli(monkeypatch, store, src) as rates:
        assert ss.main(["--project", P, "--mode", "full"]) == 2  # unknown project
        assert rates == [acc_submittals.CLI_PER_MINUTE]
        store.create_project(P, "Subs", "acc", BY)
        store.set_platform_project(P, HUB, PLAT, "Plat", "US", BY)
        store.replace_connection(P, "at", "rt", 3600, NYA_U, "NYA")
        assert ss.main(["--project", P, "--mode", "full"]) == 2  # not enabled
        store.set_item_kinds(P, ["rfi", "submittal"], BY)
        src.account_error = SourceError("not_supported", status=404)
        assert ss.main(["--project", P, "--mode", "full"]) == 2  # no submittals there
        src.account_error = SourceError("failed", status=500)
        assert ss.main(["--project", P, "--mode", "full"]) == 1  # error: run again
        src.account_error = None
        src.acct = dataclasses.replace(src.acct, company_role_known=False)
        assert ss.main(["--project", P, "--mode", "full"]) == 0  # warning
        src.records["2"] = rec("2")  # stored, its detail never read
        # every party a person: the unknown company is no warning
        assert sync(src, store, clock, detail_cap=0, open_slice=0)["status"] == "ok"
        with store.try_sync_lock(P, kind="submittal"):
            assert ss.main(["--project", P, "--mode", "incremental"]) == 1  # skipped
            monkeypatch.setattr(ss, "BACKFILL_LOCK_WAIT_SECONDS", 0.0)
            assert ss.main(["--project", P, "--backfill-detail"]) == 1  # incomplete
        assert ss.main(["--project", P, "--backfill-detail"]) == 0


# ====================================================================== review fix round

def test_missing_by_id_failure_stays_pending(memory_store, clock):
    """One missing item whose by-id read fails (503) is pending: `missing_unread:1`."""
    store = memory_store
    env(store)
    src = FakeSource([rec("A"), rec("B")])
    assert sync(src, store, clock)["status"] == "ok"
    src.hidden = {"B"}
    src.by_id = {"B": SourceError("failed", status=503)}
    res = sync(src, store, clock)
    assert res["status"] == "warning" and "missing_unread:1" in res["warnings"], res
    assert store.get_submittal(P, "B").deleted_at is None


def test_list_fenced_before_upsert(store, clock):
    """A reconnect or Submittals switched off while the list is read: nothing listed under
    the old connection is written."""
    env(store)
    src = FakeSource([rec("1", ball=[("user", NYA_U)])])
    src.list_hook = lambda: store.replace_connection(P, "at2", "rt2", 3600, NYA_U, "NYA")
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("error", "fenced"), res
    assert store.get_submittal(P, "1") is None
    src.list_hook = lambda: store.set_item_kinds(P, ["rfi"], BY)
    res = sync(src, store, clock)
    assert (res["status"], res["error"]) == ("error", "fenced"), res
    assert store.get_submittal(P, "1") is None


def test_long_list_heartbeats(memory_store, clock, monkeypatch):
    store = memory_store
    env(store)
    src = FakeSource(_many(1100))
    beats: list[int] = []
    real = store.heartbeat
    monkeypatch.setattr(store, "heartbeat", lambda *a, **k: beats.append(1) or real(*a, **k))
    at_page: list[int] = []
    src.list_hook = lambda: at_page.append(len(beats))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    assert len(at_page) == 23  # 22 list pages + 1 void list page (full run)
    assert at_page[-1] - at_page[0] >= 2  # a heartbeat every 10 pages while listing


def _stale_listing(src, sids):
    """The items stay stored open with NYA, but an incremental list returns none of them."""
    for sid in sids:
        src.records[sid] = dataclasses.replace(src.records[sid],
                                               updated_at=T0 - timedelta(days=30))


def test_on_open_pass_stops_on_rate_limit(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec(s, ball=[("user", NYA_U)]) for s in "ABC"])
    assert sync(src, store, clock)["status"] == "ok"
    clock.advance(days=5)
    _stale_listing(src, "ABC")
    src.by_id = {sid: SourceError("rate_limited", status=429) for sid in "ABC"}
    src.log.clear()
    res = sync(src, store, clock, mode="incremental", profile="on_open")
    assert len(src.names("item")) == 1, src.log
    assert res["status"] == "warning" and ss.OPEN_PASS_RATE_LIMITED in res["warnings"], res


def test_on_open_pass_counts_skipped_reads(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec(s, ball=[("user", NYA_U)]) for s in "AB"])
    assert sync(src, store, clock)["status"] == "ok"
    clock.advance(days=5)
    _stale_listing(src, "AB")
    src.by_id = {"A": SourceError("failed", status=500)}
    res = sync(src, store, clock, mode="incremental", profile="on_open")
    assert "open_read_failed:1" in res["warnings"], res


def test_backfill_fenced_when_lock_lost(memory_store, clock, monkeypatch):
    """The backfill checks the lock it holds right before writing a batch's reads: a lock
    lost while the source was read writes nothing and is not `ok`."""
    store = memory_store
    env(store)
    src = FakeSource(_many(2), revisions={"0000": (rev(1, [task("user", NYA_U)]),),
                                          "0001": (rev(1, [task("user", NYA_U)]),)})
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    real = src.revisions

    def losing(sid, *, known=(), current=None):
        store.sync_locks_held[(P, "submittal")].lost = True
        return real(sid, known=known, current=current)
    monkeypatch.setattr(src, "revisions", losing)
    res = ss.backfill_submittal_details(src, store, P, expect_platform=PLAT, batch=5,
                                        yield_seconds=0, now=clock, sleep=lambda s: None)
    assert (res["status"], res["error"]) == ("error", "fenced"), res
    assert not derived(store, "0000").get("revisions")
    assert not marked(store, "0000")


def test_incomplete_detail_read_keeps_stored_and_stays_due(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", ball=[("user", OTHER_U)])],
                     revisions={"1": (rev(1, [task("user", NYA_U)]),)})
    assert sync(src, store, clock)["status"] == "ok"
    kept = derived(store, "1").get("revisions")
    assert kept
    src.records["1"] = dataclasses.replace(src.records["1"], revision=2,
                                           updated_at=T0 + timedelta(hours=1))
    src.revs["1"] = SourceError("failed", reason="incomplete_read")
    clock.advance(hours=2)
    res = sync(src, store, clock)
    assert res["status"] == "warning" and "detail_failed:1" in res["warnings"], res
    assert derived(store, "1").get("revisions") == kept
    assert "1" in store.submittal_detail_due(P, limit=10, open_slice=0, now=clock())


def test_files_failures_rotate_behind_untried(store, clock):
    """A file listing that keeps failing records its attempt and goes behind items never
    tried, so a few failing items never take the whole daytime cap."""
    from backend import submittal_rules
    env(store)
    src = FakeSource(_many(3))
    assert sync(src, store, clock, detail_cap=0, files_cap=0, open_slice=0)["status"] == "ok"
    assert store.submittal_files_due(P, limit=3) == ["0000", "0001", "0002"]
    item = store.get_submittal(P, "0000")
    sig = submittal_rules.files_sig(item.revision, item.source_updated_at)
    store.set_submittal_files(P, "0000", [], sig, error="failed", now=clock())
    assert store.submittal_files_due(P, limit=3) == ["0001", "0002", "0000"]
    clock.advance(minutes=1)
    store.set_submittal_files(P, "0001", [], sig, error="failed", now=clock())
    assert store.submittal_files_due(P, limit=3) == ["0002", "0000", "0001"]


# ====================================================================== revision rows (migration 26)

def revs(store, sid):
    return store.submittal_revision_marks(P, [sid]).get(sid, {})


def nya_task(status="in_progress", **kw):
    return task("user", NYA_U, status, **kw)


def test_list_sync_creates_current_row(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=0), rec("2", revision=1), rec("3", revision=2)])
    assert sync(src, store, clock)["status"] == "ok"
    for sid, n in (("1", 0), ("2", 1), ("3", 2)):
        rows = revs(store, sid)
        assert list(rows) == [n] and rows[n]["is_current"]


def test_revision_bump_new_row_old_row_closed(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=0)], revisions={"1": (rev(0, [nya_task()]),)})
    assert sync(src, store, clock)["status"] == "ok"
    r0 = revs(store, "1")[0]
    assert r0["nya_first_seen_at"] is not None and r0["view_group"] == 1
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=1, ball=[("user", NYA_U)], updated=clock())
    src.revs["1"] = (rev(0, [nya_task("completed")]), rev(1))
    assert sync(src, store, clock)["status"] == "ok"
    rows = revs(store, "1")
    assert rows[0]["view_group"] == 3 and not rows[0]["is_current"]
    assert rows[0]["nya_first_seen_at"] == r0["nya_first_seen_at"]
    assert rows[1]["view_group"] == 1 and rows[1]["is_current"]
    assert rows[1]["nya_first_seen_at"] is not None


def test_detail_read_adds_past_revisions(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=2)], revisions={"1": (
        rev(0, [nya_task("completed")]), rev(1, [task("user", OTHER_U)]),
        rev(2, [nya_task()]))})
    assert sync(src, store, clock)["status"] == "ok"
    rows = revs(store, "1")
    assert sorted(rows) == [0, 1, 2]
    assert rows[0]["nya_first_seen_at"] is not None
    assert rows[2]["nya_first_seen_at"] is not None
    assert rows[1]["nya_first_seen_at"] is None
    assert [n for n, r in rows.items() if r["is_current"]] == [2]


def test_revision_missing_warns(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=None)])
    res = sync(src, store, clock)
    assert res["status"] == "warning" and "revision_missing" in res["warnings"]
    assert res["counts"]["revision_missing"] >= 1
    assert list(revs(store, "1")) == [0]


def test_revision_ahead_warns(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=2)],
                     revisions={"1": tuple(rev(n) for n in range(4))})
    res = sync(src, store, clock)
    assert "revision_ahead" in res["warnings"]
    rows = revs(store, "1")
    assert [n for n, r in rows.items() if r["is_current"]] == [3]


def test_vanished_revision_keeps_row_and_warns(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=3)], revisions={"1": (
        rev(0), rev(1), rev(2), rev(3, [nya_task()]))})
    assert sync(src, store, clock)["status"] == "ok"
    assert revs(store, "1")[3]["nya_first_seen_at"] is not None
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=2, updated=clock())
    src.revs["1"] = (rev(0), rev(1), rev(2))
    res = sync(src, store, clock)
    assert "revision_vanished:3" in res["warnings"]
    rows = revs(store, "1")
    assert rows[3]["is_current"] is False and rows[3]["view_group"] == 3
    assert rows[3]["nya_first_seen_at"] is not None
    assert [n for n, r in rows.items() if r["is_current"]] == [2]


def test_unread_detail_bump_no_vanished_warning(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=0, ball=[("user", NYA_U)])])
    assert sync(src, store, clock, detail_cap=0)["status"] == "ok"
    assert revs(store, "1")[0]["nya_first_seen_at"] is not None
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=1, ball=[("user", OTHER_U)], updated=clock())
    res = sync(src, store, clock, mode="incremental", open_pass=False, detail_cap=0)
    assert res["status"] == "ok", res
    assert not any(w.startswith("revision_vanished") for w in res["warnings"])
    rows = revs(store, "1")
    assert rows[0]["is_current"] is False and rows[0]["view_group"] == 3
    assert rows[0]["nya_first_seen_at"] is not None
    assert rows[1]["is_current"] is True


def test_draft_new_revision_keeps_earlier_rows(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=0)], revisions={"1": (rev(0, [nya_task()]),)})
    assert sync(src, store, clock)["status"] == "ok"
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=1, state="draft", updated=clock())
    src.revs["1"] = (rev(0, [nya_task("completed")]), rev(1))
    assert sync(src, store, clock)["status"] == "ok"
    rows = revs(store, "1")
    assert rows[0]["view_group"] == 3 and rows[0]["nya_first_seen_at"] is not None
    assert rows[1]["view_group"] is None
    if hasattr(store, "_sub_revs"):
        assert store._sub_revs[(P, "1", 0)]["received_at"] == T0


def test_void_writes_revision_groups(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", revision=1, ball=[("user", NYA_U)])],
                     revisions={"1": (rev(0, [nya_task("completed")]), rev(1))})
    assert sync(src, store, clock)["status"] == "ok"
    assert {r["view_group"] for r in revs(store, "1").values()} == {1, 3}
    src.hidden = {"1"}
    src.by_id = {"1": rec("1", revision=1, state="void")}
    clock.advance(hours=1)
    assert sync(src, store, clock)["status"] == "ok"
    rows = revs(store, "1")
    assert [r["view_group"] for r in rows.values()] == [None, None]
    assert all(r["nya_first_seen_at"] is not None for r in rows.values())


def test_detail_void_writes_revision_groups(memory_store, clock):
    store = memory_store
    env(store)
    crawl = ss.DetailCrawl(None, store, P, ss.NyaContext(
        frozenset({("user", NYA_U)}), frozenset({("user", NYA_U)}), frozenset(),
        ss.all_in_scope), clock, guard=lambda: None)
    src = FakeSource([rec("1", revision=0, ball=[("user", NYA_U)])])
    assert sync(src, store, clock)["status"] == "ok"
    crawl._upsert_void(rec("1", revision=0, state="void"), store.get_submittal(P, "1"),
                       revs(store, "1"))
    assert [r["view_group"] for r in revs(store, "1").values()] == [None]


def test_inaccessible_writes_revision_groups(memory_store, clock):
    store = memory_store
    env(store)
    src = FakeSource([rec("1", revision=0, ball=[("user", NYA_U)])])
    assert sync(src, store, clock)["status"] == "ok"
    assert revs(store, "1")[0]["view_group"] == 1
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=0, ball=[("user", NYA_U)], updated=clock())
    src.revs["1"] = SourceError("forbidden", status=403)
    assert sync(src, store, clock)["status"] == "ok"
    r0 = revs(store, "1")[0]
    assert r0["view_group"] is None and r0["nya_first_seen_at"] is not None


def _drop_revision_rows(store):
    if hasattr(store, "_sub_revs"):
        store._sub_revs.clear()
    else:
        with store._pool.connection() as conn:
            conn.execute("DELETE FROM submittal_revisions WHERE project_id = %s", (P,))


def test_missing_revision_rows_repaired(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=0, ball=[("user", NYA_U)])])
    assert sync(src, store, clock)["status"] == "ok"
    _drop_revision_rows(store)  # as written before migration 26
    assert store.item_health(P, "submittal")["revision_rows_missing"] == 1
    src.hidden = {"1"}  # not listed: only the repair re-derivation writes the row
    src.by_id = {"1": None}
    res = sync(src, store, clock, mode="incremental", open_pass=False, by_id_cap=0)
    assert res["counts"].get("rederived", 0) == 1
    assert store.item_health(P, "submittal")["revision_rows_missing"] == 0
    assert revs(store, "1")[0]["nya_first_seen_at"] is not None


def test_source_id_with_tilde_refused(store, clock):
    env(store)
    src = FakeSource([rec("a~1"), rec("b")])
    res = sync(src, store, clock)
    assert res["status"] == "warning" and "bad_source_id" in res["warnings"]
    assert res["counts"]["bad_source_id"] == 1
    assert store.get_submittal(P, "a~1") is None and store.get_submittal(P, "b") is not None


def test_rederive_writes_revision_rows(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=1, state="closed")],
                     revisions={"1": (rev(0, [task("company", "C1")]), rev(1))})
    assert sync(src, store, clock)["status"] == "ok"
    assert revs(store, "1")[0]["nya_first_seen_at"] is None
    nya = frozenset({("user", NYA_U), ("company", "C1")})
    out = ss.rederive_submittals(store, P, nya=nya, setup_parties=frozenset({("company", "C1")}),
                                 scope_pred=ss.all_in_scope, now=clock)
    assert out["revisionRows"] == 2
    rows = revs(store, "1")
    assert rows[0]["nya_first_seen_at"] is not None
    assert rows[0]["nya_seen_by"] == ["setup:company:C1"]
    assert rows[1]["nya_first_seen_at"] is None


def test_setup_undo_per_revision(store, clock):
    env(store)
    s1, s2 = ("user", "S1"), ("user", "S2")
    r0 = dataclasses.replace(rev(0), manager=Party(*s1))
    src = FakeSource([rec("1", revision=1, ball=[("user", OTHER_U)])],
                     revisions={"1": (r0, rev(1, [task(*s2, "in_progress")]))})
    assert sync(src, store, clock)["status"] == "ok"
    me = ("user", NYA_U)

    def rederive(setup, removed=()):
        return ss.rederive_submittals(
            store, P, nya=frozenset({me, *setup}), setup_parties=frozenset(setup),
            scope_pred=ss.all_in_scope, now=clock, removed_setup=frozenset(removed))

    rederive({s1, s2})
    rows = revs(store, "1")
    assert rows[0]["nya_seen_by"] == ["setup:user:S1"]  # rev 0's manager only
    assert rows[1]["nya_seen_by"] == ["setup:user:S2"]
    # removing S2 clears rev 1 only
    rederive({s1}, removed={s2})
    rows = revs(store, "1")
    assert rows[1]["nya_first_seen_at"] is None and rows[1]["nya_seen_by"] == []
    assert rows[0]["nya_first_seen_at"] is not None
    # removing S1 clears rev 0 (marked only as rev 0's manager) and leaves rev 1 alone
    rederive({s1, s2})
    assert revs(store, "1")[1]["nya_first_seen_at"] is not None
    rederive({s2}, removed={s1})
    rows = revs(store, "1")
    assert rows[0]["nya_first_seen_at"] is None and rows[0]["nya_seen_by"] == []
    assert rows[1]["nya_first_seen_at"] is not None


def test_dry_run_counts_revision_rows(store, clock):
    from backend.conditions import project as cproject

    env(store)
    src = FakeSource([rec("1", revision=1)], revisions={"1": (rev(0), rev(1))})
    assert sync(src, store, clock)["status"] == "ok"
    out = ss.rederive_submittals(store, P, nya=frozenset({("user", NYA_U)}),
                                 setup_parties=frozenset(), scope_pred=ss.all_in_scope,
                                 now=clock, dry_run=True)
    assert set(out) == {"marked", "unmarked", "regrouped", "rescoped", "unchanged", "items",
                        "revisionRows", "revisionsMarked", "revisionsUnmarked"}
    assert out["revisionRows"] == 2 and out["items"] == 1
    counts = cproject.apply_submittal_rules(store, P, now=clock, dry_run=True)
    assert counts["revisionRows"] == 2


def test_item_mark_is_any_revision(store, clock):
    env(store)
    src = FakeSource([rec("1", revision=1)],
                     revisions={"1": (rev(0, [nya_task("completed")]), rev(1))})
    assert sync(src, store, clock)["status"] == "ok"
    assert marked(store, "1")  # the item-level mark: any revision took part
    rows = revs(store, "1")
    assert rows[0]["nya_first_seen_at"] is not None and rows[1]["nya_first_seen_at"] is None


# ---------------------------------------------------------------- review fixes (draft bump)

def _draft_bump(store, clock):
    """Item 1: NYA in rev 0 (detail never read), then ACC opens rev 1 in Draft, list only.
    Item 2: a draft NYA never took part in."""
    env(store)
    src = FakeSource([rec("1", revision=0, ball=[("user", NYA_U)]),
                      rec("2", revision=0, state="draft")])
    assert sync(src, store, clock, detail_cap=0, files_cap=0)["status"] == "ok"
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=1, state="draft", updated=clock())
    res = sync(src, store, clock, mode="incremental", open_pass=False, detail_cap=0,
               files_cap=0, open_slice=0)
    assert res["status"] in ("ok", "warning"), res
    rows = revs(store, "1")
    assert rows[0]["view_group"] == 3 and rows[0]["nya_first_seen_at"] is not None
    assert rows[1]["view_group"] is None


def test_draft_bump_earlier_row_still_crawled(store, clock):
    """A draft current revision hides its own row only: the item stays due for its detail
    and files read and counts as unread, so the listed rev 0 row gets its response."""
    _draft_bump(store, clock)
    assert store.submittal_detail_due(P, limit=10, open_slice=0, now=clock()) == ["1"]
    assert store.submittal_files_due(P, limit=10) == ["1"]
    assert store.item_health(P, "submittal")["detail_unread"] == 1


def test_draft_bump_earlier_row_found(store, clock):
    from backend.views import ViewService
    _draft_bump(store, clock)
    assert [s.id for s in store.find_submittals_by_number(P, "S-1")] == ["1"]
    assert store.find_submittals_by_number(P, "S-2") == []
    [hit] = ViewService(store, P, kind="submittal").find_items("S-1")
    assert (hit["id"], hit["revision"], hit["group"]) == ("1~0", 0, "closed")


def test_health_counts_revision_only_mark(store, clock):
    """NYA managed rev 0 only (the item mark stays empty): the row is listed, so its item
    going from ACC is still a coverage notice."""
    env(store)
    r0 = dataclasses.replace(rev(0), manager=Party("user", NYA_U))
    r1 = dataclasses.replace(rev(1), manager=Party("user", OTHER_U))
    src = FakeSource([rec("1", revision=1, ball=[("user", OTHER_U)],
                          manager=("user", OTHER_U))], revisions={"1": (r0, r1)})
    assert sync(src, store, clock)["status"] in ("ok", "warning")
    assert revs(store, "1")[0]["nya_first_seen_at"] is not None
    assert derived(store, "1").get("nya_first_seen_at") is None
    store.mark_submittals_deleted(P, ["1"], now=clock())
    assert store.item_health(P, "submittal")["gone"] == 1


def test_bump_before_detail_keeps_old_row_dates(store, clock):
    """NYA manages rev 0 (Received from the record, detail unread); ACC bumps to rev 1: the
    rev 0 row keeps its Received date until the detail gives rev 0 itself."""
    env(store)
    src = FakeSource([rec("1", revision=0, manager=("user", NYA_U), received=T0)])
    assert sync(src, store, clock, detail_cap=0, files_cap=0)["status"] == "ok"
    assert _rev_dates(store, "1")[0][0] == T0
    clock.advance(hours=1)
    src.records["1"] = rec("1", revision=1, manager=("user", OTHER_U), updated=clock(),
                           received=clock())
    res = sync(src, store, clock, mode="incremental", open_pass=False, detail_cap=0,
               files_cap=0, open_slice=0)
    assert res["status"] in ("ok", "warning"), res
    assert _rev_dates(store, "1")[0][0] == T0


def _rev_dates(store, sid):
    return {n: (m["received_at"], m["responded_at"]) for n, m in revs(store, sid).items()}


def test_setup_undo_counts_revision_rows(store, clock):
    """The NYA-parties preview and save count the revision rows they mark and unmark (the
    table lists rows), the same numbers both ways."""
    env(store)
    s1 = ("user", "S1")
    r0 = dataclasses.replace(rev(0), manager=Party(*s1))
    src = FakeSource([rec("1", revision=1, ball=[("user", OTHER_U)])],
                     revisions={"1": (r0, rev(1))})
    assert sync(src, store, clock)["status"] == "ok"
    me = ("user", NYA_U)

    def rederive(setup, removed=(), dry_run=False):
        return ss.rederive_submittals(
            store, P, nya=frozenset({me, *setup}), setup_parties=frozenset(setup),
            scope_pred=ss.all_in_scope, now=clock, removed_setup=frozenset(removed),
            dry_run=dry_run)

    preview = rederive({s1}, dry_run=True)
    assert (preview["revisionsMarked"], preview["revisionsUnmarked"]) == (1, 0)
    saved = rederive({s1})
    assert (saved["revisionsMarked"], saved["revisionsUnmarked"]) == (1, 0)
    # S1 managed a past revision only: the item-level mark never moved
    assert (saved["marked"], saved["unmarked"]) == (0, 0)
    preview = rederive(set(), removed={s1}, dry_run=True)
    assert (preview["revisionsMarked"], preview["revisionsUnmarked"]) == (0, 1)
    saved = rederive(set(), removed={s1})
    assert (saved["revisionsMarked"], saved["revisionsUnmarked"]) == (0, 1)
    assert revs(store, "1")[0]["nya_first_seen_at"] is None
