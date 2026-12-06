"""ViewService in `conditions` / `shadow` mode: saved views over the scope rows, base-filter
bucketing with view decisions, the by-name alias, the shadow comparison and the v2 received
date (in-memory store only; the legacy fixtures migrated with the Task 6 converter)."""
from __future__ import annotations

import copy
import re
from datetime import timedelta

import pytest

from backend import conditions_legacy as L
from backend import views as views_mod
from backend.auth import User
from backend.classify import collect_evidence, evidence_signature
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from backend.conditions.engine import CompiledBase, compile_base
from backend.errors import Conflict, NotFound
from backend.fields import increment_options
from backend.rfi_columns import parse_ts
from backend.store import GROUP_CLOSED, GROUP_WITH_NYA, VIEW_GROUPS, ViewDecision
from backend.views import (WARN_BASE_SKIPPED, WARN_FILTER_SKIPPED, WARN_GROUPS_UPDATING,
                           WARN_SCOPE_BROKEN, WARN_SCOPE_UPDATING, ViewService)
from backend.named_fields import IncrementField
from tests import fixtures as fx

INC_FIELD = IncrementField(fx.INCREMENT_ATTR, increment_options(fx.INCREMENT_ATTR))

P = fx.PROJECT_ID
ALICE = User(oid="oid-alice", upn="alice@nya.com", name="Alice", is_admin=False)
BOB = User(oid="oid-bob", upn="Bob@nya.com", name="Bob", is_admin=False)
ADMIN = User(oid="oid-admin", upn="admin@nya.com", name="Admin", is_admin=True)
BY = "test@nya.com"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

ID_05887 = fx.RFI_05887["id"]
ID_05891 = fx.RFI_05891["id"]
ID_05819 = fx.RFI_05819["id"]
ID_00928 = fx.RFI_00928["id"]


def cond(root) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def extra_rfis() -> list[dict]:
    """Shapes that exercise every increment, multi-increment listing, the title + Increment
    rule and the scope (closed / someone else's RFIs are not "ours")."""
    mk = fx.make_rfi
    return [
        mk(title="INC 4 - Roof drains", customAttributes=[fx.increment_attr(4)]),
        mk(title="INC 2/3 - Stair landing", rfiTypeId=fx.TYPE_INC2),
        mk(title="Embed plates", question="Applies to INC 5 and INC6 only."),
        mk(title="INC 1 - Footing", question="See INC 3 note.",
           customAttributes=[fx.increment_attr(1)]),
        mk(title="Increment 6 canopy steel"),
        mk(title="INC 5 - Curtain wall", question="Coordinate with INC 2.",
           customAttributes=[fx.increment_attr(5)]),
        mk(title="INC 3 - Closed one", status="closed"),
        mk(title="INC 3 - Someone else's", assignedTo=[{"id": fx.OTHER_USER_ID,
                                                        "type": "user"}]),
    ]


def seed(store, rfis=None):
    store.create_project(P, "Proj", "acc", BY)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, fx.real_rfis() + extra_rfis() if rfis is None else rfis)
    return store


def migrate(store, configs: dict | None = None):
    """What `conditions_cli migrate-legacy` writes (Task 14), from the Task 6 converter."""
    store.put_settings_doc(P, "tag_sets:rfi", [L.LEGACY_TAG_SET], 0, BY)
    scope_v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": L.legacy_scope()}, scope_v, BY)
    store.put_settings_doc(P, "received:rfi", L.legacy_received(), 0, BY)
    ctx = cp.context(store, P)
    types = store.get_config(P, "rfi_types") or {}
    for n in range(1, 7):
        view = store.create_view(P, "rfi", L.legacy_view(n, (configs or {}).get(n), increment_key=fx.INCREMENT_ATTR), BY)
        base = compile_base(view["base_filter"], ctx)
        assert isinstance(base, CompiledBase), base
        rows = []
        for rid, d in store.get_decisions(P, n).items():
            rfi = store.get_rfi(P, rid)
            fresh = rfi is not None and L.legacy_signature_fresh(rfi.data, d.signature, types, INC_FIELD)
            rows.append(ViewDecision(rfi_id=rid, view_id=f"inc-{n}", decision=d.decision,
                                     signature=base.signature(rfi.data) if fresh else None,
                                     version=d.version, decided_at=d.decided_at,
                                     decided_by=d.decided_by))
        store.replace_view_decisions(P, f"inc-{n}", rows)
    cp.apply_rules(store, P, rederive_limit=None)  # as a sync end: scope, marks, groups current
    return store


def legacy_sig(rfi):
    return evidence_signature(collect_evidence(rfi, fx.RFI_TYPES, increment_options(fx.INCREMENT_ATTR), fx.INCREMENT_ATTR))


@pytest.fixture
def store(memory_store):
    return seed(memory_store)


def svc(store, mode="conditions", **kw):
    return ViewService(store, P, conditions_mode=mode, **kw)


def ids(rows):
    return [r["id"] for r in rows]


def buckets(res):
    return {b: ids(res[b]) for b in ("items", "review", "rejected")}


def row_of(result, rfi_id):
    for bucket in ("items", "review", "rejected"):
        for r in result[bucket]:
            if r["id"] == rfi_id:
                return bucket, r
    return None, None


def legacy_decisions(store):
    """Accept / reject a few RFIs in legacy mode before migrating."""
    old = svc(store, "legacy")
    for n, rid, decision in ((3, ID_00928, "accepted"), (3, ID_05887, "rejected"),
                             (2, ID_00928, "rejected"), (3, ID_05819, "accepted")):
        r = row_of(old.get_view(f"INC {n}", ALICE), rid)[1]
        old.decide(f"INC {n}", rid, decision, None, r["signature"], ALICE)


