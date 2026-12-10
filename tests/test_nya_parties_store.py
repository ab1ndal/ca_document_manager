""""What counts as NYA" with a store (plan 2026-12-09-shared-nya-parties, Tasks 1-3): the
received rule, involvement hash, dry run, members and the submittal parties. Memory and
Postgres (`-m db`, local test database only)."""
from __future__ import annotations

import copy
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from backend import nya_parties as npm
from backend import submittal_parties as sp
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED, NYA_RECEIVED, nya_ref_rule
from tests import fixtures as fx

P = fx.PROJECT_ID
ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID
MEMBER = "MEMBERUSER1"
CO = "273700666"
BY = "a@nyase.com"
UTC = ZoneInfo("UTC")


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


def seed(store, user=ME):
    store.create_project(P, "Proj", "acc", BY)
    if user is not None:
        store.replace_connection(P, "at", "rt", 3600, user, "NYA")
    return store


def nya_doc(members=True):
    return {"v": 1, "picks": [{"kind": "company", "id": CO, "members": members}],
            "people": {"added": [], "removed": []}, "names": {f"company:{CO}": "NYA"}}


def _entry(published, co=None, assigned=None):
    diffs = []
    if co is not None:
        diffs.append({"propertyName": "coReviewers", "newValue": co})
    if assigned is not None:
        diffs.append({"propertyName": "assignedTo", "newValue": assigned})
    return {"published": published, "rfi": {"status": "closed"}, "differences": diffs}


def _legacy_involvement(store):
    ctx = cp.context(store, P)
    return cp.received_hash(cp.received_definition(store, P), ctx.tag_sets,
                            ctx.catalog.version, ctx.connection_user_id) + cp.GROUP_RULE_TAG


def test_no_document_keeps_todays_hashes(store):
    seed(store)
    ctx = cp.context(store, P)
    assert ctx.nya is None and npm.load(store, P) is None
    got = cp.involvement_predicate(store, P, ctx)
    assert got[1] == _legacy_involvement(store)
    # `{"ref": "nya"}` without a document: the connection alone, like `{"ref": "connection"}`
    rfi = fx.make_rfi(status="closed", coReviewers=[{"id": ME, "type": "user"}])
    assert got[0](rfi)
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(NYA_RECEIVED), 0, BY)
    assert cp.involvement_predicate(store, P)[0](rfi)


def test_document_marks_company_and_members_from_history(store):
    seed(store)
    store.merge_people(P, {MEMBER: "Mia Member"}, "activity", companies={MEMBER: "NYA"})
    by_co, by_member, other, none = (fx.make_rfi(status="closed", assignedTo=[{"id": OTHER, "type": "user"}]) for _ in range(4))
    store.upsert_search_rows(P, [by_co, by_member, other, none])
    store.set_activity_log(P, {
        by_co["id"]: ("s", None, [_entry("2026-03-02T10:00:00Z",
                                         co=[{"id": CO, "type": "company", "name": "NYA"}])]),
        by_member["id"]: ("s", None, [_entry("2026-03-03T10:00:00Z",
                                             assigned=[{"id": MEMBER, "type": "user"}])]),
        # the company id inside text or as another type never counts
        other["id"]: ("s", None, [_entry("2026-03-04T10:00:00Z",
                                         co=[{"id": CO, "type": "role"}], assigned=f"x{CO}")]),
    })
    cp.apply_rules(store, P, rederive_limit=None)
    before = store.get_project(P)["involvement_hash"]
    assert before == _legacy_involvement(store)
    ids = [r["id"] for r in (by_co, by_member, other, none)]
    assert all(d["nyaFirstSeenAt"] is None for d in store.get_rfi_derived(P, ids).values())
    # the confirm: the doc, then the received rule's connection values -> {"ref": "nya"}
    store.put_settings_doc(P, "nya_parties", nya_doc(), 0, BY)
    rule, changed = nya_ref_rule(cp.received_definition(store, P))
    assert changed and rule == NYA_RECEIVED
    # dry run: what would change, nothing written
    dry = cp.rederive_received(store, P, dry_run=True, defn=rule)
    assert set(dry) == {by_co["id"], by_member["id"]}
    assert dry[by_co["id"]] == (None, datetime(2026, 3, 2, 10, tzinfo=UTC))
    assert all(d["nyaFirstSeenAt"] is None for d in store.get_rfi_derived(P, ids).values())
    store.put_settings_doc(P, "received:rfi", rule, 0, BY)
    out = cp.apply_rules(store, P, rederive_limit=10)
    assert out["received_rederived"] >= 2
    derived = store.get_rfi_derived(P, ids)
    assert derived[by_co["id"]]["nyaFirstSeenAt"] is not None
    assert derived[by_member["id"]]["nyaFirstSeenAt"] is not None
    assert derived[other["id"]]["nyaFirstSeenAt"] is None
    after = store.get_project(P)["involvement_hash"]
    assert after != before and ":n" in after
    assert cp.involvement_current(store, P)
    # the first pass seeds the members silently
    assert set(npm.known_members(store, P)["members"]) == {MEMBER}
    assert not [a for a in store.list_audit(P) if a["action"] == "nya_member_found"]


