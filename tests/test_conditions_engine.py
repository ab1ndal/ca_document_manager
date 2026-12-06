"""Condition engine: compile, operator semantics, explain, signatures, base-filter bucketing,
the sync search hint and (opt-in) the benchmark."""
from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend import conditions
from backend.catalog import build_catalog
from backend.conditions import CompileError, ConditionContext
from backend.conditions.engine import (SIGNATURE_VERSION, Compiled, CompiledBase, compile,
                                       compile_base, search_hint)
from backend.conditions.tags import TagSet

PT = ZoneInfo("America/Los_Angeles")
INC_ATTR = "a0000000-0000-0000-0000-000000000001"
NOTES_ATTR = "a0000000-0000-0000-0000-000000000002"
OPT_INC3 = "b0000000-0000-0000-0000-000000000003"
OPT_INC4 = "b0000000-0000-0000-0000-000000000004"
OPT_UNNAMED = "b0000000-0000-0000-0000-000000000009"
TYPE_INC3 = "t3"
TYPE_DESIGN = "t7"
TYPE_TYPO = "t9"
CONN = "CONN-USER"


def _field(key, name, kind):
    return {"field_key": key, "origin": "custom", "name_manual": name, "value_kind": kind,
            "hidden": False}


def _option(key, oid, name):
    return {"field_key": key, "option_id": oid, "name_manual": name, "hidden": False}


CATALOG = build_catalog("p1", "rfi", {"version": 1, "fields": [
    _field(INC_ATTR, "Increment", "options"),
    _field(NOTES_ATTR, "Notes", "text"),
], "options": [_option(INC_ATTR, OPT_INC3, "INC 3"), _option(INC_ATTR, OPT_INC4, "INC 4"),
               _option(INC_ATTR, OPT_UNNAMED, None)]},
    {TYPE_INC3: "INC 3 Coordination", TYPE_DESIGN: "Design", TYPE_TYPO: "NC3 Coordination"})