# ====================================================================== equality with legacy

def test_conditions_buckets_equal_legacy_for_inc_views(store):
    legacy_decisions(store)
    # one decision is already stale at migration (signals changed) and stays stale
    store.upsert_detail_rows(P, [{**fx.RFI_05819, "question": "Coordinate with INC3/4 edge."}])
    migrate(store)
    old, new = svc(store, "legacy"), svc(store)
    for n in range(1, 7):
        a = old.get_view(f"INC {n}", ALICE)
        b = new.get_view_rows(f"inc-{n}", ALICE)
        assert buckets(a) == buckets(b), n
        assert {k: a["counts"][k] for k in ("items", "review", "rejected")} == \
            {k: b["counts"][k] for k in ("items", "review", "rejected")}, n
        for bucket in ("items", "review", "rejected"):
            for ra, rb in zip(a[bucket], b[bucket]):
                assert ra["decisionStale"] == rb["decisionStale"], (n, ra["id"])
                assert ra["decision"] == rb["decision"], (n, ra["id"])
        assert b["view"] == f"INC {n}" and b["viewId"] == f"inc-{n}"
        assert b["increment"] == n and b["hasReview"] is True
        assert set(a) <= set(b)  # today's keys plus the new ones
    assert sum(len(new.get_view_rows(f"inc-{n}", ALICE)["items"]) for n in range(1, 7)) > 5


def test_view_without_base_lists_scope_matching_filter(store):
    migrate(store)
    view = store.create_view(P, "rfi", {
        "name": "Increment 3 anywhere", "visibility": "shared",
        "filter": cond({"field": "title", "op": "has_tag", "tag": "inc", "match": "any",
                        "values": [3]})}, BY)
    res = svc(store).get_view_rows(view["id"], ALICE)
    assert res["review"] == [] and res["rejected"] == []
    titles = {r["title"] for r in res["items"]}
    assert "INC 3 - Seq 34 - North Penthouse EOS dimensions" in titles
    assert "INC 2/3 - Stair landing" in titles
    assert "INC 3 - Closed one" not in titles and "INC 3 - Someone else's" not in titles
    assert "INC 4 - Roof drains" not in titles
    assert res["hasReview"] is False and res["increment"] is None
    assert res["view"] == "Increment 3 anywhere" and res["viewId"] == view["id"]
    r = row_of(res, ID_05891)[1]
    assert r["decision"] is None and r["decisionStale"] is False
    assert "Title" in r["matchedBy"]
    # an empty filter lists the whole scope
    everything = store.create_view(P, "rfi", {"name": "Everything", "visibility": "shared",
                                              "filter": cond({"all": []})}, BY)
    res = svc(store).get_view_rows(everything["id"], ALICE)
    assert len(res["items"]) == len(store.scope_ids(P)) == 10


def test_saved_query_and_q_combine(store):
    migrate(store)
    view = store.create_view(P, "rfi", {"name": "Search", "visibility": "shared",
                                        "filter": cond({"all": []}),
                                        "query": "Penthouse OR Box Column"}, BY)
    s = svc(store)
    assert sorted(ids(s.get_view_rows(view["id"], ALICE)["items"])) == sorted(
        [ID_05891, ID_00928])
    assert ids(s.get_view_rows(view["id"], ALICE, q="Welds")["items"]) == [ID_00928]
    assert s.get_view_rows(view["id"], ALICE, q="Roof")["items"] == []


def test_alias_by_name_strips_inc_terms(store):
    migrate(store, {3: {"searchTerm": "", "fields": ["title"]}})
    s = svc(store)
    whole = s.get_view_rows("inc-3", ALICE)
    # by name, "INC3" is today's increment term: stripped, the whole view shows
    by_name = s.get_view("INC 3", ALICE, q="INC3")
    assert buckets(by_name) == buckets(whole)
    assert by_name["viewId"] == "inc-3" and by_name["view"] == "INC 3"
    assert by_name["increment"] == 3
    # by id (rows route) nothing is stripped: only rows with the text "INC3"
    narrow = s.get_view_rows("inc-3", ALICE, q="INC3")
    assert ids(narrow["review"]) == [ID_05819] and narrow["items"] == []
    assert buckets(s.get_view("inc-3", ALICE)) == buckets(whole)
    assert buckets(s.get_view("inc 3", ALICE)) == buckets(whole)  # names fold case
    with pytest.raises(NotFound):
        s.get_view("Nope", ALICE)
    with pytest.raises(NotFound):
        s.get_view("INC 7", ALICE)


def test_others_private_view_not_found(store):
    migrate(store)
    mine = store.create_view(P, "rfi", {"name": "Bob's", "visibility": "private",
                                        "owner_key": "bob@nya.com",
                                        "filter": cond({"all": []})}, BY)
    s = svc(store)
    with pytest.raises(NotFound):
        s.get_view_rows(mine["id"], ALICE)
    with pytest.raises(NotFound):
        s.get_view_rows(mine["id"], ADMIN)
    assert len(s.get_view_rows(mine["id"], BOB)["items"]) == 10  # owner key folds case
    with pytest.raises(NotFound):
        s.get_view("Bob's", BOB)  # the alias names shared views only
    with pytest.raises(NotFound):
        s.get_view_rows("no-such-view", ALICE)
    with pytest.raises(NotFound):
        s.mark_seen_view(mine["id"], ALICE, "2026-11-02T00:00:00Z")


# ====================================================================== broken stored data

