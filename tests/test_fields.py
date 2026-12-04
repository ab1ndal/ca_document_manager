from backend import fields
from tests import fixtures as fx
from backend.fields import (ROW_META, flatten_custom_attributes, increment_options,
                            matches_query, parse_query, pick_fields, strip_increment_terms)

INC = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
INC3 = "33eff84b-60ec-4e1b-95a2-4082f0e602ad"
INC1 = "75373abc-2edc-41af-8b17-6ef43d7b369e"


def test_flatten_multi_unknown_nomutation():
    rfi = {"id": "1", "customAttributes": [
        {"id": INC, "values": [INC1, INC3]},
        {"id": "unknown-attr", "values": ["raw1", "raw2"]},
        {"id": "empty", "values": []},
    ]}
    snapshot = {"id": "1", "customAttributes": [dict(a) for a in rfi["customAttributes"]]}
    out = flatten_custom_attributes(rfi)
    assert rfi == snapshot
    assert out is not rfi
    assert out[INC] == "INC 1, INC 3"
    assert out["unknown-attr"] == "raw1, raw2"
    assert "customAttributes" not in out
    assert out["id"] == "1"
    # unknown option id inside a known attribute is kept raw
    out2 = flatten_custom_attributes({"customAttributes": [{"id": INC, "values": ["zzz"]}]})
    assert out2[INC] == "zzz"


def test_increment_options():
    opts = increment_options(fx.INCREMENT_ATTR)
    assert opts[INC3] == "INC 3"
    assert len(opts) == 6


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

NEW_ATTRS = ["743dfa2d-01d5-405c-ac06-56636ca2ec4f", "ed5f42d0-bb62-48bb-8268-c487201f738e",
             "7f25c95d-5fa2-42ba-a9c6-a87d4d341438", "b0220a1d-d88a-452c-9356-1120091e6178",
             "4d53e9fb-529a-4a10-80fe-533a4e8c6360", "ec638945-176f-4c09-b32d-e8f4fcb054ff"]
KNOWN_TEXT_ATTRS = ["281a18b1-0f0a-441b-b5a8-cdb9059c7639", "eb5a579a-543a-4241-ac84-c12be28a7d67"]


def test_attribute_label_known_and_unknown():
    assert fields.attribute_label(INC) == "Increment"
    assert fields.attribute_label("281a18b1-0f0a-441b-b5a8-cdb9059c7639") == "Vendor's RFI Number"
    assert fields.attribute_label("0123456789-abc") == "Custom field"  # no IDs in the UI
    labels = fields.attribute_labels()
    assert labels[INC] == "Increment"
    for a in NEW_ATTRS:
        assert a not in labels  # nameless fields stay hidden until an ACC export names them


def test_option_labels_from_custom_groups():
    opts = fields.option_labels()
    assert opts[INC][INC3] == "INC 3"
    assert set(opts) >= {INC, "187a59c9-0c02-4722-a779-14e01fce52b0"}


def test_flatten_text_and_odd_values_readable():
    out = flatten_custom_attributes({"customAttributes": [
        {"id": KNOWN_TEXT_ATTRS[0], "values": ["V-123"]},
        {"id": "brand-new", "value": "single text"},
        {"id": "nums", "values": [3, 4.5]},
        {"id": "nones", "values": [None]},
    ]})
    assert out[KNOWN_TEXT_ATTRS[0]] == "V-123"
    assert out["brand-new"] == "single text"
    assert out["nums"] == "3, 4.5"
    assert "nones" not in out


def test_flatten_locations_to_names():
    rfi = {"id": "1", "locations": ["l1", {"id": "l2"}, {"id": "l9", "name": "Named"}, "zz"]}
    out = flatten_custom_attributes(rfi, locations={"l1": "Level 1", "l2": "Level 1 › Area A"})
    assert out["locations"] == ["Level 1", "Level 1 › Area A", "Named", "Unknown location"]
    assert rfi["locations"][1] == {"id": "l2"}  # input untouched
    assert flatten_custom_attributes(rfi)["locations"] == [
        "Unknown location", "Unknown location", "Named", "Unknown location"]
    assert flatten_custom_attributes({"locations": None}, locations={})["locations"] is None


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


