"""Received-by date from activity history: the definition, `received_at`, the fallback."""
from __future__ import annotations

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

from backend import activity
from backend.catalog import build_catalog
from backend.conditions import CompileError, ConditionContext, compile
from backend.conditions.history import (DEFAULT_RECEIVED, LEGACY_RECEIVED, RECEIVED_LEAF_KINDS,
                                        check_received_definition, compile_received,
                                        received_at, received_value)
from backend.history import trim_activity
from backend.rfi_columns import parse_ts
from tests import fixtures as fx
from tests.test_activity import assign, entry

NYA = fx.NYA_USER_ID
# the assignee-only rule: equal to `activity.received_at` (the legacy received date)
DEFAULT = LEGACY_RECEIVED
ATTR = "a0000000-0000-0000-0000-000000000001"
OPT = "b0000000-0000-0000-0000-000000000003"
CATALOG = build_catalog("p1", "rfi", {"version": 1, "fields": [
    {"field_key": ATTR, "origin": "custom", "name_manual": "Increment", "value_kind": "options",
     "hidden": False}],
    "options": [{"field_key": ATTR, "option_id": OPT, "name_manual": "INC 3", "hidden": False}]},
    {})
CTX = ConditionContext(catalog=CATALOG, tag_sets={}, connection_user_id=NYA, people_names={},
                       now_pt=datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("America/Los_Angeles")))
CONNECTION_LEAF = {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}


def definition(*leaves, fallback=("openedAt", "createdAt")):
    return {"v": 1, "kind": "rfi", "when": "first_true_in_history",
            "condition": {"all": list(leaves)}, "fallback": list(fallback)}


def compiled(defn=DEFAULT, ctx=CTX):
    c = compile_received(defn, ctx)
    assert not isinstance(c, CompileError), c
    return c


def fixture_entries():
    return [
        entry("2026-03-05T10:00:00Z", diffs=[assign(NYA)]),
        entry("2026-03-01T10:00:00Z", diffs=[assign("OTHER")]),
        entry("2026-03-03T10:00:00Z", snapshot={"assignedTo": [{"id": NYA, "type": "user"}],
                                                "question": "long text"}),
        entry("2026-03-04T10:00:00Z", diffs=[{"customAttributeId": "x", "newValue": NYA}]),
        entry("2026-03-09T00:00:00Z", diffs=[{"propertyName": "assignedTo",
                                              "newValue": f"{NYA},X"}]),
        entry("not-a-date", diffs=[assign(NYA)]),
    ]


def test_default_is_the_spec_definition():
    assert DEFAULT == {
        "v": 1, "kind": "rfi", "when": "first_true_in_history",
        "condition": {"all": [CONNECTION_LEAF]},
        "fallback": ["openedAt", "createdAt"]}
    assert RECEIVED_LEAF_KINDS == ("status", "options", "people")
    assert check_received_definition(DEFAULT, CTX) == []


def test_default_received_matches_assignee_or_coreviewer():
    co_leaf = {"field": "coReviewers", "op": "in", "values": [{"ref": "connection"}]}
    assert DEFAULT_RECEIVED == {**LEGACY_RECEIVED, "condition": {"any": [CONNECTION_LEAF, co_leaf]}}
    assert LEGACY_RECEIVED["condition"] == {"all": [CONNECTION_LEAF]}
    assert check_received_definition(DEFAULT_RECEIVED, CTX) == []
    c = compiled(DEFAULT_RECEIVED)
    me = [{"id": NYA, "type": "user"}]
    other = [{"id": "OTHER", "type": "user"}]
    # current data: assignee or co-reviewer, any status
    assert c.matches({"status": "open", "assignedTo": me, "coReviewers": []})
    assert c.matches({"status": "closed", "assignedTo": other, "coReviewers": me})
    assert not c.matches({"status": "open", "assignedTo": other, "coReviewers": other})
    assert not c.matches({"status": "open"})
    # history: a co-reviewer change counts, earlier than the assignment
    acts = [entry("2026-03-05T10:00:00Z", diffs=[assign(NYA)]),
            entry("2026-03-02T10:00:00Z", diffs=[{"propertyName": "coReviewers",
                                                  "oldValue": [], "newValue": me}]),
            entry("2026-03-01T10:00:00Z", diffs=[assign("OTHER")])]
    assert received_at(acts, c) == parse_ts("2026-03-02T10:00:00Z")
    assert received_at(acts, compiled()) == parse_ts("2026-03-05T10:00:00Z")
    snap = [entry("2026-03-04T10:00:00Z", snapshot={"assignedTo": other, "coReviewers": me})]
    assert received_at(snap, c) == parse_ts("2026-03-04T10:00:00Z")
    assert received_at(snap, compiled()) is None


def test_equals_activity_received_at_on_fixtures():
    c = compiled()
    full = fixture_entries()
    for entries in (full, trim_activity(full), full[:2], full[3:4], []):
        assert received_at(entries, c) == activity.received_at(entries, NYA)
    assert received_at(full, c) == parse_ts("2026-03-03T10:00:00Z")
    assert received_at(trim_activity(full), c) == parse_ts("2026-03-03T10:00:00Z")