def test_broken_filter_skipped_with_warning(store):
    migrate(store)
    view = store.create_view(P, "rfi", {"name": "Odd", "visibility": "shared",
                                        "filter": cond({"all": []})}, BY)
    store._views[P][view["id"]]["filter"] = {"v": 99, "kind": "rfi", "root": {"all": []}}
    res = svc(store).get_view_rows(view["id"], ALICE)
    assert WARN_FILTER_SKIPPED in res["warnings"]
    assert len(res["items"]) == 10


def test_broken_base_skipped_with_warning(store):
    migrate(store)
    store._views[P]["inc-3"]["base_filter"]["include"] = {"v": 99, "kind": "rfi",
                                                          "root": {"all": []}}
    res = svc(store).get_view_rows("inc-3", ALICE)
    assert WARN_BASE_SKIPPED in res["warnings"]
    assert len(res["items"]) == 10 and res["review"] == []
    # a tag set that no longer exists breaks it too, never a 500
    store._views[P]["inc-4"]["base_filter"] = {"include": cond(
        {"field": "title", "op": "has_tag", "tag": "gone", "match": "any", "values": [4]})}
    assert WARN_BASE_SKIPPED in svc(store).get_view_rows("inc-4", ALICE)["warnings"]


def test_stale_scope_hash_uses_in_process_rows_with_warning(store):
    migrate(store)
    everything = store.create_view(P, "rfi", {"name": "Everything", "visibility": "shared",
                                              "filter": cond({"all": []})}, BY)
    before = svc(store).get_view_rows(everything["id"], ALICE)
    assert WARN_SCOPE_UPDATING not in before["warnings"]
    # a scope edit not yet materialised (the next sync re-scopes)
    v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cond(
        {"field": "status", "op": "in", "values": ["closed"]})}, v, BY)
    res = svc(store).get_view_rows(everything["id"], ALICE, group="all")
    assert WARN_SCOPE_UPDATING in res["warnings"]
    titles = {r["title"] for r in res["items"]}
    assert "INC 3 - Closed one" in titles and "INC 1 - Footing" not in titles
    # never listed: not NYA-marked (someone else's RFI), whatever the scope says
    store.put_settings_doc(P, "scope", {"rfi": cond({"all": []})}, v + 1, BY)
    titles = {r["title"] for r in svc(store).get_view_rows(everything["id"], ALICE, group="all")["items"]}
    assert "INC 3 - Someone else's" not in titles and "INC 3 - Closed one" in titles
    v += 1
    # a scope that can't be applied: the last saved list; only admins are told why
    store.put_settings_doc(P, "scope", {"rfi": {"v": 99, "kind": "rfi", "root": {"all": []}}},
                           v + 1, BY)
    res = svc(store).get_view_rows(everything["id"], ADMIN)
    assert WARN_SCOPE_BROKEN in res["warnings"]
    assert {r["id"] for r in res["items"]} == store.scope_ids(P)
    res = svc(store).get_view_rows(everything["id"], ALICE)
    assert WARN_SCOPE_BROKEN not in res["warnings"] and len(res["items"]) == 10


# ====================================================================== decisions

def test_decision_fresh_and_stale_v2(store):
    migrate(store)
    s = svc(store)
    r = row_of(s.get_view_rows("inc-3", ALICE), ID_00928)[1]
    out = s.decide_view("inc-3", ID_00928, "accepted", None, r["signature"], ALICE)
    assert out["bucket"] == "items" and out["row"]["decision"] == "accepted"
    assert out["row"]["decisionVersion"] == 1
    bucket, r2 = row_of(s.get_view_rows("inc-3", ALICE), ID_00928)
    assert bucket == "items" and r2["decisionStale"] is False
    assert store.get_view_decisions(P, "inc-3")[ID_00928].decided_by == \
        "oid-alice|alice@nya.com"
    # words outside the tags don't stale it
    store.upsert_detail_rows(P, [{**fx.RFI_00928, "title": fx.RFI_00928["title"] + " (rev)"}])
    assert row_of(s.get_view_rows("inc-3", ALICE), ID_00928)[0] == "items"
    # a changed tag does
    store.upsert_detail_rows(P, [{**fx.RFI_00928,
                                  "title": "INC2/3 - ALL - Box Column Corner Welds"}])
    bucket, r3 = row_of(s.get_view_rows("inc-3", ALICE), ID_00928)
    assert bucket == "review" and r3["decisionStale"] is True
    assert r3["decision"] == "accepted" and r3["reason"].endswith("signals changed")
    # wrong signature / version -> Conflict carrying the current row
    with pytest.raises(Conflict) as e:
        s.decide_view("inc-3", ID_00928, "rejected", 1, r["signature"], ALICE)
    assert e.value.bucket == "review" and e.value.row["id"] == ID_00928


def test_decide_view_mirrors_legacy_row(store):
    migrate(store)
    s = svc(store)
    r = row_of(s.get_view_rows("inc-3", ALICE), ID_05891)[1]
    s.decide_view("inc-3", ID_05891, "rejected", None, r["signature"], ALICE)
    legacy = store.get_decisions(P, 3)[ID_05891]
    assert legacy.decision == "rejected"
    assert legacy.signature == legacy_sig(fx.RFI_05891)
    # the legacy view agrees after a rollback
    assert row_of(svc(store, "legacy").get_view("INC 3", ALICE), ID_05891)[0] == "rejected"
    # only in conditions mode
    with pytest.raises(ValueError, match="conditions_not_enabled"):
        svc(store, "legacy").decide_view("inc-3", ID_05891, None, 1, r["signature"], ALICE)
    with pytest.raises(ValueError, match="conditions_not_enabled"):
        svc(store, "shadow").decide_view("inc-3", ID_05891, None, 1, r["signature"], ALICE)


