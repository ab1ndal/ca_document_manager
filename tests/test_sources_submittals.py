"""The neutral submittal source boundary (`backend.sources`, submittals plan Task 5)."""
from __future__ import annotations

import ast
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend import submittal_rules as sr
from backend.sources import paging
from backend.sources.paging import page_verified
from backend.sources.submittals import (RECORD_ONLY_KEYS, Party, ReviewStep, ReviewTask,
                                        Revision, SourceError, SubmittalRecord, parties_json,
                                        record_json, revisions_from_json, revisions_json)

UTC = timezone.utc


def _record(**kw) -> SubmittalRecord:
    base = dict(
        source="test", source_id="item-1", number="001", number_sort="0000000001",
        title="Shop drawings", description=None, state="in_review", status_label="In review",
        revision=1, spec_section="09-5300", spec_title="Ceilings", package=None, type_key=None,
        priority=None, due_date=date(2026, 12, 20), required_on_site_date=None,
        received_from_submitter=datetime(2026, 11, 4, tzinfo=UTC), updated_at=None,
        ball_in_court=(Party("company", "C1"),), manager=Party("user", "M1"),
        subcontractor=Party("company", "S1"),
        watchers=(Party("user", "W1"), Party("role", "R1")),
        response_key=None, response_comment=None, responded_at=None, created_at=None,
        published_at=None, required_approval_date=None, submitter_due_date=None,
        manager_due_date=None, lead_time_days=None, sent_to_review_at=None, returned_at=None,
        raw={"stateId": "rev", "permittedActions": [{"id": "x"}]})
    base.update(kw)
    return SubmittalRecord(**base)


def _task(tid, party, status, **kw) -> ReviewTask:
    base = dict(source_id=tid, party=party, status=status, required=True, response_key=None,
                response_comment=None, started_at=None, responded_at=None, completed_at=None,
                due_date=None)
    base.update(kw)
    return ReviewTask(**base)


def _revs():
    rev0 = Revision(0, (ReviewStep("s0", 1, "completed", datetime(2026, 10, 1, tzinfo=UTC),
                                   datetime(2026, 10, 5, tzinfo=UTC), None,
                                   (_task("t0", Party("company", "NYA"), "completed",
                                          responded_at=datetime(2026, 10, 4, tzinfo=UTC)),)),),
                    None, None, "resp-1", Party("user", "M1"))
    rev1 = Revision(1, (ReviewStep("s1", 1, "in_progress", datetime(2026, 11, 5, tzinfo=UTC),
                                   None, date(2026, 11, 20),
                                   (_task("t1", Party("company", "GC"), "in_progress"),)),
                        ReviewStep("s2", 2, "not_started", None, None, None,
                                   (_task("t2", Party("role", "R2"), "not_started"),))),
                    datetime(2026, 11, 4, tzinfo=UTC), None, None, Party("user", "M1"))
    return (rev0, rev1)


# ---------------------------------------------------------------- paging

def _pages(sizes, total):
    calls = []

    def fetch(offset):
        calls.append(offset)
        start = sum(sizes[:len(calls) - 1])
        assert offset == start
        idx = len(calls) - 1
        n = sizes[idx] if idx < len(sizes) else 0
        return list(range(start, start + n)), total
    return fetch, calls


def test_page_verified_count_mismatch():
    fetch, calls = _pages([50, 50, 10], 111)
    rows, ok = page_verified(fetch, page_size=50)
    assert len(rows) == 110
    assert ok is False
    assert calls == [0, 50, 100, 110]  # the short page is checked against the total


def test_page_verified_exact_total():
    fetch, calls = _pages([50, 50, 11], 111)
    rows, ok = page_verified(fetch, page_size=50)
    assert (len(rows), ok, calls) == (111, True, [0, 50, 100])


def test_page_verified_no_total_stops_on_short_page():
    fetch, calls = _pages([50, 7], None)
    rows, ok = page_verified(fetch, page_size=50)
    assert (len(rows), ok, calls) == (57, True, [0, 50])


def test_page_verified_more_rows_than_total():
    fetch, _ = _pages([50, 50], 60)
    rows, ok = page_verified(fetch, page_size=50)
    assert len(rows) == 100 and ok is False


