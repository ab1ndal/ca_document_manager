"""Label presets wired through every reader of a stored `base_filter` (plan
docs/superpowers/plans/2026-12-08-edit-views-simplify.md, task 2): `engine.compile_base`
accepts a label rule, the readers go through it or the `presets.base_*` helpers, and the
expansion runs beside it as a shadow that only logs (`label_rule_mismatch`) on a difference."""
from __future__ import annotations

import logging
import pathlib
import re

import pytest

from backend.app_conditions import _has_review, _summary, _view_conditions
from backend.conditions import engine, presets
from backend.conditions.engine import CompiledBase, CompiledLabelBase, compile_base
from backend.conditions.model import CompileError
from tests import fixtures as fx
from tests.test_app_conditions import (BASE, EMPTY, P, PM_AUTH,  # noqa: F401
                                       _name_increment_field, _rows, cenv, env, listed)
from tests.test_conditions_presets import (CTX, KEY, MATRIX, SUB_MATRIX, _label, _sub_ctx)

ROOT = pathlib.Path(__file__).resolve().parents[1]
FULL = ("field", "type", "title")


@pytest.fixture(autouse=True)
def _fresh_shadow():
    engine._shadow_reset()
    yield
    engine._shadow_reset()


def _mismatches(caplog) -> list:
    return [r for r in caplog.records if "label_rule_mismatch" in r.getMessage()]


# ---------------------------------------------------------------- compile_base


@pytest.mark.parametrize("where", [FULL, ("type", "title")])
@pytest.mark.parametrize("n", [1, 3, 6])
def test_compile_base_accepts_a_label_rule(n, where, caplog):
    got = compile_base(_label(n, where), CTX, view_id="v-inc")
    assert isinstance(got, CompiledLabelBase) and got.shadow is not None
    key = KEY if "field" in where else None
    expanded = compile_base(presets.expand_label(_label(n, where), CTX, key), CTX)
    assert isinstance(expanded, CompiledBase)
    with caplog.at_level(logging.WARNING, logger="backend.conditions.engine"):
        for data in MATRIX:
            assert got.bucket(data) == expanded.bucket(data)
            assert got.signature(data) == expanded.signature(data)
            where_ = got.bucket(data)
            if where_ is not None:  # explanations read as the expanded rule's
                half = got.include if where_ == "include" else got.review
                ref = expanded.include if where_ == "include" else expanded.review
                assert half.explain(data) == ref.explain(data)
    assert _mismatches(caplog) == []  # the shadow logs only on a difference


def test_compile_base_label_rule_for_submittals(caplog):
    ctx = _sub_ctx()
    got = compile_base(_label(3, ["title"]), ctx)
    assert isinstance(got, CompiledLabelBase)
    expanded = compile_base(presets.expand_label(_label(3, ["title"]), ctx), ctx)
    with caplog.at_level(logging.WARNING, logger="backend.conditions.engine"):
        for data in SUB_MATRIX:
            assert (got.bucket(data), got.signature(data)) == (
                expanded.bucket(data), expanded.signature(data))
    assert _mismatches(caplog) == []


@pytest.mark.parametrize("rule", [
    {**_label(3, FULL), "value": 9},           # outside the tag set's range
    {**_label(3, FULL), "tagSet": "gone"},     # unknown tag set
    {**_label(3, FULL), "where": []},          # bad shape
    {"preset": "label"},                       # bad shape
])
def test_compile_base_refuses_an_unusable_label_rule(rule):
    assert isinstance(compile_base(rule, CTX), CompileError)


def test_compile_base_raw_rules_unchanged():
    raw = presets.increment_base_filter(3, KEY, fx.LEGACY_TAG_SET)
    assert isinstance(compile_base(raw, CTX), CompiledBase)
    assert isinstance(compile_base({"include": raw["include"], "x": 1}, CTX), CompileError)


def test_shadow_logs_on_a_difference_rate_limited_ids_only(caplog):
    got = compile_base(_label(3, FULL), CTX, view_id="v-inc-3")
    # a shadow that disagrees (INC 4's expansion) stands in for a broken native evaluator
    got.shadow = compile_base(presets.increment_base_filter(4, KEY, fx.LEGACY_TAG_SET), CTX)
    differing = [d for d in MATRIX if got.native.bucket(d) != got.shadow.bucket(d)]
    assert len(differing) > engine.SHADOW_LOG_PER_WINDOW
    with caplog.at_level(logging.WARNING, logger="backend.conditions.engine"):
        results = [got.bucket(d) for d in differing]
    assert results == [got.native.bucket(d) for d in differing]  # results never change
    lines = _mismatches(caplog)
    assert len(lines) == engine.SHADOW_LOG_PER_WINDOW  # rate-limited per view
    rec = lines[0]
    assert rec.levelno == logging.WARNING
    assert rec.data["view"] == "v-inc-3" and rec.data["what"] == "bucket"
    assert rec.data["item"] == differing[0].get("id")
    assert set(rec.data) == {"event", "view", "item", "what", "native", "expanded"}
    assert differing[0]["title"] not in rec.getMessage()  # ids only, never RFI text