INC = TagSet.from_json({
    "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
    "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]})

NOW = datetime(2026, 12, 1, 9, tzinfo=PT)
TODAY = date(2026, 12, 1)


def ctx(connection=CONN, now=NOW):
    return ConditionContext(catalog=CATALOG, tag_sets={"inc": INC}, connection_user_id=connection,
                            people_names={}, now_pt=now)


CTX = ctx()


def cond(root):
    return {"v": 1, "kind": "rfi", "root": root}


def leaf(field, op, **kw):
    return {"field": field, "op": op, **kw}


def one(field, op, **kw):
    return cond({"all": [leaf(field, op, **kw)]})


def compiled(c, context=CTX) -> Compiled:
    out = compile(c, context)
    assert isinstance(out, Compiled), out
    return out


def m(c, data, context=CTX) -> bool:
    return compiled(c, context).matches(data)


def test_exported_from_package():
    assert conditions.compile is compile
    assert SIGNATURE_VERSION == 1


# ---------------------------------------------------------------- operators

def test_status_in():
    c = one("status", "in", values=["open", "openRev1"])
    assert m(c, {"status": "open"})
    assert m(c, {"status": "openRev1"})
    assert not m(c, {"status": "closed"})
    assert not m(c, {})


def test_options_in_by_id_and_label_text():
    c = one(INC_ATTR, "in", values=[OPT_INC3])
    attr = lambda v: {"customAttributes": [{"id": INC_ATTR, "values": [v]}]}  # noqa: E731
    assert m(c, attr(OPT_INC3))
    # Review Focus 2: label text equal to the option's folded name matches.
    assert m(c, attr("  inc   3 "))
    assert not m(c, attr(OPT_INC4))
    assert not m(c, attr("INC 4"))
    assert not m(c, {})
    # An unnamed option matches by id only.
    u = one(INC_ATTR, "in", values=[OPT_UNNAMED])
    assert m(u, attr(OPT_UNNAMED))
    assert not m(u, attr("Unnamed option"))
    # rfiTypeId uses the catalog's type options.
    t = one("rfiTypeId", "in", values=[TYPE_DESIGN])
    assert m(t, {"rfiTypeId": TYPE_DESIGN})
    assert m(t, {"rfiTypeId": "design"})
    assert not m(t, {"rfiTypeId": TYPE_INC3})


def test_location_in_by_id():
    c = one("locations", "in", values=["L1"])
    assert m(c, {"locations": ["L1", "L2"]})
    assert m(c, {"locations": [{"id": "L1", "name": "Level 1"}]})
    assert not m(c, {"locations": ["L2"]})
    assert not m(c, {})


def test_has_value_is_empty():
    has = one(INC_ATTR, "has_value")
    empty = one(INC_ATTR, "is_empty")
    with_value = {"customAttributes": [{"id": INC_ATTR, "values": [OPT_INC3]}]}
    blank = {"customAttributes": [{"id": INC_ATTR, "values": [""]}]}
    assert m(has, with_value) and not m(empty, with_value)
    assert not m(has, blank) and m(empty, blank)
    assert not m(has, {}) and m(empty, {})
    assert m(one("locations", "is_empty"), {"locations": []})


def test_people_in_ref_connection_and_person():
    conn = one("assignedTo", "in", values=[{"ref": "connection"}])
    pat = one("assignedTo", "in", values=[{"person": "PAT"}])
    assert m(conn, {"assignedTo": [{"id": "X", "oxygenId": CONN}]})
    assert m(conn, {"assignedTo": [CONN]})
    assert not m(conn, {"assignedTo": [{"id": "PAT"}]})
    assert m(pat, {"assignedTo": [{"id": "X"}, {"autodeskId": "PAT"}]})
    assert m(one("managerId", "in", values=[{"person": "PAT"}]), {"managerId": "PAT"})
    # No connection: the ref matches nothing.
    assert not m(conn, {"assignedTo": [{"id": "CONN-USER"}]}, ctx(connection=None))
    assert not m(conn, {})
    assert m(one("assignedTo", "is_empty"), {"assignedTo": []})
    assert not m(one("assignedTo", "is_empty"), {"assignedTo": [{"id": "X"}]})


def _iso(d: date) -> str:
    """A datetime instant at noon PT on `d`, stored as UTC."""
    return datetime(d.year, d.month, d.day, 12, tzinfo=PT).astimezone(ZoneInfo("UTC")) \
        .strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.parametrize("op, n, offsets", [
    # offsets from today (days) -> expected
    ("within_next_days", 3, {-1: False, 0: True, 3: True, 4: False}),
    ("within_last_days", 3, {-4: False, -3: True, 0: True, 1: False}),
    ("more_than_days_ago", 3, {-4: True, -3: False, 0: False, 1: False}),
])
def test_date_ops_pt_boundaries(op, n, offsets):
    c = one("answeredAt", op, value=n)
    for off, expected in offsets.items():
        assert m(c, {"answeredAt": _iso(TODAY + timedelta(days=off))}) is expected, (op, off)
    assert not m(c, {})
    assert m(one("answeredAt", "is_empty"), {})
    assert not m(one("answeredAt", "is_empty"), {"answeredAt": _iso(TODAY)})


def test_date_ops_use_pt_calendar_day():
    # 2026-12-01T07:59Z is Nov 30 in PT: "within the last 0 days" (today only) is false.
    c = one("answeredAt", "within_last_days", value=0)
    assert not m(c, {"answeredAt": "2026-12-01T07:59:00Z"})
    assert m(c, {"answeredAt": "2026-12-01T08:00:00Z"})


def test_before_after_exclusive():
    before = one("answeredAt", "before", value="2026-11-20")
    after = one("answeredAt", "after", value="2026-11-20")
    for d, b, a in [(date(2026, 11, 19), True, False), (date(2026, 11, 20), False, False),
                    (date(2026, 11, 21), False, True)]:
        assert m(before, {"answeredAt": _iso(d)}) is b
        assert m(after, {"answeredAt": _iso(d)}) is a
    assert not m(before, {}) and not m(after, {})


def test_date_only_field_reads_stored_day():
    # dueDate is date-only, stored as midnight UTC: the stored day, never shifted to PT.
    c = one("dueDate", "within_last_days", value=0)
    assert m(c, {"dueDate": "2026-12-01T00:00:00.000Z"})
    assert not m(c, {"dueDate": "2026-12-02T00:00:00.000Z"})


def test_received_by_nya_injected():
    c = one("receivedByNyaAt", "within_last_days", value=1)
    assert m(c, {"receivedByNyaAt": _iso(TODAY)})
    assert not m(c, {})


def test_overdue_excludes_closed_void_rejected():
    c = one("dueDate", "overdue")
    past = "2026-11-30T00:00:00.000Z"
    assert m(c, {"dueDate": past, "status": "open"})
    assert m(c, {"dueDate": past, "status": "answered"})
    assert not m(c, {"dueDate": past, "status": "closed"})
    assert not m(c, {"dueDate": past, "status": "void"})
    assert not m(c, {"dueDate": past, "status": "rejected"})  # an ended RFI is never overdue
    assert not m(c, {"dueDate": "2026-12-01T00:00:00.000Z", "status": "open"})
    assert not m(c, {"status": "open"})


def test_days_open():
    more = one("daysOpen", "more_than", value=10)
    most = one("daysOpen", "at_most", value=10)
    created_11 = _iso(TODAY - timedelta(days=11))
    created_10 = _iso(TODAY - timedelta(days=10))
    assert m(more, {"createdAt": created_11, "status": "open"})
    assert not m(more, {"createdAt": created_10, "status": "open"})
    assert m(most, {"createdAt": created_10, "status": "open"})
    closed = {"createdAt": created_11, "status": "closed", "closedAt": _iso(TODAY - timedelta(5))}
    assert m(most, closed) and not m(more, closed)
    assert not m(more, {}) and not m(most, {})


def test_number_field():
    c = one("commentsCount", "more_than", value=2)
    assert m(c, {"commentsCount": 3})
    assert not m(c, {"commentsCount": 2})
    assert not m(c, {})
    assert m(one("commentsCount", "at_most", value=2), {"commentsCount": 0})


def test_contains_normalized_casefold():
    c = one("title", "contains", values=["wall – type", "ZZZ"])
    assert m(c, {"title": "North WALL -   Type A"})
    assert not m(c, {"title": "wall type"})
    assert not m(c, {})
    assert m(one(NOTES_ATTR, "contains", values=["hello"]),
             {"customAttributes": [{"id": NOTES_ATTR, "value": "Say HELLO"}]})


def test_any_text():
    c = one("anyText", "contains", values=["0042"])
    assert m(c, {"title": "x", "question": "y", "customIdentifier": "0042"})
    assert m(one("anyText", "contains", values=["why"]), {"question": "WHY?"})
    assert not m(c, {"title": "0041"})


# ---------------------------------------------------------------- has_tag

def tag(field, match, values=(3,)):
    kw = {"tag": "inc", "match": match}
    if match != "none":
        kw["values"] = list(values)
    return one(field, "has_tag", **kw)


@pytest.mark.parametrize("title, clean, any_, other, none", [
    ("INC 3 wall", True, True, False, False),
    ("NC3 wall", False, True, False, False),
    ("INC 4 wall", False, False, True, False),
    ("NC4 wall", False, False, True, False),
    ("plain wall", False, False, False, True),
    ("INC 3/4", True, True, False, False),
])
def test_has_tag_modes_text(title, clean, any_, other, none):
    data = {"title": title}
    assert m(tag("title", "clean"), data) is clean
    assert m(tag("title", "any"), data) is any_
    assert m(tag("title", "other"), data) is other
    assert m(tag("title", "none"), data) is none


def test_has_tag_dropdown_uses_catalog_labels_clean_only():
    assert m(tag("rfiTypeId", "clean"), {"rfiTypeId": TYPE_INC3})
    # A misspelled label is ignored on dropdowns, even with match "any".
    assert not m(tag("rfiTypeId", "any"), {"rfiTypeId": TYPE_TYPO})
    assert m(tag("rfiTypeId", "none"), {"rfiTypeId": TYPE_TYPO})
    assert m(tag("rfiTypeId", "none"), {"rfiTypeId": TYPE_DESIGN})
    # Custom dropdown by id and by label text.
    attr = lambda v: {"customAttributes": [{"id": INC_ATTR, "value": v}]}  # noqa: E731
    assert m(tag(INC_ATTR, "clean"), attr(OPT_INC3))
    assert m(tag(INC_ATTR, "clean"), attr("inc 3"))
    assert m(tag(INC_ATTR, "other"), attr(OPT_INC4))
    assert m(tag(INC_ATTR, "none"), attr(OPT_UNNAMED))


# ---------------------------------------------------------------- groups

def test_empty_groups():
    assert m(cond({"all": []}), {})
    assert not m(cond({"any": []}), {})
    assert m(cond({"none": []}), {})


def test_none_group():
    c = cond({"none": [leaf("status", "in", values=["closed"]),
                       leaf("status", "in", values=["void"])]})
    assert m(c, {"status": "open"})
    assert not m(c, {"status": "void"})


def test_nested_groups_and_lone_leaf_root():
    c = cond({"all": [leaf("status", "in", values=["open"]),
                      {"any": [leaf("title", "contains", values=["a"]),
                               leaf("title", "contains", values=["b"])]}]})
    assert m(c, {"status": "open", "title": "b"})
    assert not m(c, {"status": "open", "title": "c"})
    assert not m(c, {"status": "closed", "title": "a"})
    assert m(cond(leaf("status", "in", values=["open"])), {"status": "open"})


def test_unknown_field_holds_no_data():
    # a field the catalog doesn't know has no data: only "is empty" and "has no tag" hold
    assert not m(one("nope", "in", values=["x"]), {"nope": "x"})
    assert not m(one("nope", "has_value"), {"nope": "x"})
    assert not m(one("nope", "contains", values=["x"]), {"nope": "x"})
    assert not m(one("nope", "has_tag", tag="inc", match="any", values=[3]), {"nope": "INC 3"})
    assert not m(one("nope", "has_tag", tag="inc", match="other", values=[3]), {"nope": "INC 4"})
    assert m(one("nope", "is_empty"), {})
    assert m(one("nope", "is_empty"), {"nope": "x"})
    assert m(one("nope", "has_tag", tag="inc", match="none"), {})
    assert m(one("nope", "has_tag", tag="inc", match="none"), {"nope": "INC 3"})


def test_compile_errors_returned_not_raised():
    bad = compile(one("status", "contains", values=["x"]), CTX)
    assert isinstance(bad, CompileError) and bad.messages
    assert isinstance(compile({"v": 99, "kind": "rfi", "root": {"all": []}}, CTX), CompileError)
    assert isinstance(compile("junk", CTX), CompileError)
    assert isinstance(compile(one("title", "has_tag", tag="gone", match="none"), CTX),
                      CompileError)


# ---------------------------------------------------------------- explain

def test_explain_matched_by_format():
    c = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="any"),
                      leaf("rfiTypeId", "has_tag", tag="inc", values=[3], match="clean"),
                      leaf("status", "in", values=["open"], label="Open RFI")]})
    k = compiled(c)
    assert k.explain({"title": "INC 3 wall"})["matchedBy"] == "Title"
    assert k.explain({"title": "NC3 wall"})["matchedBy"] == "Title~NC3"
    both = k.explain({"title": "INC 3", "rfiTypeId": TYPE_INC3, "status": "open"})
    assert both["matchedBy"] == "Title, RFI Type"
    assert both["reason"] == ("Title has tag INC 3, incl. misspellings; "
                              "RFI Type has tag INC 3; Open RFI")
    assert k.explain({"title": "plain"}) == {"matchedBy": "", "reason": ""}


