"""Conditions per document kind (submittals plan, Task 8): the model, the field accessors, the
engine, search, the per-kind catalog and the submittal presets. Pure, plus a few store reads
(InMemoryStore; the `store`-fixture tests also run on Postgres, no -n). RFI behaviour is pinned
by the existing tests, which run unedited with `kind` defaulted."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend import submittal_fields
from backend.catalog import build_catalog, load_catalog
from backend.conditions import presets
from backend.conditions import project as cproject
from backend.conditions.engine import compile as compile_condition
from backend.conditions.engine import compile_base
from backend.conditions.fields import PT, raw_values
from backend.conditions.model import (CONDITION_OTHER_KIND, UNKNOWN_FIELD, CompileError,
                                      ConditionContext, kind_of, parse, validate)
from backend.conditions.tags import TagSet
from backend.fields import matches_query, search_text
from backend.store import StoredSubmittal, SubmittalRow
from backend.submittal_rows import SubmittalNames, days_held, engine_data, nya_due_date

UTC = timezone.utc
T0 = datetime(2026, 3, 1, 17, 0, tzinfo=UTC)
P = "kinds-1"
INC = presets.inline_tag_set("INC", 1, 6)
LOOKUPS = {
    "specs": {"sp1": "05 12 00 - Structural Steel", "sp2": "03 30 00 - Cast Concrete"},
    "packages": {"pk1": "Steel package", "pk2": "Concrete package"},
    "types": {"ty1": "Shop drawings", "ty2": "Product data"},
    "responses": {"r1": {"label": "Approved", "category": "approved", "active": True}},
}


def scond(root) -> dict:
    return {"v": 1, "kind": "submittal", "root": root}


def sctx(lookups=None, *, tag_sets=None, people=None) -> ConditionContext:
    catalog = build_catalog(P, "submittal", {}, {}, submittal_lookups=lookups or LOOKUPS)
    return ConditionContext(
        catalog=catalog,
        tag_sets=tag_sets if tag_sets is not None else {"inc": TagSet.from_json(INC)},
        connection_user_id=None, people_names=people or {},
        now_pt=datetime(2026, 3, 10, 12, 0, tzinfo=PT), kind="submittal")


def srow(sid, *, title="Item", description=None, spec="05 12 00", spec_title=None,
         package=None, state="in_review", revision=1, ball=(), parties=(), revisions=None,
         received=None, responded=None, files=0, number=None) -> SubmittalRow:
    data = {"id": sid, "number": number or f"S-{sid}", "title": title,
            "description": description, "state": state, "revision": revision,
            "specSection": spec, "specTitle": spec_title, "package": package,
            "ballInCourt": [{"kind": k, "id": i, "name": n} for k, i, n in ball],
            "manager": None, "subcontractor": None, "watchers": [],
            "source": {"name": "fake", "raw": {"secretId": "RAW-1"}}}
    item = StoredSubmittal(
        id=sid, data=data, number=data["number"], title=title, state=state,
        revision=revision, first_seen_at=T0, source_updated_at=T0, deleted_at=None,
        has_detail=True, in_scope=True, view_group=2, nya_first_seen_at=T0,
        inaccessible_at=None)
    return SubmittalRow.item_level(item, list(parties), revisions, received, responded, files, ())


def names(**kw) -> SubmittalNames:
    kw.setdefault("today", date(2026, 3, 10))
    return SubmittalNames.build(**kw)


# ====================================================================== model

def test_parse_accepts_submittal():
    got = parse(scond({"all": []}))
    assert not isinstance(got, CompileError) and got[0] == "submittal"


def test_parse_rejects_unknown_kind():
    assert isinstance(parse({"v": 1, "kind": "bogus", "root": {"all": []}}), CompileError)


def test_condition_kind_must_match_the_context():
    rfi_cond = {"v": 1, "kind": "rfi", "root": {"field": "title", "op": "contains",
                                                "values": ["x"]}}
    assert validate(rfi_cond, sctx()) == [CONDITION_OTHER_KIND]


def test_submittal_condition_on_source_refused():
    for key in ("source", "status", "question", "rfiTypeId", "customIdentifier"):
        cond = scond({"field": key, "op": "is_empty"})
        assert validate(cond, sctx()) == [UNKNOWN_FIELD], key
        assert isinstance(compile_condition(cond, sctx()), CompileError)
    data = engine_data(srow("1"), names())
    assert raw_values({"source": {"raw": {"a": 1}}}, "source", kind="submittal") == []
    assert "source" not in data


def test_kind_of_reads_the_kind_catalog():
    cat = sctx().catalog
    assert kind_of("state", cat) == "status"
    assert kind_of("specSection", cat) == "options"
    assert kind_of("title", cat) == "text"
    assert kind_of("ballInCourt", cat) == "text"
    assert kind_of("daysHeld", cat) == "number"
    assert kind_of("receivedByNyaAt", cat) == "date"
    assert kind_of("status", cat) is None and kind_of("daysOpen", cat) is None
    assert kind_of("anyText", cat) == "text"


# ====================================================================== accessors

def test_submittal_raw_values():
    assert raw_values({"specSection": "05 12 00"}, "specSection",
                      kind="submittal") == ["05 12 00"]
    row = srow("1", ball=[("user", "U1", None), ("company", "C9", None)])
    data = engine_data(row, names(people={"U1": "Ann Lee"}, parties=[
        {"kind": "user", "id": "U1"}, {"kind": "company", "id": "C9"}]))
    assert data["ballInCourt"] == ["Ann Lee", "Unnamed company 1"]
    assert raw_values(data, "ballInCourt", kind="submittal") == ["Ann Lee",
                                                               "Unnamed company 1"]
    # a party object (e.g. the bare record) reads as its name only, never its id
    assert raw_values({"ballInCourt": [{"kind": "user", "id": "U1", "name": "Bo"}]},
                      "ballInCourt", kind="submittal") == ["Bo"]


def test_engine_data_has_no_ids_and_no_raw():
    row = srow("1", ball=[("user", "U1", None), ("role", "R7", None)], parties=[
        {"role": "reviewer", "kind": "company", "id": "C4", "name": None, "revision": 1,
         "open": True, "started": True, "status": "in_progress"}])
    data = engine_data(row, names(parties=row.parties + [
        {"kind": "user", "id": "U1"}, {"kind": "role", "id": "R7"}]))
    text = repr(data)
    for pid in ("U1", "R7", "C4", "RAW-1"):
        assert pid not in text
    assert data["reviewers"] == ["Unnamed company 1"]
    assert data["ballInCourt"] == ["Unnamed person 1", "Unnamed role 1"]


def test_days_held_and_nya_due():
    assert days_held("2026-03-01T17:00:00+00:00", "2026-03-05T17:00:00+00:00", None) == 4
    assert days_held(T0, None, date(2026, 3, 10)) == 9
    assert days_held(None, None, date(2026, 3, 10)) is None
    nya = frozenset({("company", "C1")})
    revs = [{"number": 1, "steps": [{"tasks": [
        {"party": {"kind": "company", "id": "C1"}, "status": "in_progress",
         "dueDate": "2026-03-10"},
        {"party": {"kind": "company", "id": "C1"}, "status": "in_progress",
         "dueDate": "2026-03-08"},
        {"party": {"kind": "company", "id": "C1"}, "status": "completed",
         "dueDate": "2026-03-01"}]}]}]
    assert nya_due_date(revs, 1, nya) == "2026-03-08"
    assert nya_due_date(revs, 2, nya) is None
    assert nya_due_date(revs, 1, frozenset()) is None


# ====================================================================== engine

def test_engine_filters_on_derived_submittal_fields():
    row = srow("1", ball=[("user", "U1", None)], received=T0)
    nm = names(people={"U1": "Ann Lee"}, parties=[{"kind": "user", "id": "U1"}])
    ctx = sctx(people={"U1": "Ann Lee"})
    by_ball = compile_condition(scond({"field": "ballInCourt", "op": "contains",
                                       "values": ["Ann"]}), ctx)
    by_received = compile_condition(scond({"field": "receivedByNyaAt", "op": "after",
                                           "value": "2026-02-28"}), ctx)
    data = engine_data(row, nm)
    assert by_ball.matches(data) and by_received.matches(data)
    # the bare record has no resolved names and no derived dates: neither matches it
    assert not by_ball.matches(row.item.data)
    assert not by_received.matches(row.item.data)
    other = engine_data(srow("2", ball=[("user", "U2", "Bo Diaz")]), nm)
    assert not by_ball.matches(other) and not by_received.matches(other)


def test_spec_filter_and_search_engine_level():
    nm = names()
    rows = [engine_data(srow("1", spec="05 12 00", spec_title="Structural Steel"), nm),
            engine_data(srow("2", spec="03 30 00", spec_title="Cast Concrete"), nm),
            engine_data(srow("3", spec="05 12 00", state="closed", number="S-0042"), nm)]
    ctx = sctx()
    spec = compile_condition(scond({"field": "specSection", "op": "in",
                                    "values": ["05 12 00"]}), ctx)
    assert [d["id"] for d in rows if spec.matches(d)] == ["1", "3"]
    assert matches_query(rows[2], ["s-0042"], kind="submittal")
    assert matches_query(rows[1], ["concrete"], kind="submittal")
    assert not matches_query(rows[0], ["concrete"], kind="submittal")
    assert "Cast Concrete" in search_text(rows[1], "submittal")
    hl = compile_condition(scond({"field": "state", "op": "in", "values": ["in_review"]}), ctx)
    assert [d["id"] for d in rows if hl.matches(d)] == ["1", "2"]
    moved = dict(rows[0], specSection="03 30 00")
    assert spec.signature(rows[0]) != spec.signature(moved)
    anytext = compile_condition(scond({"field": "anyText", "op": "contains",
                                       "values": ["steel"]}), ctx)
    assert [d["id"] for d in rows if anytext.matches(d)] == ["1"]


def test_submittal_overdue_uses_submittal_states():
    ctx = sctx()
    overdue = compile_condition(scond({"field": "dueDate", "op": "overdue"}), ctx)
    nm = names()
    open_ = dict(engine_data(srow("1"), nm), dueDate="2026-03-01")
    closed = dict(engine_data(srow("2", state="closed"), nm), dueDate="2026-03-01")
    assert overdue.matches(open_) and not overdue.matches(closed)


# ====================================================================== catalog

def test_submittal_catalog_builtins_pure():
    cat = build_catalog(P, "submittal", {}, {}, submittal_lookups=LOOKUPS)
    assert cat.item_kind == "submittal"
    builtins = [f.key for f in cat.fields if f.origin == "builtin"]
    assert builtins == [f["key"] for f in submittal_fields.BUILTIN_FIELDS]
    assert not {"status", "question", "rfiTypeId", "customIdentifier"} & set(builtins)
    kinds = {f.key: f.value_kind for f in cat.fields}
    for key in ("state", "specSection", "package", "type", "response"):
        assert kinds[key] == "options", key
    assert kinds["ballInCourt"] == kinds["reviewers"] == "text"
    assert kinds["revision"] == kinds["daysHeld"] == "number"
    assert kinds["dueDate"] == kinds["receivedByNyaAt"] == "date"
    opts = {f.key: [(o.id, o.name) for o in f.options] for f in cat.fields}
    assert ("05 12 00", "05 12 00 - Structural Steel") in opts["specSection"]
    # keyed by the package key the record stores (titles repeat at UCSF, Task 0 C2)
    assert ("pk1", "Steel package") in opts["package"]
    assert ("ty1", "Shop drawings") in opts["type"]
    assert ("r1", "Approved") in opts["response"]
    assert ("in_review", "In review") in opts["state"]
    # the RFI catalog is unchanged by the kind parameter
    rfi = build_catalog(P, "rfi", {}, {"t1": "Design"})
    assert "status" in [f.key for f in rfi.fields]


def test_submittal_catalog_builtins(memory_store):
    store = memory_store
    store.create_project(P, "Kinds", "acc", "admin@nya.com")
    store.set_submittal_lookups(P, {k: v for k, v in LOOKUPS.items()}, now=T0)
    cat = load_catalog(store, P, "submittal")
    assert [f.key for f in cat.fields if f.origin == "builtin"] == [
        f["key"] for f in submittal_fields.BUILTIN_FIELDS]
    assert kind_of("state", cat) == "status"
    assert kind_of("specSection", cat) == "options"
    assert kind_of("title", cat) == "text"
    spec = cat.field("specSection")
    assert [o.name for o in spec.options] == ["03 30 00 - Cast Concrete",
                                              "05 12 00 - Structural Steel"]
    # the RFI catalog of the same project is the RFI one
    assert "status" in [f.key for f in load_catalog(store, P).fields]


# ====================================================================== presets

def test_seeded_submittal_rule_has_review():
    base = presets.submittal_increment_base_filter(3, INC)
    assert base["include"]["kind"] == base["review"]["kind"] == "submittal"
    got = compile_base(base, sctx())
    assert not isinstance(got, CompileError), got
    nm = names()
    titled = engine_data(srow("1", title="INC3 - SEQ 102 Steel"), nm)
    described = engine_data(srow("2", title="Steel shop drawings",
                                 description="For INC 3 erection"), nm)
    spec_only = engine_data(srow("3", title="Anchor bolts", spec_title="INC 3 steel"), nm)
    neither = engine_data(srow("4", title="Steel", description="INC 4"), nm)
    other_title = engine_data(srow("5", title="INC 4 steel", description="see INC 3"), nm)
    assert got.bucket(titled) == "include"
    assert got.bucket(described) == "review"
    assert got.bucket(spec_only) == "review"
    assert got.bucket(neither) is None
    assert got.bucket(other_title) == "review"  # the title names no 3: a doubt
    # a description-only mention is not in the include half
    assert not got.include.matches(described)


def test_submittal_rule_leaves_resolve_in_catalog():
    cat = sctx().catalog
    base = presets.submittal_increment_base_filter(2, INC)
    from backend.conditions.model import referenced_fields
    keys = referenced_fields(base["include"]) | referenced_fields(base["review"])
    assert keys == {"title", "description", "specTitle"}
    assert all(kind_of(k, cat) is not None for k in keys)
    with pytest.raises(ValueError):
        presets.submittal_increment_base_filter(9, INC)


def test_all_submittals_preset_has_no_review():
    view = presets.all_submittals_view(submittal_fields.default_columns())
    assert view["base_filter"] is None
    assert view["filter"]["kind"] == "submittal"
    got = compile_condition(view["filter"], sctx())
    assert not isinstance(got, CompileError)


# ====================================================================== scope

def test_submittal_default_scope_all(memory_store):
    store = memory_store
    store.create_project(P, "Kinds", "acc", "admin@nya.com")
    cond = cproject.scope_condition({}, kind="submittal")
    assert cond == {"v": 1, "kind": "submittal", "root": {"all": []}}
    assert cproject.stored_scope(store, P, "submittal") == cond
    got = cproject.scope_predicate(store, P, kind="submittal")
    assert not isinstance(got, CompileError), got
    fn, h = got
    nm = names()
    assert all(fn(engine_data(srow(s, state=st), nm)) for s, st in (
        ("1", "in_review"), ("2", "closed"), ("3", "unknown")))
    # never the RFI legacy rule (status in open + assignedTo connection)
    assert "assignedTo" not in repr(cond) and "status" not in repr(cond)


def test_submittal_scope_record_fields_only(memory_store):
    store = memory_store
    store.create_project(P, "Kinds", "acc", "admin@nya.com")
    store.put_settings_doc(P, "scope:submittal", scond(
        {"field": "ballInCourt", "op": "contains", "values": ["Ann"]}), 0, "admin@nya.com")
    got = cproject.scope_predicate(store, P, kind="submittal")
    assert isinstance(got, CompileError) and got.messages == (cproject.SCOPE_RECORD_ONLY,)
    store.put_settings_doc(P, "scope:submittal", scond(
        {"none": [{"field": "package", "op": "in", "values": ["Steel package"]}]}), 1,
        "admin@nya.com")
    fn, _ = cproject.scope_predicate(store, P, kind="submittal")
    assert not fn({"package": "Steel package"}) and fn({"package": "Other"})


# ====================================================================== client deadline

def test_settings_wait_fits_client_deadline():
    import backend.app_conditions as ac
    assert ac.SUBMITTAL_SETTINGS_LOCK_WAIT + ac.REDERIVE_BUDGET_SECONDS <= 100
    setup_js = Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "setup.js"
    m = re.search(r"SUBMITTAL_SETTINGS_TIMEOUT_MS\s*=\s*([\d_]+)",
                  setup_js.read_text(encoding="utf-8"))
    assert m is not None
    assert int(m.group(1).replace("_", "")) >= 120000


def _with_package_raw(row: SubmittalRow, raw: dict) -> SubmittalRow:
    import dataclasses
    data = {**row.item.data, "source": {"name": "fake", "raw": raw}}
    return dataclasses.replace(row, item=dataclasses.replace(row.item, data=data))


def test_package_condition_matches_id_and_legacy_name():
    """Packages are keyed by id (titles repeat). A condition holding the id matches a record
    stored with the id and one stored with the name before (its payload's `packageId`); a
    condition saved with a name before still matches the record now stored with the id."""
    nm = names()
    new = _with_package_raw(srow("1", package="pk1"),
                            {"packageId": "pk1", "packageTitle": "Steel package"})
    legacy = _with_package_raw(srow("2", package="Steel package"),
                               {"packageId": "pk1", "packageTitle": "Steel package"})
    legacy_no_key = srow("3", package="Steel package")
    other = _with_package_raw(srow("4", package="pk2"),
                              {"packageId": "pk2", "packageTitle": "Concrete package"})
    unset = _with_package_raw(srow("5"), {"packageTitle": "Steel package"})
    rows = [engine_data(r, nm) for r in (new, legacy, legacy_no_key, other, unset)]

    def ids(values):
        got = compile_condition(scond({"field": "package", "op": "in", "values": values}),
                                sctx())
        assert not isinstance(got, CompileError), got
        return [d["id"] for d in rows if got.matches(d)]
    assert ids(["pk1"]) == ["1", "2", "3"]  # "3": by the option's name (no key stored)
    assert ids(["Steel package"]) == ["1", "2", "3"]
    assert ids(["pk2"]) == ["4"]
    # duplicate titles: the second option reads "Doors (2)", a record stored with the name
    # before still matches its id through the payload's key
    dup = {**LOOKUPS, "packages": {"pd1": "Doors", "pd2": "Doors"}}
    old_doors = engine_data(_with_package_raw(srow("6", package="Doors"),
                                              {"packageId": "pd2", "packageTitle": "Doors"}),
                            nm)
    got = compile_condition(scond({"field": "package", "op": "in", "values": ["pd2"]}),
                            sctx(dup))
    assert not isinstance(got, CompileError), got
    assert got.matches(old_doors)