def test_label_rule_without_expansion_still_evaluates(monkeypatch):
    """No expansion (too wide, or the label field ticked but not found): the native evaluator
    alone, no explanations, never an error."""
    def no_expansion(*_a, **_k):
        raise presets.LabelRuleError("too_many_labels", "too wide")
    real = compile_base(_label(3, ("type", "title")), CTX)
    monkeypatch.setattr(presets, "expand_label", no_expansion)
    stub = compile_base(_label(3, ("type", "title")), CTX)
    assert isinstance(stub, CompiledLabelBase) and stub.shadow is None
    for data in MATRIX[:200]:
        assert stub.bucket(data) == real.bucket(data)
        assert stub.signature(data) == real.signature(data)
        assert stub.include.explain(data) == {} and stub.review.explain(data) == {}


def test_label_field_ticked_but_not_found_is_an_error():
    """Never drop the field tick silently: the view's rule is not applied (with its warning)."""
    from backend.catalog import build_catalog
    no_field = build_catalog("p1", "rfi", {"version": 1, "fields": [], "options": []},
                             fx.GRID_RFI_TYPES)
    ctx = CTX.__class__(catalog=no_field, tag_sets=CTX.tag_sets, connection_user_id=None, people_names={},
                        now_pt=CTX.now_pt)
    got = compile_base(_label(3, FULL), ctx)
    assert got == CompileError(("Label field not found",))
    assert isinstance(compile_base(_label(3, ("type", "title")), CTX), CompiledLabelBase)


def test_label_rule_keeps_its_stored_field_key(monkeypatch):
    """Codex review: a preset stores the label field's key; a renamed (or second) "Increment"
    field never changes what it means, as raw rules keep their stored key."""
    from types import SimpleNamespace

    import backend.named_fields as nf
    ref = compile_base(_label(3, FULL), CTX)
    # the field renamed: no field is found by the name "Increment" any more
    monkeypatch.setattr(nf, "increment_field", lambda _catalog: SimpleNamespace(key=None))
    assert compile_base(_label(3, FULL), CTX) == CompileError(("Label field not found",))
    got = compile_base({**_label(3, FULL), "fieldKey": KEY}, CTX)
    assert isinstance(got, CompiledLabelBase)
    for data in MATRIX:
        assert got.bucket(data) == ref.bucket(data)
        assert got.signature(data) == ref.signature(data)


def test_label_rule_field_key_shape():
    rule = presets.LabelRule.from_json({**_label(3, FULL), "fieldKey": KEY})
    assert rule.field_key == KEY and rule.to_json() == {**_label(3, FULL), "fieldKey": KEY}
    assert presets.LabelRule.from_json(_label(3, FULL)).to_json() == _label(3, FULL)
    # the field unticked: its key is dropped
    assert "fieldKey" not in presets.LabelRule.from_json(
        {**_label(3, ("type", "title")), "fieldKey": KEY}).to_json()
    for bad in ("", 3, None):
        with pytest.raises(presets.LabelRuleError):
            presets.LabelRule.from_json({**_label(3, FULL), "fieldKey": bad})
    with pytest.raises(presets.LabelRuleError):
        presets.LabelRule.from_json({**_label(3, FULL), "other": 1})


# ---------------------------------------------------------------- readers


def test_has_review():
    assert _has_review({"base_filter": _label(3, FULL)}) is True
    assert _has_review({"base_filter": None}) is False
    assert _has_review({}) is False
    raw = presets.increment_base_filter(3, KEY, fx.LEGACY_TAG_SET)
    assert _has_review({"base_filter": raw}) is True
    assert _has_review({"base_filter": {"include": raw["include"], "review": None}}) is False