def test_explain_skips_leaves_under_none_and_false_groups():
    c = cond({"all": [
        leaf("status", "in", values=["open"]),
        {"none": [leaf("title", "has_tag", tag="inc", values=[4], match="clean")]},
        {"any": [{"all": [leaf("title", "contains", values=["wall"]),
                          leaf("title", "contains", values=["zzz"])]},
                 leaf("title", "has_tag", tag="inc", values=[3], match="clean")]}]})
    out = compiled(c).explain({"status": "open", "title": "INC 3 wall"})
    assert out["matchedBy"] == "Title"
    assert out["reason"] == "Status is any of Open; Title has tag INC 3"


# ---------------------------------------------------------------- reads, time

def test_reads():
    c = cond({"all": [leaf("status", "in", values=["open"]),
                      {"any": [tag("title", "clean")["root"]["all"][0]]}]})
    assert compiled(c).reads == frozenset({"status", "title"})


def test_time_dependent_flags():
    assert not compiled(one("status", "in", values=["open"])).time_dependent
    assert not compiled(tag("title", "clean")).time_dependent
    assert compiled(one("dueDate", "overdue")).time_dependent
    assert compiled(one("answeredAt", "before", value="2026-01-01")).time_dependent
    assert compiled(one("daysOpen", "at_most", value=3)).time_dependent
    assert compiled(one("receivedByNyaAt", "is_empty")).time_dependent