def test_new_member_found_later_is_audited_and_regroups(store):
    seed(store)
    store.put_settings_doc(P, "nya_parties", nya_doc(), 0, BY)
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(NYA_RECEIVED), 0, BY)
    cp.apply_rules(store, P, rederive_limit=None)
    first = store.get_project(P)["involvement_hash"]
    rfi = fx.make_rfi(status="closed", assignedTo=[{"id": OTHER, "type": "user"}])
    store.upsert_search_rows(P, [rfi])
    store.set_activity_log(P, {rfi["id"]: ("s", None, [
        _entry("2026-04-01T10:00:00Z", assigned=[{"id": MEMBER, "type": "user"}])])})
    store.merge_people(P, {MEMBER: "Mia Member"}, "activity", companies={MEMBER: "NYA"})
    assert not cp.involvement_current(store, P)  # the set moved: the next pass regroups
    cp.apply_rules(store, P, rederive_limit=10)
    assert store.get_project(P)["involvement_hash"] != first
    found = [a for a in store.list_audit(P) if a["action"] == "nya_member_found"]
    assert [a["detail"]["personId"] for a in found] == [MEMBER]
    assert store.get_rfi_derived(P, [rfi["id"]])[rfi["id"]]["nyaFirstSeenAt"] is not None
    # the member's company moves away: a `left` day, the mark stays
    store.merge_people(P, {MEMBER: "Mia Member"}, "export", companies={MEMBER: "HDR"})
    cp.apply_rules(store, P, rederive_limit=None)
    assert npm.known_members(store, P)["members"][MEMBER].get("left")
    assert store.get_rfi_derived(P, [rfi["id"]])[rfi["id"]]["nyaFirstSeenAt"] is not None
    assert cp.context(store, P).nya.users[MEMBER] is not None  # history before still counts


def test_submittal_parties_old_key_then_shared_doc(store):
    seed(store)
    store.put_settings_doc(P, "nya_parties:submittal", [["role", "R1"]], 0, BY)
    assert sp.setup_parties(store, P) == {("role", "R1")}
    store.merge_people(P, {MEMBER: "Mia"}, "activity", companies={MEMBER: "NYA"})
    store.put_settings_doc(P, "nya_parties", nya_doc(), 0, BY)
    assert sp.setup_parties(store, P) == {("company", CO), ("user", MEMBER)}  # the doc wins
    assert sp.setup_from_doc(store, P, nya_doc(members=False)) == {("company", CO)}
    out = cp.preview_submittal_parties(store, P, nya_doc())
    assert set(out) >= {"marked", "unmarked"}


