"""Condition field accessors: raw values, people ids, PT dates, days open, option names,
status groups and the Discipline / Category value lists."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from backend.acc.fields import STATUS_OPTIONS
from backend.catalog import build_catalog
from backend.conditions import fields as F
from backend.conditions.model import PSEUDO_FIELDS, ConditionContext, validate
from backend.fields import matches_query

INC_ATTR = "a0000000-0000-0000-0000-000000000001"
TEXT_ATTR = "a0000000-0000-0000-0000-000000000002"
OPT_INC3 = "b0000000-0000-0000-0000-000000000001"
OPT_UNNAMED = "b0000000-0000-0000-0000-000000000002"
OPT_GONE = "b0000000-0000-0000-0000-000000000009"
PT = ZoneInfo("America/Los_Angeles")


def _field(key, name, kind):
    return {"field_key": key, "origin": "custom", "name_manual": name, "value_kind": kind,
            "hidden": False}


def _option(key, oid, name):
    return {"field_key": key, "option_id": oid, "name_manual": name, "hidden": False}


CATALOG = build_catalog("p1", "rfi", {"version": 1, "fields": [
    _field(INC_ATTR, "Increment", "options"),
    _field(TEXT_ATTR, "Notes", "text"),
], "options": [_option(INC_ATTR, OPT_INC3, "INC 3"), _option(INC_ATTR, OPT_UNNAMED, None)]},
    {"7": "Design"})


def ctx(now=datetime(2026, 12, 1, 9, tzinfo=PT), catalog=CATALOG):
    return ConditionContext(catalog=catalog, tag_sets={}, connection_user_id=None,
                            people_names={}, now_pt=now)


def test_pseudo_fields_come_from_the_model():
    assert F.PSEUDO_FIELDS is PSEUDO_FIELDS
    assert F.RECEIVED_KEY == "receivedByNyaAt"


def test_raw_values_builtin_custom_pseudo():
    data = {
        "status": "open", "title": "", "question": None,
        "assignedTo": [{"id": "A"}, {"id": "B"}],
        "discipline": [["Arch", "Struct"], "", None, "MEP"],
        "commentsCount": 0,
        "receivedByNyaAt": "2026-03-01T10:00:00Z",
        "customAttributes": [
            {"id": INC_ATTR, "values": [OPT_INC3, ""]},
            {"id": TEXT_ATTR, "value": "hello"},
            {"id": INC_ATTR, "value": OPT_UNNAMED},
        ],
    }
    assert F.raw_values(data, "status") == ["open"]
    assert F.raw_values(data, "title") == []
    assert F.raw_values(data, "question") == []
    assert F.raw_values(data, "assignedTo") == [{"id": "A"}, {"id": "B"}]
    assert F.raw_values(data, "discipline") == ["Arch", "Struct", "MEP"]
    assert F.raw_values(data, "commentsCount") == [0]
    assert F.raw_values(data, INC_ATTR) == [OPT_INC3, OPT_UNNAMED]
    assert F.raw_values(data, TEXT_ATTR) == ["hello"]
    assert F.raw_values(data, "nope") == []
    assert F.raw_values(data, F.RECEIVED_KEY) == ["2026-03-01T10:00:00Z"]
    assert F.raw_values({"title": "T", "customIdentifier": "12"}, "anyText") == ["T \n \n12"]


def test_any_text_haystack_equals_matches_query_haystack():
    row = {"title": "Wall INC 3", "question": "Why?\nBecause", "customIdentifier": "0042"}
    (hay,) = F.raw_values(row, "anyText")
    assert hay == "Wall INC 3 \nWhy?\nBecause \n0042"
    # matches_query searches the same text, lower-cased
    assert matches_query(row, ["why?\nbecause \n00"])
    assert matches_query(row, [hay[3:20].upper()])


def test_text_values_are_normalized():
    data = {"title": "INC 3 –  wall", "commentsCount": 3,
            "assignedTo": [{"id": "A"}]}
    assert F.text_values(data, "title") == ["INC 3 - wall"]
    assert F.text_values(data, "commentsCount") == ["3"]
    assert F.text_values(data, "assignedTo") == []
    assert F.text_values({}, "title") == []


def test_person_ids_nested():
    value = [{"id": "A", "oxygenId": "OX"}, [{"autodeskId": "AD"}, "PLAIN"], None,
             {"name": "no id"}, {"id": ""}]
    assert F.person_ids(value) == {"A", "OX", "AD", "PLAIN"}
    assert F.person_ids("X") == {"X"}
    assert F.person_ids(None) == set()
    assert F.person_ids("") == set()


def test_pt_date_boundaries():
    # DST starts 2026-03-08 10:00Z (02:00 PST -> 03:00 PDT); PST is UTC-8 before it
    assert F.pt_date("2026-03-08T07:59:59Z") == date(2026, 3, 7)
    assert F.pt_date("2026-03-08T08:00:00Z") == date(2026, 3, 8)
    assert F.pt_date("2026-12-01T07:59:00Z") == date(2026, 11, 30)
    assert F.pt_date("2026-12-01T08:00:00.000Z") == date(2026, 12, 1)
    assert F.pt_date("2026-12-01") == date(2026, 12, 1)
    assert F.pt_date(datetime(2026, 12, 1, 7, 59, tzinfo=ZoneInfo("UTC"))) == date(2026, 11, 30)
    assert F.pt_date(date(2026, 5, 4)) == date(2026, 5, 4)
    assert F.pt_date(None) is None and F.pt_date("") is None and F.pt_date("bad") is None
    # date-only fields (ACC stores them as midnight UTC): the UTC calendar day, as shown
    assert F.pt_date("2026-03-13T00:00:00.000Z", date_only=True) == date(2026, 3, 13)
    assert F.pt_date("bad", date_only=True) is None


def test_date_values_use_the_field_type():
    data = {"dueDate": "2026-03-13T00:00:00.000Z", "createdAt": "2026-03-13T00:00:00.000Z",
            "receivedByNyaAt": "2026-03-13T07:00:00Z",
            "customAttributes": [{"id": TEXT_ATTR, "value": "2026-04-01"}]}
    assert F.date_values(data, "dueDate", CATALOG) == [date(2026, 3, 13)]
    assert F.date_values(data, "createdAt", CATALOG) == [date(2026, 3, 12)]
    assert F.date_values(data, F.RECEIVED_KEY, CATALOG) == [date(2026, 3, 13)]
    assert F.date_values(data, TEXT_ATTR, CATALOG) == [date(2026, 4, 1)]
    assert F.date_values(data, "closedAt", CATALOG) == []


def test_today_is_the_pt_date_of_now():
    assert F.today(ctx(datetime(2026, 12, 1, 7, 59, tzinfo=ZoneInfo("UTC")))) == date(2026, 11, 30)
    assert F.today(ctx()) == date(2026, 12, 1)


def test_days_open_closed_vs_open():
    c = ctx()
    opened = {"createdAt": "2026-11-21T18:00:00Z", "status": "open"}
    assert F.days_open(opened, c) == 10
    closed = {**opened, "status": "closed", "closedAt": "2026-11-24T20:00:00Z"}
    assert F.days_open(closed, c) == 3
    void = {**closed, "status": "void"}
    assert F.days_open(void, c) == 3
    # closed without a close date, or a closedAt left on a re-opened RFI: up to today
    assert F.days_open({**opened, "status": "closed"}, c) == 10
    assert F.days_open({**closed, "status": "openRev1"}, c) == 10
    # PT days: created 2026-11-30 23:30 PT (= Dec 1 07:30Z) is 1 day before today
    assert F.days_open({"createdAt": "2026-12-01T07:30:00Z", "status": "open"}, c) == 1
    assert F.days_open({"status": "open"}, c) is None
    # created "after" today (clock skew) never reads as negative
    assert F.days_open({"createdAt": "2026-12-03T00:00:00Z", "status": "open"}, c) == 0


def test_option_labels_for_id_and_folded_text():
    data = {"customAttributes": [{"id": INC_ATTR, "values": [
        OPT_INC3, "  inc   3 ", OPT_UNNAMED, OPT_GONE, "INC 9", 5]}]}
    assert F.option_labels_for(data, INC_ATTR, CATALOG) == ["INC 3", "INC 3"]
    assert F.option_labels_for({"rfiTypeId": "7"}, "rfiTypeId", CATALOG) == ["Design"]
    assert F.option_labels_for({"rfiTypeId": "design"}, "rfiTypeId", CATALOG) == ["Design"]
    assert F.option_labels_for({"rfiTypeId": "8"}, "rfiTypeId", CATALOG) == []
    assert F.option_labels_for({"status": "openRev1"}, "status", CATALOG) == ["Open (Rev. 1)"]
    assert F.option_labels_for(data, "nope", CATALOG) == []


def test_status_groups_cover_status_options():
    grouped = [s for _, ids in F.STATUS_GROUPS for s in ids]
    assert sorted(grouped) == sorted(i for i, _ in STATUS_OPTIONS)
    assert len(grouped) == len(set(grouped))
    assert [name for name, _ in F.STATUS_GROUPS] == [
        "Open", "Answered", "Closed", "Void", "Draft", "Submitted", "Rejected"]
    assert F.CLOSED_STATUSES == ("closed", "void")


# ---------------------------------------------------------------- Discipline / Category

RFIS = [
    {"discipline": ["Architectural", "Structural"], "category": ["Coordination"]},
    {"discipline": ["  architectural "], "category": []},
    {"discipline": ["Mechanical", ""], "category": None},
    {"title": "no lists"},
]


def test_value_list_options_distinct_folded_natural_order():
    opts = F.value_list_options(RFIS, "discipline")
    assert [(o.id, o.name) for o in opts] == [
        ("Architectural", "Architectural"), ("Mechanical", "Mechanical"),
        ("Structural", "Structural")]
    assert F.value_list_options(RFIS, "category")[0].name == "Coordination"
    assert F.value_list_options([], "category") == ()


def test_with_value_lists_makes_discipline_and_category_filterable():
    assert CATALOG.field("discipline").value_kind == "complex"
    cat = F.with_value_lists(CATALOG, RFIS)
    assert CATALOG.field("discipline").value_kind == "complex"  # the input is untouched
    disc = cat.field("discipline")
    assert disc.value_kind == "options" and cat.field("category").value_kind == "options"
    assert [o.name for o in disc.options] == ["Architectural", "Mechanical", "Structural"]
    # every other field is the same object
    assert cat.field("status") is CATALOG.field("status")
    assert cat.field(INC_ATTR) is CATALOG.field(INC_ATTR)
    assert [f.key for f in cat.fields] == [f.key for f in CATALOG.fields]
    # option matching: the stored text (any case / spacing) matches the option
    assert disc.matches_option("Architectural", "  architectural ")
    assert F.option_labels_for(RFIS[1], "discipline", cat) == ["Architectural"]
    # the condition model now accepts the leaves and names the values
    leaf = {"v": 1, "kind": "rfi", "root": {"all": [
        {"field": "discipline", "op": "in", "values": ["Mechanical"]},
        {"field": "category", "op": "is_empty"}]}}
    assert validate(leaf, ctx(catalog=cat)) == []
    assert validate(leaf, ctx()) != []


def test_with_value_lists_without_values_still_filterable():
    cat = F.with_value_lists(CATALOG, [])
    assert cat.field("discipline").value_kind == "options"
    assert cat.field("discipline").options == ()

