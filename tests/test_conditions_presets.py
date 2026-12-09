"""Starter view presets (`backend.conditions.presets`): the increment rule for any tag set,
pinned to the retired legacy rule on the `inc` 1-6 set and to the retired classifier without a
field (their answers frozen in tests/data/legacy_oracle.json)."""
from __future__ import annotations

import ast
import copy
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


# ====================================================================== label rules
# Plan docs/superpowers/plans/2026-12-08-edit-views-simplify.md, task 1: the label rule
# (`{"preset": "label", ...}`) evaluated natively must equal its expansion compiled by the
# engine, bucket and evidence signature, on a dense synthetic matrix.

ALL_WHERE = [tuple(p for p in presets.LABEL_PLACES if p in combo)
             for r in (1, 2, 3) for combo in itertools.combinations(presets.LABEL_PLACES, r)]
STORED_WHERE = [("field", "type", "title"), ("type", "title")]


def _label(n: int, where, tag="inc") -> dict:
    return {"preset": "label", "v": 1, "tagSet": tag, "value": n, "where": list(where)}


M_TYPES = [None, TYPE_PLAIN, TYPE_MISSPELLED, *TYPE_BY_INC.values()]
M_FIELDS = [None, *INCS, [3, 4], [2, 5]]
M_TITLES = ["Boundary Vertical Bars", *(f"INC {m} - Seq 34" for m in INCS),
            *(f"NC{m} - Typo" for m in (2, 3, 4)), "INC 2/3 - Shared", "INC 3/4 - Shared",
            "INC 2-4 - Shared plates", "Increments 3 & 4 - Plates", "INC 7 - Out of range"]
M_QUESTIONS = [None, *(f"Coordinate with INC{m} slab edge." for m in INCS),
               "See NC3 detail.", "INC 2/5 shared embeds."]


def _matrix() -> list[dict]:
    rows = [rfi(t, d, ti, q) for t, d, ti, q in
            itertools.product(M_TYPES, M_FIELDS, M_TITLES, M_QUESTIONS)]
    return rows + [data for data, _ in NAMED_CASES.values()] + fx.real_rfis()


MATRIX = _matrix()
# a thinner matrix for the tick sets that have no stored rule yet (still every kind of mention)
SMALL_MATRIX = [rfi(t, d, ti, q) for t, d, ti, q in itertools.product(
    [None, TYPE_PLAIN, TYPE_MISSPELLED, TYPE_BY_INC[2], TYPE_BY_INC[3], TYPE_BY_INC[4]],
    [None, 2, 3, 4, [3, 4]], M_TITLES,
    [None, "See INC 3.", "See INC 4.", "See NC3 detail."])]


def _diffs(rule: dict, ctx, rows, field_key=KEY) -> list:
    native = presets.compile_label(rule, ctx, field_key)
    expanded = _base(presets.expand_label(rule, ctx, field_key), ctx)
    out = []
    for data in rows:
        a = (native.bucket(data), native.signature(data))
        b = (expanded.bucket(data), expanded.signature(data))
        if a != b:
            out.append((data.get("rfiTypeId"), data["title"], data.get("question"), a, b))
    return out


def test_label_matrix_is_dense():
    assert len(MATRIX) > 10_000
    buckets = {presets.evaluate_label(_label(3, STORED_WHERE[0]), d, CTX, KEY).bucket
               for d in MATRIX}
    assert buckets == {"include", "review", None}


@pytest.mark.parametrize("where", STORED_WHERE, ids="+".join)
@pytest.mark.parametrize("n", INCS)
def test_label_rule_equals_stored_expansion(n, where):
    """Today's two stored shapes: native evaluation == the engine on the expansion."""
    rule = _label(n, where)
    assert presets.expand_label(rule, CTX, KEY) == presets.increment_base_filter(
        n, KEY if "field" in where else None, LEGACY_TAG_SET)
    diffs = _diffs(rule, CTX, MATRIX)
    assert diffs == [], f"{len(diffs)} differences, first: {diffs[:5]}"


@pytest.mark.parametrize("where", [w for w in ALL_WHERE if w not in STORED_WHERE],
                         ids="+".join)
@pytest.mark.parametrize("n", INCS)
def test_label_rule_equals_expansion_for_new_tick_sets(n, where):
    diffs = _diffs(_label(n, where), CTX, SMALL_MATRIX)
    assert diffs == [], f"{len(diffs)} differences, first: {diffs[:5]}"


def test_label_rule_without_the_field_in_the_catalog():
    """A label field the catalog doesn't know carries no label, as the engine reads it."""
    ctx = _ctx(LEGACY_TAG_SET, build_catalog("p1", "rfi", {"version": 1, "fields": [],
                                                           "options": []}, TYPES))
    for n in (1, 3):
        diffs = _diffs(_label(n, STORED_WHERE[0]), ctx, SMALL_MATRIX)
        assert diffs == [], diffs[:5]