def test_decide_view_needs_a_review_pile(store):
    migrate(store)
    view = store.create_view(P, "rfi", {"name": "Plain", "visibility": "shared",
                                        "filter": cond({"all": []})}, BY)
    with pytest.raises(ValueError, match="no_review"):
        svc(store).decide_view(view["id"], ID_05891, "accepted", None, "x", ALICE)


def test_legacy_decide_mirrors_when_views_exist(store):
    old = svc(store, "legacy")
    r = row_of(old.get_view("INC 3", ALICE), ID_05887)[1]
    old.decide("INC 3", ID_05887, "accepted", None, r["signature"], ALICE)
    assert store.get_view_decisions(P, "inc-3") == {}  # no views yet: nothing mirrored
    migrate(store)
    r = row_of(old.get_view("INC 3", ALICE), ID_05891)[1]
    old.decide("INC 3", ID_05891, "accepted", None, r["signature"], ALICE)
    vd = store.get_view_decisions(P, "inc-3")[ID_05891]
    base = compile_base(store.get_view_def(P, "inc-3")["base_filter"], cp.context(store, P))
    assert vd.decision == "accepted" and vd.signature == base.signature(fx.RFI_05891)
    # and the conditions view shows it accepted and fresh
    bucket, row = row_of(svc(store).get_view_rows("inc-3", ALICE), ID_05891)
    assert bucket == "items" and row["decisionStale"] is False


def test_by_name_decide_and_seen_alias_in_conditions_mode(store, clock):
    migrate(store)
    s = svc(store)
    r = row_of(s.get_view("INC 3", ALICE), ID_05819)[1]
    out = s.decide("INC 3", ID_05819, "accepted", None, r["signature"], ALICE)
    assert out["bucket"] == "items"
    assert store.get_view_decisions(P, "inc-3")[ID_05819].decision == "accepted"
    s.mark_seen("INC 3", ALICE, "2026-11-02T00:00:00Z")
    assert store.get_last_seen(P, ALICE.oid, "inc-3") is not None
    assert store.get_last_seen(P, ALICE.oid, "INC 3") is None
    s.mark_seen_view("inc-4", ALICE, "2026-11-02T00:00:00Z")
    assert store.get_last_seen(P, ALICE.oid, "inc-4") == parse_ts("2026-11-02T00:00:00Z")
    # legacy mode keeps keying visits by name
    svc(store, "legacy").mark_seen("INC 5", ALICE, "2026-11-02T00:00:00Z")
    assert store.get_last_seen(P, ALICE.oid, "INC 5") is not None


def test_seen_undo_by_saved_view_id_and_by_name_alias(store, clock):
    migrate(store)
    s = svc(store)
    out = s.mark_seen("INC 3", ALICE, "2026-11-02T00:00:00Z")  # by name: keyed inc-3
    assert out["undoable"] and out["previous"] is None
    assert s.undo_seen("INC 3", ALICE, out["cutoff"], None) is True
    assert store.get_last_seen(P, ALICE.oid, "inc-3") is None
    saved = store.get_view_def(P, "inc-4")
    out = s.mark_seen_view("inc-4", ALICE, "2026-11-02T00:00:00Z", view=saved)
    assert store.get_last_seen(P, ALICE.oid, "inc-4") == parse_ts(out["cutoff"])
    assert s.undo_seen("inc-4", ALICE, out["cutoff"], None, saved=saved) is True
    assert store.get_last_seen(P, ALICE.oid, "inc-4") is None
    # legacy mode keys by name, for mark and undo alike
    legacy = svc(store, "legacy")
    out = legacy.mark_seen("INC 5", ALICE, "2026-11-02T00:00:00Z")
    assert legacy.undo_seen("INC 5", ALICE, out["cutoff"], None) is True
    assert store.get_last_seen(P, ALICE.oid, "INC 5") is None


# ====================================================================== shadow

def test_shadow_records_zero_mismatch_when_equal(store):
    legacy_decisions(store)
    migrate(store)
    s = svc(store, "shadow", shadow_sample=lambda: True)
    legacy = svc(store, "legacy")
    for n in range(1, 7):
        assert buckets(s.get_view(f"INC {n}", ALICE)) == buckets(
            legacy.get_view(f"INC {n}", ALICE))
    sh = store.get_shadow(P)
    assert sh["checks"] == 6 and sh["mismatches"] == 0
    # not sampled -> nothing recorded
    svc(store, "shadow", shadow_sample=lambda: False).get_view("INC 3", ALICE)
    assert store.get_shadow(P)["checks"] == 6
    # legacy mode never compares
    legacy.get_view("INC 3", ALICE)
    assert store.get_shadow(P)["checks"] == 6


def test_shadow_records_mismatch_with_rfi_numbers(store, caplog):
    migrate(store)
    # the stored INC 3 view now includes title tags only (its review pile is gone)
    store._views[P]["inc-3"]["base_filter"] = {"include": cond(
        {"field": "title", "op": "has_tag", "tag": "inc", "match": "any", "values": [3]}),
        "review": None}
    with caplog.at_level("WARNING"):
        res = svc(store, "shadow", shadow_sample=lambda: True).get_view("INC 3", ALICE)
    assert ID_05819 in ids(res["review"])  # legacy still serves
    sh = store.get_shadow(P)
    assert sh["checks"] == 1 and sh["mismatches"] == 1
    last = sh["last"]
    assert last["view"] == "INC 3" and parse_ts(last["at"]) is not None
    text = "\n".join(last["lines"])
    assert "RFI 05819: to review in legacy, not listed with conditions" in text
    assert "00928" in text and "05891" not in text
    assert not UUID_RE.search(str(last))  # RFIs are named by number, never by id
    assert any("shadow" in r.getMessage().lower() for r in caplog.records)