def test_party_names_rank_and_history_kept(store):
    seed(store)
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    store.set_submittal_lookups(P, {"company_names": {
        "C1": {"name": "Exported", "source": "export"},
        "C2": {"name": "Guess", "source": "learned"}}}, now=now)
    n = store.set_party_names(P, "company", {"C1": "Hist 1", "C2": "Hist 2", "C3": "Hist 3",
                                             "": "x", "C4": " "}, "history")
    assert n == 2
    names = store.get_submittal_lookups(P)["company_names"]
    assert names["C1"] == {"name": "Exported", "source": "export"}
    assert names["C2"] == {"name": "Hist 2", "source": "history"}
    assert store.set_party_names(P, "company", {"C3": "Hist 3"}, "history") == 0
    # the submittal sync rebuilds the list: history names it leaves out or only guesses stay
    store.set_submittal_lookups(P, {"company_names": {
        "C1": {"name": "Exported", "source": "export"},
        "C2": {"name": "Guess", "source": "learned"},
        "C3": {"name": "Payload", "source": "payload"}}}, now=now)
    names = store.get_submittal_lookups(P)["company_names"]
    assert names["C2"]["source"] == "history" and names["C3"]["source"] == "payload"
    with pytest.raises(ValueError):
        store.set_party_names(P, "user", {"U": "x"}, "history")
    with pytest.raises(ValueError):
        store.set_party_names(P, "company", {"C": "x"}, "guess")


def test_received_hash_unchanged_without_nya_ref(store):
    seed(store)
    store.put_settings_doc(P, "nya_parties", nya_doc(), 0, BY)
    ctx = cp.context(store, P)
    assert ctx.nya is not None
    defn = copy.deepcopy(DEFAULT_RECEIVED)  # connection only: the set does not move it
    assert cp.received_hash_for(defn, ctx) == cp.received_hash(
        defn, ctx.tag_sets, ctx.catalog.version, ctx.connection_user_id)
    assert cp.received_hash_for(NYA_RECEIVED, ctx) != cp.received_hash(
        NYA_RECEIVED, ctx.tag_sets, ctx.catalog.version, ctx.connection_user_id)


# ---------------------------------------------------------------- PR #68 review (part A)

def _confirm(store, doc, version=0):
    from backend import nya_settings
    got = nya_settings.preview(store, P, copy.deepcopy(doc))
    out = nya_settings.apply(store, P, copy.deepcopy(doc), version=version,
                             preview_hash=got["previewHash"], by=BY, sleep=lambda s: None,
                             wait=0)
    return got, out


def test_apply_works_on_a_two_connection_pool_and_preview_equals_apply(store):
    # pg_store's pool has two connections, as a CLI's `open_store`: both sync locks share one
    seed(store)
    store.merge_people(P, {MEMBER: "Mia Member"}, "activity", companies={MEMBER: "NYA"})
    # assigned to a member now, no stored history: the apply marks it (current data)
    now_only = fx.make_rfi(status="open", assignedTo=[{"id": MEMBER, "type": "user"}])
    # found in history only
    hist = fx.make_rfi(status="closed", assignedTo=[{"id": OTHER, "type": "user"}])
    none = fx.make_rfi(status="closed", assignedTo=[{"id": OTHER, "type": "user"}])
    store.upsert_search_rows(P, [now_only, hist, none])
    store.set_activity_log(P, {hist["id"]: ("s", None, [
        _entry("2026-03-03T10:00:00Z", assigned=[{"id": MEMBER, "type": "user"}])])})
    cp.apply_rules(store, P, rederive_limit=None)
    got, out = _confirm(store, nya_doc())
    assert got["kinds"]["rfi"]["newlyMarked"] == 2
    marked = {rid for rid, d in store.get_rfi_derived(
        P, [now_only["id"], hist["id"], none["id"]]).items() if d["nyaFirstSeenAt"]}
    assert marked == {now_only["id"], hist["id"]}
    assert out["applied"]["rfi"]["marked"] + out["applied"]["rfi"]["received_rederived"] >= 1
    # the confirm seeds the members it showed: nobody is audited as found
    assert set(npm.known_members(store, P)["members"]) == {MEMBER}
    assert not [a for a in store.list_audit(P) if a["action"] == "nya_member_found"]
    # a second preview of the same document: nothing new to mark
    from backend import nya_settings
    again = nya_settings.preview(store, P, nya_doc())
    assert again["kinds"]["rfi"]["newlyMarked"] == 0