def test_label_rule_signature_ignores_the_range():
    """The signature is the parsed findings, so it matches the expansion on any range and
    doesn't depend on which value the rule names."""
    data = rfi(TYPE_BY_INC[3], [3, 4], "INC 3 - Slab", "See INC 4.")
    sigs = {presets.evaluate_label(_label(n, STORED_WHERE[0]), data, CTX, KEY).signature
            for n in INCS}
    assert len(sigs) == 1
    assert sigs == {_base(presets.increment_base_filter(3, KEY, LEGACY_TAG_SET), CTX)
                    .signature(data)}


@pytest.mark.parametrize("name", list(NAMED_CASES))
def test_label_rule_named_cases(name):
    data, expected = NAMED_CASES[name]
    for n in INCS:
        got = presets.evaluate_label(_label(n, STORED_WHERE[0]), data, CTX, KEY).bucket
        assert got == expected.get(n), (name, n)


def test_label_rule_wider_range_has_no_cap():
    """Direct comparison: a range wider than one expanded condition holds still evaluates
    (the expansion refuses it with a code)."""
    wide = _ts("INC", 1, 30)
    ctx = _ctx(wide)
    data = rfi(None, None, "INC 25 - Roof", "See INC 26.")
    assert presets.evaluate_label(_label(25, ("type", "title")), data, ctx).bucket == "include"
    assert presets.evaluate_label(_label(26, ("type", "title")), data, ctx).bucket == "review"
    with pytest.raises(presets.LabelRuleError) as e:
        presets.expand_label(_label(25, STORED_WHERE[0]), ctx, KEY)
    assert e.value.code == "too_many_labels" and e.value.status == 400


# ---------------------------------------------------------------- submittals

_SUB_LOOKUPS = {"specs": {}, "packages": {}, "types": {}, "responses": {}}


def _sub_ctx(tag_set=LEGACY_TAG_SET):
    return CTX.__class__(catalog=build_catalog("p1", "submittal", {}, {},
                                               submittal_lookups=_SUB_LOOKUPS),
                         tag_sets={tag_set["id"]: TagSet.from_json(tag_set)},
                         connection_user_id=None, people_names={}, now_pt=CTX.now_pt,
                         kind="submittal")


SUB_MATRIX = [{"title": t, "description": d, "specTitle": s, "state": "in_review"}
              for t, d, s in itertools.product(
                  M_TITLES, [None, "For INC 3 erection", "See NC4", "INC 2/3"],
                  [None, "INC 3 steel", "INC 5 steel"])]


@pytest.mark.parametrize("n", INCS)
def test_submittal_label_rule_equals_expansion(n):
    ctx = _sub_ctx()
    rule = _label(n, ("title",))
    assert presets.expand_label(rule, ctx) == presets.submittal_increment_base_filter(
        n, LEGACY_TAG_SET)
    native = presets.compile_label(rule, ctx)
    expanded = _base(presets.expand_label(rule, ctx), ctx)
    diffs = [(d, native.evaluate(d), expanded.bucket(d), expanded.signature(d))
             for d in SUB_MATRIX
             if (native.bucket(d), native.signature(d))
             != (expanded.bucket(d), expanded.signature(d))]
    assert diffs == [], diffs[:5]
    if n == 3:  # the matrix has every kind of mention for 3
        assert {native.bucket(d) for d in SUB_MATRIX} == {"include", "review", None}


def test_submittal_label_rule_reads_the_title_only():
    with pytest.raises(presets.LabelRuleError) as e:
        presets.compile_label(_label(3, ("type", "title")), _sub_ctx())
    assert e.value.code == "invalid_label_rule"


# ---------------------------------------------------------------- match_label

@pytest.mark.parametrize("n", INCS)
def test_match_label_round_trip(n):
    tag_sets = [_ts("Phase", 1, 4), LEGACY_TAG_SET]
    for where in STORED_WHERE:
        rule = _label(n, where)
        base = presets.expand_label(rule, CTX, KEY)
        # a matched rule with the field ticked carries the field's key
        keyed = {**rule, "fieldKey": KEY} if "field" in where else rule
        assert presets.match_label(base, tag_sets, KEY) == keyed
        assert presets.expand_label(keyed, CTX, KEY) == base  # the key never changes it
    # without a known label field only the type + title shape is recognised
    assert presets.match_label(presets.expand_label(_label(n, STORED_WHERE[1]), CTX), tag_sets,
                               None) == _label(n, STORED_WHERE[1])
    assert presets.match_label(presets.expand_label(_label(n, STORED_WHERE[0]), CTX, KEY),
                               tag_sets, None) is None
    sub = presets.submittal_increment_base_filter(n, LEGACY_TAG_SET)
    assert presets.match_label(sub, tag_sets, KEY, "submittal") == _label(n, ("title",))
    assert presets.match_label(sub, tag_sets, KEY) is None  # an RFI view never matches it


