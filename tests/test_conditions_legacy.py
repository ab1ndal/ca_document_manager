"""Legacy rules as condition data (`backend.conditions_legacy`), proven equivalent to the
classifier: same tier / bucket for INC 1-6 and the same decision freshness."""
from __future__ import annotations

import copy
import functools
import hashlib
import itertools
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend import classify
from backend import conditions_legacy as L
from backend.catalog import build_catalog
from backend.conditions import ConditionContext
from backend.conditions import history
from backend.conditions.engine import CompiledBase, compile_base
from backend.conditions.model import MAX_DEPTH, MAX_LEAVES, _depth, leaves, parse, validate
from backend.conditions.tags import TagSet
from backend.fields import increment_options, parse_query, strip_increment_terms
from backend.store import OPEN_STATUSES
from backend.named_fields import IncrementField
from tests import fixtures as fx

INC_FIELD = IncrementField(fx.INCREMENT_ATTR, increment_options(fx.INCREMENT_ATTR))

PT = ZoneInfo("America/Los_Angeles")
INCS = range(1, 7)

# RFI types: the fixture types, one "INC m - ..." type per increment and names with no INC tag.
TYPE_BY_INC = {m: f"type-inc{m}" for m in INCS}
TYPE_PLAIN = "type-plain"
TYPE_MISSPELLED = "type-nc3"
TYPES = {**fx.RFI_TYPES, **{tid: f"INC {m} - Structural RFI" for m, tid in TYPE_BY_INC.items()},
         TYPE_PLAIN: "Galvanized zinc 3 coat", TYPE_MISSPELLED: "NC3 Coordination"}

# The field-list Increment options, named in the catalog (both sides read the same names).
CATALOG = build_catalog("p1", "rfi", {
    "version": 1,
    "fields": [{"field_key": fx.INCREMENT_ATTR, "origin": "custom",
                "name_manual": "Increment", "value_kind": "options", "hidden": False}],
    "options": [{"field_key": fx.INCREMENT_ATTR, "option_id": oid, "name_manual": label,
                 "hidden": False} for oid, label in increment_options(fx.INCREMENT_ATTR).items()],
}, TYPES)

CTX = ConditionContext(catalog=CATALOG, tag_sets={"inc": TagSet.from_json(L.LEGACY_TAG_SET)},
                       connection_user_id=fx.NYA_USER_ID, people_names={},
                       now_pt=datetime(2026, 12, 1, 9, tzinfo=PT))

TIER_TO_BUCKET = {"high": "include", "review": "review"}


def _base(n: int) -> CompiledBase:
    out = compile_base(L.legacy_base_filter(n, fx.INCREMENT_ATTR), CTX)
    assert isinstance(out, CompiledBase), out
    return out


BASES = {n: _base(n) for n in INCS}


def legacy_bucket(data: dict, n: int) -> str | None:
    ev = classify.collect_evidence(data, TYPES, increment_options(fx.INCREMENT_ATTR), fx.INCREMENT_ATTR)
    c = classify.classify(ev, n)
    return TIER_TO_BUCKET[c.tier] if c else None


def rfi(type_id=None, dropdown=None, title="Boundary Vertical Bars", question=None) -> dict:
    data = {"title": title, "question": question, "status": "open",
            "assignedTo": [{"id": fx.NYA_USER_ID, "type": "user"}],
            "customAttributes": [fx.increment_attr(dropdown)]}
    if type_id is not None:
        data["rfiTypeId"] = type_id
    return data


GRID_TYPES = [None, fx.TYPE_DEFAULT, TYPE_PLAIN, TYPE_MISSPELLED, *TYPE_BY_INC.values()]
GRID_DROPDOWNS = [None, *INCS]
# Several Increment values (multi-select): pairs, a triple and a run the dash-range titles meet.
MULTI_DROPDOWNS = [[3, 4], [3, 5], [4, 5], [2, 4], [1, 6], [2, 3, 4], [5, 3]]
GRID_TITLES = ["Boundary Vertical Bars",
               *(f"INC {m} - Seq 34 - North Penthouse" for m in INCS),
               *(f"NC{m} - ALL - MC13x31.8 Increase" for m in INCS),
               *(f"INC {a}/{b} - Shared Embed Plates" for a, b in itertools.combinations(INCS, 2))]
