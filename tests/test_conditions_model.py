"""Condition model: parse, limits, validation messages and the plain-language description."""
from __future__ import annotations

import copy
import re
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from backend.catalog import build_catalog
from backend.conditions import CompileError, ConditionContext, describe, validate
from backend.conditions.engine import compile as compile_condition
from backend.conditions.model import (MAX_DEPTH, MAX_LEAVES, MAX_TAG_SETS, MAX_VALUES,
                                      OPERATORS, Group, Leaf, kind_of, leaves, parse,
                                      referenced_fields, referenced_tag_sets, too_deep)

INC_ATTR = "a0000000-0000-0000-0000-000000000001"
TEXT_ATTR = "a0000000-0000-0000-0000-000000000002"
UNNAMED_ATTR = "a0000000-0000-0000-0000-000000000003"
OPT_INC3 = "b0000000-0000-0000-0000-000000000001"
OPT_UNNAMED = "b0000000-0000-0000-0000-000000000002"
OPT_GONE = "b0000000-0000-0000-0000-000000000009"
PERSON = "PERSON1"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _field(key, name, kind):
    return {"field_key": key, "origin": "custom", "name_manual": name, "value_kind": kind,
            "hidden": False}


def _option(key, oid, name):
    return {"field_key": key, "option_id": oid, "name_manual": name, "hidden": False}


CATALOG = build_catalog("p1", "rfi", {"version": 1, "fields": [
    _field(INC_ATTR, "Increment", "options"),
    _field(TEXT_ATTR, "Notes", "text"),
    _field(UNNAMED_ATTR, None, "options"),
], "options": [_option(INC_ATTR, OPT_INC3, "INC 3"), _option(INC_ATTR, OPT_UNNAMED, None)]},
    {"7": "Design"})

INC = SimpleNamespace(id="inc", name="Increment", word="INC", values_from=1, values_to=6)
CTX = ConditionContext(catalog=CATALOG, tag_sets={"inc": INC}, connection_user_id="CONN",
                       people_names={PERSON: "Pat Lee"},
                       now_pt=datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("America/Los_Angeles")))


def cond(root):
    return {"v": 1, "kind": "rfi", "root": root}


def leaf(field, op, **kw):
    return cond({"all": [{"field": field, "op": op, **kw}]})


SPEC_EXAMPLE = cond({"all": [
    {"field": "status", "op": "in", "values": ["open", "openRev1", "openRev2"]},
    {"any": [
        {"field": INC_ATTR, "op": "in", "values": [OPT_INC3]},
        {"field": "title", "op": "has_tag", "tag": "inc", "values": [3], "match": "clean",
         "label": "Title tag INC 3"}]}]})


def nested(depth):
    """`depth` groups nested inside each other, one leaf at the bottom."""
    node = {"field": "status", "op": "in", "values": ["open"]}
    for _ in range(depth):
        node = {"all": [node]}
    return cond(node)


# ---------------------------------------------------------------- parse

def test_limits_constants():
    assert (MAX_DEPTH, MAX_LEAVES, MAX_VALUES, MAX_TAG_SETS) == (4, 50, 200, 20)


def test_parse_valid_examples():
    kind, root = parse(SPEC_EXAMPLE)
    assert kind == "rfi"
    assert root == Group("all", (
        Leaf("status", "in", ("open", "openRev1", "openRev2"), None, None, None, None),
        Group("any", (
            Leaf(INC_ATTR, "in", (OPT_INC3,), None, None, None, None),
            Leaf("title", "has_tag", (3,), None, "inc", "clean", "Title tag INC 3"),
        ), None),
    ), None)
    assert validate(SPEC_EXAMPLE, CTX) == []


def test_parse_lone_leaf_root_and_group_label():
    _, root = parse(cond({"field": "status", "op": "in", "values": ["open"]}))
    assert isinstance(root, Leaf)
    _, root = parse(cond({"none": [], "label": "Nothing"}))
    assert root == Group("none", (), "Nothing")


def test_unknown_version_is_compile_error_not_raised():
    newer = {**SPEC_EXAMPLE, "v": 2}
    assert parse(newer) == CompileError(("This filter was saved by a newer version of the app",))
    assert validate(newer, CTX) == ["This filter was saved by a newer version of the app"]