def test_field_list_new_groups():
    groups = fields.load_field_list()["groups"]
    by_key = {g["key"]: g for g in groups}
    assert len(by_key) == len(groups), "duplicate keys"
    for key, typ in EXPECTED_TYPES.items():
        assert by_key[key]["type"] == typ, key
        assert by_key[key]["label"] and by_key[key]["category"]
    for a in NEW_ATTRS:
        assert a not in by_key  # no "Custom field <id>" entries offered as columns
    assert not any(g["label"].startswith("Custom field") for g in groups)
    for a in KNOWN_TEXT_ATTRS:
        assert not by_key[a]["label"].startswith("Custom field")


# ---------------------------------------------------------------- learned labels (ACC export)

LEARNED = {"attributes": {"743dfa2d-01d5-405c-ac06-56636ca2ec4f": "14 - Impact To Ongoing Work",
                          INC: "04 - Increment (export name)"},
           "options": {"743dfa2d-01d5-405c-ac06-56636ca2ec4f": {"o-rebar": "Rebar"},
                       INC: {INC3: "Other label", "o-new": "INC 7"}}}


def test_learned_labels_fill_gaps_field_list_wins():
    labels = fields.attribute_labels(LEARNED)
    assert labels["743dfa2d-01d5-405c-ac06-56636ca2ec4f"] == "14 - Impact To Ongoing Work"
    assert labels[INC] == "Increment"  # curated field list wins
    opts = fields.option_labels(LEARNED)
    assert opts["743dfa2d-01d5-405c-ac06-56636ca2ec4f"] == {"o-rebar": "Rebar"}
    assert opts[INC][INC3] == "INC 3" and opts[INC]["o-new"] == "INC 7"
    assert fields.attribute_labels() == fields.attribute_labels(None)


def test_flatten_uses_learned_option_labels():
    rfi = {"customAttributes": [
        {"id": "743dfa2d-01d5-405c-ac06-56636ca2ec4f",
         "values": ["o-rebar", "0b9d7c1e-1111-4222-8333-944455556666"]}]}
    out = flatten_custom_attributes(rfi, labels=LEARNED)
    assert out["743dfa2d-01d5-405c-ac06-56636ca2ec4f"] == "Rebar, Unnamed option"


def test_field_catalog_adds_learned_attributes():
    cat = fields.field_catalog(LEARNED)
    by_key = {g["key"]: g for g in cat}
    g = by_key["743dfa2d-01d5-405c-ac06-56636ca2ec4f"]
    assert g["label"] == "14 - Impact To Ongoing Work"
    assert g["category"] == "customAttributes" and g["type"] == "string"
    assert g["options"] == [{"key": "o-rebar", "label": "Rebar"}]
    assert by_key[INC]["label"] == "Increment"
    assert len(by_key) == len(cat)
    assert fields.field_catalog(None) == fields.load_field_list()["groups"]
    assert by_key["receivedByNyaAt"] == {"key": "receivedByNyaAt", "label": "Received by NYA",
                                         "type": "datetime", "category": "dates"}
    assert by_key["respondedByNyaAt"] == {"key": "respondedByNyaAt", "label": "Responded by NYA",
                                          "type": "datetime", "category": "dates"}


def test_norm_attr_name():
    n = fields.norm_attr_name
    assert n("14 - Impact To Ongoing Work") == n("Impact  to ongoing work") == "impact to ongoing work"
    assert n("02 – CCD Status") == "ccd status"
    assert n("CCD #, NMA/ACD #") == "ccd #, nma/acd #"
    assert n(None) == ""


def test_field_list_copies_never_touch_the_cache():
    """Callers get their own copy: changing it never leaks into later reads."""
    fl = fields.load_field_list()
    fl["groups"][0]["label"] = "changed"
    fl["custom_groups"].clear()
    cat = fields.field_catalog(None)
    cat[0]["label"] = "changed too"
    cat.append({"key": "extra"})
    fresh = fields.load_field_list()
    assert fresh["groups"][0]["label"] != "changed"
    assert fresh["custom_groups"]
    assert fields.field_catalog(None) == fresh["groups"]
    assert fields.increment_options(fx.INCREMENT_ATTR)