GRID_QUESTIONS = [None, *(f"Coordinate with INC{m} slab edge." for m in INCS)]
# A clean and a misspelled tag in one title: in one list ("INC 3 / NC4": one misspelled
# finding {3, 4}) and as two tags ("INC 3 - NC4": clean {3} and misspelled {4}).
MIXED_TITLES = [*(f"INC {a} / NC{b} - Mixed Tags" for a, b in itertools.permutations(INCS, 2)),
                *(f"INC {a} - NC{b} - Mixed Tags" for a, b in itertools.permutations(INCS, 2))]
# Each increment in two pairs (neighbours, and 1 with 6).
MULTI_QUESTIONS = [f"Affects INC {a} and INC {b}." for a, b in itertools.combinations(INCS, 2)
                   if b - a in (1, 5)]


RANGE_TITLES = ["INC 2-4 - Shared plates", "INC 3-5 - Shared plates", "NC2-4 - Typo range",
                # written-out forms (user decision 2026-12-04)
                "INCs 3 and 4 - Plates", "Increments 3 & 4 - Plates", "INC 2 - INC 4 - Plates",
                "INC 3 thru 5 - Plates", "INC 1 - 3 - Plates",
                # dimensions, not ranges: {2} only (live titles of RFIs 00528, 00494.2)
                "INC2 - 4' Diameter Pile Rebar Coverage",
                "INC2 - 3' Diameter Pile Rebar Coverage",
                'INC 2 - 3/4" Plates', "INC 2 - 4 FT Wall"]



def _grid() -> list[dict]:
    return [rfi(t, d, ti, q) for t, d, ti, q in itertools.product(
        GRID_TYPES, GRID_DROPDOWNS, GRID_TITLES, GRID_QUESTIONS)]


def _multi_grid() -> list[dict]:
    """Multi-value Increment fields against every title shape (incl. ranges), the INC types and
    a question naming another increment."""
    types = [None, TYPE_BY_INC[2], TYPE_BY_INC[3], TYPE_BY_INC[4]]
    return [rfi(t, d, ti, q) for t, d, ti, q in itertools.product(
        types, MULTI_DROPDOWNS, [*GRID_TITLES, *RANGE_TITLES], [None, GRID_QUESTIONS[6]])]


def _hard_grid() -> list[dict]:
    """Mixed clean/misspelled titles, and questions naming several increments (types with no
    tag already covered by `_grid` are left out to keep the run short)."""
    types = [None, *TYPE_BY_INC.values()]
    return [rfi(t, d, ti, q) for t, d, ti, q in itertools.chain(
        itertools.product(types, GRID_DROPDOWNS, MIXED_TITLES, [None, *GRID_QUESTIONS[1::2]]),
        itertools.product(types, GRID_DROPDOWNS, GRID_TITLES, MULTI_QUESTIONS))]


# --------------------------------------------------------------------------- equivalence

@functools.cache
def _equivalence_rows() -> tuple[dict, ...]:
    """Built once per worker; the tests only read the rows."""
    return tuple(fx.real_rfis() + _grid() + _hard_grid() + _multi_grid())


@pytest.mark.parametrize("n", INCS, ids=[f"INC{n}" for n in INCS])
def test_equivalence_legacy_classify_vs_engine(n):
    """One test per increment, so xdist spreads the ~20 s grid over the workers."""
    mismatches = []
    for data in _equivalence_rows():
        want, got = legacy_bucket(data, n), BASES[n].bucket(data)
        if want != got:
            mismatches.append((n, data.get("rfiTypeId"), data["customAttributes"],
                               data["title"], data["question"], want, got))
    assert mismatches == [], f"{len(mismatches)} differences, first: {mismatches[:5]}"


# A project whose catalog has no Increment field (not discovered yet): the field holds no data,
# so the rules read as "field empty" (as the legacy classifier does without the field).
NO_INC_CATALOG = build_catalog("p1", "rfi", {"version": 1, "fields": [], "options": []}, TYPES)
NO_INC_CTX = ConditionContext(catalog=NO_INC_CATALOG,
                              tag_sets={"inc": TagSet.from_json(L.LEGACY_TAG_SET)},
                              connection_user_id=fx.NYA_USER_ID, people_names={},
                              now_pt=datetime(2026, 12, 1, 9, tzinfo=PT))