def test_page_verified_runaway_guard(monkeypatch):
    monkeypatch.setattr(paging, "MAX_PAGES", 3)
    rows, ok = page_verified(lambda off: ([1] * 50, 10_000), page_size=50)
    assert len(rows) == 150 and ok is False


# ---------------------------------------------------------------- parallel paging

class _Source:
    """A thread-safe offset source over `n` rows: `short` {offset: rows} answers that page
    short, `fail` {offset: exception}, `totals` {offset: total} overrides the page's total."""

    def __init__(self, n, *, short=None, fail=None, totals=None, delay=0.0):
        self.n, self.short, self.fail = n, dict(short or {}), dict(fail or {})
        self.totals = dict(totals or {})
        self.delay = delay
        self.calls: list[int] = []
        self.threads: set[str] = set()
        self.mu = threading.Lock()

    def __call__(self, offset):
        with self.mu:
            self.calls.append(offset)
            self.threads.add(threading.current_thread().name)
        if self.delay:
            time.sleep(self.delay)
        if offset in self.fail:
            raise self.fail[offset]
        size = self.short.get(offset, 50)
        rows = list(range(offset, min(self.n, offset + size)))
        return rows, self.totals.get(offset, self.n)


@pytest.mark.parametrize("n", [0, 1, 50, 51, 260, 1000])
def test_parallel_paging_same_rows_in_order(n):
    seq, par = _Source(n), _Source(n)
    want = page_verified(seq, page_size=50)
    pages: list[tuple[int, int | None, str]] = []
    got = page_verified(par, page_size=50, workers=3,
                        on_page=lambda k, t: pages.append(
                            (k, t, threading.current_thread().name)))
    assert got == want and got[0] == list(range(n)) and got[1] is True
    assert sorted(par.calls) == sorted(seq.calls)  # no extra reads
    assert [k for k, _, _ in pages] == list(range(1, len(seq.calls) + 1))
    assert {name for _, _, name in pages} == {threading.current_thread().name}


def test_parallel_paging_runs_pages_concurrently():
    src = _Source(1000, delay=0.02)
    rows, ok = page_verified(src, page_size=50, workers=4)
    assert ok and rows == list(range(1000))
    assert len(src.threads - {threading.current_thread().name}) >= 2


def test_parallel_paging_short_page_mid_list_reads_as_sequential():
    # offset 50 answers 30 rows: the next page starts at 80, off the grid of pages read ahead
    seq, par = _Source(300, short={50: 30}), _Source(300, short={50: 30})
    want = page_verified(seq, page_size=50)
    got = page_verified(par, page_size=50, workers=3)
    assert got == want
    assert got[0] == list(range(300)) and got[1] is True
    assert seq.calls == [0, 50, 80, 130, 180, 230, 280]


def test_parallel_paging_failing_page_raises_in_order():
    boom = RuntimeError("page 3 failed")
    src = _Source(1000, fail={150: boom}, delay=0.01)
    consumed: list[int] = []
    with pytest.raises(RuntimeError, match="page 3 failed"):
        page_verified(src, page_size=50, workers=3, on_page=lambda k, t: consumed.append(k))
    assert consumed == [1, 2, 3]  # pages 0, 50, 100: never one past the failure
    assert len(src.calls) < 20  # the pages not started are cancelled


def test_parallel_paging_failure_past_the_stop_is_ignored():
    # page 2 is empty (the list shrank): the read ends there, a failing later page is unused
    src = _Source(1000, short={100: 0}, fail={150: RuntimeError("unused")})
    rows, ok = page_verified(src, page_size=50, workers=3)
    assert rows == list(range(100)) and ok is False


def test_parallel_paging_budget_stop_propagates():
    class Stop(Exception):
        pass
    spent = []
    mu = threading.Lock()

    def fetch(offset):
        with mu:
            if len(spent) >= 4:
                raise Stop()
            spent.append(offset)
        return list(range(offset, offset + 50)), 1000
    with pytest.raises(Stop):
        page_verified(fetch, page_size=50, workers=3)
    assert len(spent) == 4


