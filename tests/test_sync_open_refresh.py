"""Incremental open-RFI refresh: ACC changes assignedTo / responses / draftResponses without
moving `updatedAt`; every incremental run re-reads the open RFIs (FakeAcc + InMemoryStore only)."""
from __future__ import annotations

from backend import sync
from backend.errors import AccError
from backend.rfi_columns import parse_ts
from backend.store import NON_TERMINAL_STATUSES, OPEN_STATUSES, STALE_SIGNATURE
from tests import fixtures as fx
from tests.test_activity import assign, entry
from tests.test_sync import PID, detail_ids, make_env, other, searches, sync_

OPEN = list(OPEN_STATUSES)
OTHER2 = "OTHER-USER-2"


def open_searches(acc):
    from tests.test_sync import is_open_refresh
    return [b for b in searches(acc) if is_open_refresh(b)]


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


def test_default_detail_slice_caps_open_detail_reads_per_run(clock):
    """Each slice detail is one ACC call per background run: the default stays small."""
    assert sync.OPEN_DETAIL_SLICE == 15
    rfis = [other() for _ in range(sync.OPEN_DETAIL_SLICE + 7)]
    store, acc = make_env(clock, rfis)
    sync_(acc, store, "full", clock)
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert len(detail_ids(acc)) == sync.OPEN_DETAIL_SLICE


def test_on_open_refresh_has_no_open_pass_or_detail_slice(clock):
    theirs = other()
    store, acc = make_env(clock, [theirs, other()])
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock, lookups=False)
    assert res["status"] == "ok", res
    assert open_searches(acc) == [] and detail_ids(acc) == []  # page opens stay fast
    # the next background run corrects it
    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock)
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"][0]["id"] == OTHER2


def test_change_seen_by_on_open_refresh_rereads_history_later_durably(clock):
    """The on-open refresh (no crawls) finds a silent assignment via the reconcile search; the
    history mark is stored, so later background runs re-read the log (retrying a failure)
    although the stored row already equals ACC."""
    theirs = other()
    store, acc = make_env(clock, [theirs])
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": fx.NYA_USER_ID, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock, lookups=False)
    assert res["counts"]["open_changed"] == 1
    assert ("rfi_activities", theirs["id"]) not in acc.calls
    assert store.stale_history_ids(PID) == {theirs["id"]}

    acc.activities[theirs["id"]] = AccError(500, "boom")
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert ("rfi_activities", theirs["id"]) in acc.calls
    assert res["counts"]["open_changed"] == 0  # DB == ACC now: only the stored mark remains
    assert store.stale_history_ids(PID) == {theirs["id"]}  # read failed: retried

    acc.activities[theirs["id"]] = [entry("2026-03-03T10:00:00Z", diffs=[assign(fx.NYA_USER_ID)])]
    clock.advance(minutes=10)
    sync_(acc, store, "incremental", clock)
    assert store.stale_history_ids(PID) == set()
    derived = store.get_rfi_derived(PID, [theirs["id"]])[theirs["id"]]
    assert derived["receivedAt"] == parse_ts("2026-03-03T10:00:00Z")


