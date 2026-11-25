from backend import fields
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
    opts = increment_options()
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
