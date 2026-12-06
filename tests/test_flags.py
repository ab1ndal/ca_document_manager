"""Orange flags: rule loading, resolution against learned labels, row matching."""
from __future__ import annotations

import json

from backend import flags
from tests import fixtures as fx

IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
CCD = "187a59c9-0c02-4722-a779-14e01fce52b0"
INC = fx.INCREMENT_ATTR
REBAR, STAIRS, PAINT = "opt-rebar", "opt-stairs", "opt-paint"
CCD_ACD_REQ = "d3e01455-7f02-49de-922f-68129ce1dcec"
CCD_NONE = "bae46532-8231-48c4-adab-a681504a0956"

LEARNED = {"attributes": {IMPACT: "14 - Impact To Ongoing Work"},
           "options": {IMPACT: {REBAR: "Rebar", STAIRS: "Stairs", PAINT: "Paint"}}}

# the names the catalog gives UCSF's Increment / CCD Status fields (as the retired field list did)
CATALOG_ATTRS = {INC: "Increment", CCD: "CCD Status"}
CATALOG_OPTS = {INC: dict(fx.INCREMENT_OPTIONS_MAP), CCD: {
    "b6670d8d-dd68-40b1-94bd-435989cc6df5": "ACD Approved", CCD_ACD_REQ: "ACD Required",
    "1caa0e71-0152-467a-8122-3cbb48552585": "ACD Submitted",
    "1cfea5bf-5549-4ab4-8964-332f53cf3c25": "Actionable - Future CCD Required",
    "675bb2f1-c2e3-4373-a32b-426973c8d49f": "Multiple CCDs Required",
    "8d931173-2503-4f2b-b0ee-bef8ed829780": "NMA Issued",
    "41343baa-4845-4f00-8b45-daa185774f5f": "NMA Required", CCD_NONE: "No CCD Required"}}


def attribute_labels(learned):
    return {**(learned or {}).get("attributes", {}), **CATALOG_ATTRS}


def option_labels(learned):
    out = {k: dict(v) for k, v in ((learned or {}).get("options") or {}).items()}
    for k, v in CATALOG_OPTS.items():
        out.setdefault(k, {}).update(v)
    return out



def resolved(learned=LEARNED):
    return flags.resolve(flags.load_rules(), attribute_labels(learned), option_labels(learned))


def rfi(status="open", **ca):
    return {"status": status,
            "customAttributes": [{"id": k, "values": v if isinstance(v, list) else [v]}
                                 for k, v in ca.items()]}


def by_key(fl):
    return {f.key: f for f in fl}


def test_default_rules_load():
    rules = flags.load_rules()
    assert [r["key"] for r in rules] == ["impacting_field", "inc3_field_ccd"]
    assert rules[0]["color"] == "orange"


def test_inactive_without_learned_labels():
    fl = by_key(resolved({}))
    assert not fl["impacting_field"].active and not fl["inc3_field_ccd"].active
    assert "14 - Impact To Ongoing Work" in fl["impacting_field"].missing
    assert flags.row_flags(rfi(**{IMPACT: REBAR}), list(fl.values())) == []


def test_active_after_learning_and_matching():
    fl = resolved()
    d = by_key(fl)
    assert d["impacting_field"].active and d["inc3_field_ccd"].active
    assert "14 - Impact To Ongoing Work: Concrete" in d["impacting_field"].missing  # not learned
    assert flags.row_flags(rfi(**{IMPACT: [PAINT, REBAR]}), fl) == ["impacting_field"]
    assert flags.row_flags(rfi(**{IMPACT: PAINT}), fl) == []
    assert flags.row_flags(rfi(status="openRev1", **{IMPACT: STAIRS}), fl) == ["impacting_field"]
    assert flags.row_flags(rfi(status="closed", **{IMPACT: STAIRS}), fl) == []
    inc3 = fx.INCREMENT_OPTIONS[3]
    both = rfi(status="answered", **{IMPACT: STAIRS, CCD: CCD_ACD_REQ, INC: inc3})
    assert flags.row_flags(both, fl) == ["inc3_field_ccd"]
    closed = rfi(status="closed", **{IMPACT: STAIRS, CCD: CCD_ACD_REQ, INC: inc3})
    assert flags.row_flags(closed, fl) == []  # only open RFIs are flagged
    assert flags.row_flags(rfi(**{IMPACT: STAIRS, CCD: CCD_ACD_REQ, INC: inc3}), fl) == [
        "impacting_field", "inc3_field_ccd"]
    assert flags.row_flags(rfi(status="answered", **{IMPACT: STAIRS, CCD: CCD_NONE, INC: inc3}),
                           fl) == []
    assert flags.row_flags(rfi(status="answered", **{IMPACT: STAIRS, CCD: CCD_ACD_REQ,
                                                     INC: fx.INCREMENT_OPTIONS[2]}), fl) == []
    assert flags.row_flags({"status": "open"}, fl) == []


def test_answered_covers_acc_answered_variants():
    # ACC's "Open - Answered" is stored as answered, answeredManager, answeredRev1/2 (live data).
    fl = resolved()
    inc3 = fx.INCREMENT_OPTIONS[3]
    for status in ("answered", "answeredManager", "answeredRev1", "answeredRev2"):
        row = rfi(status=status, **{IMPACT: REBAR, CCD: CCD_ACD_REQ, INC: inc3})
        assert flags.row_flags(row, fl) == ["inc3_field_ccd"], status


def test_free_text_values_match_labels():
    fl = resolved()
    assert flags.row_flags(rfi(**{IMPACT: "  rebar "}), fl) == ["impacting_field"]


def test_ambiguous_attribute_name_is_unresolved():
    learned = {"attributes": {"a1": "12 - Impact To Ongoing Work",
                              "a2": "15 - Impact To Ongoing Work"},
               "options": {"a1": {"o": "Rebar"}, "a2": {"p": "Rebar"}}}
    fl = by_key(resolved(learned))
    assert not fl["impacting_field"].active
    # an exact name wins over a prefix-only match
    learned["attributes"]["a2"] = "Impact To Ongoing Work"
    rules = [{"key": "k", "status": ["open"], "attributes": {"Impact To Ongoing Work": ["Rebar"]}}]
    (f,) = flags.resolve(rules, attribute_labels(learned), option_labels(learned))
    assert f.active and f.conditions[0].attr_id == "a2"


def test_bad_rules_file(tmp_path):
    p = tmp_path / "f.json"
    p.write_text(json.dumps([{"key": "ok", "attributes": {}}, {"nokey": 1}, "x"]),
                 encoding="utf-8")
    rules = flags.load_rules(p)
    assert [r["key"] for r in rules] == ["ok"]
    (f,) = flags.resolve(rules, {}, {})
    assert not f.active  # a rule without conditions never flags everything
    p.write_text("{broken", encoding="utf-8")
    assert flags.load_rules(p) == []
    assert flags.load_rules(tmp_path / "missing.json") == []
    assert flags.Flag("k", "L", "orange", frozenset(), (), True, ()).definition() == {
        "key": "k", "label": "L", "color": "orange", "active": True}