# ---------------------------------------------------------------- signatures

TAG_FILTER = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="any"),
                           leaf("rfiTypeId", "in", values=[TYPE_INC3])]})


def test_signature_ignores_words_outside_tags():
    k = compiled(TAG_FILTER)
    a = k.signature({"title": "INC 3 north wall", "rfiTypeId": TYPE_DESIGN, "question": "a"})
    b = k.signature({"title": "INC 3 south wall", "rfiTypeId": TYPE_DESIGN, "question": "b"})
    assert a == b
    assert len(a) == 16 and int(a, 16) >= 0


def test_signature_changes_with_tag_or_type():
    k = compiled(TAG_FILTER)
    base = k.signature({"title": "INC 3 wall", "rfiTypeId": TYPE_DESIGN})
    assert k.signature({"title": "INC 3/4 wall", "rfiTypeId": TYPE_DESIGN}) != base
    assert k.signature({"title": "NC3 wall", "rfiTypeId": TYPE_DESIGN}) != base
    assert k.signature({"title": "INC 3 wall", "rfiTypeId": TYPE_INC3}) != base


def test_signature_dedupes_has_tag_leaves():
    two = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="clean"),
                        leaf("title", "has_tag", tag="inc", values=[3], match="any")]})
    single = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="any")]})
    data = {"title": "INC 3 wall"}
    assert compiled(two).signature(data) == compiled(single).signature(data)


