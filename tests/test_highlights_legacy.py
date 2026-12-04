"""backend.highlights_legacy: flags.json rules -> piece 3 condition JSON through the catalog."""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from backend.catalog import build_catalog
from backend.conditions.model import (CONDITION_VERSION, CompileError, ConditionContext, parse,
                                      validate)
from backend.flags import FLAGS_PATH, load_rules
from backend.highlights_legacy import ConvertResult, convert_legacy

IMPACT = "a0000000-0000-0000-0000-000000000001"
CCD = "a0000000-0000-0000-0000-000000000002"
INC = "a0000000-0000-0000-0000-000000000003"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)

IMPACT_LABELS = ["Inserts & Sleeves", "Metal Deck", "Misc Metal", "Rebar", "Stairs",
                 "Steel Erection", "Steel Fabrication", "Concrete", "Other"]
CCD_LABELS = ["ACD Required", "Actionable - Future CCD Required", "CCD Expected",
              "Multiple CCDs Required", "NMA Required", "None"]
INC_LABELS = ["INC 1", "INC 3"]


def _ids(prefix: str, labels: list[str]) -> dict[str, str]:
    return {lab: f"{prefix}{i:011d}" for i, lab in enumerate(labels, 1)}


IMPACT_IDS = _ids("b0000000-0000-0000-0000-", IMPACT_LABELS)
CCD_IDS = _ids("c0000000-0000-0000-0000-", CCD_LABELS)
INC_IDS = _ids("d0000000-0000-0000-0000-", INC_LABELS)


def _field(key, name):
    return {"field_key": key, "origin": "custom", "name_manual": name, "value_kind": "options",
            "hidden": False}


def _option(key, oid, name, hidden=False):
    return {"field_key": key, "option_id": oid, "name_manual": name, "hidden": hidden}


def catalog(impact_name="Impact To Ongoing Work", impact=IMPACT_IDS, extra_options=()):
    options = [_option(IMPACT, oid, lab) for lab, oid in impact.items()]
    options += [_option(CCD, oid, lab) for lab, oid in CCD_IDS.items()]
    options += [_option(INC, oid, lab) for lab, oid in INC_IDS.items()]
    options += list(extra_options)
    return build_catalog("p1", "rfi", {"version": 1, "fields": [
        _field(IMPACT, impact_name), _field(CCD, "CCD Status"), _field(INC, "Increment"),
    ], "options": options}, {})


def ctx(cat):
    return ConditionContext(catalog=cat, tag_sets={}, connection_user_id=None, people_names={},
                            now_pt=datetime(2026, 12, 1, 9,
                                            tzinfo=ZoneInfo("America/Los_Angeles")))


def cond(*leaves):
    return {"v": CONDITION_VERSION, "kind": "rfi", "root": {"all": list(leaves)}}


def opts(ids: dict[str, str], *names: str) -> list[str]:
    """Option ids in catalog option order (natural name order)."""
    return [ids[n] for n in names]


def test_convert_real_flags_json():
    result = convert_legacy(load_rules(FLAGS_PATH), catalog())
    assert isinstance(result, ConvertResult)
    assert result.missing == []
    impact_all = opts(IMPACT_IDS, "Concrete", "Inserts & Sleeves", "Metal Deck", "Misc Metal",
                      "Rebar", "Stairs", "Steel Erection", "Steel Fabrication")
    impact_no_concrete = impact_all[1:]
    assert result.rules == [
        {"id": "impacting_field", "name": "Impacting work in field", "color": "orange",
         "enabled": True, "condition": cond(
             {"field": "status", "op": "in", "values": ["open", "openRev1", "openRev2"]},
             {"field": IMPACT, "op": "in", "values": impact_all})},
        {"id": "inc3_field_ccd", "name": "INC 3 field — requires CCD", "color": "orange",
         "enabled": True, "condition": cond(
             {"field": "status", "op": "in",
              "values": ["open", "openRev1", "openRev2", "answered", "answeredManager",
                         "answeredRev1", "answeredRev2"]},
             {"field": CCD, "op": "in",
              "values": opts(CCD_IDS, "ACD Required", "Actionable - Future CCD Required",
                             "CCD Expected", "Multiple CCDs Required", "NMA Required")},
             {"field": INC, "op": "in", "values": [INC_IDS["INC 3"]]},
             {"field": IMPACT, "op": "in", "values": impact_no_concrete})},
    ]


