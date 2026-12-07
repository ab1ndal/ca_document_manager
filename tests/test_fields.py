from backend import fields
from tests import fixtures as fx
from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.fields import (ROW_META, flatten_custom_attributes, matches_query, parse_query,
                            pick_fields, strip_increment_terms)

INC = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
INC3 = "33eff84b-60ec-4e1b-95a2-4082f0e602ad"
INC1 = "75373abc-2edc-41af-8b17-6ef43d7b369e"
OPTIONS = {INC: dict(fx.INCREMENT_OPTIONS_MAP)}  # the catalog's option names (option_labels)


def test_flatten_multi_unknown_nomutation():
    rfi = {"id": "1", "customAttributes": [
        {"id": INC, "values": [INC1, INC3]},
        {"id": "unknown-attr", "values": ["raw1", "raw2"]},
        {"id": "empty", "values": []},
    ]}
    snapshot = {"id": "1", "customAttributes": [dict(a) for a in rfi["customAttributes"]]}
    out = flatten_custom_attributes(rfi, options=OPTIONS)
    assert rfi == snapshot
    assert out is not rfi
    assert out[INC] == "INC 1, INC 3"
    assert out["unknown-attr"] == "raw1, raw2"
    assert "customAttributes" not in out
    assert out["id"] == "1"
    # unknown option id inside a known attribute is kept raw
    out2 = flatten_custom_attributes({"customAttributes": [{"id": INC, "values": ["zzz"]}]},
                                     options=OPTIONS)
    assert out2[INC] == "zzz"


def test_pick_fields_keeps_meta():
    row = {k: k for k in ROW_META}
    row.update({"title": "T", "question": "Q", "priority": "high", "dueDate": "d", "createdAt": "c"})
    out = pick_fields(row, ["priority"])
    assert set(out) == set(ROW_META) | {"priority"}
    default = pick_fields(row, None)
    assert "question" in default and "dueDate" in default and "createdAt" in default
    assert "priority" not in default
    assert set(ROW_META) <= set(default)


def test_parse_query():
    assert parse_query('"INC 3" OR  "INC3"') == ["INC 3", "INC3"]
    assert parse_query("door or window") == ["door or window"]
    assert parse_query('"a OR b"') == ["a OR b"]
    assert parse_query("a OR b") == ["a", "b"]
    assert parse_query("") == []
    assert parse_query(None) == []


def test_matches_query():
    row = {"title": "Door Hardware", "question": "Is steel OK?", "customIdentifier": "RFI-0042"}
    assert matches_query(row, [])
    assert matches_query(row, ["door"])
    assert matches_query(row, ["nothing", "STEEL"])
    assert matches_query(row, ["0042"])
    assert not matches_query(row, ["window"])
    assert not matches_query({"title": None}, ["x"])


def test_strip_increment_terms():
    assert strip_increment_terms(["INC3"], 3) == []
    assert strip_increment_terms(["INC 3", "inc3"], 3) == []
    assert strip_increment_terms(["INC3 steel"], 3) == ["INC3 steel"]
    assert strip_increment_terms(["INC2"], 3) == ["INC2"]
    assert strip_increment_terms(["INC3", "door"], 3) == ["door"]


# ---------------------------------------------------------------- lookups / new fields

KNOWN_TEXT_ATTRS = ["281a18b1-0f0a-441b-b5a8-cdb9059c7639", "eb5a579a-543a-4241-ac84-c12be28a7d67"]


def test_flatten_text_and_odd_values_readable():
    out = flatten_custom_attributes({"customAttributes": [
        {"id": KNOWN_TEXT_ATTRS[0], "values": ["V-123"]},
        {"id": "brand-new", "value": "single text"},
        {"id": "nums", "values": [3, 4.5]},
        {"id": "nones", "values": [None]},
    ]}, options=OPTIONS)
    assert out[KNOWN_TEXT_ATTRS[0]] == "V-123"
    assert out["brand-new"] == "single text"
    assert out["nums"] == "3, 4.5"
    assert "nones" not in out


def test_flatten_locations_to_names():
    rfi = {"id": "1", "locations": ["l1", {"id": "l2"}, {"id": "l9", "name": "Named"}, "zz"]}
    out = flatten_custom_attributes(rfi, locations={"l1": "Level 1", "l2": "Level 1 › Area A"},
                                    options={})
    assert out["locations"] == ["Level 1", "Level 1 › Area A", "Named", "Unknown location"]
    assert rfi["locations"][1] == {"id": "l2"}  # input untouched
    assert flatten_custom_attributes(rfi, options={})["locations"] == [
        "Unknown location", "Unknown location", "Named", "Unknown location"]
    assert flatten_custom_attributes({"locations": None}, locations={},
                                     options={})["locations"] is None


EXPECTED_TYPES = {
    "assignedTo": "userList", "reviewers": "userList", "coReviewers": "userList",
    "watchers": "userList", "architects": "userList",
    "managerId": "userId", "constructionManagerId": "userId",
    "discipline": "list", "category": "list", "locations": "locationList",
    "locationDescription": "string", "reference": "string", "costImpact": "string",
    "scheduleImpact": "string", "suggestedAnswer": "string", "officialResponse": "string",
    "officialResponseStatus": "string", "workflowType": "string",
    "commentsCount": "int", "openedAt": "datetime",
}


def test_builtin_field_types():
    by_key = {f["key"]: f for f in BUILTIN_RFI_FIELDS}
    assert len(by_key) == len(BUILTIN_RFI_FIELDS), "duplicate keys"
    for key, typ in EXPECTED_TYPES.items():
        assert by_key[key]["type"] == typ, key
        assert by_key[key]["name"] and by_key[key]["category"]
    assert not any(f["category"] == "customAttributes" for f in BUILTIN_RFI_FIELDS)


def test_flatten_uses_catalog_option_names():
    rfi = {"customAttributes": [
        {"id": "743dfa2d-01d5-405c-ac06-56636ca2ec4f",
         "values": ["o-rebar", "0b9d7c1e-1111-4222-8333-944455556666"]}]}
    out = flatten_custom_attributes(
        rfi, options={"743dfa2d-01d5-405c-ac06-56636ca2ec4f": {"o-rebar": "Rebar"}})
    assert out["743dfa2d-01d5-405c-ac06-56636ca2ec4f"] == "Rebar, Unnamed option"


def test_norm_attr_name():
    n = fields.norm_attr_name
    assert n("14 - Impact To Ongoing Work") == n("Impact  to ongoing work") == "impact to ongoing work"
    assert n("02 – CCD Status") == "ccd status"
    assert n("CCD #, NMA/ACD #") == "ccd #, nma/acd #"
    assert n(None) == ""