# ---------------------------------------------------------------- base filters

INCLUDE = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="clean"),
                        leaf(INC_ATTR, "in", values=[OPT_INC3])]})
REVIEW = cond({"any": [leaf("title", "has_tag", tag="inc", values=[3], match="any"),
                       leaf("question", "has_tag", tag="inc", values=[3], match="any")]})


def test_compiled_base_bucket_order():
    b = compile_base({"include": INCLUDE, "review": REVIEW}, CTX)
    assert isinstance(b, CompiledBase)
    assert b.bucket({"title": "INC 3 wall"}) == "include"
    assert b.bucket({"title": "NC3 wall"}) == "review"
    assert b.bucket({"title": "wall", "question": "see INC 3"}) == "review"
    assert b.bucket({"title": "INC 4"}) is None
    only = compile_base({"include": INCLUDE, "review": None}, CTX)
    assert only.review is None
    assert only.bucket({"title": "NC3 wall"}) is None
    assert only.bucket({"title": "INC 3"}) == "include"


def test_compiled_base_signature_covers_review_reads():
    b = compile_base({"include": INCLUDE, "review": REVIEW}, CTX)
    s1 = b.signature({"title": "INC 3", "question": "plain"})
    assert b.signature({"title": "INC 3", "question": "other words"}) == s1
    assert b.signature({"title": "INC 3", "question": "INC 4"}) != s1
    attr = {"customAttributes": [{"id": INC_ATTR, "value": OPT_INC4}]}
    assert b.signature({"title": "INC 3", "question": "plain", **attr}) != s1


def test_compile_base_requires_leaves_and_shape():
    empty = compile_base({"include": cond({"all": []}), "review": None}, CTX)
    assert isinstance(empty, CompileError)
    assert "Add at least one condition" in empty.messages
    empty_review = compile_base({"include": INCLUDE, "review": cond({"any": []})}, CTX)
    assert isinstance(empty_review, CompileError)
    assert isinstance(compile_base({"review": REVIEW}, CTX), CompileError)
    assert isinstance(compile_base("junk", CTX), CompileError)


# ---------------------------------------------------------------- search hint

def test_search_hint_superset_rules():
    scope = cond({"all": [leaf("status", "in", values=["open", "openRev1"]),
                          leaf("assignedTo", "in", values=[{"ref": "connection"},
                                                           {"person": "PAT"}])]})
    assert search_hint(scope, CTX) == {"status": ["open", "openRev1"],
                                       "assignedTo": [CONN, "PAT"]}
    # A lone leaf root.
    assert search_hint(cond(leaf("status", "in", values=["open"])), CTX) == {"status": ["open"]}
    # Connection unresolvable: that leaf is skipped when nothing else resolves.
    conn_only = cond({"all": [leaf("assignedTo", "in", values=[{"ref": "connection"}])]})
    assert search_hint(conn_only, ctx(connection=None)) == {}
    # A status leaf under `any` (or `none`) is not a superset: list everything.
    under_any = cond({"any": [leaf("status", "in", values=["open"]),
                              leaf("title", "contains", values=["x"])]})
    assert search_hint(under_any, CTX) == {}
    assert search_hint(cond({"none": [leaf("status", "in", values=["open"])]}), CTX) == {}
    nested = cond({"all": [{"any": [leaf("status", "in", values=["open"])]}]})
    assert search_hint(nested, CTX) == {}
    # Other leaves are ignored; an unusable condition lists everything.
    other = cond({"all": [leaf("title", "contains", values=["x"]),
                          leaf("status", "in", values=["open"])]})
    assert search_hint(other, CTX) == {"status": ["open"]}
    assert search_hint({"v": 2}, CTX) == {}


