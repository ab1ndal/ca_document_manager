"""Label rules over real views (edit-views plan, Task 3; the user's gate).

`tests/golden/view_presets_rfis.json.gz` holds every stored RFI of the local copy of a live
project, anonymised (`scripts/make_view_presets_fixture.py`: fake ids and words, the label
tags kept; the script refuses an RFI whose label findings change), its six stored INC views
and their shared decisions. Per view and RFI the stored (raw) rule and the label rule
`presets.match_label` finds for it give the same (bucket, signature, decision state); the
submittal increment rule likewise on submittals made of the same texts. The labels found
outside the tag set's range are listed and pinned (plan, risks: "out-of-range labels").
"""
from __future__ import annotations

import gzip
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import pytest

from backend.catalog import build_catalog
from backend.conditions import presets
from backend.conditions.tags import TagSet
from backend.conditions.engine import CompiledBase, CompiledLabelBase, compile_base
from backend.store import ViewDecision
from backend.views import ViewService
from scripts.make_view_presets_fixture import FAKE_FIELD, fixture_context

FIXTURE = Path(__file__).parent / "golden" / "view_presets_rfis.json.gz"
INCS = range(1, 7)



@lru_cache(maxsize=1)
def _doc() -> dict:
    return json.loads(gzip.decompress(FIXTURE.read_bytes()))


@lru_cache(maxsize=1)
def _ctx():
    return fixture_context(_doc())


def _state(d: dict | None, signature: str, matched: bool) -> str | None:
    """The decision state as the views apply it (`ViewService._decision_first`)."""
    if d is None:
        return None
    dec = ViewDecision(rfi_id=d["rfiId"], view_id="v", decision=d["decision"],
                       signature=d["signature"], version=1,
                       decided_at=datetime(2026, 1, 1, tzinfo=timezone.utc), decided_by="x|y")
    return ViewService._decision_first({"reason": ""}, dec, d["signature"] == signature,
                                       matched)


def _results(base, rfis, decisions) -> list:
    out = []
    for r in rfis:
        bucket, sig = base.bucket(r), base.signature(r)
        out.append((r["customIdentifier"], bucket, sig,
                    _state(decisions.get(r["id"]), sig, bucket is not None)))
    return out


def test_fixture_is_real_size_and_clean():
    from backend.submittals_probe import fixture_leaks
    doc = _doc()
    assert len(doc["rfis"]) > 5000
    assert [v["id"] for v in doc["views"]] == [f"inc-{n}" for n in INCS]
    assert fixture_leaks(json.dumps(doc)) == []


@pytest.mark.parametrize("n", INCS)
def test_stored_inc_view_raw_equals_label_rule(n, caplog):
    doc, ctx = _doc(), _ctx()
    view = doc["views"][n - 1]
    rule = presets.match_label(view["baseFilter"], doc["tagSets"], FAKE_FIELD)
    assert rule == {"preset": presets.LABEL_PRESET, "v": presets.LABEL_RULE_VERSION,
                    "tagSet": "inc", "value": n, "where": ["field", "type", "title"],
                    "fieldKey": FAKE_FIELD}  # the label field's key, kept with the rule
    raw = compile_base(view["baseFilter"], ctx)
    assert isinstance(raw, CompiledBase)
    label = compile_base(rule, ctx, view_id=view["id"])
    assert isinstance(label, CompiledLabelBase)
    assert presets.expand_label(rule, ctx, FAKE_FIELD) == view["baseFilter"]
    decisions = {d["rfiId"]: d for d in view["decisions"]}
    with caplog.at_level(logging.WARNING):
        want = _results(raw, doc["rfis"], decisions)
        got = _results(label, doc["rfis"], decisions)
    diffs = [(a, b) for a, b in zip(want, got) if a != b]
    assert diffs == [], diffs[:5]
    assert "label_rule_mismatch" not in caplog.text
    # the data reaches every bucket of the view: the gate compares something
    buckets = Counter(b for _id, b, _s, _st in want)
    assert buckets["include"] > 0 and None in buckets