@pytest.mark.parametrize("bad", [
    None,
    [],
    {"v": 1, "kind": "submittal", "root": {"all": []}},
    {"v": 1, "kind": "rfi"},
    cond({"all": [], "any": []}),
    cond({"all": "x"}),
    cond({"all": [], "extra": 1}),
    cond({"field": "status"}),
    cond({"field": "status", "op": "in", "values": "open"}),
    cond({"field": "status", "op": "in", "colour": "red"}),
    cond({"field": "dueDate", "op": "before", "value": 1.5}),
    cond({"field": "title", "op": "has_tag", "tag": 3}),
    cond({"field": "title", "op": "has_tag", "tag": "inc", "match": "maybe"}),
    cond({"field": "title", "op": "contains", "values": ["x"], "label": 4}),
])
def test_bad_shapes_are_compile_errors(bad):
    assert parse(bad) == CompileError(("This filter could not be read",))
    assert validate(bad, CTX) == ["This filter could not be read"]


def test_limits_depth_leaves_values():
    assert validate(nested(MAX_DEPTH), CTX) == []
    assert validate(nested(MAX_DEPTH + 1), CTX) == ["Groups can be nested at most 4 deep"]

    # far past the limit: a clean error, never a RecursionError (parse stops at the limit)
    for depth in (400, 5000):
        deep = nested(depth)
        assert parse(deep) == CompileError(("Groups can be nested at most 4 deep",))
        assert validate(deep, CTX) == ["Groups can be nested at most 4 deep"]
        assert describe(deep, CTX) == "Groups can be nested at most 4 deep"
        assert compile_condition(deep, CTX) == CompileError(
            ("Groups can be nested at most 4 deep",))

    assert not too_deep(nested(MAX_DEPTH)) and not too_deep({"a": [1, {"b": []}]}, 4)
    assert too_deep({"a": [1, {"b": []}]}, 3) and too_deep(nested(5000))

    one = {"field": "status", "op": "in", "values": ["open"]}
    assert validate(cond({"all": [one] * MAX_LEAVES}), CTX) == []
    assert validate(cond({"all": [one] * (MAX_LEAVES + 1)}), CTX) == [
        "A condition can have at most 50 rules"]

    assert validate(leaf("status", "in", values=["open"] * MAX_VALUES), CTX) == []
    assert validate(leaf("status", "in", values=["open"] * (MAX_VALUES + 1)), CTX) == [
        "Status: at most 200 values"]


def test_empty_groups_semantics_shape():
    for op in ("all", "any", "none"):
        assert parse(cond({op: []})) == ("rfi", Group(op, (), None))
        assert validate(cond({op: []}), CTX) == []


def test_require_leaf_refuses_empty():
    assert validate(cond({"all": [{"any": []}]}), CTX, require_leaf=True) == [
        "Add at least one condition"]
    assert validate(SPEC_EXAMPLE, CTX, require_leaf=True) == []


# ---------------------------------------------------------------- operators

def test_operator_table():
    assert OPERATORS == {
        "status": ("in",),
        "options": ("in", "has_value", "is_empty", "has_tag"),
        "location": ("in", "has_value", "is_empty"),
        "people": ("in", "is_empty"),
        "date": ("overdue", "within_next_days", "within_last_days", "more_than_days_ago",
                 "before", "after", "is_empty"),
        "number": ("more_than", "at_most"),
        "text": ("contains", "has_tag"),
        "complex": (),
        "unknown": (),
    }


def test_kind_of():
    assert kind_of("status", CATALOG) == "status"
    assert kind_of("daysOpen", CATALOG) == "number"
    assert kind_of("anyText", CATALOG) == "text"
    assert kind_of(INC_ATTR, CATALOG) == "options"
    assert kind_of("dueDate", CATALOG) == "date"
    assert kind_of("discipline", CATALOG) == "complex"
    assert kind_of("nope", CATALOG) is None


def test_operator_not_allowed_for_kind():
    assert validate(leaf("status", "contains", values=["x"]), CTX) == [
        "Status: 'contains' can't be used on this field"]
    assert validate(leaf("locations", "has_tag", tag="inc", values=[3], match="clean"), CTX) == [
        "Locations: 'has tag' can't be used on this field"]
    assert validate(leaf("discipline", "is_empty"), CTX) == [
        "Discipline: 'is empty' can't be used on this field"]
    assert validate(leaf(UNNAMED_ATTR, "contains", values=["x"]), CTX) == [
        "Unnamed field 3: 'contains' can't be used on this field"]


def test_overdue_only_on_due_date():
    assert validate(leaf("dueDate", "overdue"), CTX) == []
    assert validate(leaf("createdAt", "overdue"), CTX) == [
        "Created At: 'overdue' can't be used on this field"]


def test_missing_value_message_exact():
    assert validate(leaf("dueDate", "within_next_days"), CTX) == [
        "Due (per ACC): 'within next days' needs a number of days"]