@pytest.mark.parametrize("data", [
    rfi(None, None, "INC 3 bars"),
    rfi(TYPE_BY_INC[3], None, "Boundary Vertical Bars"),
], ids=["title", "type"])
def test_catalog_without_increment_field_includes_as_legacy(data):
    for n in INCS:
        base = compile_base(L.legacy_base_filter(n, fx.INCREMENT_ATTR), NO_INC_CTX)
        assert isinstance(base, CompiledBase), base
        want = "include" if n == 3 else None
        assert legacy_bucket(data, n) == want, n
        assert base.bucket(data) == want, n


T3 = TYPE_BY_INC[3]

# (data, {n: expected bucket}); increments not listed are None. Each row is checked on both
# sides, so the grid above can't be passing vacuously on these rules.
NAMED_CASES = {
    "agreement via dropdown; question names another increment": (
        rfi(None, 3, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include"}),
    "agreement via type; question names another increment": (
        rfi(T3, None, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include"}),
    "title and Increment name several; question names a third": (
        rfi(None, 3, "INC 2/3 - Shared plates", "Also INC5."), {2: "review", 3: "include"}),
    "no field: title alone includes; question still reaches the review pile": (
        rfi(None, None, "INC 3 - Seq 34", "See INC 4 slab."), {3: "include", 4: "review"}),
    "misspelled title does not settle the question": (
        rfi(None, 3, "NC3 - Seq 34", "See INC 4 slab."), {3: "include", 4: "review"}),
    "type disagrees with dropdown": (
        rfi(T3, 4, "Boundary Vertical Bars"), {3: "review", 4: "review"}),
    "type alone": (rfi(T3, None, "Boundary Vertical Bars"), {3: "include"}),
    "dropdown without a title tag": (rfi(None, 3, "Boundary"), {3: "include"}),
    "title INC 3 is one of the field's values (05461)": (
        rfi(None, [3, 4], "INC 3 - Seq 12 - Slab edge"), {3: "include", 4: "include"}),
    "title INC 3 is one of the field's values (05221)": (
        rfi(T3, [3, 5], "INC3-Level 2 embeds", "Coordinate with INC 6."),
        {3: "include", 5: "include"}),
    "title INC 3 is not in the field: a doubt": (
        rfi(None, [4, 5], "INC 3 - Slab"), {3: "review", 4: "review", 5: "review"}),
    "title names one the field lacks": (
        rfi(None, [2, 4], "INC 2/3 - Shared plates"), {2: "include", 3: "review", 4: "include"}),
    "dash range title meets the field": (
        rfi(None, [3, 5], "INC 2-4 - Shared plates"),
        {2: "review", 3: "include", 4: "review", 5: "include"}),
    "question only": (rfi(None, None, "Boundary", "INC 6 work"), {6: "review"}),
}


@pytest.mark.parametrize("name", list(NAMED_CASES))
def test_equivalence_named_title_and_increment_cases(name):
    data, expected = NAMED_CASES[name]
    for n in INCS:
        assert legacy_bucket(data, n) == expected.get(n), (name, n)
        assert BASES[n].bucket(data) == expected.get(n), (name, n)


# --------------------------------------------------------------------------- freshness

def _migrate(decided: dict, now: dict, n: int) -> tuple[str, str | None]:
    """A decision taken on `decided`, migrated while the RFI reads `now`: the legacy signature,
    and `signature_v2` only when the legacy one is still fresh (stale stays stale)."""
    legacy_sig = classify.evidence_signature(
        classify.collect_evidence(decided, TYPES, increment_options(fx.INCREMENT_ATTR), fx.INCREMENT_ATTR))
    fresh = L.legacy_signature_fresh(now, legacy_sig, TYPES, INC_FIELD)
    return legacy_sig, (BASES[n].signature(now) if fresh else None)


def _v2_fresh(sig_v2: str | None, data: dict, n: int) -> bool:
    return sig_v2 is not None and BASES[n].signature(data) == sig_v2


EDITS = {  # name -> (edit, expected freshness on both sides)
    "no change": (lambda d: d, True),
    "title words outside tags": (
        lambda d: {**d, "title": d["title"].replace("Seq 34", "Sequence 34 (rev)")}, True),
    "question words outside tags": (
        lambda d: {**d, "question": (d["question"] or "") + " Thanks."}, True),
    "title tag changed": (
        lambda d: {**d, "title": d["title"].replace("INC 3", "INC 4")}, False),
    "type changed": (lambda d: {**d, "rfiTypeId": TYPE_BY_INC[4]}, False),
    "dropdown changed": (lambda d: {**d, "customAttributes": [fx.increment_attr(4)]}, False),
    "question tag added": (lambda d: {**d, "question": "Coordinate with INC5."}, False),
}

FRESHNESS_ROWS = [rfi(T3, 3, "INC 3 - Seq 34 - North Penthouse"),
                  rfi(None, 3, "INC 3 - Seq 34", "See INC 4 slab."),
                  rfi(T3, None, "INC 3 - Seq 34 - door"),
                  *fx.real_rfis()]


@pytest.mark.parametrize("edit", list(EDITS))
def test_freshness_equivalence(edit):
    change, expected = EDITS[edit]
    for decided in FRESHNESS_ROWS:
        if edit == "title tag changed" and "INC 3" not in decided["title"]:
            continue
        for n in INCS:
            legacy_sig, sig_v2 = _migrate(decided, decided, n)
            assert sig_v2 is not None  # fresh at migration
            edited = change(copy.deepcopy(decided))
            assert L.legacy_signature_fresh(edited, legacy_sig, TYPES, INC_FIELD) is expected, (edit, n)
            assert _v2_fresh(sig_v2, edited, n) is expected, (edit, n)


def test_freshness_stale_before_migration_stays_stale():
    decided = rfi(T3, 3, "INC 3 - Seq 34")
    moved = {**decided, "title": "INC 4 - Seq 34"}
    for n in INCS:
        legacy_sig, sig_v2 = _migrate(decided, moved, n)
        assert not L.legacy_signature_fresh(moved, legacy_sig, TYPES, INC_FIELD)
        assert sig_v2 is None and not _v2_fresh(sig_v2, moved, n)


def test_freshness_equivalence_over_grid():
    """Every grid row decided, then edited each way: legacy fresh <=> v2 fresh."""
    rows = _grid()[::31]
    for decided, (edit, (change, _)) in itertools.product(rows, EDITS.items()):
        edited = change(copy.deepcopy(decided))
        for n in (1, 3):
            legacy_sig, sig_v2 = _migrate(decided, decided, n)
            assert (L.legacy_signature_fresh(edited, legacy_sig, TYPES, INC_FIELD)
                    == _v2_fresh(sig_v2, edited, n)), (edit, n, decided)


# --------------------------------------------------------------------------- shape and limits

@pytest.mark.parametrize("n", INCS)
def test_base_filter_limits(n):
    base = L.legacy_base_filter(n, fx.INCREMENT_ATTR)
    assert set(base) == {"include", "review"}
    review_root = parse(base["review"])[1]
    assert sum(1 for _ in leaves(review_root)) == 28
    assert _depth(review_root) == MAX_DEPTH == 4
    for half in base.values():
        assert validate(half, CTX, require_leaf=True) == []
    labels = {lf.label for half in base.values() for lf in leaves(parse(half)[1])}
    assert {f"Type names INC {n}", f"Increment field says INC {n}", f"Title tag INC {n}",
            f"Question mentions INC {n}"} <= labels


@pytest.mark.parametrize("n", INCS)
def test_include_half_within_limits(n):
    root = parse(L.legacy_base_filter(n, fx.INCREMENT_ATTR)["include"])[1]
    assert sum(1 for _ in leaves(root)) <= MAX_LEAVES
    assert _depth(root) <= MAX_DEPTH


# sha1 of the canonical JSON `migrate-legacy` stored before the "doubt only on a mismatch" rule
V1_DIGESTS = {1: "400296395dbe58737897d2b974c70a7786081ad6",
              2: "ecd8d43f00e62eab9ad915e7c9c9a1b0ded129dd",
              3: "52e1e2baf929cbfdaabe975e46dc7cdd3cba01d4",
              4: "79d6010ba5397877c65b04f707747f55b168172d",
              5: "33a459888cf9fadf039aee9d81e8b632d96545fd",
              6: "17a8e122be2d77c5aa3ff670643f23913a8a90da"}


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("n", INCS)
def test_v1_base_filter_is_frozen(n):
    assert _digest(L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR)) == V1_DIGESTS[n]
    assert L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR) != L.legacy_base_filter(n, fx.INCREMENT_ATTR)
    assert L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR)["review"] == L.legacy_base_filter(n, fx.INCREMENT_ATTR)["review"]


def test_rule_change_keeps_decision_signatures():
    """The new base filter reads the same fields and tag set: every RFI's view-decision
    signature is unchanged, so no decision turns stale (or fresh) by the rule change."""
    v1 = {n: compile_base(L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR), CTX) for n in INCS}
    for data in fx.real_rfis() + _grid()[::7] + _multi_grid()[::5]:
        for n in INCS:
            assert v1[n].signature(data) == BASES[n].signature(data)


