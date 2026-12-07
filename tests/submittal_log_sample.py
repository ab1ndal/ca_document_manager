"""A log-shaped submittal fixture (plan 2026-12-06-submittals-per-revision, Task 8a): a
FakeSource whose items and revisions follow the shapes of NYA's Submittals log (numbers and
versions only, no names) and the log's (number, version) rows, written as an in-memory xlsx.
Kept beside `tests/fixtures.py` (a `tests/fixtures/` module would be shadowed by it)."""
from __future__ import annotations

import dataclasses
import io

import openpyxl

from tests.test_sync_submittals import NYA_U, OTHER_U, FakeSource, rec, rev, task

# (source id, number, current revision, state, {revision: party of its review task})
ITEMS = (
    ("s-a", "03 30 00-12", 2, "in_review", {0: NYA_U, 1: NYA_U, 2: NYA_U}),
    ("s-b", "05 12 00-3", 1, "in_review", {0: OTHER_U, 1: NYA_U}),
    ("s-c", "07 92 00-1", 0, "in_review", {0: NYA_U}),   # voided in ACC after a sync
    ("s-d", "08 71 00-4", 1, "closed", {0: NYA_U, 1: NYA_U}),
)

# the log's rows: (number, version) as the sheet holds them
LOG_ROWS = (
    ("03 30 00-12", 0), ("03 30 00-12", 1.0), ("03 30 00-12", "2"),
    ("03 30 00-12", "1 (Reopened)"),        # the same pair again: one pair, reopened
    ("05 12 00-3", 0),                      # NYA was not a party in revision 0
    ("05 12 00-3", 1),
    ("07 92 00-1", 0),                      # void in ACC
    ("08 71 00-4", "0 (reopened)"), ("08 71 00-4", 1),
    ("08 71 00-4", 2),                      # a newer revision the sync has not seen
    ("TBD", 0),                             # an unofficial number
    ("99 99 99-9", 1),                      # never in ACC
)


def source() -> FakeSource:
    records, revisions = [], {}
    for sid, number, current, state, parties in ITEMS:
        ball = [("user", parties[current])] if state == "in_review" else []
        records.append(rec(sid, number=number, revision=current, state=state, ball=ball))
        revisions[sid] = tuple(
            rev(n, [task("user", who, "in_progress" if n == current else "completed")])
            for n, who in sorted(parties.items()))
    return FakeSource(records, revisions=revisions)


VOIDED = "s-c"


def sync_sample(store, sync, clock) -> FakeSource:
    """Sync the sample, then void `VOIDED` in ACC and sync again (a void item drops out of
    the list and is read by id, so it stays stored as void)."""
    src = source()
    res = sync(src, store, clock)
    assert res["status"] in ("ok", "warning"), res
    void = dataclasses.replace(src.records[VOIDED], state="void")
    src.records[VOIDED] = void
    src.by_id = {VOIDED: void}
    clock.advance(hours=1)
    res = sync(src, store, clock)
    assert res["status"] in ("ok", "warning"), res
    return src


def workbook(rows=LOG_ROWS, sheet="Submittals", headers=("Submittal No.", "Spec No.",
                                                        "version", "Description")) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(["UCSF INC 3 Submittal Log"])
    ws.append([])
    ws.append(list(headers))
    for number, version in rows:
        ws.append([number, "", version, "item"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