def test_shadow_stale_stays_stale_is_not_a_mismatch(store):
    """A decision already stale at migration (v2 signature None) that the RFI is later edited
    back to: legacy shows it fresh again, v2 keeps it stale (spec: stale stays stale)."""
    legacy_decisions(store)
    original = store.get_rfi(P, ID_00928).data
    store.upsert_detail_rows(P, [{**original, "title": "INC2/3 - ALL - Box Column Corner Welds"}])
    migrate(store)
    assert store.get_view_decisions(P, "inc-3")[ID_00928].signature is None
    store.upsert_detail_rows(P, [original])  # edited back
    s = svc(store, "shadow", shadow_sample=lambda: True)
    legacy_row = row_of(s.get_view("INC 3", ALICE), ID_00928)
    assert legacy_row[0] == "items" and legacy_row[1]["decisionStale"] is False
    v2_row = row_of(svc(store).get_view_rows("inc-3", ALICE), ID_00928)
    assert v2_row[0] == "review" and v2_row[1]["decisionStale"] is True
    sh = store.get_shadow(P)
    assert sh["checks"] == 1 and sh["mismatches"] == 0


def test_shadow_never_raises(store, monkeypatch, caplog):
    migrate(store)

    def boom(*_a, **_k):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(views_mod, "compile_base", boom)
    with caplog.at_level("WARNING"):
        res = svc(store, "shadow", shadow_sample=lambda: True).get_view("INC 3", ALICE)
    assert ids(res["items"]) == [ID_05891, ID_05887]
    assert store.get_shadow(P)["checks"] == 0
    assert any("shadow" in r.getMessage().lower() for r in caplog.records)

    def sample_boom():
        raise RuntimeError("no dice")

    res = svc(store, "shadow", shadow_sample=sample_boom).get_view("INC 3", ALICE)
    assert ids(res["items"]) == [ID_05891, ID_05887]


def test_shadow_without_views_records_nothing(store):
    s = svc(store, "shadow", shadow_sample=lambda: True)
    assert ids(s.get_view("INC 3", ALICE)["items"]) == [ID_05891, ID_05887]
    assert store.get_shadow(P)["checks"] == 0


# ====================================================================== received, mode, cache

def test_received_v2_only_when_hash_current(store, clock):
    migrate(store)
    a, b = fx.RFI_05891, fx.RFI_05887
    t_legacy = fx.BASE_TIME + timedelta(days=1)
    t_v2 = fx.BASE_TIME + timedelta(days=2)
    store.set_activity_results(P, {a["id"]: (a["updatedAt"], t_legacy),
                                   b["id"]: (b["updatedAt"], t_legacy)})
    ctx = cp.context(store, P)
    h = cp.received_hash(cp.received_definition(store, P), ctx.tag_sets, ctx.catalog.version,
                         ctx.connection_user_id)
    store.set_received_v2(P, {a["id"]: (t_v2, h), b["id"]: (t_v2, "old-hash")})
    field = ["receivedByNyaAt", "inc3Log"]

    def received(s, rid):
        if s.conditions_mode == "conditions":
            res = s.get_view_rows("inc-3", ALICE, fields=field)
        else:
            res = s.get_view("INC 3", ALICE, fields=field)
        return row_of(res, rid)[1]["receivedByNyaAt"]

    new, old = svc(store), svc(store, "legacy")
    assert received(new, a["id"]) == t_v2.isoformat()
    assert received(new, b["id"]) == t_legacy.isoformat()  # hash not current: legacy value
    assert received(old, a["id"]) == t_legacy.isoformat()
    assert new.rfi_detail(a["id"])["receivedByNyaAt"] == t_v2.isoformat()
    assert old.rfi_detail(a["id"])["receivedByNyaAt"] == t_legacy.isoformat()
    row = row_of(new.get_view_rows("inc-3", ALICE, fields=field), a["id"])[1]
    assert row["inc3Log"] is not None
    # current hash, no history match: the definition's fallback (createdAt), never blank
    store.set_received_v2(P, {a["id"]: (None, h)})
    assert received(new, a["id"]) == parse_ts(a["createdAt"]).isoformat()


def test_effective_mode_override_else_project_column(store):
    assert ViewService(store, P).effective_mode() == "conditions"  # new projects
    store.set_conditions_mode(P, "legacy", BY)
    assert ViewService(store, P).effective_mode() == "legacy"
    store.set_conditions_mode(P, "conditions", BY)
    assert ViewService(store, P).effective_mode() == "conditions"  # read per request
    assert svc(store, "shadow").effective_mode() == "shadow"
    with pytest.raises(ValueError):
        svc(store, "bogus").effective_mode()


def test_conditions_context_cached_per_data_version(store, monkeypatch, clock):
    migrate(store)
    calls = []  # reads of RFI rows (all: the first; then only the ones written since)
    real = store.rfi_rows_versioned
    monkeypatch.setattr(store, "rfi_rows_versioned",
                        lambda pid, ids: calls.append(pid) or real(pid, ids))
    s = svc(store)
    s.get_view_rows("inc-3", ALICE)
    s.get_view_rows("inc-4", ALICE)
    assert len(calls) == 1
    # a refresh sync that wrote nothing (same rows re-upserted) keeps the cache warm
    clock.advance(minutes=1)
    store.start_sync(P, "incremental")
    assert store.upsert_detail_rows(P, [fx.RFI_05891]) == 0
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    s.get_view_rows("inc-3", ALICE)
    s.conditions_mode = "legacy"  # the same (per-project) service: its mirror reads it too
    s.decide("INC 3", ID_05891, "accepted", None, legacy_sig(fx.RFI_05891), ALICE)
    assert store.get_view_decisions(P, "inc-3")[ID_05891].decision == "accepted"
    s.conditions_mode = "conditions"
    assert len(calls) == 1
    # a sync that writes a row invalidates it
    clock.advance(minutes=1)
    store.start_sync(P, "incremental")
    store.upsert_detail_rows(P, [{**fx.RFI_05891, "title": fx.RFI_05891["title"] + " (rev)"}])
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    s.get_view_rows("inc-3", ALICE)
    assert len(calls) == 2
    s.get_view_rows("inc-3", ALICE)
    assert len(calls) == 2