def test_upsert_with_answers_by_people_under_a_held_lock_never_waits_for_a_connection(store):
    import time
    seed(store)
    doc = {**nya_doc(), "answersByPeople": True}
    store.merge_people(P, {MEMBER: "Mia Member"}, "activity", companies={MEMBER: "NYA"})
    store.put_settings_doc(P, "nya_parties", doc, 0, BY)
    rfi = fx.make_rfi(status="open", coReviewers=[{"id": ME, "type": "user"}])
    with store.try_sync_lock(P) as lock:
        assert lock is not None
        t0 = time.monotonic()
        store.upsert_search_rows(P, [rfi])
        store.refresh_involvement(P, lambda d: True, "h")
        assert time.monotonic() - t0 < 5


def test_answers_set_read_errors_propagate(store, monkeypatch):
    seed(store)
    store.put_settings_doc(P, "nya_parties", {**nya_doc(), "answersByPeople": True}, 0, BY)

    def boom(*a, **k):
        raise RuntimeError("read failed")
    monkeypatch.setattr(npm, "load", boom)
    with pytest.raises(RuntimeError):
        store.upsert_search_rows(P, [fx.make_rfi(status="open")])


def test_removal_day_passing_changes_hashes_and_answerers():
    from datetime import date
    nya = npm.NyaSet(connection=ME, users={MEMBER: date(2026, 12, 9), OTHER: None},
                     answers=True)
    assert nya.hash(date(2026, 12, 9)) == nya.hash(date(2026, 12, 8))
    assert nya.hash(date(2026, 12, 10)) != nya.hash(date(2026, 12, 9))
    assert MEMBER in npm.answerers(nya, ME, date(2026, 12, 9))
    assert MEMBER not in npm.answerers(nya, ME, date(2026, 12, 10))
    cond = {"v": 1, "kind": "rfi", "root": {"field": "assignedTo", "op": "includes",
                                            "value": {"ref": "nya"}}}
    a = cp.scope_hash(cond, {}, 1, ME, nya=nya, today=date(2026, 12, 9))
    b = cp.scope_hash(cond, {}, 1, ME, nya=nya, today=date(2026, 12, 10))
    c = cp.scope_hash(cond, {}, 1, ME, nya=npm.connection_only(ME), today=date(2026, 12, 9))
    assert len({a, b, c}) == 3
    # a scope without the NYA reference keeps today's hash
    plain = {"v": 1, "kind": "rfi", "root": {"field": "status", "op": "is", "value": "open"}}
    assert cp.scope_hash(plain, {}, 1, ME, nya=nya) == cp.scope_hash(plain, {}, 1, ME)


def test_put_settings_docs_is_one_transaction_with_one_audit_row(store):
    from backend.errors import StaleSettings

    seed(store)
    n0 = len(store.list_audit(P, limit=500))
    with pytest.raises(StaleSettings):
        store.put_settings_docs(P, [(npm.DOC_KEY, nya_doc(), 0),
                                    ("received:rfi", NYA_RECEIVED, 7)], "pm@x",
                                audit=("nya_parties_updated", {"x": 1}))
    assert store.get_settings_doc(P, npm.DOC_KEY)["value"] is None
    assert len(store.list_audit(P, limit=500)) == n0
    versions = store.put_settings_docs(P, [(npm.DOC_KEY, nya_doc(), 0),
                                           ("received:rfi", NYA_RECEIVED, 0)], "pm@x",
                                       audit=("nya_parties_updated", {"x": 1}))
    assert versions == [1, 1]
    rows = store.list_audit(P, limit=500)
    assert len(rows) == n0 + 1 and rows[0]["action"] == "nya_parties_updated"
    store.put_settings_docs(P, [(npm.DOC_KEY, nya_doc(members=False), 1)], "sync",
                            audit=None)
    assert len(store.list_audit(P, limit=500)) == n0 + 1
    assert store.get_settings_doc(P, npm.DOC_KEY)["version"] == 2