def test_match_label_other_tag_set():
    phase = _ts("Phase", 1, 4)
    base = presets.increment_base_filter(2, None, phase)
    assert presets.match_label(base, [LEGACY_TAG_SET, phase], KEY) == _label(
        2, STORED_WHERE[1], "phase")


def _edits(base: dict):
    """Every one-condition edit of a stored rule: one leaf's label, value, match or field
    changed, or one leaf removed."""
    paths = []

    def walk(node, path):
        for k in ("all", "any", "none"):
            if k in node:
                for i, child in enumerate(node[k]):
                    walk(child, path + [k, i])
                return
        paths.append(path)

    for half in ("include", "review"):
        walk(base[half]["root"], [half, "root"])
    for path in paths:
        for change in ("label", "value", "match", "field", "drop"):
            edited = copy.deepcopy(base)
            parent = edited
            for step in path[:-1]:
                parent = parent[step]
            leaf = parent[path[-1]]
            if change == "drop":
                del parent[path[-1]]
            elif change == "label":
                leaf["label"] = (leaf.get("label") or "") + " (edited)"
            elif change == "value":
                if "values" not in leaf:
                    continue
                leaf["values"] = [leaf["values"][0] % 6 + 1]
            elif change == "match":
                leaf["match"] = "clean" if leaf["match"] != "clean" else "any"
            else:
                leaf["field"] = "title" if leaf["field"] != "title" else "question"
            yield edited


@pytest.mark.parametrize("where", STORED_WHERE, ids="+".join)
def test_match_label_one_condition_edit_never_matches(where):
    base = presets.expand_label(_label(3, where), CTX, KEY)
    count = 0
    for edited in _edits(base):
        count += 1
        assert presets.match_label(edited, [LEGACY_TAG_SET], KEY) is None
    assert count > 100


def test_match_label_refuses_other_shapes():
    assert presets.match_label(None, [LEGACY_TAG_SET], KEY) is None
    assert presets.match_label(_label(3, STORED_WHERE[0]), [LEGACY_TAG_SET], KEY) is None
    base = presets.increment_base_filter(3, KEY, LEGACY_TAG_SET)
    assert presets.match_label({**base, "extra": 1}, [LEGACY_TAG_SET], KEY) is None
    # another field key: not the setup-built rule of this project
    assert presets.match_label(base, [LEGACY_TAG_SET], "other-key") is None
    # the tag set changed since (a typo added): the stored JSON no longer equals the build
    changed = {**LEGACY_TAG_SET, "misspellings": [*LEGACY_TAG_SET["misspellings"], "INV"]}
    assert presets.match_label(base, [changed], KEY) == {**_label(3, STORED_WHERE[0]),
                                                         "fieldKey": KEY}
    narrowed = {**LEGACY_TAG_SET, "values": {"from": 1, "to": 5}}
    assert presets.match_label(base, [narrowed], KEY) is None
    assert presets.match_label(base, [{"id": "inc"}], KEY) is None  # broken tag set: skipped


# ---------------------------------------------------------------- shape

def test_label_rule_json_round_trip():
    for where in ALL_WHERE:
        rule = _label(4, where)
        assert presets.LabelRule.from_json(rule).to_json() == rule
        assert presets.is_label_rule(rule)
    assert not presets.is_label_rule(presets.increment_base_filter(3, KEY, LEGACY_TAG_SET))
    assert not presets.is_label_rule(None)


@pytest.mark.parametrize("bad", [
    None, [], "label", {},
    {"preset": "label", "v": 1, "tagSet": "inc", "value": 3},                    # no where
    {**_label(3, ("title",)), "extra": 1},
    {**_label(3, ("title",)), "preset": "other"},
    {**_label(3, ("title",)), "v": 2},
    {**_label(3, ("title",)), "v": True},
    {**_label(3, ("title",)), "tagSet": ""},
    {**_label(3, ("title",)), "tagSet": 3},
    {**_label(3, ("title",)), "value": "3"},
    {**_label(3, ("title",)), "value": True},
    {**_label(3, ("title",)), "value": 0},
    {**_label(3, ("title",)), "value": 2.5},
    {**_label(3, ("title",)), "where": []},
    {**_label(3, ("title",)), "where": "title"},
    {**_label(3, ("title",)), "where": ["question"]},
    {**_label(3, ("title",)), "where": ["title", "title"]},
    {**_label(3, ("title",)), "where": ["title", "field"]},                       # order
], ids=repr)
def test_label_rule_invalid_shape_refused(bad):
    with pytest.raises(presets.LabelRuleError) as e:
        presets.LabelRule.from_json(bad)
    assert e.value.code == "invalid_label_rule" and e.value.status == 400
    with pytest.raises(presets.LabelRuleError):
        presets.compile_label(bad, CTX, KEY)