@lru_cache(maxsize=1)
def _submittals() -> list[dict]:
    """Submittals made of the fixture's texts: title, question as description, type name as
    spec title (the submittal rule's three places)."""
    doc = _doc()
    return [{"id": r["id"], "customIdentifier": r["customIdentifier"], "title": r["title"],
             "description": r["question"], "specTitle": doc["types"].get(r["rfiTypeId"] or ""),
             "state": "in_review"} for r in doc["rfis"]]


def _sub_ctx():
    ctx = _ctx()
    lookups = {"specs": {}, "packages": {}, "types": {}, "responses": {}}
    return ctx.__class__(catalog=build_catalog("p1", "submittal", {}, {},
                                               submittal_lookups=lookups),
                         tag_sets=ctx.tag_sets, connection_user_id=None, people_names={},
                         now_pt=ctx.now_pt, kind="submittal")


@pytest.mark.parametrize("n", INCS)
def test_submittal_view_raw_equals_label_rule(n, caplog):
    doc, ctx = _doc(), _sub_ctx()
    ts = doc["tagSets"][0]
    raw_json = presets.submittal_increment_base_filter(n, ts)
    rule = presets.match_label(raw_json, doc["tagSets"], None, kind="submittal")
    assert rule is not None and rule["where"] == ["title"]
    raw = compile_base(raw_json, ctx)
    label = compile_base(rule, ctx, view_id=f"sub-inc-{n}")
    with caplog.at_level(logging.WARNING):
        want = _results(raw, _submittals(), {})
        got = _results(label, _submittals(), {})
    diffs = [(a, b) for a, b in zip(want, got) if a != b]
    assert diffs == [], diffs[:5]
    assert "label_rule_mismatch" not in caplog.text
    assert any(b == "include" for _i, b, _s, _st in want)


def _out_of_range() -> dict[str, dict[int, int]]:
    """Per place, label value -> RFIs naming it, for values outside the tag set's range."""
    doc, ctx = _doc(), _ctx()
    ts = ctx.tag_sets["inc"]
    wide = TagSet.from_json({**ts.to_json(), "values": {"from": 1, "to": 999}})
    ctx = ctx.__class__(catalog=ctx.catalog, tag_sets={"inc": wide},
                        connection_user_id=ctx.connection_user_id, people_names={},
                        now_pt=ctx.now_pt)  # the parser reads every value, not only 1-6
    rule = presets.LabelRule("inc", 1, presets.LABEL_PLACES)
    compiled = presets.compile_label(rule, ctx, FAKE_FIELD)
    places = [*presets.LABEL_PLACES, "question"]
    out: dict[str, Counter] = {p: Counter() for p in places}
    for r in doc["rfis"]:
        for place, findings in zip(places, compiled._found(r)):
            for v in {v for f in findings for v in f.values}:
                if not ts.values_from <= v <= ts.values_to:
                    out[place][v] += 1
    return {p: dict(sorted(c.items())) for p, c in out.items() if c}


def test_labels_outside_the_tag_set_range_are_listed():
    """The listing the plan asks for (risks: "out-of-range labels"), read with the range
    widened to 1-999 so the parser reports every value. Not empty, explained:
    - INC 8 is a real label of the project (an Increment field option, an RFI type, titles)
      while its `inc` tag set is 1-6: no INC 8 view exists, and the INC 1-6 views agree RFI by
      RFI with raw and label rules above (an RFI naming INC 8 and INC 3 is judged the same).
      Widening the tag set is a settings change for Task 3b's preview, not this migration.
    - 7 and 9-56 in titles / questions are wide ranges ("INC 1-13"-like) and sheet-like
      numbers that only a range past 6 reads; with the stored 1-6 set they are clipped.
    Pinned so new ones are seen."""
    got = _out_of_range()
    assert got["field"] == {8: 56} and got["type"] == {8: 26}, got
    assert got["title"][8] == 35 and got["question"][8] == 8, got
    assert set(got) == {"field", "type", "title", "question"}
    assert set(got["title"]) == {*range(7, 57)}
    assert set(got["question"]) == {*range(7, 23)}
