"""Full sync rewrites only rows whose content changed (FakeAcc + InMemoryStore only).

Live (UCSF, 2026-12-04): ACC's `hash` of every RFI changed between two daily full syncs while
`updatedAt` and all content stayed the same, so each full sync's search pages rewrote ~6,300
rows (changed=6292) and every view cache missed the next morning."""
from __future__ import annotations

from backend import sync
from backend.errors import AccError
from tests import fixtures as fx
from tests.test_sync import PID, detail_ids, make_env, other, sync_


def _rehash(acc, tag):
    for rid in list(acc.rfis):
        acc.edit(rid, bump=False, hash=f"{tag}-{rid}", syncVersion=tag)


def test_second_full_with_only_new_hashes_writes_nothing(clock, monkeypatch):
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    closed = [fx.make_rfi(status="closed") for _ in range(3)]
    rfis = [fx.make_rfi(), other(), *closed]
    store, acc = make_env(clock, rfis)
    _rehash(acc, "day1")
    assert sync_(acc, store, "full", clock)["status"] == "ok"
    before = {r["id"]: store.get_rfi(PID, r["id"]).data for r in rfis}

    _rehash(acc, "day2")  # ACC: new hash, nothing else changed
    clock.advance(hours=24)
    acc.calls.clear()
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert res["changed"] == 0, res["counts"]
    assert res["counts"]["upserted"] == 0 and res["counts"]["detail_changed"] == 0
    assert {r["id"]: store.get_rfi(PID, r["id"]).data for r in rfis} == before
    assert set(detail_ids(acc)) == {rfis[0]["id"], rfis[1]["id"]}  # open rows still re-read


def test_full_keeps_detail_when_search_shape_differs(clock, monkeypatch):
    """Open RFI with a draft response: its search row never equals the stored detail. The
    full sync re-reads its detail anyway; no write when the detail is unchanged."""
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    rfi = other(responses=[], draftResponses=[{"id": "d1", "state": "draft"}])
    store, acc = make_env(clock, [rfi])
    acc.search_shape[rfi["id"]] = {"responses": [{"id": "d1", "state": "draft"}]}
    sync_(acc, store, "full", clock)
    stored = store.get_rfi(PID, rfi["id"]).data
    assert stored["responses"] == []
    clock.advance(hours=24)
    res = sync_(acc, store, "full", clock)
    assert res["changed"] == 0, res["counts"]
    assert store.get_rfi(PID, rfi["id"]).data == stored


def test_full_still_writes_real_changes(clock, monkeypatch):
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    closed, opened = fx.make_rfi(status="closed"), other()
    store, acc = make_env(clock, [closed, opened])
    sync_(acc, store, "full", clock)
    acc.edit(closed["id"], bump=False, title="Renamed in ACC", hash="h2")
    acc.edit(opened["id"], bump=False, draftResponses=[{"id": "d9"}], hash="h2")
    clock.advance(hours=24)
    res = sync_(acc, store, "full", clock)
    assert res["changed"] == 2, res["counts"]
    assert store.get_rfi(PID, closed["id"]).data["title"] == "Renamed in ACC"
    assert store.get_rfi(PID, opened["id"]).data["draftResponses"] == [{"id": "d9"}]


def test_full_detail_failure_stores_the_changed_search_row(clock, monkeypatch):
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    rfi = other()
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.edit(rfi["id"], bump=False, assignedTo=[{"id": "OTHER-USER-2", "type": "user"}])
    acc.detail_errors[rfi["id"]] = AccError(500, "boom")
    clock.advance(hours=24)
    res = sync_(acc, store, "full", clock)
    assert res["counts"]["detail_failed"] == 1
    assert store.get_rfi(PID, rfi["id"]).data["assignedTo"] == [
        {"id": "OTHER-USER-2", "type": "user"}]


def test_full_search_only_reassignment_with_unchanged_detail_rereads_history(clock, monkeypatch):
    """Codex review: a deferred open row whose detail re-read is unchanged while the search
    row shows a reassignment still gets its history re-read (as the incremental path)."""
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    rfi = other()
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.search_shape[rfi["id"]] = {"assignedTo": [{"id": "OTHER-USER-2", "type": "user"}]}
    clock.advance(hours=24)
    acc.calls.clear()
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert ("rfi_activities", rfi["id"]) in acc.calls


def test_full_detail_failure_marks_the_searched_change_stale(clock, monkeypatch):
    monkeypatch.setattr(sync, "DETAIL_DUE_MAX", 0)
    rfi = other()
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.edit(rfi["id"], bump=False, assignedTo=[{"id": "OTHER-USER-2", "type": "user"}])
    acc.detail_errors[rfi["id"]] = AccError(500, "boom")
    clock.advance(hours=24)
    acc.calls.clear()
    sync_(acc, store, "full", clock)
    assert ("rfi_activities", rfi["id"]) in acc.calls