def test_rule_change_only_moves_review_to_include():
    v1 = {n: compile_base(L.legacy_base_filter_v1(n, fx.INCREMENT_ATTR), CTX) for n in INCS}
    moves = set()
    for data in fx.real_rfis() + _grid()[::3] + _hard_grid()[::5] + _multi_grid():
        for n in INCS:
            a, b = v1[n].bucket(data), BASES[n].bucket(data)
            if a != b:
                moves.add((a, b))
    assert moves == {("review", "include")}


def test_base_filter_is_fresh_data_each_call():
    a = L.legacy_base_filter(3, fx.INCREMENT_ATTR)
    a["review"]["root"]["any"].clear()
    assert L.legacy_base_filter(3, fx.INCREMENT_ATTR)["review"]["root"]["any"]


def test_legacy_tag_set_scope_and_received():
    assert TagSet.from_json(L.LEGACY_TAG_SET).to_json() == L.LEGACY_TAG_SET
    scope = L.legacy_scope()
    assert scope == {"v": 1, "kind": "rfi", "root": {"all": [
        {"field": "status", "op": "in", "values": list(OPEN_STATUSES)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]}}
    assert validate(scope, CTX, require_leaf=True) == []
    received = L.legacy_received()
    assert received == history.LEGACY_RECEIVED == {
        "v": 1, "kind": "rfi", "when": "first_true_in_history",
        "condition": {"all": [{"field": "assignedTo", "op": "in",
                               "values": [{"ref": "connection"}]}]},
        "fallback": ["openedAt", "createdAt"]}
    received["condition"]["all"].clear()
    assert L.legacy_received()["condition"]["all"]


# --------------------------------------------------------------------------- views

@pytest.mark.parametrize("term,n,want", [
    ("INC 3", 3, ""),
    ('INC3 OR "fire OR smoke"', 3, '"fire OR smoke"'),
    ("INC 3 OR INC 4 OR door", 3, "INC 4 OR door"),
    ("", 2, ""),
    (None, 2, ""),
])
def test_view_query_roundtrip(term, n, want):
    assert L.legacy_view_query(term, n) == want


def test_view_query_refuses_a_term_it_cannot_write(monkeypatch):
    # The saved search parses to one term; neither "door" nor '"door"' reads back as it.
    monkeypatch.setattr(L, "parse_query", lambda q: ["door"] if q == "saved" else [])
    with pytest.raises(ValueError, match="door"):
        L.legacy_view_query("saved", 3)


@pytest.mark.parametrize("term", [
    'INC3 OR "fire OR smoke"', 'say "a OR b" OR door', '"""x"""', '"a" b "c" OR INC 3',
    '"OR"', '"a OR" OR b', 'x OR "fire OR smoke', 'x OR "', 'a"b OR c',
])
def test_view_query_parses_back_to_the_stripped_terms(term):
    for n in INCS:
        want = strip_increment_terms(parse_query(term), n)
        assert parse_query(L.legacy_view_query(term, n)) == want, (term, n)


# The live `config:increments` field shape (ConfigTab): objects with key/type/label/order/enabled.
CUSTOM_NAMED = "1a2b3c4d-0000-4000-8000-00000000000a"
CUSTOM_UNNAMED = "1a2b3c4d-0000-4000-8000-00000000000b"
INC2_FIELDS = [
    {"key": "title", "type": "string", "label": "Title", "order": 2, "enabled": True},
    {"key": "customIdentifier", "type": "string", "label": "RFI#", "order": 1, "enabled": True},
    {"key": "status", "type": "string", "label": "Status", "order": 3, "enabled": False},
    {"key": "question", "type": "string", "label": "Question", "order": 4, "enabled": True},
    "priority",                     # older shape: a plain key (order = its list position)
    {"label": "no key", "order": 9, "enabled": True},  # malformed: skipped, never a crash
    42,
    {"key": "createdAt", "type": "datetime", "label": "Created At", "order": 5, "enabled": True},
    {"key": "dueDate", "type": "date", "label": "Due (per ACC)", "order": 6, "enabled": True},
    {"key": "title", "type": "string", "label": "Title again", "order": 7, "enabled": True},
]
INC2_ENABLED = ["customIdentifier", "title", "question", "priority", "createdAt", "dueDate"]

FIELD_CATALOG = build_catalog("p1", "rfi", {
    "version": 1,
    "fields": [{"field_key": CUSTOM_NAMED, "origin": "custom", "name_manual": "Spec Section",
                "value_kind": "text", "hidden": False},
               {"field_key": CUSTOM_UNNAMED, "origin": "custom", "value_kind": "text",
                "hidden": False}],
    "options": []}, TYPES)


def test_legacy_view():
    cfg = {"searchTerm": "INC 4 OR door", "fields": ["title", "status"]}
    view = L.legacy_view(4, cfg, increment_key=fx.INCREMENT_ATTR)
    assert view == {
        "id": "inc-4", "name": "INC 4", "visibility": "shared", "owner_key": None,
        "filter": {"v": 1, "kind": "rfi", "root": {"all": []}},
        "base_filter": L.legacy_base_filter(4, fx.INCREMENT_ATTR), "query": "door",
        "columns": [
            {"key": "title", "type": "string", "label": "Title", "order": 1, "enabled": True},
            {"key": "status", "type": "string", "label": "Status", "order": 2,
             "enabled": True}],
        "position": 4}
    bare = L.legacy_view(2, None, increment_key=fx.INCREMENT_ATTR)
    assert bare["query"] == "" and L.column_keys(bare["columns"]) == [
        f["key"] for f in L.DEFAULT_FIELDS]


def test_legacy_view_columns_from_the_saved_object_shape():
    view = L.legacy_view(2, {"searchTerm": "", "fields": copy.deepcopy(INC2_FIELDS)}, increment_key=fx.INCREMENT_ATTR)
    cols = view["columns"]
    assert all(isinstance(c, dict) and isinstance(c["key"], str) for c in cols)
    assert L.column_keys(cols) == INC2_ENABLED
    # disabled kept in its place
    assert [c["key"] for c in cols] == ["customIdentifier", "title", "status", "question",
                                        "priority", "createdAt", "dueDate"]
    assert [c["order"] for c in cols] == list(range(1, len(cols) + 1))
    by_key = {c["key"]: c for c in cols}
    assert by_key["status"]["enabled"] is False
    assert by_key["dueDate"] == {"key": "dueDate", "type": "date", "label": "Due (per ACC)",
                                 "order": 7, "enabled": True}
    assert by_key["title"]["label"] == "Title"  # first entry of a duplicated key wins
    # a plain key sits at its list position, labelled like the field list
    assert by_key["priority"] == {"key": "priority", "type": "string", "label": "Priority",
                                  "order": 5, "enabled": True}
    # the store accepts it (the live failure: "view columns must be a list of field keys")
    from backend.store import _check_view
    _check_view(view)


def test_legacy_columns_ignore_junk():
    assert L.legacy_columns(None) == [] and L.legacy_columns("title") == []
    assert L.legacy_columns([None, {}, {"key": ""}, {"key": 3}, ""]) == []
    # an object without `enabled` is hidden, as the legacy table shows it
    assert L.legacy_columns([{"key": "title", "label": "Title"}])[0]["enabled"] is False
    # a raw UUID is never a label when the catalog has a name; unnamed -> neutral text
    cols = L.legacy_columns([{"key": CUSTOM_NAMED, "label": CUSTOM_NAMED, "enabled": True},
                             CUSTOM_UNNAMED], FIELD_CATALOG)
    assert [c["label"] for c in cols] == ["Spec Section", "Unnamed field"]


def test_mirror_config_only_inc_views():
    saved = {"searchTerm": "door", "fields": ["title"]}
    view = L.legacy_view(3, saved, increment_key=fx.INCREMENT_ATTR)
    assert L.mirror_config(view, saved) == ("INC 3", {"searchTerm": "door", "fields": [
        {"key": "title", "type": "string", "label": "Title", "order": 1, "enabled": True}]})
    for vid in ("custom-search", "inc-7", "inc-0", "my-view", "inc-3x"):
        assert L.mirror_config({**view, "id": vid}) is None


def test_legacy_config_round_trip():
    cfg = {"searchTerm": "slab", "fields": copy.deepcopy(INC2_FIELDS)}
    key, out = L.mirror_config(L.legacy_view(2, cfg, increment_key=fx.INCREMENT_ATTR), cfg, FIELD_CATALOG)
    assert key == "INC 2" and out["searchTerm"] == "slab"
    assert all(isinstance(f, dict) for f in out["fields"])
    enabled = [f for f in out["fields"] if f["enabled"]]
    assert [f["key"] for f in sorted(enabled, key=lambda f: f["order"])] == INC2_ENABLED
    by_key = {f["key"]: f for f in out["fields"]}
    assert by_key["dueDate"]["label"] == "Due (per ACC)" and by_key["dueDate"]["type"] == "date"
    assert by_key["customIdentifier"]["label"] == "RFI#"
    assert by_key["status"]["enabled"] is False
    # and back again: the same view
    assert L.legacy_view(2, out, increment_key=fx.INCREMENT_ATTR)["columns"] == L.legacy_view(2, cfg, increment_key=fx.INCREMENT_ATTR)["columns"]


def test_mirror_config_merges_with_the_saved_fields():
    saved = {"searchTerm": "old", "fields": [
        {"key": "title", "type": "string", "label": "My title", "order": 1, "enabled": True},
        {"key": "status", "type": "string", "label": "Status", "order": 2, "enabled": True},
        {"key": "question", "type": "string", "label": "Question", "order": 3,
         "enabled": False}]}
    view = {"id": "inc-5", "query": "new", "columns": [
        "dueDate", {"key": "title", "enabled": True, "order": 2}, CUSTOM_NAMED, CUSTOM_UNNAMED]}
    key, out = L.mirror_config(view, saved, FIELD_CATALOG)
    assert key == "INC 5"
    assert out == {"searchTerm": "new", "fields": [
        {"key": "dueDate", "type": "date", "label": "Due (per ACC)", "order": 1,
         "enabled": True},
        {"key": "title", "type": "string", "label": "My title", "order": 2, "enabled": True},
        {"key": CUSTOM_NAMED, "type": "string", "label": "Spec Section", "order": 3,
         "enabled": True},
        {"key": CUSTOM_UNNAMED, "type": "string", "label": "Unnamed field", "order": 4,
         "enabled": True},
        # previously configured, no longer in the view: kept, switched off
        {"key": "status", "type": "string", "label": "Status", "order": 5, "enabled": False},
        {"key": "question", "type": "string", "label": "Question", "order": 6,
         "enabled": False}]}


def _frontend_default_fields() -> list[dict]:
    """DEFAULT_FIELDS as written in frontend/src/lib/fieldDefaults.js (the legacy fallback)."""
    import pathlib
    import re as _re
    src = (pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib"
           / "fieldDefaults.js").read_text(encoding="utf-8")
    block = src[src.index("DEFAULT_FIELDS = ["):src.index("];")]
    out = []
    for obj in _re.findall(r"\{([^}]*)\}", block):
        pairs = dict(_re.findall(r'(\w+):\s*("[^"]*"|\d+|true|false)', obj))
        out.append({k: (v.strip('"') if v.startswith('"') else
                        v == "true" if v in ("true", "false") else int(v))
                    for k, v in pairs.items()})
    assert out
    return out


def test_default_fields_match_the_frontend():
    assert list(L.DEFAULT_FIELDS) == _frontend_default_fields()


def test_legacy_view_without_saved_fields_uses_the_defaults():
    """MainPage shows DEFAULT_FIELDS when an increment has no saved config (UCSF INC 1/5/6)."""
    want = [{"key": f["key"], "type": f["type"], "label": f["label"], "order": f["order"],
             "enabled": True} for f in L.DEFAULT_FIELDS]
    for cfg in (None, {}, {"searchTerm": "x"}, {"searchTerm": "", "fields": []}):
        assert L.legacy_view(1, cfg, increment_key=fx.INCREMENT_ATTR)["columns"] == want, cfg
    key, out = L.mirror_config({"id": "inc-1", "query": "", "columns": ["status", "title"]})
    assert key == "INC 1"
    assert [(f["key"], f["enabled"]) for f in out["fields"]] == [
        ("status", True), ("title", True), ("customIdentifier", False), ("question", False),
        ("receivedByNyaAt", False), ("respondedByNyaAt", False),
        ("dueDate", False)]
