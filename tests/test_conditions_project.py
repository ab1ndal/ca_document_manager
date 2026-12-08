"""Project glue for conditions: scope as a condition, context, hashes, materialisation and the
read-only stale fallback (in-memory store only)."""
from __future__ import annotations

import copy
import dataclasses
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from backend import snapshot_cli
from backend.conditions import CompileError
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED, LEGACY_RECEIVED
from backend.conditions.model import CONDITION_VERSION
from backend.conditions.tags import TagSet
from backend.store import OPEN_STATUSES, default_scope, extract_columns, is_candidate
from tests import fixtures as fx

P = fx.PROJECT_ID
ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID
PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 1, 9, tzinfo=PT)
INC = {"id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
       "misspellings": ["Increment", "NC"]}


def cond(root) -> dict:
    return {"v": CONDITION_VERSION, "kind": "rfi", "root": root}


def tag_leaf(tag, field="title"):
    return {"field": field, "op": "has_tag", "tag": tag, "match": "any", "values": [3]}


def tagset(tag_id, word="INC"):
    return {**INC, "id": tag_id, "name": f"Set {tag_id}", "word": word}


def project(store, user=ME):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    if user is not None:
        store.replace_connection(P, "at", "rt", 3600, user, "NYA")
    return store


# The scope stored on projects created before closed RFIs in the views (the old default).
LEGACY_SCOPE = {"kind": "assigned_to_connection", "statuses": list(OPEN_STATUSES)}


def legacy_project(store, user=ME):
    """A project created before the NYA scope: its row holds the old default scope."""
    project(store, user).update_project(P, {"scope": copy.deepcopy(LEGACY_SCOPE)}, "a@nyase.com")
    return store


# ---------------------------------------------------------------- scope as a condition

