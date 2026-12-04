"""Legacy `flags.json` flags == the converted highlight rules, per RFI, rule by rule and in order.

The proof behind `highlights_cli import-legacy`: the real `flags.json`, converted through a
catalog that names every listed option (`convert_legacy`), compiled with piece 3's engine
(`compile_rules`) and evaluated per row (`row_highlights`) gives exactly the keys `flags.row_flags`
gives on the same catalog — for the real RFI shapes, crafted edge cases and a generated grid.
No database. Deleted with the legacy flags path (plan Task 12).
"""
from __future__ import annotations

import itertools
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend import flags
from backend.catalog import build_catalog
from backend.conditions.model import ConditionContext
from backend.highlights import compile_rules, row_highlights
from backend.highlights_legacy import convert_legacy
from tests import fixtures as fx

IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
CCD = "187a59c9-0c02-4722-a779-14e01fce52b0"
INC = fx.INCREMENT_ATTR
OTHER_ATTR = "7f2e3e37-8f64-47ef-b757-e53abab77e09"  # AHJ: in no rule

IMPACT_LABELS = ["Inserts & Sleeves", "Metal Deck", "Misc Metal", "Rebar", "Stairs",
                 "Steel Erection", "Steel Fabrication", "Concrete", "Other"]
CCD_LABELS = ["ACD Required", "Actionable - Future CCD Required", "CCD Expected",
              "Multiple CCDs Required", "NMA Required", "No CCD Required"]
IMPACT_IDS = {lab: f"e0000000-0000-0000-0000-{i:012d}" for i, lab in enumerate(IMPACT_LABELS, 1)}
CCD_IDS = {lab: f"f0000000-0000-0000-0000-{i:012d}" for i, lab in enumerate(CCD_LABELS, 1)}
INC_IDS = {f"INC {n}": oid for n, oid in fx.INCREMENT_OPTIONS.items()}

KEYS = ["impacting_field", "inc3_field_ccd"]
STATUSES = ["draft", "open", "openRev1", "openRev2", "answered", "answeredManager",
            "answeredRev1", "answeredRev2", "closed", "void"]


def _field(key, name):
    return {"field_key": key, "origin": "custom", "name_manual": name, "value_kind": "options",
            "hidden": False}


def _options(key, ids):
    return [{"field_key": key, "option_id": oid, "name_manual": lab, "hidden": False}
            for lab, oid in ids.items()]


def _catalog():
    """Names as UCSF's catalog has them (ACC's "NN - " prefixes are only in flags.json)."""
    return build_catalog(fx.PROJECT_ID, "rfi", {"version": 1, "fields": [
        _field(IMPACT, "Impact To Ongoing Work"), _field(CCD, "CCD Status"),
        _field(INC, "Increment")],
        "options": _options(IMPACT, IMPACT_IDS) + _options(CCD, CCD_IDS)
        + _options(INC, INC_IDS)}, fx.RFI_TYPES)


@pytest.fixture(scope="module")
def both():
    cat = _catalog()
    rules = flags.load_rules()
    legacy = flags.resolve(rules, cat.attribute_names(), cat.option_labels())
    assert [f.key for f in legacy] == KEYS and all(f.active for f in legacy)
    converted = convert_legacy(rules, cat)
    assert converted.missing == []
    ctx = ConditionContext(catalog=cat, tag_sets={}, connection_user_id=fx.NYA_USER_ID,
                           people_names={},
                           now_pt=datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("America/Los_Angeles")))
    compiled = compile_rules(converted.rules, ctx)
    assert [(r.key, r.label, r.color, r.active) for r in compiled] == [
        (f.key, f.label, f.color, f.active) for f in legacy]
    return legacy, compiled


def rfi(status="open", **attrs):
    """`attrs`: attribute id -> list of values (or `"value"` single form via a tuple)."""
    custom = []
    for aid, vals in attrs.items():
        if isinstance(vals, tuple):  # the single `value` shape ACC also returns
            custom.append({"id": aid, "value": vals[0]})
        else:
            custom.append({"id": aid, "values": list(vals)})
    return fx.make_rfi(status=status, customAttributes=custom)


def attrs(impact=None, ccd=None, inc=None):
    out = {}
    if impact is not None:
        out[IMPACT] = impact
    if ccd is not None:
        out[CCD] = ccd
    if inc is not None:
        out[INC] = inc
    return out