@pytest.mark.parametrize("node, message", [
    ({"field": "dueDate", "op": "within_last_days", "value": -1},
     "Due (per ACC): 'within last days' needs a number of days"),
    ({"field": "dueDate", "op": "more_than_days_ago", "value": True},
     "Due (per ACC): 'more than days ago' needs a number of days"),
    ({"field": "dueDate", "op": "before", "value": "2026-13-01"},
     "Due (per ACC): 'before' needs a date"),
    ({"field": "dueDate", "op": "after", "value": 3}, "Due (per ACC): 'after' needs a date"),
    ({"field": "dueDate", "op": "after", "value": "20261103"},
     "Due (per ACC): 'after' needs a date"),
    ({"field": "daysOpen", "op": "more_than", "value": "30"},
     "Days open: 'more than' needs a number"),
    ({"field": "status", "op": "in", "values": []}, "Status: 'in' needs at least one value"),
    ({"field": "title", "op": "contains"}, "Title: 'contains' needs at least one value"),
    ({"field": "status", "op": "in", "values": ["open", 3]}, "Status: some values are not valid"),
    ({"field": "title", "op": "contains", "values": ["  "]}, "Title: some values are not valid"),
    ({"field": "assignedTo", "op": "in", "values": ["CONN"]},
     "Assigned To: some values are not valid"),
    ({"field": "assignedTo", "op": "in", "values": [{"ref": "boss"}]},
     "Assigned To: some values are not valid"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": ["3"], "match": "clean"},
     "Title: some values are not valid"),
    ({"field": "title", "op": "has_tag", "values": [3], "match": "clean"},
     "Title: 'has tag' needs a tag set"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": [3]},
     "Title: 'has tag' needs to say which tags count"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "match": "other"},
     "Title: 'has tag' needs at least one value"),
    ({"field": "dueDate", "op": "is_empty", "value": 3},
     "Due (per ACC): 'is empty' doesn't take a value"),
    ({"field": "dueDate", "op": "overdue", "values": ["x"]},
     "Due (per ACC): 'overdue' doesn't take a value"),
    ({"field": "status", "op": "in", "values": ["open"], "value": 3},
     "Status: 'in' doesn't take a value"),
    ({"field": "title", "op": "contains", "values": ["x"], "tag": "inc"},
     "Title: 'contains' doesn't take a value"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": [3], "match": "none"},
     "Title: 'has tag' doesn't take a value"),
])
def test_value_messages(node, message):
    assert validate(cond(node), CTX) == [message]


@pytest.mark.parametrize("node", [
    {"field": "dueDate", "op": "within_next_days", "value": 0},
    {"field": "dueDate", "op": "before", "value": "2026-02-28"},
    {"field": "daysOpen", "op": "at_most", "value": 30},
    {"field": "assignedTo", "op": "in", "values": [{"person": PERSON}, {"ref": "connection"}]},
    {"field": "assignedTo", "op": "is_empty"},
    {"field": "anyText", "op": "contains", "values": ["door"]},
    {"field": INC_ATTR, "op": "has_tag", "tag": "inc", "values": [3], "match": "any"},
    {"field": "title", "op": "has_tag", "tag": "inc", "match": "none"},
    {"field": INC_ATTR, "op": "has_value"},
])
def test_valid_leaves(node):
    assert validate(cond(node), CTX) == []


def test_unknown_field_is_not_an_error():
    assert validate(leaf("gone-field", "whatever", values=[{"x": 1}]), CTX) == []


def test_unknown_tag_set_and_out_of_range_value():
    assert validate(leaf("title", "has_tag", tag="wp", values=[3], match="clean"), CTX) == [
        "Title: this tag set no longer exists"]
    assert validate(leaf("title", "has_tag", tag="inc", values=[3, 7], match="any"), CTX) == [
        "Title: Increment has no value 7"]


def test_messages_listed_once_in_order():
    bad = {"field": "status", "op": "contains", "values": ["x"]}
    due = {"field": "dueDate", "op": "before"}
    assert validate(cond({"all": [bad, due, bad]}), CTX) == [
        "Status: 'contains' can't be used on this field", "Due (per ACC): 'before' needs a date"]


# ---------------------------------------------------------------- references

def test_leaves_and_references():
    _, root = parse(SPEC_EXAMPLE)
    assert [lf.field for lf in leaves(root)] == ["status", INC_ATTR, "title"]
    assert referenced_fields(SPEC_EXAMPLE) == {"status", INC_ATTR, "title"}
    assert referenced_tag_sets(SPEC_EXAMPLE) == {"inc"}
    assert referenced_fields({"v": 2}) == set()
    assert referenced_tag_sets({"v": 2}) == set()


# ---------------------------------------------------------------- describe

