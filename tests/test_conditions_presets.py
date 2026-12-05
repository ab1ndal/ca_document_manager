"""Starter view presets (`backend.conditions.presets`): the increment rule for any tag set,
pinned to the legacy rule on the `inc` 1-6 set and to the classifier without a field."""
from __future__ import annotations

import ast
import itertools
import pathlib
import re

import pytest

from backend import classify
from backend import conditions_legacy as L
from backend.conditions import presets
from backend.conditions.engine import CompiledBase, compile_base
from backend.conditions.tags import TagSet
from backend.catalog import build_catalog
from tests import fixtures as fx
from tests.test_conditions_legacy import (CTX, GRID_QUESTIONS, GRID_TITLES, NAMED_CASES,
                                          RANGE_TITLES, TYPE_BY_INC, TYPE_MISSPELLED,
                                          TYPE_PLAIN, TYPES, rfi)

KEY = fx.INCREMENT_ATTR
INCS = range(1, 7)
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _ts(word="INC", lo=1, hi=6, id_=None):
    return {"id": id_ or word.lower(), "name": word, "word": word,
            "values": {"from": lo, "to": hi}, "misspellings": []}


def _ctx(tag_set: dict, catalog=None):
    return CTX.__class__(catalog=catalog or CTX.catalog,
                         tag_sets={tag_set["id"]: TagSet.from_json(tag_set)},
                         connection_user_id=CTX.connection_user_id, people_names={},
                         now_pt=CTX.now_pt)


def _base(rule: dict, ctx) -> CompiledBase:
    out = compile_base(rule, ctx)
    assert isinstance(out, CompiledBase), out
    return out


def _walk(node: dict):
    for k in ("all", "any", "none"):
        if k in node:
            for child in node[k]:
                yield from _walk(child)
            return
    yield node


def _leaves(rule: dict) -> list[dict]:
    return [leaf for half in ("include", "review") for leaf in _walk(rule[half]["root"])]


@pytest.mark.parametrize("n", INCS)
def test_increment_base_filter_equals_legacy_for_inc_1_to_6(n):
    assert presets.increment_base_filter(n, KEY, L.LEGACY_TAG_SET) == L.legacy_base_filter(n, KEY)


def test_increment_base_filter_uses_tag_set_id_and_range():
    phase = _ts("Phase", 1, 4)
    ctx = _ctx(phase)
    for key in (KEY, None):
        for n in range(1, 5):
            rule = presets.increment_base_filter(n, key, phase)
            for leaf in _leaves(rule):
                assert leaf["tag"] == "phase"
                assert all(1 <= v <= 4 for v in leaf.get("values", []))
                assert "INC" not in leaf.get("label", "")
            _base(rule, ctx)  # compiles with only that tag set


def _inc_catalog(hi: int):
    """The Increment field with one option per value 1..hi (the fixture ids for 1-6)."""
    ids = {m: fx.INCREMENT_OPTIONS.get(m, f"99999999-0000-4000-8000-{m:012d}")
           for m in range(1, hi + 1)}
    return build_catalog("p1", "rfi", {
        "version": 1,
        "fields": [{"field_key": KEY, "origin": "custom", "name_manual": "Increment",
                    "value_kind": "options", "hidden": False}],
        "options": [{"field_key": KEY, "option_id": oid, "name_manual": f"INC {m}",
                     "hidden": False} for m, oid in ids.items()]}, TYPES)


def test_increment_base_filter_other_range_sees_inc_7():
    """Values outside 1..6 work (here INC 2..7): a title naming INC 7 that the Increment field
    lacks is a doubt in INC 7 and in the field's INC 3; a field naming both agrees."""
    wide = _ts("INC", 2, 7)
    ctx = _ctx(wide, _inc_catalog(7))
    data = rfi(None, 3, "INC 7 - Plates")
    assert _base(presets.increment_base_filter(7, KEY, wide), ctx).bucket(data) == "review"
    assert _base(presets.increment_base_filter(3, KEY, wide), ctx).bucket(data) == "review"
    agree = {**data, "customAttributes": [
        {"id": KEY, "values": [fx.INCREMENT_OPTIONS[3], "99999999-0000-4000-8000-000000000007"]}]}
    assert _base(presets.increment_base_filter(7, KEY, wide), ctx).bucket(agree) == "include"


@pytest.mark.parametrize("key", [KEY, None])
def test_increment_base_filter_fits_one_condition_at_the_cap(key):
    """The widest range a rule fits in (MAX_LEAVES per condition) compiles; one more value is
    refused with a plain message, never a rule that can't compile."""
    cap = presets.MAX_INCREMENT_VALUES
    assert cap == 6
    widest = _ts("INC", 1, cap)
    for n in range(1, cap + 1):
        _base(presets.increment_base_filter(n, key, widest), _ctx(widest))
    with pytest.raises(ValueError, match="Up to 6 increments."):
        presets.increment_base_filter(1, key, _ts("INC", 1, cap + 1))
    with pytest.raises(ValueError, match="Up to 6 increments."):
        presets.increment_views(_ts("INC", 1, 10), key, [])


@pytest.mark.parametrize("n", [0, 7, -1])
def test_increment_base_filter_refuses_n_outside_range(n):
    with pytest.raises(ValueError):
        presets.increment_base_filter(n, KEY, L.LEGACY_TAG_SET)


NO_FIELD_BASES = {n: _base(presets.increment_base_filter(n, None, L.LEGACY_TAG_SET),
                           _ctx(L.LEGACY_TAG_SET)) for n in INCS}