def test_converted_conditions_are_valid_piece3_conditions():
    cat = catalog()
    for rule in convert_legacy(load_rules(FLAGS_PATH), cat).rules:
        assert not isinstance(parse(rule["condition"]), CompileError)
        assert validate(rule["condition"], ctx(cat), require_leaf=True) == []


def test_convert_attribute_prefix_and_case():
    rules = [{"key": "k", "label": "L", "color": "red",
              "attributes": {"14 - Impact To Ongoing Work": ["rebar"]}}]
    result = convert_legacy(rules, catalog(impact_name="Impact to ongoing work"))
    assert result.missing == []
    assert result.rules[0]["condition"] == cond(
        {"field": IMPACT, "op": "in", "values": [IMPACT_IDS["Rebar"]]})


def test_convert_no_status_no_status_leaf():
    rules = [{"key": "k", "label": "L", "color": "red",
              "attributes": {"Increment": ["INC 3"]}}]
    leaves = convert_legacy(rules, catalog()).rules[0]["condition"]["root"]["all"]
    assert [lf["field"] for lf in leaves] == [INC]


def test_convert_label_folded_and_duplicate_names_all_ids():
    dup = "b0000000-0000-0000-0000-000000000099"
    hidden = "b0000000-0000-0000-0000-000000000098"
    cat = catalog(extra_options=[_option(IMPACT, dup, "  metal   DECK "),
                                 _option(IMPACT, hidden, "Rebar", hidden=True)])
    rules = [{"key": "k", "label": "L", "color": "red",
              "attributes": {"Impact To Ongoing Work": ["Metal Deck", "REBAR"]}}]
    values = convert_legacy(rules, cat).rules[0]["condition"]["root"]["all"][0]["values"]
    field_order = [o.id for o in cat.field(IMPACT).options]
    assert sorted(values, key=field_order.index) == values
    assert set(values) == {IMPACT_IDS["Metal Deck"], dup, IMPACT_IDS["Rebar"], hidden}


def test_convert_unmapped_label_refuses():
    impact = {k: v for k, v in IMPACT_IDS.items() if k != "Concrete"}
    result = convert_legacy(load_rules(FLAGS_PATH), catalog(impact=impact))
    assert result.missing == ["14 - Impact To Ongoing Work: Concrete"]
    assert result.rules == []


def test_convert_unknown_attribute_missing():
    rules = [{"key": "k", "label": "L", "color": "red", "status": ["open"],
              "attributes": {"07 - Discipline": ["Structural"],
                             "Increment": ["INC 3", "INC 9"]}}]
    result = convert_legacy(rules, catalog())
    assert result.missing == ["07 - Discipline", "Increment: INC 9"]
    assert result.rules == []


def test_convert_missing_once_each_and_has_no_ids():
    impact = {k: v for k, v in IMPACT_IDS.items() if k not in ("Concrete", "Rebar")}
    result = convert_legacy(load_rules(FLAGS_PATH), catalog(impact=impact))
    assert result.missing == ["14 - Impact To Ongoing Work: Rebar",
                              "14 - Impact To Ongoing Work: Concrete"]
    assert not any(UUID_RE.search(m) for m in result.missing)


def test_convert_output_has_no_labels_in_values():
    cat = catalog()
    for rule in convert_legacy(load_rules(FLAGS_PATH), cat).rules:
        for lf in rule["condition"]["root"]["all"]:
            if lf["field"] == "status":
                continue
            known = {o.id for o in cat.field(lf["field"]).options}
            assert lf["values"] and set(lf["values"]) <= known


def test_convert_rule_without_attributes_is_missing():
    """Legacy: inactive (highlights nothing). Converted it would match every open RFI."""
    for attrs in ({}, None):
        rules = [{"key": "k", "label": "Bare", "color": "red", "status": ["open"],
                  "attributes": attrs}]
        result = convert_legacy(rules, catalog())
        assert result.rules == []
        assert result.missing == ["Bare: lists no attributes (it highlights nothing today)"]