def test_silent_attachment_change_rereads_folder(clock):
    from tests.test_lookups import folder_calls, folder_item, with_folder
    theirs = other()
    store, acc = make_env(clock, [theirs])
    urn = with_folder(acc, theirs, [folder_item()])
    acc.add(theirs)
    sync_(acc, store, "full", clock)
    assert folder_calls(acc) == [urn]
    acc.folders[urn] = [folder_item(("U7", "New Person"), ("U7", "New Person"))]
    acc.edit(theirs["id"], bump=False, attachmentsCount=2,
             assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert folder_calls(acc) == [urn]
    assert store.get_people(PID)["U7"] == "New Person"
    assert store.stale_history_ids(PID) == set()


def test_silent_assignment_only_change_leaves_attachment_folder_alone(clock, monkeypatch):
    """Only assignedTo changed (same updatedAt, same responses / attachmentsCount): the
    activity log is re-read, the attachment folder and records are not (nothing there moved)."""
    from tests.test_lookups import folder_calls, folder_item, with_folder
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    theirs = other()
    store, acc = make_env(clock, [theirs])
    urn = with_folder(acc, theirs, [folder_item()])
    acc.add(theirs)
    sync_(acc, store, "full", clock)
    assert folder_calls(acc) == [urn]
    crawled = store.get_crawl_signatures(PID, ids=[theirs["id"]])[theirs["id"]]
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    with monkeypatch.context() as m:  # hold the crawls back: inspect the marks themselves
        m.setattr(sync, "INCREMENTAL_ACTIVITY_MAX_RFIS", 0)
        m.setattr(sync, "INCREMENTAL_CRAWL_MAX_FOLDERS", 0)
        res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert res["counts"]["open_changed"] == 1
    assert store.get_history_signatures(PID, [theirs["id"]])[theirs["id"]][0] == STALE_SIGNATURE
    assert store.get_crawl_signatures(PID, ids=[theirs["id"]])[theirs["id"]] == crawled
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert ("rfi_activities", theirs["id"]) in acc.calls
    assert folder_calls(acc) == [] and ("rfi_attachments", theirs["id"]) not in acc.calls
    assert store.stale_history_ids(PID) == set()


def test_reordered_members_and_volatile_keys_are_no_change(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    a, b = {"id": "A1", "type": "user"}, {"id": "B2", "type": "user"}
    theirs = fx.make_rfi(assignedTo=[a, b], hash="h1", syncVersion=1)
    store, acc = make_env(clock, [theirs])
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[b, a], hash="h2", syncVersion=2,
             bridgeSyncOutdated=True)
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["counts"]["open_changed"] == 0 and res["changed"] == 0
    assert detail_ids(acc) == [] and store.stale_history_ids(PID) == set()
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"] == [a, b]  # not rewritten


def test_changed_detail_fetches_capped_with_warning(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    monkeypatch.setattr(sync, "OPEN_CHANGED_MAX", 1)
    rfis = [other(), other()]
    store, acc = make_env(clock, rfis)
    sync_(acc, store, "full", clock)
    for r in rfis:
        acc.edit(r["id"], bump=False, responses=[{"id": "x"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "warning" and res["counts"]["open_changed"] == 2
    assert any("2 open RFIs changed" in w for w in res["warnings"])
    assert len(detail_ids(acc)) == 1
    # details are capped; history is queued for every changed RFI (none lost over the cap)
    assert len([c for c in acc.calls if c[0] == "rfi_activities"]) == 2
    assert store.stale_history_ids(PID) == set()
    assert all(store.get_rfi(PID, r["id"]).data["responses"] == [{"id": "x"}] for r in rfis)


def test_open_pass_failure_is_a_warning(clock):
    from tests.test_sync import WrappedAcc
    store, acc = make_env(clock, [other()])
    sync_(acc, store, "full", clock)

    class OpenFails(WrappedAcc):
        def search_rfis(self, body):
            from tests.test_sync import is_open_refresh
            if is_open_refresh(body):
                raise AccError(500, "open search down")
            return self.inner.search_rfis(body)

    clock.advance(hours=1)
    res = sync_(OpenFails(acc), store, "incremental", clock)
    assert res["status"] == "warning" and res["error"] is None, res
    assert any("open RFIs not refreshed" in w for w in res["warnings"])
    assert store.get_sync_state(PID, "incremental")["watermark"] is not None


def test_reconcile_and_open_pass_racing_on_one_row_still_see_the_change(clock):
    """Both passes list the row at the same moment: compare + upsert is one step per page,
    so whichever goes first sees the change."""
    import threading
    from tests.test_sync import WrappedAcc
    theirs = other()
    store, acc = make_env(clock, [theirs])
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": fx.NYA_USER_ID, "type": "user"}])
    both = threading.Barrier(2, timeout=5)

    class Together(WrappedAcc):
        def search_rfis(self, body):
            page = self.inner.search_rfis(body)
            if "updatedAt" not in body["filter"] and "fields" not in body:
                both.wait()  # reconcile and open pass return their page together
            return page

    clock.advance(hours=2)
    res = sync_(Together(acc), store, "incremental", clock)
    assert res["status"] == "ok", res
    assert res["counts"]["open_changed"] == 1
    assert store.stale_history_ids(PID) == {theirs["id"]} or \
        ("rfi_activities", theirs["id"]) in acc.calls


def test_conditions_mode_open_refresh_runs_beside_narrow_reconcile(clock):
    from tests.test_sync import reconcile_searches, set_scope, status_in
    theirs = other()
    store, acc = make_env(clock, [theirs])
    set_scope(store, {"all": [status_in(*OPEN)]}, mode="conditions")
    sync_(acc, store, "full", clock)
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert len(open_searches(acc)) == 1 and len(reconcile_searches(acc)) == 1
    assert res["counts"]["open_refreshed"] == 1 and res["counts"]["open_changed"] == 1
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"][0]["id"] == OTHER2


def test_silent_response_change_rereads_attachment_folder(clock):
    """A response (with its file) added without a new `updatedAt`: the open refresh finds the
    change, so the attachment folder and records are re-read in the same incremental run."""
    rfi = other(attachmentsCount=0, virtualFolderUrn="urn:f1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.edit(rfi["id"], bump=False, responses=[
        {"id": "resp-1", "createdAt": "2026-03-03T10:00:00Z", "updatedAt": "2026-03-03T10:00:00Z",
         "text": "see SSK"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] in ("ok", "warning"), res
    assert ("rfi_attachments", rfi["id"]) in acc.calls


# ---------------------------------------------------------------- closed RFIs in the views (Task 7)

def refresh_filters(acc):
    """Filters of the open-refresh passes (status lists covering every non-terminal code)."""
    return [b["filter"] for b in searches(acc)
            if set(b["filter"]) == {"status", "includeHidden"} and "fields" not in b
            and set(b["filter"]["status"]) >= set(sync.REFRESH_STATUSES)]


def test_open_refresh_covers_non_terminal_statuses(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    answered = fx.make_rfi(status="answered")  # NYA left as assignee: group 2
    draft = other(status="draft", coReviewers=[])  # ACC lists the key, empty
    store, acc = make_env(clock, [answered, draft, fx.make_rfi(status="closed")])
    sync_(acc, store, "full", clock)
    assert store.get_rfi_derived(PID, [answered["id"]])[answered["id"]]["viewGroup"] == 2
    assert store.get_rfi_derived(PID, [draft["id"]])[draft["id"]]["nyaFirstSeenAt"] is None

    acc.edit(answered["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    acc.edit(draft["id"], bump=False, coReviewers=[{"id": fx.NYA_USER_ID, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert refresh_filters(acc) == [{"status": sorted(sync.REFRESH_STATUSES),
                                     "includeHidden": True}]
    assert res["counts"]["open_changed"] == 2
    assert store.get_rfi(PID, answered["id"]).data["assignedTo"][0]["id"] == OTHER2
    got = store.get_rfi_derived(PID, [draft["id"]])[draft["id"]]
    assert got["nyaFirstSeenAt"] is not None and got["viewGroup"] == 2
    for rid in (answered["id"], draft["id"]):
        assert rid in detail_ids(acc)  # silent change: detail re-read
    assert ("rfi_activities", answered["id"]) in acc.calls  # stale history re-read
    assert ("rfi_activities", draft["id"]) not in acc.calls  # ignored even when stale
    assert ("rfi_comments", draft["id"]) not in acc.calls


def test_unknown_status_silent_reassign_refreshed(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    odd = fx.make_rfi(status="weirdNew")
    store, acc = make_env(clock, [odd])
    sync_(acc, store, "full", clock)
    assert store.get_rfi_derived(PID, [odd["id"]])[odd["id"]]["viewGroup"] == 2

    acc.edit(odd["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock, lookups=True)
    flts = refresh_filters(acc)
    assert len(flts) == 1 and "weirdNew" in flts[0]["status"]
    assert any("weirdNew" in w for w in res["warnings"])
    assert store.get_rfi(PID, odd["id"]).data["assignedTo"][0]["id"] == OTHER2
    assert store.get_rfi_derived(PID, [odd["id"]])[odd["id"]]["viewGroup"] == 2
    assert res["counts"]["open_changed"] == 1
    assert odd["id"] in detail_ids(acc)
    assert ("rfi_activities", odd["id"]) in acc.calls


# ---------------------------------------------------------------- on-open refresh stays light

BACKLOG_CALLS = ("detail_due", "nonterminal_without_detail", "stale_history_ids",
                 "history_unread_ids")


def spy_store(store, monkeypatch):
    called: list[str] = []
    for name in BACKLOG_CALLS:
        real = getattr(store, name)

        def spy(*a, _real=real, _name=name, **kw):
            called.append(_name)
            return _real(*a, **kw)
        monkeypatch.setattr(store, name, spy)
    return called


def test_on_open_refresh_reads_no_backlogs_but_scheduled_does(clock, monkeypatch):
    from tests.test_sync import set_scope, status_in
    closed = [fx.make_rfi(status="closed") for _ in range(3)]
    mine = fx.make_rfi()
    store, acc = make_env(clock, [mine, *closed])
    set_scope(store, {"all": [status_in(*OPEN, "closed")]}, mode="conditions")
    sync_(acc, store, "full", clock)
    acc.edit(mine["id"], title="changed")  # a changed row: still upserted + re-detailed
    clock.advance(hours=1)
    acc.calls.clear()
    called = spy_store(store, monkeypatch)
    res = sync_(acc, store, "incremental", clock, lookups=False)
    assert res["status"] in ("ok", "warning"), res
    assert called == []
    assert "detail_due" not in res["counts"]
    assert store.get_rfi(PID, mine["id"]).data["title"] == "changed"
    assert mine["id"] in detail_ids(acc)
    assert not any(rid in detail_ids(acc) for rid in (c["id"] for c in closed))

    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock)  # scheduled: backlogs run
    assert "detail_due" in called and "stale_history_ids" in called


# ---------------------------------------------------------------- ACC's search status enum

def test_refresh_filter_sends_only_codes_acc_search_accepts():
    # live: ACC's search rejects answeredRev2 (400 ENUM_MISMATCH path filter.status)
    assert "answeredRev2" not in sync.REFRESH_STATUSES
    assert set(sync.REFRESH_STATUSES) == set(NON_TERMINAL_STATUSES) - {"answeredRev2"}


def test_enum_mismatch_codes_parsed_from_json_and_text_bodies():
    from tests.fakes import enum_mismatch_body
    sent = ["answered", "answeredRev2", "weirdNew"]
    assert sync.enum_rejected(enum_mismatch_body(["answeredRev2"]), sent) == {"answeredRev2"}
    assert sync.enum_rejected('ENUM_MISMATCH params ["answeredRev2"] path filter.status',
                              sent) == {"answeredRev2"}
    assert sync.enum_rejected('{"code": "OTHER"}', sent) == set()
    assert sync.enum_rejected(enum_mismatch_body(["notSent"]), sent) == set()


def test_open_refresh_drops_rejected_codes_and_retries_once(clock, monkeypatch):
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    monkeypatch.setattr(sync, "_SEARCH_REJECTED", set())
    odd = other(status="weirdNew")
    theirs = other()
    store, acc = make_env(clock, [odd, theirs])
    sync_(acc, store, "full", clock)
    acc.status_enum = set(sync.REFRESH_STATUSES) | set(OPEN)  # refuses the unknown code
    acc.edit(theirs["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}])
    clock.advance(hours=2)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    flts = refresh_filters(acc)
    assert len(flts) == 2 and "weirdNew" in flts[0]["status"]
    assert "weirdNew" not in flts[1]["status"]
    assert not any("open RFIs not refreshed" in w for w in res["warnings"]), res
    assert store.get_rfi(PID, theirs["id"]).data["assignedTo"][0]["id"] == OTHER2
    assert res["counts"]["open_changed"] == 1
    # remembered: the next run sends only accepted codes (no 400 again)
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    flts = refresh_filters(acc)
    assert len(flts) == 1 and "weirdNew" not in flts[0]["status"]
    assert not any("open RFIs not refreshed" in w for w in res["warnings"]), res


def test_open_refresh_enum_mismatch_twice_is_one_warning(clock, monkeypatch):
    monkeypatch.setattr(sync, "_SEARCH_REJECTED", set())
    from tests.fakes import enum_mismatch_body
    from tests.test_sync import WrappedAcc, is_open_refresh
    store, acc = make_env(clock, [other()])
    sync_(acc, store, "full", clock)
    tried = []

    class AlwaysRejects(WrappedAcc):
        def search_rfis(self, body):
            flt = body.get("filter") or {}
            if set(flt) == {"status", "includeHidden"} and "fields" not in body:
                tried.append(list(flt["status"]))
                raise AccError(400, enum_mismatch_body([flt["status"][0]]))
            return self.inner.search_rfis(body)

    clock.advance(hours=1)
    res = sync_(AlwaysRejects(acc), store, "incremental", clock)
    assert res["status"] == "warning" and res["error"] is None, res
    assert any("open RFIs not refreshed" in w for w in res["warnings"])
    assert len(tried) == 2 and tried[0][0] not in tried[1]  # one retry, then a warning
    assert is_open_refresh({"filter": {"status": tried[0], "includeHidden": True}})


def _crawl_calls(acc, rid):
    return [name for name, arg in acc.calls
            if arg == rid and name in ("rfi_activities", "rfi_attachments")]


def test_search_shape_differing_from_detail_is_not_a_change_every_run(clock, monkeypatch):
    """Live (RFIs 05367, 05572, 05600, 05661, 05735.1): open RFIs with draft responses whose
    search row never equals the stored detail (`responses`). Each incremental flagged them as
    changed, wrote the search shape, re-read the detail (writing it back), marked history and
    attachments stale and re-crawled them: rows rewritten with no content change every run,
    view_generation moved, ~15 ACC calls per run."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(responses=[], draftResponses=[{"id": "d1", "state": "draft"}],
                virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi, other()])
    acc.search_shape[rfi["id"]] = {"responses": [{"id": "d1", "state": "draft"}]}
    sync_(acc, store, "full", clock)
    stored = store.get_rfi(PID, rfi["id"]).data
    assert stored["responses"] == [] and stored["draftResponses"] == [{"id": "d1",
                                                                       "state": "draft"}]
    reads = 0
    for _ in range(3):
        clock.advance(minutes=10)
        gen = store.view_generation(PID)
        acc.calls.clear()
        res = sync_(acc, store, "incremental", clock)
        assert res["status"] == "ok", res
        assert res["changed"] == 0, res["counts"]
        assert store.view_generation(PID) == gen
        assert not _crawl_calls(acc, rfi["id"])
        reads += detail_ids(acc).count(rfi["id"])
    assert reads <= 1  # verified once, then known to be the same RFI
    assert store.get_rfi(PID, rfi["id"]).data == stored


def test_search_shape_difference_with_a_real_change_still_rereads(clock, monkeypatch):
    """The detail is re-read and differs: a real silent change (history and, for responses,
    attachments re-read), even when the search row always differs from the detail."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(responses=[], draftResponses=[{"id": "d1"}], virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    acc.search_shape[rfi["id"]] = {"responses": [{"id": "d1"}]}
    sync_(acc, store, "full", clock)
    for _ in range(2):
        clock.advance(minutes=10)
        sync_(acc, store, "incremental", clock)
    acc.edit(rfi["id"], bump=False, responses=[{"id": "r1"}], draftResponses=[])
    acc.search_shape[rfi["id"]] = {"responses": [{"id": "r1"}, {"id": "d2"}]}
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert store.get_rfi(PID, rfi["id"]).data["responses"] == [{"id": "r1"}]
    assert ("rfi_activities", rfi["id"]) in acc.calls
    assert res["counts"]["attachment_folders"] == 1


def test_silent_change_detail_failure_falls_back_to_the_search_row(clock, monkeypatch):
    """A changed RFI whose detail read fails keeps today's behaviour: the search row is
    stored and its history (and attachments) marked stale for the crawls."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.edit(rfi["id"], bump=False, assignedTo=[{"id": OTHER2, "type": "user"}],
             responses=[{"id": "resp1"}])
    acc.detail_errors[rfi["id"]] = AccError(500, "boom")
    clock.advance(minutes=10)
    res = sync_(acc, store, "incremental", clock)
    assert res["counts"]["detail_failed"] == 1
    data = store.get_rfi(PID, rfi["id"]).data
    assert data["assignedTo"] == [{"id": OTHER2, "type": "user"}]
    assert data["responses"] == [{"id": "resp1"}]
    assert ("rfi_activities", rfi["id"]) in acc.calls


def test_search_only_attachment_count_change_still_recrawls(clock, monkeypatch):
    """Codex review of 1a0ca6d: the search row shows a new attachmentsCount while the detail
    is still equal to the stored row. Only `responses` is a known search/detail shape
    difference: any other changed key keeps its invalidation (crawl), once."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(attachmentsCount=0, virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.search_shape[rfi["id"]] = {"attachmentsCount": 1}
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert res["counts"].get("attachment_folders") == 1
    assert ("rfi_activities", rfi["id"]) in acc.calls
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert not _crawl_calls(acc, rfi["id"]) and res["changed"] == 0, res["counts"]


def test_rotating_detail_read_of_a_proven_shape_marks_the_change(clock, monkeypatch):
    """Codex review of 1a0ca6d: the search row matches the remembered (search, detail) pair,
    so the open refresh leaves it alone; the rotating detail slice then reads a new response.
    The silent change must still re-read history and attachments."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(responses=[], draftResponses=[{"id": "d1"}], virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    acc.search_shape[rfi["id"]] = {"responses": [{"id": "d1"}]}
    sync_(acc, store, "full", clock)
    for _ in range(2):
        clock.advance(minutes=10)
        sync_(acc, store, "incremental", clock)
    acc.edit(rfi["id"], bump=False, responses=[{"id": "r1"}])  # search row unchanged
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 50)
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert res["status"] == "ok", res
    assert store.get_rfi(PID, rfi["id"]).data["responses"] == [{"id": "r1"}]
    assert ("rfi_activities", rfi["id"]) in acc.calls
    assert res["counts"]["attachment_folders"] == 1


def test_rfi_in_reconcile_and_open_refresh_is_suppressed_in_both(clock, monkeypatch):
    """Codex review of 1a0ca6d: an NYA-assigned open RFI comes back from the candidate
    reconcile and the open refresh. The second pass must keep the first pass's decision,
    not upsert the search shape again (2 writes, a detail read and crawls every run)."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    mine = fx.make_rfi(responses=[], draftResponses=[{"id": "d1"}],
                       virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [mine])
    acc.search_shape[mine["id"]] = {"responses": [{"id": "d1"}]}
    sync_(acc, store, "full", clock)
    stored = store.get_rfi(PID, mine["id"]).data
    reads = 0
    for _ in range(3):
        clock.advance(minutes=10)
        acc.calls.clear()
        res = sync_(acc, store, "incremental", clock)
        assert res["status"] == "ok", res
        assert res["changed"] == 0, res["counts"]
        assert not _crawl_calls(acc, mine["id"])
        reads += detail_ids(acc).count(mine["id"])
    assert reads <= 1
    assert store.get_rfi(PID, mine["id"]).data == stored


def test_search_only_reassignment_and_responses_change_recrawls_attachments(clock, monkeypatch):
    """Codex review: `responses` is a known shape difference, but beside another real
    search-only change it still decides the attachment re-read."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.search_shape[rfi["id"]] = {"assignedTo": [{"id": OTHER2, "type": "user"}],
                                   "responses": [{"id": "r9"}]}
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert ("rfi_activities", rfi["id"]) in acc.calls
    assert res["counts"].get("attachment_folders") == 1, res["counts"]


def test_failed_stale_mark_is_retried_next_run(clock, monkeypatch):
    """Codex review: the proven (search, detail) pair is remembered only once its stale mark
    is stored; a failed mark is retried by the next run."""
    monkeypatch.setattr(sync, "OPEN_DETAIL_SLICE", 0)
    rfi = other(attachmentsCount=0, virtualFolderUrn="urn:folder:1")
    store, acc = make_env(clock, [rfi])
    sync_(acc, store, "full", clock)
    acc.search_shape[rfi["id"]] = {"attachmentsCount": 1}
    real = store.mark_history_stale

    def boom(*a, **k):
        raise RuntimeError("db blip")
    monkeypatch.setattr(store, "mark_history_stale", boom)
    clock.advance(minutes=10)
    sync_(acc, store, "incremental", clock)
    monkeypatch.setattr(store, "mark_history_stale", real)
    clock.advance(minutes=10)
    acc.calls.clear()
    res = sync_(acc, store, "incremental", clock)
    assert ("rfi_activities", rfi["id"]) in acc.calls
    assert res["counts"].get("attachment_folders") == 1, res["counts"]