def test_legacy_scope_shape_reads_as_condition():
    legacy = {"kind": "assigned_to_connection", "statuses": ["open", "openRev1"]}
    want = cond({"all": [
        {"field": "status", "op": "in", "values": ["open", "openRev1"]},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})
    assert cp.scope_condition({"scope": legacy}) == want
    default = cond({"all": [
        {"field": "status", "op": "in", "values": list(OPEN_STATUSES)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})
    assert cp.scope_condition({"scope": LEGACY_SCOPE}) == default
    for odd in (None, {}, {"kind": "something else"}, "text", {"rfi": None}):
        assert cp.scope_condition({"scope": odd}) == default
    assert cp.scope_condition({}) == default
    mine = cond({"field": "status", "op": "in", "values": ["closed"]})
    assert cp.scope_condition({"scope": {"rfi": mine}}) == mine


def test_scope_condition_equals_is_candidate_on_fixtures(memory_store):
    store = legacy_project(memory_store)
    rfis = fx.real_rfis()
    rfis += [{**r, "status": s} for r in fx.real_rfis()[:1]
             for s in ("closed", "openRev2", "answered", "draft")]
    rfis += [{**fx.real_rfis()[0], "assignedTo": []},
             {**fx.real_rfis()[0], "assignedTo": [{"id": OTHER, "type": "user"}]}]
    for user in (ME, OTHER, None):
        ctx = cp.context(store, P, now=NOW)
        ctx = dataclasses.replace(ctx, connection_user_id=user)
        fn, _h = cp.scope_predicate(store, P, ctx)
        for rfi in rfis:
            assert fn(rfi) == is_candidate(extract_columns(rfi), False, user), (user, rfi)
    # with the store's own connection
    fn, _h = cp.scope_predicate(store, P)
    assert [fn(r) for r in fx.real_rfis()] == [True] * 4


def test_scope_refuses_time_dependent_and_received(memory_store):
    store = project(memory_store)
    for leaf in ({"field": "dueDate", "op": "overdue"},
                 {"field": "daysOpen", "op": "more_than", "value": 5},
                 {"field": "receivedByNyaAt", "op": "is_empty"}):
        store.put_settings_doc(P, "scope", {"rfi": cond({"all": [leaf]})},
                               store.get_settings_doc(P, "scope")["version"], "a@nyase.com")
        got = cp.scope_predicate(store, P)
        assert isinstance(got, CompileError), leaf
        assert got.messages and all("id" not in m.split() for m in got.messages)
    # an unusable scope (unknown version) is a CompileError too, never raised
    store.put_settings_doc(P, "scope", {"rfi": {"v": 99, "kind": "rfi", "root": {"all": []}}},
                           store.get_settings_doc(P, "scope")["version"], "a@nyase.com")
    assert isinstance(cp.scope_predicate(store, P), CompileError)


# ---------------------------------------------------------------- context and hashes

def test_context_reads_project_settings(memory_store):
    store = project(memory_store)
    store.put_settings_doc(P, "tag_sets:rfi", [tagset("inc"), {"id": "broken"}], 0, "a@x.com")
    store.merge_people(P, {ME: "Nya Person"}, "export")
    ctx = cp.context(store, P, now=NOW)
    assert ctx.connection_user_id == ME
    assert set(ctx.tag_sets) == {"inc"}  # the broken one is skipped
    assert isinstance(ctx.tag_sets["inc"], TagSet)
    assert ctx.now_pt == NOW
    assert ctx.people_names == {ME: "Nya Person"}
    assert ctx.now_pt.tzinfo is not None and cp.context(store, P).now_pt.tzinfo is not None
    nobody = cp.context(project(type(memory_store)(), user=None), P, now=NOW)
    assert nobody.connection_user_id is None and nobody.tag_sets == {}


def test_received_definition_default_and_stored(memory_store):
    store = project(memory_store)
    d = cp.received_definition(store, P)
    assert d["when"] == "first_true_in_history" and d["fallback"] == ["openedAt", "createdAt"]
    d["fallback"].append("x")  # a copy: the default is never changed
    assert cp.received_definition(store, P)["fallback"] == ["openedAt", "createdAt"]
    mine = {**cp.received_definition(store, P), "fallback": ["createdAt"]}
    store.put_settings_doc(P, "received:rfi", mine, 0, "a@nyase.com")
    assert cp.received_definition(store, P) == mine


def test_hash_changes_with_scope_tagsets_catalog_user():
    a = cond({"all": [{"field": "status", "op": "in", "values": ["open"]}, tag_leaf("inc")]})
    b = cond({"all": [{"field": "status", "op": "in", "values": ["closed"]}, tag_leaf("inc")]})
    ts = {"inc": TagSet.from_json(tagset("inc"))}
    ts2 = {"inc": TagSet.from_json({**tagset("inc"), "misspellings": ["Increment"]})}
    unused = {**ts, "zzz": TagSet.from_json(tagset("zzz", word="ZZ"))}
    base = cp.scope_hash(a, ts, 1, ME)
    assert base == cp.scope_hash(a, dict(ts), 1, ME)  # deterministic
    assert isinstance(base, str) and base
    assert cp.scope_hash(b, ts, 1, ME) != base
    assert cp.scope_hash(a, ts2, 1, ME) != base
    assert cp.scope_hash(a, ts, 2, ME) != base
    assert cp.scope_hash(a, ts, 1, OTHER) != base
    assert cp.scope_hash(a, ts, 1, None) != base
    assert cp.scope_hash(a, unused, 1, ME) == base  # tag sets the scope doesn't use don't count
    # key order of the stored JSON does not matter
    a2 = {"root": a["root"], "kind": "rfi", "v": CONDITION_VERSION}
    assert cp.scope_hash(a2, ts, 1, ME) == base
    d = {"v": 1, "kind": "rfi", "when": "first_true_in_history",
         "condition": {"all": [{"field": "assignedTo", "op": "in",
                                "values": [{"ref": "connection"}]}]},
         "fallback": ["openedAt", "createdAt"]}
    r = cp.received_hash(d, ts, 1, ME)
    assert r == cp.received_hash(dict(d), ts, 1, ME)
    assert cp.received_hash({**d, "fallback": ["createdAt"]}, ts, 1, ME) != r
    assert cp.received_hash(d, ts, 1, OTHER) != r
    assert cp.received_hash(d, ts, 2, ME) != r


# ---------------------------------------------------------------- materialisation

def test_ensure_scope_noop_when_current_rescope_when_changed(memory_store, caplog):
    store = legacy_project(memory_store)
    a = fx.make_rfi(status="open")
    b = fx.make_rfi(status="closed")
    store.upsert_search_rows(P, [a, b])
    assert store.get_project(P)["scope_hash"] is None
    # first call: hash absent -> re-scope with today's rule (nothing moves) and store the hash
    assert cp.ensure_scope(store, P) == 0
    h = store.get_project(P)["scope_hash"]
    assert h == cp.scope_predicate(store, P)[1]
    assert cp.ensure_scope(store, P) is None  # current: nothing done
    # a scope edit -> re-scope
    store.put_settings_doc(P, "scope", {"rfi": cond(
        {"field": "status", "op": "in", "values": ["closed"]})}, 0, "a@nyase.com")
    assert cp.ensure_scope(store, P) == 2
    assert store.scope_ids(P) == {b["id"]}
    assert store.get_project(P)["scope_hash"] not in (None, h)
    assert cp.ensure_scope(store, P) is None
    # a broken scope keeps the stored rows and only warns
    before = store.get_project(P)["scope_hash"]
    store.put_settings_doc(P, "scope", {"rfi": cond({"field": "dueDate", "op": "overdue"})},
                           1, "a@nyase.com")
    with caplog.at_level("WARNING"):
        assert cp.ensure_scope(store, P) is None
    assert "scope" in caplog.text.lower()
    assert store.scope_ids(P) == {b["id"]} and store.get_project(P)["scope_hash"] == before
    with pytest.raises(KeyError):
        cp.ensure_scope(store, "nope-1")


def test_live_scope_rows_stale_fallback_no_writes(memory_store, clock):
    store = legacy_project(memory_store)
    a = fx.make_rfi(status="open")
    b = fx.make_rfi(status="closed")
    gone = fx.make_rfi(status="closed")
    store.upsert_search_rows(P, [a, b, gone])
    store.mark_deleted(P, {gone["id"]})
    cp.ensure_scope(store, P)
    # current: the stored rows, not stale
    rows, stale = cp.live_scope_rows(snapshot_cli.MemoStore(store), P, cp.context(store, P))
    assert (rows, stale) == (store.scope_rows(P), False)
    # scope edited, not yet re-scoped: evaluated in-process, nothing written
    clock.advance(minutes=5)
    store.put_settings_doc(P, "scope", {"rfi": cond(
        {"field": "status", "op": "in", "values": ["open", "closed"]})}, 0, "a@nyase.com")
    memo = snapshot_cli.MemoStore(store)  # every non-read call raises
    rows, stale = cp.live_scope_rows(memo, P, cp.context(memo, P))
    assert stale is True
    assert [r.data["id"] for r in rows] == sorted([a["id"], b["id"]])  # live only, by id
    newly = next(r for r in rows if r.data["id"] == b["id"])
    assert newly.became_candidate_at is None  # kept, as a re-scope does (never "new")
    assert store.scope_ids(P) == {a["id"]}  # stored rows untouched
    # the later re-scope agrees with the in-process rows
    cp.ensure_scope(store, P)
    assert store.scope_rows(P) == rows


def test_live_scope_rows_broken_scope_keeps_stored_rows(memory_store):
    store = project(memory_store)
    a = fx.make_rfi(status="open")
    store.upsert_search_rows(P, [a])
    store.put_settings_doc(P, "scope", {"rfi": cond({"field": "dueDate", "op": "overdue"})},
                           0, "a@nyase.com")
    memo = snapshot_cli.MemoStore(store)
    rows, stale = cp.live_scope_rows(memo, P, cp.context(memo, P))
    assert [r.data["id"] for r in rows] == [a["id"]] and stale is True


# ---------------------------------------------------------------- mode and tag sets in use

def test_effective_mode_is_always_conditions(caplog):
    """The legacy and shadow modes are retired: every row is served in conditions mode; a row
    still on a retired mode is logged at ERROR once per process and project."""
    cp._RETIRED_MODE_LOGGED.clear()
    with caplog.at_level(logging.ERROR, logger="backend.conditions.project"):
        for row in ({"id": "p1", "conditions_mode": "conditions"}, {},
                    {"id": "p2", "conditions_mode": "shadow"},
                    {"id": "p2", "conditions_mode": "shadow"},
                    {"id": "p3", "conditions_mode": "legacy"}):
            assert cp.effective_mode(row) == "conditions"
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2 and "p2" in errors[0] and "p3" in errors[1]
    cp._RETIRED_MODE_LOGGED.clear()


def test_tag_sets_in_use(memory_store):
    store = project(memory_store)
    assert cp.tag_sets_in_use(store, P) == set()
    store.put_settings_doc(P, "scope", {"rfi": cond({"all": [tag_leaf("s")]})}, 0, "a@x.com")
    store.put_settings_doc(P, "received:rfi", {
        "v": 1, "kind": "rfi", "when": "first_true_in_history",
        "condition": {"all": [tag_leaf("r", field="rfiTypeId")]},
        "fallback": ["createdAt"]}, 0, "a@x.com")
    store.create_view(P, "rfi", {
        "name": "Shared", "visibility": "shared", "filter": cond({"any": [tag_leaf("f")]}),
        "base_filter": {"include": cond(tag_leaf("i")), "review": cond(tag_leaf("v"))}},
        "pm@nyase.com")
    store.create_view(P, "rfi", {
        "name": "Plain", "visibility": "shared", "filter": cond({"all": []}),
        "base_filter": {"include": cond(tag_leaf("i2")), "review": None}}, "pm@nyase.com")
    assert cp.tag_sets_in_use(store, P) == {"s", "r", "f", "i", "v", "i2"}
    store.create_view(P, "rfi", {  # someone's private view counts too
        "name": "Mine", "visibility": "private", "owner_key": "a@x.com",
        "filter": cond(tag_leaf("p"))}, "a@x.com")
    assert cp.tag_sets_in_use(store, P) == {"s", "r", "f", "i", "v", "i2", "p"}


# ---------------------------------------------------------------- received re-derivation

def _entry(published, assigned=None, diff_to=None):
    e = {"published": published, "rfi": {"status": "open",
                                         "assignedTo": [{"id": u} for u in (assigned or [])]}}
    if diff_to:
        e["differences"] = [{"propertyName": "assignedTo", "newValue": diff_to}]
    return e


def test_rederive_received_db_only(memory_store):
    store = project(memory_store)  # no ACC client exists here: stored entries only
    a, b, c = (fx.make_rfi() for _ in range(3))
    store.upsert_search_rows(P, [a, b, c])
    store.set_activity_log(P, {
        a["id"]: ("s", None, [_entry("2026-11-03T10:00:00.000Z", [ME]),
                              _entry("2026-11-02T10:00:00.000Z", [OTHER]),
                              _entry("2026-11-04T10:00:00.000Z", [ME])]),
        b["id"]: ("s", None, [_entry("2026-11-05T10:00:00.000Z", [OTHER])]),
    })  # c: no stored entries -> not in the backlog
    ctx = cp.context(store, P)
    h = cp.received_hash(cp.received_definition(store, P), ctx.tag_sets, ctx.catalog.version,
                         ctx.connection_user_id)
    assert cp.rederive_received(store, P) == 2
    got = store.get_rfi_derived(P, [a["id"], b["id"], c["id"]])
    assert got[a["id"]]["receivedAtV2"] == datetime(2026, 11, 3, 10, tzinfo=ZoneInfo("UTC"))
    assert got[a["id"]]["receivedDefHash"] == h
    # no history match: stored as None (the fallback applies when read), hash recorded
    assert got[b["id"]]["receivedAtV2"] is None and got[b["id"]]["receivedDefHash"] == h
    assert got[c["id"]]["receivedDefHash"] is None  # not re-derived (row: upsert involvement)
    assert got[a["id"]]["receivedAt"] is None  # legacy column never touched
    assert cp.rederive_received(store, P) == 0  # current: nothing left
    # a definition change re-derives, bounded by `limit`
    store.put_settings_doc(P, "received:rfi", {**cp.received_definition(store, P), "condition": {
        "all": [{"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]},
                {"field": "status", "op": "in", "values": ["open"]}]}}, 0, "a@nyase.com")
    assert cp.rederive_received(store, P, limit=1) == 1
    assert cp.rederive_received(store, P) == 1
    assert cp.rederive_received(store, P) == 0


def test_rederive_received_unusable_definition_writes_nothing(memory_store, caplog):
    store = project(memory_store)
    a = fx.make_rfi()
    store.upsert_search_rows(P, [a])
    store.set_activity_log(P, {a["id"]: ("s", None, [_entry("2026-11-03T10:00:00.000Z", [ME])])})
    store.put_settings_doc(P, "received:rfi", {
        **cp.received_definition(store, P),
        "condition": {"all": [{"field": "dueDate", "op": "overdue"}]}}, 0, "a@nyase.com")
    with caplog.at_level("WARNING"):
        assert cp.rederive_received(store, P) == 0
    assert "received" in caplog.text.lower()
    assert store.get_rfi_derived(P, [a["id"]])[a["id"]]["receivedDefHash"] is None


def test_default_received_is_history_constant(memory_store):
    from backend.conditions.history import DEFAULT_RECEIVED
    assert cp.received_definition(project(memory_store), P) == DEFAULT_RECEIVED
    assert not hasattr(cp, "_DEFAULT_RECEIVED")


# ---------------------------------------------------------------- involvement (closed RFIs)

def _co_entry(published, who=ME):
    """A co-reviewer change only (the assignee stays someone else)."""
    return {"published": published, "model": "rfi", "rfi": {"status": "closed"},
            "differences": [{"propertyName": "coReviewers", "oldValue": [],
                             "newValue": [{"id": who, "type": "user"}]}]}


def _hashes(store):
    ctx = cp.context(store, P)
    rh = cp.received_hash(cp.received_definition(store, P), ctx.tag_sets, ctx.catalog.version,
                          ctx.connection_user_id) + cp.GROUP_RULE_TAG  # involvement hash
    return rh, cp.scope_predicate(store, P, ctx)[1]


def _unusable(store):
    return {**cp.received_definition(store, P),
            "condition": {"all": [{"field": "dueDate", "op": "overdue"}]}}


def test_empty_scope_matches_everything(memory_store):
    assert cp.NYA_SCOPE == {"v": 1, "kind": "rfi", "root": {"all": []}}
    assert default_scope() == {"rfi": cp.NYA_SCOPE}
    default_scope()["rfi"]["root"]["all"].append("x")  # a copy each time
    assert cp.NYA_SCOPE["root"] == {"all": []}
    store = project(memory_store)
    assert cp.scope_condition(store.get_project(P)) == cp.NYA_SCOPE
    fn, h = cp.scope_predicate(store, P)
    assert isinstance(h, str) and h
    for rfi in (fx.make_rfi(status="closed"), fx.make_rfi(assignedTo=[]),
                fx.make_rfi(status="draft", assignedTo=[{"id": OTHER, "type": "user"}]), {}):
        assert fn(rfi) is True


def test_involvement_predicate_is_the_received_rule(memory_store):
    store = project(memory_store)
    fn, h = cp.involvement_predicate(store, P)
    assert h == _hashes(store)[0]
    assert fn(fx.make_rfi(status="closed"))  # assignee, any status
    assert fn(fx.make_rfi(assignedTo=[], coReviewers=[{"id": ME, "type": "user"}]))
    assert not fn(fx.make_rfi(assignedTo=[{"id": OTHER, "type": "user"}]))
    store.put_settings_doc(P, "received:rfi", _unusable(store), 0, "a@nyase.com")
    assert isinstance(cp.involvement_predicate(store, P), CompileError)


def test_group_rule_change_makes_stored_hash_stale(memory_store):
    """#53 rollout: a hash stored before the group-rule tag (the plain received hash) is stale,
    so the next rule pass regroups every stored RFI once."""
    store = project(memory_store)
    b = fx.make_rfi(status="open", assignedTo=[], coReviewers=[{"id": ME, "type": "user"}],
                    responses=[{"createdBy": ME, "createdAt": "2026-01-05T00:00:00Z"}])
    store.upsert_search_rows(P, [b])
    store.set_received_v2(P, {b["id"]: (datetime(2026, 1, 1, tzinfo=timezone.utc), "h1")})
    plain = _hashes(store)[0].removesuffix(cp.GROUP_RULE_TAG)
    store.refresh_involvement(P, cp.involvement_predicate(store, P)[0], plain)  # older release
    assert cp.involvement_current(store, P) is False
    assert cp.ensure_involvement(store, P) is not None  # the pass runs
    assert store.get_rfi(P, b["id"]).view_group == 2
    assert cp.involvement_current(store, P) is True


def test_ensure_involvement_noop_when_hash_current(memory_store, monkeypatch, caplog):
    store = project(memory_store)
    a = fx.make_rfi(status="open")
    b = fx.make_rfi(status="open", assignedTo=[], coReviewers=[{"id": ME, "type": "user"}])
    store.upsert_search_rows(P, [a, b])  # legacy involvement: only a marked
    assert store.get_rfi(P, b["id"]).nya_first_seen_at is None
    got = cp.ensure_involvement(store, P)
    assert got == {"marked": 1, "regrouped": 1}
    assert store.get_rfi(P, b["id"]).nya_first_seen_at is not None
    assert store.get_rfi(P, b["id"]).view_group == 1
    assert store.get_project(P)["involvement_hash"] == _hashes(store)[0]
    assert cp.involvement_current(store, P) is True

    def boom(*a, **kw):
        raise AssertionError("refresh_involvement called")
    monkeypatch.setattr(store, "refresh_involvement", boom)
    assert cp.ensure_involvement(store, P) is None
    # an unusable rule: nothing done, a warning
    store.put_settings_doc(P, "received:rfi", _unusable(store), 0, "a@nyase.com")
    with caplog.at_level("WARNING"):
        assert cp.ensure_involvement(store, P) is None
    assert "received" in caplog.text.lower()
    assert cp.involvement_current(store, P) is False


def test_apply_rules_order_and_uncapped_rederive_on_rule_change(memory_store, monkeypatch):
    store = project(memory_store)
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(LEGACY_RECEIVED), 0, "a@nyase.com")
    other = [{"id": OTHER, "type": "user"}]
    rows = [fx.make_rfi(status="closed", assignedTo=other) for _ in range(2500)]
    store.upsert_search_rows(P, rows)
    store.set_activity_log(P, {r["id"]: ("s", None, [_co_entry("2026-03-02T10:00:00Z")])
                               for r in rows})
    first = cp.apply_rules(store, P, rederive_limit=10)
    assert first["received_rederived"] == 2500  # involvement hash never set: uncapped
    assert store.view_rows(P, None) == []  # co-reviewer only: not under the old rule
    # the rule switch: widened -> every row marked from history, uncapped
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(DEFAULT_RECEIVED), 1, "a@nyase.com")
    assert cp.involvement_current(store, P) is False
    calls = []
    for name in ("rederive_received", "ensure_involvement", "ensure_scope"):
        real = getattr(cp, name)

        def spy(*a, _n=name, _r=real, **kw):
            calls.append((_n, kw.get("limit", "-")))
            return _r(*a, **kw)
        monkeypatch.setattr(cp, name, spy)
    got = cp.apply_rules(store, P, rederive_limit=10)
    assert [c[0] for c in calls] == ["rederive_received", "ensure_involvement", "ensure_scope"]
    assert calls[0][1] is None  # uncapped
    assert got == {"received_rederived": 2500, "marked": 0, "regrouped": 0, "rescoped": 0}
    derived = store.get_rfi_derived(P, [r["id"] for r in rows])
    assert len(derived) == 2500
    assert all(d["nyaSeenSource"] == "history" and d["nyaFirstSeenAt"] is not None
               and d["viewGroup"] == 3 for d in derived.values())
    rh, sh = _hashes(store)
    p = store.get_project(P)
    assert (p["involvement_hash"], p["scope_hash"]) == (rh, sh)
    assert len(store.view_rows(P, 3)) == 2500
    assert cp.involvement_current(store, P) is True


def test_apply_rules_capped_when_rule_unchanged(memory_store):
    store = project(memory_store)
    cp.apply_rules(store, P, rederive_limit=10)
    rows = [fx.make_rfi(status="closed", assignedTo=[]) for _ in range(5)]
    store.upsert_search_rows(P, rows)
    store.set_activity_log(P, {r["id"]: ("s", None, [_co_entry("2026-03-02T10:00:00Z")])
                               for r in rows})
    got = cp.apply_rules(store, P, rederive_limit=2)
    assert got == {"received_rederived": 2, "marked": 0, "regrouped": 0, "rescoped": 0}
    assert cp.apply_rules(store, P, rederive_limit=None)["received_rederived"] == 3


def test_rederive_received_none_limit_loops_until_empty(memory_store, monkeypatch):
    store = project(memory_store)
    rows = [fx.make_rfi() for _ in range(5)]
    store.upsert_search_rows(P, rows)
    store.set_activity_log(P, {r["id"]: ("s", None, [_co_entry("2026-03-02T10:00:00Z")])
                               for r in rows})
    monkeypatch.setattr(cp, "REDERIVE_BATCH", 2)
    seen = []
    real = store.received_backlog

    def spy(pid, h, limit):
        seen.append(limit)
        return real(pid, h, limit)
    monkeypatch.setattr(store, "received_backlog", spy)
    assert cp.rederive_received(store, P, limit=None) == 5
    assert seen == [2, 2, 2, 2]  # 2 + 2 + 1, then an empty batch


def test_live_scope_rows_hides_unmarked(memory_store):
    store = project(memory_store)
    a = fx.make_rfi(status="open")
    b = fx.make_rfi(status="open", assignedTo=[{"id": OTHER, "type": "user"}])
    c = fx.make_rfi(status="closed")
    store.upsert_search_rows(P, [a, b, c])
    cp.apply_rules(store, P, rederive_limit=None)
    assert store.scope_ids(P) == {a["id"], b["id"], c["id"]}  # empty scope: everything
    rows, stale = cp.live_scope_rows(store, P, cp.context(store, P))
    assert stale is False
    assert {r.data["id"]: r.view_group for r in rows} == {a["id"]: 1, c["id"]: 3}
    # stale path (scope edited, not re-scoped) filters unmarked rows too
    store.put_settings_doc(P, "scope", {"rfi": cond(
        {"field": "status", "op": "in", "values": ["open"]})}, 0, "a@nyase.com")
    memo = snapshot_cli.MemoStore(store)
    rows, stale = cp.live_scope_rows(memo, P, cp.context(memo, P))
    assert stale is True and [r.data["id"] for r in rows] == [a["id"]]


def test_received_only_change_involvement_not_current(memory_store):
    store = project(memory_store)
    store.upsert_search_rows(P, [fx.make_rfi()])
    cp.apply_rules(store, P, rederive_limit=None)
    assert cp.involvement_current(store, P) is True
    scope_hash = store.get_project(P)["scope_hash"]
    store.put_settings_doc(P, "received:rfi", copy.deepcopy(LEGACY_RECEIVED), 0, "a@nyase.com")
    assert cp.scope_predicate(store, P)[1] == scope_hash  # scope unchanged
    assert cp.involvement_current(store, P) is False