def test_base_helpers():
    raw = presets.increment_base_filter(3, KEY, fx.LEGACY_TAG_SET)
    assert presets.base_conditions(raw) == [raw["include"], raw["review"]]
    assert presets.base_conditions(_label(3, FULL)) == []
    assert presets.base_conditions(None) == []
    assert presets.base_tag_set_ids(_label(3, FULL)) == {"inc"}
    assert presets.base_tag_set_ids(raw) == set()
    assert _view_conditions({"filter": EMPTY, "base_filter": _label(3, FULL)}) == [EMPTY]


def test_summary_of_a_label_rule():
    assert _summary(_label(3, ("type", "title")), CTX) == (
        "RFIs labelled INC 3 in the type or the title. RFIs where these disagree, or that "
        "mention INC 3 only in the question, go to Needs review.")
    assert _summary(_label(3, ("title",)), CTX) == (
        "RFIs labelled INC 3 in the title. RFIs that mention INC 3 only in the question go to "
        "Needs review.")
    full = _summary(_label(3, FULL), CTX)
    assert full.startswith("RFIs labelled INC 3 in ") and "(the label field), the type or the " \
        "title." in full
    assert KEY not in full  # names only, never ids
    assert _summary(_label(3, ["title"]), _sub_ctx()).startswith(
        "Submittals labelled INC 3 in the title.")
    assert _summary({**_label(3, FULL), "value": 9}, CTX) == ""  # never breaks the list


def test_tag_sets_in_use_counts_a_label_rule(cenv):  # noqa: F811 (fixture)
    """A tag set a label view names is in use (so it can't be deleted from under the view)."""
    from backend.conditions import project as cp
    _name_increment_field(cenv)
    for v in cenv.store.list_views(P, "rfi", None):
        rule = presets.match_label(v["base_filter"], [fx.LEGACY_TAG_SET], KEY)
        if rule is not None:
            _put_base(cenv, v["id"], rule)
    assert all(presets.is_label_rule(v["base_filter"])
               for v in cenv.store.list_views(P, "rfi", None) if v["base_filter"])
    assert "inc" in cp.tag_sets_in_use(cenv.store, P)


def _put_base(e, vid, base):
    view = next(v for v in listed(e, PM_AUTH)["views"] if v["id"] == vid)
    r = e.http.put(f"{BASE}/views/{vid}", headers=PM_AUTH,
                     json={"baseFilter": base, "version": view["version"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_view_rows_identical_with_a_label_rule(cenv, caplog):  # noqa: F811 (fixture)
    """A stored INC 3 view switched to its label rule lists the same rows, buckets, meta
    (explanations, signatures) and decisions state; the shadow stays quiet."""
    _name_increment_field(cenv)
    vid = next(v["id"] for v in cenv.store.list_views(P, "rfi", None) if v["name"] == "INC 3")
    stored = cenv.store.get_view_def(P, vid)["base_filter"]
    rule = presets.match_label(stored, [fx.LEGACY_TAG_SET], KEY)
    assert rule is not None
    before = _rows(cenv, vid)
    with caplog.at_level(logging.WARNING, logger="backend.conditions.engine"):
        _put_base(cenv, vid, rule)
        after = _rows(cenv, vid)
    assert cenv.store.get_view_def(P, vid)["base_filter"] == rule

    def strip(out):
        return {b: out[b] for b in ("items", "review", "rejected")}
    for b in ("items", "review", "rejected"):
        for x, y in zip(before[b], after[b]):
            diff = {k: (x.get(k), y.get(k)) for k in set(x) | set(y) if x.get(k) != y.get(k)}
            assert not diff, diff
    assert strip(after) == strip(before)
    assert after.get("hasReview", True) is True
    assert view_has_review(cenv, vid)
    assert _mismatches(caplog) == []


def view_has_review(e, vid) -> bool:
    return next(v for v in listed(e, PM_AUTH)["views"] if v["id"] == vid)["hasReview"]


# ---------------------------------------------------------------- nothing reads halves directly

ALLOWED = {"backend/conditions/engine.py", "backend/conditions/presets.py"}
_HALF = re.compile(r"""\bbase\w*\s*(\.get\(\s*["'](include|review)["']|\[\s*["'](include|review)["']\s*\])""")


def test_no_module_reads_base_filter_halves_directly():
    """Every reader of a stored base filter goes through `compile_base` or the `presets.base_*`
    helpers: a label preset has no include / review halves (plan risk 1)."""
    offenders = []
    for path in sorted((ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED:
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _HALF.search(line) or re.search(r"base_filter[\"']?\]?\s*\)?\s*\[\s*[\"'](include|review)", line):
                offenders.append(f"{rel}:{i}: {line.strip()}")
    assert offenders == []