def test_parallel_paging_grown_total_reads_on():
    # the first page says 100, the second 160 (items added mid-read): the read goes on past
    # the pages read ahead, one page at a time, as the sequential read does
    src, seq = _Source(160, totals={0: 100}), _Source(160, totals={0: 100})
    got = page_verified(src, page_size=50, workers=3)
    assert got == page_verified(seq, page_size=50)
    assert got == (list(range(160)), True)
    assert sorted(src.calls) == [0, 50, 100, 150]


def test_paging_module_is_pure():
    tree = ast.parse(Path(paging.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    banned = {"backend.store", "backend.sync", "backend.sync_core", "backend.pg_store"}
    assert not any(m == b or m.startswith(b + ".") for m in imported for b in banned)
    assert not any(m.startswith("backend") for m in imported)


# ---------------------------------------------------------------- stored JSON

def test_record_json_keys_and_raw():
    data = record_json(_record(extra={"subsection": "2.1",
                                      "sentToSubmitterAt": datetime(2026, 10, 1, tzinfo=UTC)}))
    assert data["id"] == "item-1" and data["number"] == "001"
    assert data["dueDate"] == "2026-12-20"
    assert data["receivedFromSubmitter"] == "2026-11-04T00:00:00+00:00"
    assert data["subsection"] == "2.1"
    assert data["sentToSubmitterAt"] == "2026-10-01T00:00:00+00:00"
    assert data["ballInCourt"] == [{"kind": "company", "id": "C1", "name": None}]
    assert data["source"] == {"name": "test", "raw": {"stateId": "rev"}}  # permissions stripped
    assert set(RECORD_ONLY_KEYS) == {"id", "source", "numberSort"}
    for key in ("stateId", "statusId", "folderUrn"):
        assert key not in set(data) - {"source"}


def test_record_json_extra_clash_refused():
    with pytest.raises(ValueError):
        record_json(_record(extra={"title": "x"}))


def test_revisions_json_round_trip():
    revs = _revs()
    stored = revisions_json(revs)
    assert [r["number"] for r in stored] == [0, 1]
    assert stored[0]["steps"][0]["tasks"][0]["party"] == {"kind": "company", "id": "NYA",
                                                          "name": None}
    assert revisions_from_json(stored) == revs
    assert revisions_from_json(None) == ()


def test_stored_revisions_feed_the_rules():
    stored = revisions_json(_revs())
    nya = frozenset({("company", "NYA")})
    received, responded = sr.received_responded(stored, 0, nya, manager_received=None)
    assert received == datetime(2026, 10, 1, tzinfo=UTC)
    assert responded == datetime(2026, 10, 4, tzinfo=UTC)


def test_parties_json_roles():
    parties = parties_json(_record(), _revs())
    roles = {(p["role"], p["kind"], p["id"], p["revision"]) for p in parties}
    assert ("ball", "company", "C1", 1) in roles
    assert ("manager", "user", "M1", 1) in roles
    assert ("subcontractor", "company", "S1", 1) in roles
    assert ("watcher", "user", "W1", 1) in roles and ("watcher", "role", "R1", 1) in roles
    reviewers = {p["id"]: p for p in parties if p["role"] == "reviewer"}
    assert set(reviewers) == {"NYA", "GC", "R2"}  # every revision
    assert reviewers["NYA"]["revision"] == 0 and reviewers["NYA"]["open"] is False
    assert reviewers["GC"]["open"] is True and reviewers["GC"]["started"] is True
    assert reviewers["R2"]["started"] is False and reviewers["R2"]["status"] == "not_started"
    assert parties == sorted(parties, key=lambda p: (p["role"], p["kind"], p["id"],
                                                     p["revision"], p.get("step") or 0))
    # the rules read them: NYA reviewed rev 0 -> took part; a future step never marks
    assert sr.took_part(parties, frozenset({("company", "NYA")})) is True
    assert sr.took_part(parties, frozenset({("role", "R2")})) is False


def test_source_error_codes():
    e = SourceError("forbidden", status=403, body="no access")
    assert (e.code, e.status, e.body, e.reason) == ("forbidden", 403, "no access", None)
    assert "no access" not in str(e)  # the body stays server-side
    with pytest.raises(ValueError):
        SourceError("partial")