@pytest.mark.parametrize("rule, code", [
    (_label(3, ("title",), tag="gone"), "unknown_tag_set"),
    (_label(7, ("title",)), "label_out_of_range"),
])
def test_label_rule_checked_against_the_project(rule, code):
    for call in (lambda: presets.compile_label(rule, CTX, KEY),
                 lambda: presets.expand_label(rule, CTX, KEY),
                 lambda: presets.evaluate_label(rule, rfi(), CTX, KEY)):
        with pytest.raises(presets.LabelRuleError) as e:
            call()
        assert e.value.code == code and e.value.status == 400


def test_expand_label_needs_the_field_key_when_ticked():
    with pytest.raises(presets.LabelRuleError) as e:
        presets.expand_label(_label(3, STORED_WHERE[0]), CTX, None)
    assert e.value.code == "label_field_missing"
    # evaluation reads an unknown field as empty (as the engine does), never an error
    got = presets.evaluate_label(_label(3, STORED_WHERE[0]), rfi(None, 3, "INC 3 - Slab"), CTX)
    assert got.bucket == "include"


# ---------------------------------------------------------------- new tick sets
# PENDING_USER_SIGNOFF: worked examples for the tick sets no stored view uses yet (title only,
# field only, field + title), following the definition in presets.py (fixed priority field >
# type > title, Q-C; question-only mentions built in, Q-D). They pin what the code does today;
# the user signs them off with the guide's worked examples (plan task 1 / task 11) before the
# form offers these tick sets. A changed answer = edit the expected bucket here (and the code).
_T4 = TYPE_BY_INC[4]
PENDING_USER_SIGNOFF = [
    # (name, where, data, {n: expected bucket}; values not listed: not in the view)
    ("title only: a clean tag", ("title",),
     rfi(None, None, "INC 3 - Slab"), {3: "include"}),
    ("title only: a misspelled tag still lists it", ("title",),
     rfi(None, None, "NC3 - Slab"), {3: "include"}),
    ("title only: two labels list it in both", ("title",),
     rfi(None, None, "INC 2/3 - Shared"), {2: "include", 3: "include"}),
    ("title only: type and field are not read", ("title",),
     rfi(_T4, [5], "INC 3 - Slab"), {3: "include"}),
    ("title only: a question-only mention goes to Needs review", ("title",),
     rfi(None, None, "INC 3 - Slab", "See INC 4."), {3: "include", 4: "review"}),
    ("title only: no title label, question mention", ("title",),
     rfi(None, None, "Slab edge", "See INC 4."), {4: "review"}),
    ("field only: the field lists it, the title is not read", ("field",),
     rfi(None, [3, 4], "INC 5 - Slab"), {3: "include", 4: "include"}),
    ("field only: an empty field lists nothing", ("field",),
     rfi(_T4, None, "INC 3 - Slab"), {}),
    ("field only: a question-only mention goes to Needs review", ("field",),
     rfi(None, 3, "Slab", "See INC 4."), {3: "include", 4: "review"}),
    ("field + title: they agree", ("field", "title"),
     rfi(None, 3, "INC 3 - Slab"), {3: "include"}),
    ("field + title: title is one of the field's labels", ("field", "title"),
     rfi(None, [3, 4], "INC 3 - Slab"), {3: "include", 4: "include"}),
    ("field + title: they disagree", ("field", "title"),
     rfi(None, [4, 5], "INC 3 - Slab"), {3: "review", 4: "review", 5: "review"}),
    ("field + title: empty field, the title decides (type not read)", ("field", "title"),
     rfi(_T4, None, "INC 3 - Slab"), {3: "include"}),
    ("field + title: agreement settles a question mention", ("field", "title"),
     rfi(None, 3, "INC 3 - Slab", "See INC 4."), {3: "include"}),
    ("field + title: a misspelled title agrees but doesn't settle the question",
     ("field", "title"),
     rfi(None, 3, "NC3 - Slab", "See INC 4."), {3: "include", 4: "review"}),
]


@pytest.mark.parametrize("name, where, data, expected", PENDING_USER_SIGNOFF,
                         ids=[c[0] for c in PENDING_USER_SIGNOFF])
def test_label_rule_new_tick_sets_pending_signoff(name, where, data, expected):
    for n in INCS:
        assert presets.evaluate_label(_label(n, where), data, CTX, KEY).bucket \
            == expected.get(n), (name, n)