# ====================================================================== live-row cache

class _CountingStore:
    def __init__(self, rows, delay=0.0):
        self.rows, self.delay, self.calls = rows, delay, 0
        self._mu = __import__("threading").Lock()

    def list_rfis(self, pid):
        with self._mu:
            self.calls += 1
        __import__("time").sleep(self.delay)
        return list(self.rows)


def test_live_rows_cache_lru_bound_across_projects():
    cache = views_mod.LiveRowsCache(max_projects=2)
    stores = [_CountingStore([{"id": str(i)}]) for i in range(3)]

    def get(i, version="v1"):
        s = stores[i]
        return cache.get(s, f"p{i}", version, lambda: s.list_rfis(f"p{i}"))

    assert get(0) == [{"id": "0"}] and get(1) and get(0)  # 0 is now most recent
    assert [s.calls for s in stores] == [1, 1, 0]
    get(2)  # evicts 1, the least recently used
    get(0)
    assert [s.calls for s in stores] == [1, 1, 1]
    get(1)  # reloaded after eviction
    assert stores[1].calls == 2
    get(1, "v2")  # a new data version reloads
    assert stores[1].calls == 3
    assert views_mod.LIVE_ROWS.max_projects == views_mod.LIVE_ROWS_MAX_PROJECTS == 2


def test_live_rows_cache_concurrent_misses_load_once():
    import threading

    cache = views_mod.LiveRowsCache(max_projects=2)
    s = _CountingStore([{"id": "a"}], delay=0.2)
    out, start = [], threading.Barrier(8)

    def worker():
        start.wait()
        out.append(cache.get(s, "p", "v1", lambda: s.list_rfis("p")))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert s.calls == 1 and len(out) == 8 and all(o is out[0] for o in out)


def test_live_rows_cache_eviction_keeps_a_load_in_progress():
    """Evicting a project whose next load is running must not let a second load start."""
    import threading

    cache = views_mod.LiveRowsCache(max_projects=2)
    started, go, loads = threading.Event(), threading.Event(), []

    def slow_load():
        loads.append("p0")
        started.set()
        go.wait(5)
        return [{"id": "new"}]

    cache.get("s", "p0", "v1", lambda: [{"id": "old"}])
    out = {}
    a = threading.Thread(target=lambda: out.setdefault("a", cache.get("s", "p0", "v2", slow_load)))
    a.start()
    assert started.wait(5)
    cache.get("s", "p1", "v1", lambda: [])
    cache.get("s", "p2", "v1", lambda: [])  # evicts p0 while its v2 load runs
    # b's miss check under the cache lock is the only one while a's load blocks: once it
    # has run, b holds p0's in-progress load lock and must wait for a's load, not start one
    b_checked = threading.Event()
    inner = cache._mu

    class _SignalingLock:
        def __enter__(self):
            return inner.__enter__()

        def __exit__(self, *exc):
            inner.__exit__(*exc)
            b_checked.set()

    cache._mu = _SignalingLock()
    b = threading.Thread(target=lambda: out.setdefault("b", cache.get("s", "p0", "v2", slow_load)))
    b.start()
    assert b_checked.wait(5)
    go.set()
    a.join(5)
    b.join(5)
    assert loads == ["p0"] and out["a"] is out["b"]


def test_live_rows_cache_failed_load_leaves_no_loading_entry():
    cache = views_mod.LiveRowsCache(max_projects=2)

    def boom():
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        cache.get("s", "p", "v1", boom)
    # the next request loads again (nothing cached, nothing left blocking) and is cached
    assert cache.get("s", "p", "v1", lambda: [{"id": "a"}]) == [{"id": "a"}]
    assert cache.get("s", "p", "v1", boom) == [{"id": "a"}]


# ====================================================================== groups (closed RFIs in the views)

NYA = [{"id": fx.NYA_USER_ID, "type": "user"}]
OTHER = [{"id": fx.OTHER_USER_ID, "type": "user"}]


def everything_view(store):
    return store.create_view(P, "rfi", {"name": "Everything", "visibility": "shared",
                                        "filter": cond({"all": []})}, BY)


def co_reviewed(store, **kw):
    """An RFI assigned to someone else with NYA as co-reviewer (not marked by the legacy rule)."""
    rfi = fx.make_rfi(assignedTo=OTHER, coReviewers=NYA, **kw)
    store.upsert_detail_rows(P, [rfi])
    return rfi["id"]


def widen(store):
    """The rule switch: default received rule (assignee or co-reviewer) and no extra scope
    condition, applied as the switch does (DB only)."""
    rv = store.get_settings_doc(P, "received:rfi")["version"]
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(DEFAULT_RECEIVED), rv, BY)
    sv = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cp.NYA_SCOPE}, sv, BY)
    cp.apply_rules(store, P, rederive_limit=None)
    return store


def all_ids(res):
    return {r["id"] for b in ("items", "review", "rejected") for r in res[b]}


def titled(store, title):
    return next(r for r in store.list_rfis(P) if r["title"] == title)


