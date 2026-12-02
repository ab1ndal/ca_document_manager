"""Incremental open-RFI refresh: ACC changes assignedTo / responses / draftResponses without
moving `updatedAt`; every incremental run re-reads the open RFIs (FakeAcc + InMemoryStore only)."""
from __future__ import annotations

from backend import sync
from backend.rfi_columns import parse_ts
from backend.store import OPEN_STATUSES
from tests import fixtures as fx
from tests.test_activity import assign, entry
from tests.test_sync import PID, detail_ids, make_env, other, searches, sync_

OPEN = list(OPEN_STATUSES)
OTHER2 = "OTHER-USER-2"


def open_searches(acc):
    return [b for b in searches(acc) if b["filter"] == {"status": OPEN, "includeHidden": True}
            and "fields" not in b]


def test_open_rfi_silent_change_corrected_by_one_incremental(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)  # the rotating slice is tested below
    mine, theirs = fx.make_rfi(), other()
    closed = fx.make_rfi(status="closed")
    store, acc = make_env(clock, [mine, theirs, closed])
    sync_(acc, store, "full", clock)
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == {mine["id"]}

    # ACC changes these without moving updatedAt (and out of the window)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}],
             responses=[{"id": "resp1"}], draftResponses=[{"id": "d1"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    data = store.get_rfi(PID, theirs["id"]).data
    assert data["assignedTo"] == [{"id": OTHER2, "type": "user"}]
    assert data["responses"] == [{"id": "resp1"}]
    assert data["draftResponses"] == [{"id": "d1"}]  # its detail was re-read
    assert open_searches(acc), "the open RFIs are re-read"
    assert theirs["id"] in detail_ids(acc)
    assert closed["id"] not in detail_ids(acc)
    assert res["counts"]["open_refreshed"] == 2
    assert res["counts"]["open_changed"] == 1
    assert res["changed"] >= 1

    # nothing changed: no detail fetched again for it, nothing counted as changed
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["counts"]["open_changed"] == 0 and res["changed"] == 0
    assert theirs["id"] not in detail_ids(acc)


def test_candidate_reassigned_away_leaves_candidates_and_scope(clock):
    """RFI 05747: assignedTo moved away from NYA, updatedAt equal (conditions mode, a scope
    whose search hint does not list it again)."""
    from tests.test_sync import set_scope, status_in
    mine = fx.make_rfi()
    store, acc = make_env(clock, [mine])
    set_scope(store, {"all": [status_in("open"),
                              {"field": "assignedTo", "op": "in",
                               "values": [{"ref": "connection"}]}]}, mode="conditions")
    sync_(acc, store, "full", clock)
    assert store.scope_ids(PID) == {mine["id"]}

    acc.edit(mine["id"], bump=False, assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    clock.advance(hours=2)
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert store.get_rfi(PID, mine["id"]).data["assignedTo"][0]["id"] == fx.OTHER_USER_ID
    assert store.scope_ids(PID) == set()
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == set()


def test_silent_assignment_rereads_activity_for_received_date(clock):
    theirs = other()
    store, acc = make_env(clock, [theirs])
    sync_(acc, store, "full", clock)
    acc.activities[theirs["id"]] = [entry("2026-03-03T10:00:00Z", diffs=[assign(fx.NYA_USER_ID)])]
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": fx.NYA_USER_ID, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert store.candidate_ids(PID, fx.NYA_USER_ID) == {theirs["id"]}
    assert ("rfi_activities", theirs["id"]) in acc.calls
    derived = store.get_rfi_derived(PID, [theirs["id"]])[theirs["id"]]
    assert derived["receivedAt"] == parse_ts("2026-03-03T10:00:00Z")


def test_draft_only_change_found_by_rotating_detail_slice(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 2)
    rfis = [other() for _ in range(5)]
    store, acc = make_env(clock, rfis)
    sync_(acc, store, "full", clock)
    target = rfis[3]["id"]
    acc.edit(target, bump=False, draftResponses=[{"id": "draft"}])  # detail-only key
    seen: set[str] = set()
    for _ in range(3):  # ceil(5 / 2) runs read every open detail once
        clock.advance(minutes=10)
        acc.calls.clear()
        res = sync_(acc, store, "incremental", clock)
        assert res["status"] == "ok", res
        got = detail_ids(acc)
        assert len(got) <= 2
        seen.update(got)
    assert seen == {r["id"] for r in rfis}
    assert store.get_rfi(PID, target).data["draftResponses"] == [{"id": "draft"}]


def test_on_open_refresh_reads_open_rows_but_no_detail_slice(clock):
    theirs = other()
    quiet = other()
    store, acc = make_env(clock, [theirs, quiet])
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock, lookups=False)
    assert res["status"] == "ok", res
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"][0]["id"] == OTHER2
    assert detail_ids(acc) == [theirs["id"]]  # the changed row only; no rotating slice


def test_scope_hint_covering_open_rows_is_not_searched_twice(clock):
    from tests.test_sync import set_scope, status_in
    theirs = other()
    store, acc = make_env(clock, [theirs])
    set_scope(store, {"all": [status_in(*OPEN)]}, mode="conditions")
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert len(open_searches(acc)) == 1  # the reconcile pass is the open pass
    assert res["counts"]["open_refreshed"] == 1 and res["counts"]["open_changed"] == 1
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"][0]["id"] == OTHER2