# ---------------------------------------------------------------- PR #68 review: rollback

def _backup(store):
    from backend import nya_settings
    cur = nya_settings.current(store, P)
    return {"projectId": P, "doc": cur["doc"], "saved": cur["saved"],
            "receivedRule": cp.received_definition(store, P)}


def _rollback(store, backup):
    from backend import nya_settings
    return nya_settings.rollback(store, P, copy.deepcopy(backup), by=BY,
                                 sleep=lambda s: None, wait=0)


def test_rollback_to_no_setting_clears_the_doc_and_rule_in_one_audit_row(store):
    seed(store)
    before = _backup(store)
    assert before["saved"] is False
    _confirm(store, nya_doc())
    assert npm.stored_doc(store, P)["value"] is not None
    assert npm.uses_nya_ref(cp.received_definition(store, P)["condition"])
    v_saved = npm.stored_doc(store, P)["version"]
    n0 = len(store.list_audit(P, limit=500))
    out = _rollback(store, before)
    assert out["docRestored"] is True and out["receivedRuleRestored"] is True
    stored = npm.stored_doc(store, P)
    # cleared, not reset: the version moves on so an old writer stays stale
    assert stored["value"] is None and stored["version"] == v_saved + 1
    assert cp.received_definition(store, P) == before["receivedRule"]
    new = store.list_audit(P, limit=500)[:len(store.list_audit(P, limit=500)) - n0]
    acts = [a["action"] for a in new]
    assert acts.count("nya_parties_updated") == 1 and "received_updated" not in acts
    row = next(a for a in new if a["action"] == "nya_parties_updated")
    assert row["detail"]["rollback"] is True and row["detail"]["after"] is None
    assert "receivedAfter" in row["detail"]
    # a second rollback of the same backup writes nothing
    n1 = len(store.list_audit(P, limit=500))
    again = _rollback(store, before)
    assert again["docRestored"] is False and again["receivedRuleRestored"] is False
    assert len(store.list_audit(P, limit=500)) == n1


def test_rollback_to_a_saved_doc_keeps_removed_picks_pending(store):
    seed(store)
    _confirm(store, nya_doc())
    saved = _backup(store)
    assert saved["saved"] is True
    other = {"v": 1, "picks": [{"kind": "company", "id": "999", "members": True}],
             "people": {"added": [], "removed": []}, "names": {"company:999": "Other"}}
    _confirm(store, other, version=npm.stored_doc(store, P)["version"])
    out = _rollback(store, saved)
    assert out["docRestored"] is True and out["receivedRuleRestored"] is False
    doc = npm.stored_doc(store, P)["value"]
    assert [(p["kind"], p["id"]) for p in doc["picks"]] == [("company", CO)]
    # the pick the backup lacks waits in pendingRemovals until a submittal pass undid its
    # marks (the rollback's own pass clears it when submittals are on)
    from backend import item_kinds
    sub_on = item_kinds.SUBMITTAL in item_kinds.enabled_kinds(store.get_project(P) or {})
    assert (("company", "999") in npm.pending_removals(doc)) is not sub_on


def test_rollback_refused_while_a_sync_holds_a_lock_and_bad_backups(store):
    from backend import nya_settings
    seed(store)
    before = _backup(store)
    _confirm(store, nya_doc())
    from tests.test_app_conditions_submittal import _hold
    for kind in ("rfi", "submittal"):
        release = threading.Event()
        t = _hold(store, release, kind)
        try:
            with pytest.raises(nya_settings.Refused) as e:
                _rollback(store, before)
            assert e.value.code == "sync_running"
        finally:
            release.set()
            t.join(5)
        assert npm.stored_doc(store, P)["value"] is not None
    for bad in ({**before, "projectId": "other"}, {k: v for k, v in before.items()
                                                    if k != "saved"},
                {**before, "receivedRule": None}, {**before, "saved": True, "doc": {"v": 9}}):
        with pytest.raises(ValueError):
            nya_settings.check_backup(bad, P)
