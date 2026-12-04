import logging

from backend.acc import fields as acc_fields
from backend.acc.fields import (BUILTIN_KEYS, BUILTIN_RFI_FIELDS, RESERVED_FIELD_KEYS,
                                STATUS_OPTIONS, builtin_value_kind, custom_key_allowed,
                                discover_rfi, infer_value_kind)
from backend.fields import load_field_list
from backend.store import DiscoveredField

UUID_A = "75373abc-2edc-41af-8b17-6ef43d7b369e"
UUID_B = "09960468-ac96-44c6-9c2c-faf6d2667743"
ATTR_1 = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
ATTR_2 = "281a18b1-0f0a-441b-b5a8-cdb9059c7639"


def test_builtins_match_field_list_groups():
    groups = [g for g in load_field_list()["groups"] if g.get("category") != "customAttributes"]
    assert [f["key"] for f in BUILTIN_RFI_FIELDS] == [g["key"] for g in groups]
    for f, g in zip(BUILTIN_RFI_FIELDS, groups):
        assert f["name"] == g["label"]
        assert f["type"] == g["type"]
        assert f["category"] == g["category"]
        assert f["value_kind"] == builtin_value_kind(f["key"], f["type"])
        assert set(f) == {"key", "name", "type", "category", "value_kind"}
    assert BUILTIN_KEYS == frozenset(g["key"] for g in groups)


def test_builtin_value_kinds():
    kinds = {f["key"]: f["value_kind"] for f in BUILTIN_RFI_FIELDS}
    assert kinds["status"] == "options"
    assert kinds["rfiTypeId"] == "options"
    assert kinds["priority"] == "options"
    assert kinds["createdAt"] == "date"
    assert kinds["dueDate"] == "date"
    assert kinds["assignedTo"] == "people"
    assert kinds["createdBy"] == "people"
    assert kinds["locations"] == "location"
    assert kinds["responses"] == "complex"
    assert kinds["discipline"] == "complex"
    assert kinds["commentsCount"] == "number"
    assert kinds["title"] == "text"


def test_status_options():
    assert [i for i, _ in STATUS_OPTIONS] == [
        "draft", "submitted", "open", "openRev1", "openRev2", "answered", "answeredManager",
        "answeredRev1", "answeredRev2", "rejected", "closed", "void"]
    names = dict(STATUS_OPTIONS)
    assert names["openRev1"] == "Open (Rev. 1)"
    assert names["answeredManager"] == "Answered (Manager)"
    assert names["void"] == "Void"


def test_reserved_and_allowed_keys():
    assert RESERVED_FIELD_KEYS == frozenset({"daysOpen", "anyText"})
    assert not custom_key_allowed("status")
    assert not custom_key_allowed("daysOpen")
    assert not custom_key_allowed("anyText")
    assert not custom_key_allowed("")
    assert custom_key_allowed(ATTR_1)


def test_infer_value_kind():
    assert infer_value_kind(UUID_A) == "options"
    assert infer_value_kind(UUID_A.upper()) == "options"
    assert infer_value_kind("2026-01-02") == "date"
    assert infer_value_kind("2026-01-02T03:04:05Z") == "date"
    assert infer_value_kind(3) == "number"
    assert infer_value_kind(4.5) == "number"
    assert infer_value_kind("4.5") == "number"
    assert infer_value_kind("-12") == "number"
    assert infer_value_kind(True) == "text"
    assert infer_value_kind("INC 3") == "text"
    assert infer_value_kind({"a": 1}) == "text"


def test_discover_rfi_collects_options_and_kinds():
    rfi = {"id": "r1", "customAttributes": [
        {"id": ATTR_1, "name": "  Increment ", "values": [UUID_A, UUID_B]},
        {"id": ATTR_2, "value": "V-12"},
        "not-a-dict",
    ]}
    out = discover_rfi(rfi)
    assert set(out) == {ATTR_1, ATTR_2}
    assert out[ATTR_1] == DiscoveredField(kinds={"options"}, options={UUID_A, UUID_B},
                                          name="Increment")
    assert out[ATTR_2] == DiscoveredField(kinds={"text"}, options=set(), name=None)


def test_discover_rejects_builtin_and_reserved_keys(caplog):
    rfi = {"customAttributes": [
        {"id": "status", "values": ["x"]},
        {"id": "daysOpen", "values": [3]},
        {"id": ATTR_2, "values": ["2026-01-02"]},
    ]}
    with caplog.at_level(logging.INFO, logger=acc_fields.logger.name):
        out = discover_rfi(rfi)
    assert set(out) == {ATTR_2}
    assert out[ATTR_2].kinds == {"date"}
    assert sum("skipped" in r.getMessage() for r in caplog.records) == 2


def test_discover_ignores_empty_values():
    rfi = {"customAttributes": [
        {"id": ATTR_1, "values": []},
        {"id": ATTR_2, "values": [None, ""]},
        {"id": "eb5a579a-543a-4241-ac84-c12be28a7d67", "value": None, "name": "  "},
        {"values": ["x"]},
    ]}
    assert discover_rfi(rfi) == {}
    assert discover_rfi({}) == {}
    assert discover_rfi({"customAttributes": None}) == {}


def test_discovered_field_merge():
    a = DiscoveredField(kinds={"text"}, options=set())
    b = DiscoveredField(kinds={"options"}, options={UUID_A}, name="Increment")
    c = DiscoveredField(kinds=set(), options={UUID_B}, name="Other")
    a.merge(b)
    a.merge(c)
    assert a == DiscoveredField(kinds={"text", "options"}, options={UUID_A, UUID_B},
                                name="Increment")