def test_describe_spec_sentence():
    c = cond({"all": [
        {"field": "status", "op": "in", "values": ["open", "openRev1"]},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})
    assert describe(c, CTX) == (
        "Status is any of Open, Open (Rev. 1) and "
        "Assigned To is any of The connected ACC account")


def test_describe_groups_and_labels():
    assert describe(SPEC_EXAMPLE, CTX) == (
        "Status is any of Open, Open (Rev. 1), Open (Rev. 2) and "
        "Any of (Increment is any of INC 3; Title tag INC 3)")
    assert describe(cond({"none": [{"field": "status", "op": "in", "values": ["void"]}]}),
                    CTX) == "None of (Status is any of Void)"
    assert describe(cond({"all": [{"any": [], "label": "Waiting on us"}]}), CTX) == (
        "Waiting on us")


@pytest.mark.parametrize("node, text", [
    ({"field": "rfiTypeId", "op": "in", "values": ["7"]}, "RFI Type is any of Design"),
    ({"field": INC_ATTR, "op": "has_value"}, "Increment has any value"),
    ({"field": "assignedTo", "op": "is_empty"}, "Assigned To is empty"),
    ({"field": "assignedTo", "op": "in", "values": [{"person": PERSON}]},
     "Assigned To is any of Pat Lee"),
    ({"field": "dueDate", "op": "overdue"}, "Due (per ACC) is overdue"),
    ({"field": "dueDate", "op": "within_next_days", "value": 7},
     "Due (per ACC) is within the next 7 days"),
    ({"field": "dueDate", "op": "within_last_days", "value": 1},
     "Due (per ACC) was within the last 1 day"),
    ({"field": "createdAt", "op": "more_than_days_ago", "value": 30},
     "Created At is more than 30 days ago"),
    ({"field": "dueDate", "op": "before", "value": "2026-11-03"},
     "Due (per ACC) is before Nov 3, 2026"),
    ({"field": "dueDate", "op": "after", "value": "2026-11-03"},
     "Due (per ACC) is after Nov 3, 2026"),
    ({"field": "daysOpen", "op": "more_than", "value": 30}, "Days open more than 30 days"),
    ({"field": "daysOpen", "op": "at_most", "value": 1}, "Days open at most 1 day"),
    ({"field": "anyText", "op": "contains", "values": ["door", "frame"]},
     'Any text (title, question, RFI #) contains any of "door", "frame"'),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": [3, 4], "match": "clean"},
     "Title has tag INC 3, 4"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": [3], "match": "any"},
     "Title has tag INC 3, incl. misspellings"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "values": [3], "match": "other"},
     "Title has a different INC tag"),
    ({"field": "title", "op": "has_tag", "tag": "inc", "match": "none"},
     "Title has no INC tag"),
])
def test_describe_leaves(node, text):
    assert describe(cond(node), CTX) == text


def test_describe_names_only():
    c = cond({"all": [
        {"field": INC_ATTR, "op": "in", "values": [OPT_INC3, OPT_UNNAMED, OPT_GONE]},
        {"field": INC_ATTR, "op": "in", "values": [OPT_GONE, "b-other-gone"]},
        {"field": UNNAMED_ATTR, "op": "has_value"},
        {"field": "gone-field", "op": "in", "values": [{"person": PERSON}]},
        {"field": "assignedTo", "op": "in", "values": [{"person": "STRANGER"}]},
        {"field": "title", "op": "has_tag", "tag": "wp", "values": [3], "match": "clean"}]})
    text = describe(c, CTX)
    assert text == (
        "Increment is any of INC 3, Unnamed option 2, 1 value is no longer known and "
        "Increment is any of 2 values are no longer known and "
        "Unnamed field 3 has any value and "
        "Unnamed field is any of 1 value is no longer known and "
        "Assigned To is any of 1 value is no longer known and "
        "Title has a tag that is no longer known")
    assert not UUID_RE.search(text)


def test_describe_empty_is_all_rfis_in_scope():
    assert describe(cond({"all": []}), CTX) == "All RFIs in scope"


def test_describe_unreadable_gives_the_reason():
    assert describe({"v": 2}, CTX) == "This filter was saved by a newer version of the app"


def test_parse_does_not_mutate_input():
    c = copy.deepcopy(SPEC_EXAMPLE)
    parse(c)
    validate(c, CTX)
    describe(c, CTX)
    assert c == SPEC_EXAMPLE


def test_view_only_field_is_refused_in_conditions():
    """Responded by NYA is computed for the table only: no condition can use it."""
    for op, kw in (("is_empty", {}), ("after", {"value": "2026-01-01"})):
        msgs = validate(leaf("respondedByNyaAt", op, **kw), CTX)
        assert msgs == ["Responded by NYA can't be used in a condition"], (op, msgs)