def check(both, rows) -> dict[tuple, int]:
    """Every row: legacy keys == rule keys (content and order). Returns hits per key tuple."""
    legacy, compiled = both
    seen: dict[tuple, int] = {}
    for data in rows:
        want = flags.row_flags(data, legacy)
        got = row_highlights(data, compiled)
        assert got == want, (data.get("status"), data.get("customAttributes"), want, got)
        seen[tuple(want)] = seen.get(tuple(want), 0) + 1
    return seen


def test_real_rfis_equal(both):
    assert check(both, fx.real_rfis()) == {(): 4}


REBAR, DECK, CONCRETE, OTHER = (IMPACT_IDS[x] for x in ("Rebar", "Metal Deck", "Concrete",
                                                         "Other"))
ACD, NO_CCD = CCD_IDS["ACD Required"], CCD_IDS["No CCD Required"]
INC3, INC1 = INC_IDS["INC 3"], INC_IDS["INC 1"]

CRAFTED = [
    # (rfi, expected keys) — expectations pinned on both sides, not only their equality
    (rfi(**attrs([REBAR])), ["impacting_field"]),
    (rfi(**attrs(["  metal  deck"])), ["impacting_field"]),              # label text, folded
    (rfi(**attrs(["METAL DECK"], ["acd required"], ["inc 3"])), KEYS),   # all as label text
    (rfi(**attrs((DECK,))), ["impacting_field"]),                         # single `value` shape
    (rfi("openRev1", **attrs([REBAR])), ["impacting_field"]),
    (rfi("openRev2", **attrs([REBAR], [ACD], [INC3])), KEYS),
    (rfi("answeredManager", **attrs([REBAR], [ACD], [INC3])), ["inc3_field_ccd"]),
    (rfi("answeredRev2", **attrs([REBAR], [ACD], [INC3])), ["inc3_field_ccd"]),
    (rfi("answered", **attrs([REBAR])), []),
    (rfi("closed", **attrs([REBAR], [ACD], [INC3])), []),
    (rfi("void", **attrs([REBAR], [ACD], [INC3])), []),
    # Concrete is in impacting_field only
    (rfi(**attrs([CONCRETE], [ACD], [INC3])), ["impacting_field"]),
    (rfi("answered", **attrs([CONCRETE], [ACD], [INC3])), []),
    (rfi(**attrs([CONCRETE, REBAR], [ACD], [INC3])), KEYS),
    # Increment INC 3 as label text
    (rfi(**attrs([REBAR], [ACD], ["INC 3"])), KEYS),
    (rfi(**attrs([REBAR], [ACD], ["  inc   3 "])), KEYS),
    (rfi(**attrs([REBAR], [ACD], ["INC 1"])), ["impacting_field"]),
    (rfi(**attrs([REBAR], [ACD], [INC1])), ["impacting_field"]),
    # missing attributes: absent, present but empty, other attributes only
    (rfi(), []),
    (rfi(**attrs([], [], [])), []),
    (rfi(**attrs([REBAR], None, [INC3])), ["impacting_field"]),
    (rfi(**attrs([REBAR], [ACD])), ["impacting_field"]),
    (rfi(**attrs(None, [ACD], [INC3])), []),
    (rfi(**{OTHER_ATTR: ["Both"]}), []),
    (rfi(**attrs([OTHER], [NO_CCD], [INC3])), []),
    (rfi(**attrs([OTHER, "rebar"], [NO_CCD, "ccd expected"], [INC1, INC3])), KEYS),
    (rfi(**attrs(["Rebar, Stairs"])), []),  # one text value naming two options: no match
    (rfi(**attrs(["unknown-option-id"])), []),
]


def test_crafted_rfis_equal_and_expected(both):
    legacy, compiled = both
    for data, want in CRAFTED:
        assert flags.row_flags(data, legacy) == want, data["customAttributes"]
    check(both, [data for data, _ in CRAFTED])


def _grid():
    impact = [None, [], [REBAR], [CONCRETE], [OTHER], ["  metal  deck"], ["concrete"],
              [OTHER, IMPACT_IDS["Stairs"]], (DECK,)]
    ccd = [None, [ACD], [NO_CCD], ["CCD  expected"], [NO_CCD, CCD_IDS["NMA Required"]]]
    inc = [None, [], [INC3], [INC1], ["INC 3"], [" inc 3"], [INC1, INC3]]
    for status, i, c, n in itertools.product(STATUSES, impact, ccd, inc):
        yield rfi(status, **attrs(i, c, n))


def test_generated_grid_equal(both):
    seen = check(both, list(_grid()))
    # the grid exercises every outcome, both rules together in priority order included
    assert set(seen) == {(), ("impacting_field",), ("inc3_field_ccd",), tuple(KEYS)}