def test_view_rows_default_group_equals_old_list_plus_coreviewers(store):
    migrate(store)
    view = everything_view(store)
    co_open = co_reviewed(store, title="INC 3 - Co-reviewed open")
    co_closed = co_reviewed(store, title="INC 3 - Co-reviewed closed", status="closed")
    old = all_ids(svc(store).get_view_rows(view["id"], ALICE))
    assert old == store.scope_ids(P) and co_open not in old
    widen(store)
    res = svc(store).get_view_rows(view["id"], ALICE)
    assert res["group"] == "with_nya"
    assert all_ids(res) == old | {co_open}
    assert co_closed in all_ids(svc(store).get_view_rows(view["id"], ALICE, group="closed"))
    # the INC views: group 1 = today's buckets plus the co-reviewed RFI
    inc3 = svc(store).get_view_rows("inc-3", ALICE)
    assert co_open in all_ids(inc3) and co_closed not in all_ids(inc3)


def test_view_rows_closed_group_classified_and_decided(store):
    migrate(store)
    widen(store)
    closed = titled(store, "INC 3 - Closed one")
    s = svc(store)
    assert closed["id"] not in all_ids(s.get_view_rows("inc-3", ALICE))
    res = s.get_view_rows("inc-3", ALICE, group="closed")
    assert res["group"] == "closed"
    bucket, row = row_of(res, closed["id"])
    assert bucket in ("items", "review") and "Title" in row["matchedBy"]
    out = s.decide_view("inc-3", closed["id"], "rejected", None, row["signature"], ALICE)
    assert out["bucket"] == "rejected" and out["row"]["decision"] == "rejected"
    bucket, row = row_of(s.get_view_rows("inc-3", ALICE, group="closed"), closed["id"])
    assert bucket == "rejected" and row["decisionStale"] is False
    assert row_of(s.get_view_rows("inc-3", ALICE, group="all"), closed["id"])[0] == "rejected"


def test_group_counts_equal_group_row_totals_before_classification(store):
    migrate(store)
    co_reviewed(store, title="Co-reviewed open")
    co_reviewed(store, status="answered", title="Co-reviewed answered")
    store.upsert_detail_rows(P, [fx.make_rfi(status="answered", title="Answered, still NYA")])
    widen(store)
    view = everything_view(store)
    s = svc(store)
    totals = {}
    for key in ("with_nya", "open_other", "closed", "all"):
        res = s.get_view_rows(view["id"], ALICE, group=key)
        totals[key] = res["counts"]["items"]
        assert res["groupCounts"]["all"] == sum(
            res["groupCounts"][k] for k in ("with_nya", "open_other", "closed"))
    assert res["groupCounts"] == totals
    assert all(totals[k] > 0 for k in totals)
    for key, g in VIEW_GROUPS.items():
        assert totals[key] == len(store.view_rows(P, g))
    # counts are before classification: the INC 3 view shows the same chips
    assert s.get_view_rows("inc-3", ALICE)["groupCounts"] == totals
    # NYA left as assignee on an answered RFI: group 2, never group 1
    titles = {r["title"] for r in s.get_view_rows(view["id"], ALICE)["items"]}
    assert "Answered, still NYA" not in titles and "Co-reviewed answered" not in titles
    titles = {r["title"] for r in s.get_view_rows(view["id"], ALICE, group="open_other")["items"]}
    assert {"Answered, still NYA", "Co-reviewed answered"} <= titles


def test_coverage_only_outside_with_nya(store, monkeypatch):
    migrate(store)
    s = svc(store)
    unread = store.view_health(P)["history_unread"]
    assert unread > 0  # no activity log stored yet
    assert s.get_view_rows("inc-3", ALICE)["coverage"] is None
    for key in ("open_other", "closed", "all"):
        assert s.get_view_rows("inc-3", ALICE, group=key)["coverage"] == {
            "historyUnread": unread}
    monkeypatch.setattr(store, "view_health", lambda pid: {
        "history_unread": 0, "gone_from_acc": 0, "detail_waiting": 0, "ungrouped": 0})
    assert s.get_view_rows("inc-3", ALICE, group="closed")["coverage"] is None


def test_notices_only_when_asked(store, monkeypatch):
    migrate(store)
    s = svc(store)
    assert "notices" not in s.get_view_rows("inc-3", ALICE)
    assert "notices" not in s.get_view("INC 3", ALICE)
    monkeypatch.setattr(store, "view_health", lambda pid: {
        "history_unread": 0, "history_inaccessible": 3, "gone_from_acc": 4,
        "detail_waiting": 7, "ungrouped": 2})
    want = {"goneFromAcc": 4, "detailWaiting": 7, "ungrouped": 2}  # private: not a notice
    assert s.get_view_rows("inc-3", ALICE, notices=True)["notices"] == want
    assert s.get_view("INC 3", ALICE, notices=True)["notices"] == want


def _void_and_private(store, status="void"):
    """A void RFI and an open RFI ACC refused as not visible, both with NYA (Revision 2)."""
    void = fx.make_rfi(status=status, title="INC 3 - Ignored one")
    private = fx.make_rfi(status="open", title="INC 3 - Private one")
    store.upsert_detail_rows(P, [void, private])
    store.set_history_inaccessible(P, {private["id"]})
    return void["id"], private["id"]


def _assert_ignored(s, view_id, hidden):
    for key in ("with_nya", "open_other", "closed", "all"):
        res = s.get_view_rows(view_id, ALICE, group=key)
        assert not hidden & all_ids(res), key
    totals = {k: s.get_view_rows(view_id, ALICE, group=k)["counts"]["items"]
              for k in ("with_nya", "open_other", "closed", "all")}
    assert s.get_view_rows(view_id, ALICE)["groupCounts"] == totals