TIER_TO_BUCKET = {"high": "include", "review": "review"}


def _classify_without_field(data: dict, n: int) -> str | None:
    ev = classify.collect_evidence(data, TYPES, {}, None)
    c = classify.classify(ev, n)
    return TIER_TO_BUCKET[c.tier] if c else None


def _no_field_rows() -> list[dict]:
    types = [None, fx.TYPE_DEFAULT, TYPE_PLAIN, TYPE_MISSPELLED, *TYPE_BY_INC.values()]
    dropdowns = [None, 3, [3, 4]]  # ignored on both sides: no field
    rows = [rfi(t, d, ti, q) for t, d, ti, q in itertools.product(
        types, dropdowns, [*GRID_TITLES, *RANGE_TITLES, "INC 3 - 4th floor"],
        GRID_QUESTIONS[:3])]
    return rows + [data for data, _ in NAMED_CASES.values()] + fx.real_rfis()


def test_increment_base_filter_without_field_matches_classify():
    diffs = []
    for data in _no_field_rows():
        for n in INCS:
            want, got = _classify_without_field(data, n), NO_FIELD_BASES[n].bucket(data)
            if want != got:
                diffs.append((n, data.get("rfiTypeId"), data["title"], data["question"],
                              want, got))
    assert diffs == [], f"{len(diffs)} differences, first: {diffs[:5]}"


def test_increment_views_use_tag_set_word_and_range():
    views = presets.increment_views(_ts("Phase", 1, 4), KEY, presets.starter_columns())
    assert [v["name"] for v in views] == ["Phase 1", "Phase 2", "Phase 3", "Phase 4"]
    assert all(re.fullmatch(r"phase-\d-[0-9a-f]{6}", v["id"]) for v in views)
    assert [v["position"] for v in views] == [0, 1, 2, 3]
    assert all(v["visibility"] == "shared" and v["query"] == "" for v in views)


def test_increment_views_ids_are_generated_never_fixed():
    a = presets.increment_views(L.LEGACY_TAG_SET, KEY, [])
    b = presets.increment_views(L.LEGACY_TAG_SET, KEY, [])
    ids_a, ids_b = {v["id"] for v in a}, {v["id"] for v in b}
    assert not ids_a & ids_b
    assert not ids_a & {f"inc-{n}" for n in INCS}
    uuid = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
    assert all(re.fullmatch(r"inc-\d-[0-9a-f]{6}", i) and not uuid.match(i) for i in ids_a)


@pytest.mark.parametrize("key", [KEY, None])
def test_increment_views_filter_is_empty_like_legacy(key):
    views = presets.increment_views(L.LEGACY_TAG_SET, key, [])
    for n in INCS:
        legacy = L.legacy_view(n, None, increment_key=key or KEY)
        assert views[n - 1]["filter"] == legacy["filter"] == {
            "v": 1, "kind": "rfi", "root": {"all": []}}
        assert views[n - 1]["base_filter"] == presets.increment_base_filter(
            n, key, L.LEGACY_TAG_SET)


def test_starter_columns_include_required_nya_dates():
    cols = presets.starter_columns()
    shown = [c["key"] for c in cols if c["enabled"]]
    assert {"receivedByNyaAt", "respondedByNyaAt"} <= set(shown)
    assert shown[:3] == ["customIdentifier", "title", "question"]


def test_all_rfis_view_has_no_base_filter():
    v = presets.all_rfis_view(presets.starter_columns(), position=6)
    assert v["name"] == "All RFIs" and v["base_filter"] is None and v["position"] == 6
    assert v["filter"] == {"v": 1, "kind": "rfi", "root": {"all": []}}
    assert re.fullmatch(r"all-rfis-[0-9a-f]{6}", v["id"])


VIEW_COLUMN_INPUTS = [
    None, [], "junk",
    [{"key": "title"}, {"key": KEY, "label": KEY}, {"key": "title", "label": "Dup"}],
    [{"key": "customIdentifier", "label": "RFI#", "type": "string", "enabled": False},
     {"key": KEY}, {"key": "dueDate", "label": "  "}, {"bad": 1}],
    [dict(f) for f in presets.DEFAULT_FIELDS],
]


@pytest.mark.parametrize("fields", VIEW_COLUMN_INPUTS)
@pytest.mark.parametrize("with_catalog", [False, True])
def test_view_columns_equals_legacy_columns(fields, with_catalog):
    catalog = CTX.catalog if with_catalog else None
    assert presets.view_columns(fields, catalog) == L.legacy_columns(fields, catalog)


def test_default_fields_pinned():
    assert presets.DEFAULT_FIELDS is L.DEFAULT_FIELDS


def _imports(path: pathlib.Path) -> list[tuple[str, list[str]]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in tree.body:  # module level only
        if isinstance(node, ast.ImportFrom):
            out.append((node.module or "", [a.name for a in node.names]))
        elif isinstance(node, ast.Import):
            out += [(a.name, []) for a in node.names]
    return out


def test_conditions_modules_do_not_import_legacy():
    app_cond = _imports(ROOT / "backend" / "app_conditions.py")
    assert not [m for m, _ in app_cond
                if m in ("backend.classify", "backend.conditions_legacy")]
    assert not any(m == "backend" and {"classify", "conditions_legacy"} & set(names)
                   for m, names in app_cond)
    views = dict(_imports(ROOT / "backend" / "views.py"))
    assert "column_keys" in views.get("backend.conditions.presets", [])
    assert "parse_view_increment" in views.get("backend.conditions.tags", [])