# ---------------------------------------------------------------- benchmark

_WORDS = "north south wall slab beam column door roof stair duct pipe level".split()


def _synthetic(n: int, salt: str) -> list[dict]:
    rows = []
    statuses = ["open", "openRev1", "answered", "closed", "void", "draft"]
    for i in range(n):
        w = [_WORDS[(i * k) % len(_WORDS)] for k in (1, 3, 5, 7)]
        inc = i % 9
        title = f"{salt}{i} {' '.join(w)} " + (f"INC {inc}" if inc <= 6 else f"NC{inc - 3}")
        rows.append({
            "id": f"r{i}", "customIdentifier": str(i), "status": statuses[i % len(statuses)],
            "title": title,
            "question": f"{salt}{i} " + " ".join(w * 12) + (" refer INC 2/3" if i % 7 == 0 else ""),
            "assignedTo": [{"id": f"u{i % 40}", "oxygenId": CONN if i % 5 == 0 else f"o{i}"}],
            "rfiTypeId": [TYPE_INC3, TYPE_DESIGN, TYPE_TYPO][i % 3],
            "createdAt": "2026-06-01T17:00:00Z", "dueDate": "2026-11-15T00:00:00.000Z",
            "customAttributes": [{"id": INC_ATTR, "values": [[OPT_INC3, OPT_INC4][i % 2]]},
                                 {"id": NOTES_ATTR, "value": f"note {i}"}],
        })
    return rows


def _ucsf_base(n: int) -> dict:
    tags = lambda field, match: leaf(field, "has_tag", tag="inc", values=[n], match=match)  # noqa: E731
    return {
        "include": cond({"any": [tags("rfiTypeId", "clean"), tags(INC_ATTR, "clean"),
                                 tags("title", "clean")]}),
        "review": cond({"any": [tags("title", "any"), tags("question", "any")]}),
    }


def _ms(fn) -> float:
    t = time.perf_counter()
    fn()
    return (time.perf_counter() - t) * 1000


@pytest.mark.skipif(os.environ.get("CONDITIONS_BENCH") != "1", reason="set CONDITIONS_BENCH=1")
def test_bench_engine():
    scope = cond({"all": [leaf("status", "in", values=["open", "openRev1", "openRev2"]),
                          leaf("assignedTo", "in", values=[{"ref": "connection"}])]})
    rows = _synthetic(7000, f"s{time.time_ns()}-")

    def run_scope():
        k = compile(scope, CTX)
        return [r for r in rows if k.matches(r)]

    scope_ms = _ms(run_scope)

    # Fresh texts each time, so the process-wide tag parser cache starts cold.
    cold = _synthetic(600, f"b{time.time_ns()}-")

    def run_bucket():
        b = compile_base(_ucsf_base(3), CTX)
        return [b.bucket(r) for r in cold]

    bucket_ms = _ms(run_bucket)

    both = _synthetic(600, f"c{time.time_ns()}-")

    def run_both():
        b = compile_base(_ucsf_base(3), CTX)
        return [(b.bucket(r), b.signature(r)) for r in both]

    both_cold_ms = _ms(run_both)
    both_warm_ms = _ms(run_both)  # next request: new compile, process cache warm
    print(f"\nscope 7000 rows: {scope_ms:.1f} ms; INC base 600 rows: bucket {bucket_ms:.1f} ms "
          f"(cold), bucket+signature {both_cold_ms:.1f} ms (cold) / {both_warm_ms:.1f} ms (warm)")
    assert scope_ms <= 300
    assert bucket_ms <= 60
    assert both_warm_ms <= 60


def test_remembered_answers_start_empty_even_for_none():
    """The 'last data seen' memos start with a private sentinel: a first call with None is
    evaluated, never answered from the initial state."""
    from backend.conditions import engine as E

    calls = []
    test = E._remember_last(lambda d: calls.append(d) or True)
    assert test(None) is True and calls == [None]
    assert test(None) is True and calls == [None]  # remembered now

    tags = E._Tags("title", "text", None, None, {})
    tags._findings = lambda data: ["found"]
    assert tags(None) == ["found"]