def test_snapshot_or_changed_values():
    c = compiled(definition(
        {"field": "status", "op": "in", "values": ["open"]},
        {"field": ATTR, "op": "in", "values": [OPT]}))
    # changed values only: a status diff and a custom-attribute diff make one partial record
    both = entry("2026-04-02T00:00:00Z", diffs=[
        {"propertyName": "status", "oldValue": "draft", "newValue": "open"},
        {"customAttributeId": ATTR, "oldValue": None, "newValue": OPT}])
    # snapshot only
    snap = entry("2026-04-01T00:00:00Z", snapshot={
        "status": "open", "customAttributes": [{"id": ATTR, "values": [OPT]}]})
    # only one of the two leaves changed: neither snapshot nor partial satisfies both
    half = entry("2026-03-30T00:00:00Z", diffs=[{"propertyName": "status", "newValue": "open"}])
    assert received_at([both], c) == parse_ts("2026-04-02T00:00:00Z")
    assert received_at([both, snap], c) == parse_ts("2026-04-01T00:00:00Z")
    assert received_at([half], c) is None
    assert received_at([entry("2026-03-01T00:00:00Z", snapshot={"status": "draft"})], c) is None


def test_plain_text_mention_matches():
    c = compiled()
    text = entry("2026-05-01T00:00:00Z", diffs=[
        {"propertyName": "assignedTo", "newValue": f"Ann <{NYA}>, Bo"}])
    nested = entry("2026-05-02T00:00:00Z", snapshot={
        "assignedTo": [{"id": "R1", "type": "role", "members": [{"oxygenId": NYA}]}]})
    assert received_at([text], c) == parse_ts("2026-05-01T00:00:00Z")
    assert received_at([nested], c) == parse_ts("2026-05-02T00:00:00Z")
    assert received_at([text, nested], c) == activity.received_at([text, nested], NYA)
    # the strict engine does not substring-match; only the history compile does
    strict = compile({"v": 1, "kind": "rfi", "root": DEFAULT["condition"]}, CTX)
    assert not strict.matches({"assignedTo": f"Ann <{NYA}>"})
    assert c.matches({"assignedTo": f"Ann <{NYA}>"})


def test_definition_rejects_dates_and_time_dependent():
    def bad(*leaves, **kw):
        return check_received_definition(definition(*leaves, **kw), CTX)

    assert bad({"field": "dueDate", "op": "before", "value": "2026-01-01"})
    assert bad({"field": "createdAt", "op": "within_last_days", "value": 3})
    assert bad({"field": "daysOpen", "op": "more_than", "value": 3})
    assert bad({"field": "anyText", "op": "contains", "values": ["x"]})
    assert bad(CONNECTION_LEAF, fallback=["status"])
    assert bad(CONNECTION_LEAF, fallback="openedAt")
    assert check_received_definition(definition(), CTX)  # needs at least one rule
    assert check_received_definition({**DEFAULT, "when": "always"}, CTX)
    assert check_received_definition({**DEFAULT, "v": 2}, CTX)
    assert check_received_definition({**DEFAULT, "kind": "x"}, CTX)
    assert check_received_definition([], CTX)
    assert isinstance(compile_received(definition(
        {"field": "dueDate", "op": "before", "value": "2026-01-01"}), CTX), CompileError)
    assert bad({"field": "status", "op": "in", "values": ["open"]}) == []


def test_received_value_fallback_order():
    derived = parse_ts("2026-01-05T00:00:00Z")
    data = {"openedAt": "2026-01-02T00:00:00Z", "createdAt": "2026-01-01T00:00:00Z"}
    assert received_value(data, derived, DEFAULT) == derived
    assert received_value(data, None, DEFAULT) == parse_ts("2026-01-02T00:00:00Z")
    assert received_value({"openedAt": "", "createdAt": "2026-01-01T00:00:00Z"}, None,
                          DEFAULT) == parse_ts("2026-01-01T00:00:00Z")
    assert received_value({"openedAt": "junk", "createdAt": "2026-01-01T00:00:00Z"}, None,
                          DEFAULT) == parse_ts("2026-01-01T00:00:00Z")
    assert received_value({}, None, DEFAULT) is None
    reordered = copy.deepcopy(DEFAULT) | {"fallback": ["createdAt", "openedAt"]}
    assert received_value(data, None, reordered) == parse_ts("2026-01-01T00:00:00Z")


def test_assignee_diff_variants_and_repeats_match_legacy():
    c = compiled()
    variant = [entry("2026-06-01T00:00:00Z", diffs=[assign(NYA) | {"propertyName": "AssignedToUsers"}])]
    repeated = [entry("2026-06-02T00:00:00Z", diffs=[assign("OTHER"), assign(NYA)])]
    for entries, at in ((variant, "2026-06-01T00:00:00Z"), (repeated, "2026-06-02T00:00:00Z")):
        assert received_at(entries, c) == activity.received_at(entries, NYA) == parse_ts(at)


def test_definition_rejects_rules_that_match_absent_values():
    """An entry's changed values miss most fields, which count as empty: "is empty" and
    "None of" would match nearly every entry."""
    empty = {"field": ATTR, "op": "is_empty"}
    none_group = {"none": [{"field": "status", "op": "in", "values": ["closed"]}]}
    for defn in (definition(empty), definition(CONNECTION_LEAF, empty),
                 definition(CONNECTION_LEAF, none_group),
                 definition({"any": [CONNECTION_LEAF, {"all": [none_group]}]})):
        messages = check_received_definition(defn, CTX)
        assert messages and "is empty" in messages[0] and "None of" in messages[0]
        assert isinstance(compile_received(defn, CTX), CompileError)
    assert check_received_definition(definition(CONNECTION_LEAF, {"any": [
        {"field": "status", "op": "in", "values": ["open"]}]}), CTX) == []
    # the default definition and every option / people rule stay usable
    assert check_received_definition(DEFAULT, CTX) == []
    assert check_received_definition(definition({"field": ATTR, "op": "has_value"}), CTX) == []
