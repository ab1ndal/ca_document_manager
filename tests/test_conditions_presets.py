"""Starter view presets (`backend.conditions.presets`): the increment rule for any tag set,
pinned to the retired legacy rule on the `inc` 1-6 set and to the retired classifier without a
field (their answers frozen in tests/data/legacy_oracle.json)."""
from __future__ import annotations

import ast
import itertools
import json
import pathlib
import re

import pytest

from backend.conditions import presets
from backend.conditions.engine import CompiledBase, compile_base
from backend.conditions.tags import TagSet
from backend.catalog import build_catalog
from tests import fixtures as fx
from tests.fixtures import (GRID_QUESTIONS, GRID_TITLES, LEGACY_TAG_SET, NAMED_CASES,
                            RANGE_TITLES, TYPE_BY_INC, TYPE_MISSPELLED, TYPE_PLAIN)
from tests.fixtures import GRID_RFI_TYPES as TYPES
from tests.fixtures import grid_rfi as rfi

KEY = fx.INCREMENT_ATTR
INCS = range(1, 7)
ROOT = pathlib.Path(__file__).resolve().parents[1]
ORACLE = json.loads((ROOT / "tests" / "data" / "legacy_oracle.json").read_text(encoding="utf-8"))
CTX = fx.increment_context()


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
    frozen = ORACLE["legacy_base_filter"]
    assert frozen["key"] == KEY
    assert presets.increment_base_filter(n, KEY, LEGACY_TAG_SET) == frozen["rules"][str(n)]


@pytest.mark.parametrize("name", list(NAMED_CASES))
def test_increment_base_filter_named_cases(name):
    """The rule with the Increment field on hand-checked cases (title, type, field, question)."""
    data, expected = NAMED_CASES[name]
    for n in INCS:
        got = _base(presets.increment_base_filter(n, KEY, LEGACY_TAG_SET), CTX).bucket(data)
        assert got == expected.get(n), (name, n)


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
    cap = presets.max_increment_values(key is not None)
    assert cap == (6 if key else 23)  # no other cap: the 50-condition rule size decides
    widest = _ts("INC", 1, cap)
    for n in range(1, cap + 1):
        _base(presets.increment_base_filter(n, key, widest), _ctx(widest))
    too_many = presets.too_many_increments(cap + 1, key is not None)
    assert f"enough for up to {cap} phases" in too_many
    with pytest.raises(ValueError, match="phases don't fit"):
        presets.increment_base_filter(1, key, _ts("INC", 1, cap + 1))
    with pytest.raises(ValueError, match="phases don't fit"):
        presets.increment_views(_ts("INC", 1, 30), key, [])


@pytest.mark.parametrize("n", [0, 7, -1])
def test_increment_base_filter_refuses_n_outside_range(n):
    with pytest.raises(ValueError):
        presets.increment_base_filter(n, KEY, LEGACY_TAG_SET)


NO_FIELD_BASES = {n: _base(presets.increment_base_filter(n, None, LEGACY_TAG_SET),
                           _ctx(LEGACY_TAG_SET)) for n in INCS}
_FROZEN_BUCKET = {"I": "include", "R": "review", "-": None}


def _classify_without_field(data: dict, n: int) -> str | None:
    """The retired classifier's bucket without an Increment field (frozen per type, title and
    question: the field is ignored on both sides)."""
    key = "|".join([data.get("rfiTypeId") or "", data["title"], data["question"] or ""])
    return _FROZEN_BUCKET[ORACLE["buckets_without_field"][key][n - 1]]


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
    assert len(ORACLE["buckets_without_field"]) > 1000


def test_increment_views_use_tag_set_word_and_range():
    views = presets.increment_views(_ts("Phase", 1, 4), KEY, presets.starter_columns())
    assert [v["name"] for v in views] == ["Phase 1", "Phase 2", "Phase 3", "Phase 4"]
    assert all(re.fullmatch(r"phase-\d-[0-9a-f]{6}", v["id"]) for v in views)
    assert [v["position"] for v in views] == [0, 1, 2, 3]
    assert all(v["visibility"] == "shared" and v["query"] == "" for v in views)


def test_increment_views_ids_are_generated_never_fixed():
    a = presets.increment_views(LEGACY_TAG_SET, KEY, [])
    b = presets.increment_views(LEGACY_TAG_SET, KEY, [])
    ids_a, ids_b = {v["id"] for v in a}, {v["id"] for v in b}
    assert not ids_a & ids_b
    assert not ids_a & {f"inc-{n}" for n in INCS}
    uuid = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-")
    assert all(re.fullmatch(r"inc-\d-[0-9a-f]{6}", i) and not uuid.match(i) for i in ids_a)


@pytest.mark.parametrize("key", [KEY, None])
def test_increment_views_filter_is_empty_like_legacy(key):
    views = presets.increment_views(LEGACY_TAG_SET, key, [])
    for n in INCS:
        assert views[n - 1]["filter"] == {"v": 1, "kind": "rfi", "root": {"all": []}}
        assert views[n - 1]["base_filter"] == presets.increment_base_filter(
            n, key, LEGACY_TAG_SET)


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


@pytest.mark.parametrize("case", ORACLE["view_columns"],
                         ids=lambda c: f"{type(c['fields']).__name__}-{c['catalog']}")
def test_view_columns_equals_legacy_columns(case):
    """Saved fields with raw-id labels, missing types, duplicates and junk, with a catalog and
    without: the legacy columns' answer, frozen."""
    catalog = CTX.catalog if case["catalog"] else None
    assert presets.view_columns(case["fields"], catalog) == case["out"]


def test_view_columns_cases_cover_the_defaults():
    inputs = [c["fields"] for c in ORACLE["view_columns"]]
    assert [dict(f) for f in presets.DEFAULT_FIELDS] in inputs
    assert None in inputs and "junk" in inputs and len(inputs) == 12


def test_default_fields_pinned():
    assert [dict(f) for f in presets.DEFAULT_FIELDS] == ORACLE["default_fields"]


def _frontend_default_fields() -> list[dict]:
    """DEFAULT_FIELDS as written in frontend/src/lib/fieldDefaults.js."""
    src = (ROOT / "frontend" / "src" / "lib" / "fieldDefaults.js").read_text(encoding="utf-8")
    block = src[src.index("DEFAULT_FIELDS = ["):src.index("];")]
    out = []
    for obj in re.findall(r"\{([^}]*)\}", block):
        pairs = dict(re.findall(r'(\w+):\s*("[^"]*"|\d+|true|false)', obj))
        out.append({k: (v.strip('"') if v.startswith('"') else
                        v == "true" if v in ("true", "false") else int(v))
                    for k, v in pairs.items()})
    assert out
    return out


def test_default_fields_match_the_frontend():
    assert [dict(f) for f in presets.DEFAULT_FIELDS] == _frontend_default_fields()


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