@pytest.mark.parametrize("status", ["void", "draft"])
def test_void_and_private_rfis_are_in_no_group(store, monkeypatch, status):
    migrate(store)
    widen(store)
    view = everything_view(store)
    before = svc(store).get_view_rows(view["id"], ALICE, group="all", notices=True)
    void, private = _void_and_private(store, status)
    stored = store.get_rfi(P, void)
    assert stored.view_group == (GROUP_CLOSED if status == "void" else 2)
    assert stored.ignored
    assert store.get_rfi(P, private).ignored
    assert store.get_rfi(P, private).history_inaccessible_at is not None
    s = svc(store)
    _assert_ignored(s, view["id"], {void, private})
    after = s.get_view_rows(view["id"], ALICE, group="all", notices=True)
    assert after["coverage"] == before["coverage"]
    assert after["notices"] == before["notices"]
    h = store.view_health(P)
    assert h["ungrouped"] == 0
    # the stale-rules path (the request's scope rows split by stored group) leaves them out too
    real = store.get_project
    monkeypatch.setattr(store, "get_project",
                        lambda pid: {**real(pid), "involvement_hash": "older-rule"})
    s = svc(store)
    assert WARN_GROUPS_UPDATING in s.get_view_rows(view["id"], ALICE)["warnings"]
    _assert_ignored(s, view["id"], {void, private})


def test_invalid_group_raises(store):
    migrate(store)
    for mode in ("conditions", "legacy"):
        with pytest.raises(ValueError, match="invalid_group"):
            svc(store, mode).get_view_rows("inc-3", ALICE, group="open")
        with pytest.raises(ValueError, match="invalid_group"):
            svc(store, mode).get_view("INC 3", ALICE, group="nope")


def test_rule_switch_marks_no_rows_new(store, clock):
    migrate(store)
    rid = co_reviewed(store, title="INC 3 - Co-reviewed open")
    before = store.get_rfi(P, rid)
    assert before.nya_first_seen_at is None and before.view_group != GROUP_WITH_NYA
    clock.advance(days=3)
    widen(store)
    after = store.get_rfi(P, rid)
    assert after.view_group == GROUP_WITH_NYA and after.nya_first_seen_at is not None
    assert after.became_candidate_at == before.became_candidate_at
    res = svc(store).get_view_rows(everything_view(store)["id"], ALICE)
    assert rid in all_ids(res)
    assert res["counts"]["new"] == 0
    assert all(r["newState"] is None for r in res["items"])


def test_legacy_mode_ignores_group(store):
    migrate(store)
    old = svc(store, "legacy")
    a = old.get_view_rows("inc-3", ALICE)
    b = old.get_view_rows("inc-3", ALICE, group="closed", notices=True)
    for res in (a, b):
        assert "groupCounts" not in res and "group" not in res and "notices" not in res
    assert buckets(a) == buckets(b)
    c = old.get_view("INC 3", ALICE, group="closed", notices=True)
    assert buckets(old.get_view("INC 3", ALICE)) == buckets(c)
    assert "groupCounts" not in c and "notices" not in c


def test_rfi_detail_involvement_source_and_since(store, clock):
    migrate(store)
    s = svc(store)
    got = s.rfi_detail(ID_05891)["involvement"]
    first = store.get_rfi(P, ID_05891).nya_first_seen_at
    assert got == {"source": "current", "since": first.isoformat()}
    other = titled(store, "INC 3 - Someone else's")
    assert s.rfi_detail(other["id"])["involvement"] is None
    at = clock() - timedelta(days=40)
    store.set_received_v2(P, {other["id"]: (at, "h")})
    got = s.rfi_detail(other["id"])["involvement"]
    assert got == {"source": "history", "since": at.isoformat()}
    assert not UUID_RE.search(str(got))


def test_decide_unmarked_rfi_refused(store):
    migrate(store)
    widen(store)  # no extra scope condition: the RFI is in scope, only the mark is missing
    other = titled(store, "INC 3 - Someone else's")
    assert store.get_rfi(P, other["id"]).nya_first_seen_at is None
    assert other["id"] in store.scope_ids(P)
    s = svc(store)
    sig = compile_base(store.get_view_def(P, "inc-3")["base_filter"],
                       cp.context(store, P)).signature(other)
    with pytest.raises(Conflict) as e:
        s.decide_view("inc-3", other["id"], "accepted", None, sig, ALICE)
    assert (e.value.row, e.value.bucket) == (None, None)
    with pytest.raises(Conflict):
        s.decide("INC 3", other["id"], "accepted", None, sig, ALICE)  # the by-name alias
    assert other["id"] not in store.get_view_decisions(P, "inc-3")
    for key in ("with_nya", "open_other", "closed", "all"):
        assert other["id"] not in all_ids(s.get_view_rows("inc-3", ALICE, group=key))


def test_received_only_change_view_stale(store):
    migrate(store)
    rid = co_reviewed(store, title="INC 3 - Co-reviewed open")
    view = everything_view(store)
    assert WARN_GROUPS_UPDATING not in svc(store).get_view_rows(view["id"], ALICE)["warnings"]
    rv = store.get_settings_doc(P, "received:rfi")["version"]
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(DEFAULT_RECEIVED), rv, BY)
    assert cp.involvement_current(store, P) is False
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE)
    assert WARN_GROUPS_UPDATING in res["warnings"]
    assert rid not in all_ids(res)  # stored marks and groups until the rule is applied
    assert all_ids(res) == {r.data["id"] for r in store.view_rows(P, GROUP_WITH_NYA)}
    closed = s.get_view_rows(view["id"], ALICE, group="closed")
    assert all_ids(closed) == {r.data["id"] for r in store.view_rows(P, GROUP_CLOSED)}
    # chips count what the stale list shows
    assert closed["groupCounts"]["closed"] == len(all_ids(closed))
    assert closed["groupCounts"]["with_nya"] == len(all_ids(res))
