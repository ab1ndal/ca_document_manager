"""backend.catalog: the per-project field catalog read interface (pure build + store load)."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from backend import catalog as cat_mod
from backend.acc.fields import BUILTIN_RFI_FIELDS, STATUS_OPTIONS
from backend.catalog import (UNLABELLED_OPTION, Catalog, CatalogField, Resolution, Usage,
                             build_catalog, catalog_json, catalog_usage, default_source,
                             load_catalog)
from backend.store import DiscoveredField
from tests import fixtures as fx

PID = "cat-1"
ATTR = "a0000000-0000-0000-0000-000000000001"
ATTR2 = "a0000000-0000-0000-0000-000000000002"
ATTR3 = "a0000000-0000-0000-0000-000000000003"
OPT1 = "b0000000-0000-0000-0000-000000000001"
OPT2 = "b0000000-0000-0000-0000-000000000002"
OPT3 = "b0000000-0000-0000-0000-000000000003"
T0 = datetime(2026, 11, 1, tzinfo=UTC)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def frow(key, *, sync=None, imp=None, manual=None, kind="unknown", hidden=False,
         origin="custom", first=None):
    return {"field_key": key, "origin": origin, "name_sync": sync, "name_import": imp,
            "name_manual": manual, "value_kind": kind, "hidden": hidden,
            "first_seen_at": first, "last_seen_at": first, "updated_at": T0, "updated_by": "t"}


def orow(key, oid, *, sync=None, imp=None, manual=None, hidden=False, first=None):
    return {"field_key": key, "option_id": oid, "name_sync": sync, "name_import": imp,
            "name_manual": manual, "hidden": hidden, "first_seen_at": first,
            "last_seen_at": first, "updated_at": T0, "updated_by": "t"}


def build(fields=(), options=(), version=3, rfi_types=None) -> Catalog:
    return build_catalog(PID, "rfi", {"version": version, "fields": list(fields),
                                      "options": list(options)}, rfi_types or {})


def increment_catalog(**opt_kwargs) -> CatalogField:
    c = build([frow(ATTR, manual="Increment", kind="options")],
              [orow(ATTR, OPT1, manual="INC 3", **opt_kwargs), orow(ATTR, OPT2)])
    return c.field(ATTR)


# ---------------------------------------------------------------- names and visibility

def test_name_precedence_manual_import_sync():
    c = build([frow(ATTR, sync="S", imp="I", manual="M"), frow(ATTR2, sync="S", imp="I"),
               frow(ATTR3, sync="S")])
    assert (c.field(ATTR).name, c.field(ATTR).name_source) == ("M", "manual")
    assert (c.field(ATTR2).name, c.field(ATTR2).name_source) == ("I", "import")
    assert (c.field(ATTR3).name, c.field(ATTR3).name_source) == ("S", "sync")
    c = build([frow(ATTR)], [orow(ATTR, OPT1, sync="s", imp="i")])
    opt = c.field(ATTR).option(OPT1)
    assert (opt.name, opt.name_source) == ("i", "import")
    unnamed = c.field(ATTR)
    assert (unnamed.name, unnamed.name_source) == (None, None)


def test_clear_manual_falls_back_to_import(memory_store):
    s = memory_store
    s.create_project(PID, "Catalog", "acc", "x@nyase.com")
    s.set_catalog_names(PID, "rfi", "import", {ATTR: "From export"}, {}, "import")
    v = s.update_catalog_field(PID, "rfi", ATTR, name="By hand", expected_version=1, by="a@x")
    c = load_catalog(s, PID, source="catalog")
    assert (c.field(ATTR).name, c.field(ATTR).name_source) == ("By hand", "manual")
    s.update_catalog_field(PID, "rfi", ATTR, name=None, expected_version=v, by="a@x")
    c = load_catalog(s, PID, source="catalog")
    assert (c.field(ATTR).name, c.field(ATTR).name_source) == ("From export", "import")


def test_visibility_only_hidden_hides():
    """User rule: hidden info is read as missing info, so an unnamed field is shown (under a
    neutral label); only an admin's hide hides."""
    c = build([frow(ATTR, manual="Named"), frow(ATTR2), frow(ATTR3, manual="Hid", hidden=True),
               frow("title", origin="builtin", hidden=True)])
    assert c.field(ATTR).visible
    assert c.field(ATTR2).visible and c.field(ATTR2).unnamed
    assert c.field(ATTR2).label == "Unnamed field 2"  # its place among all custom fields
    assert not c.field(ATTR3).visible
    assert not c.field("title").visible and c.field("title").hidden
    keys = [f.key for f in c.visible_fields()]
    assert ATTR in keys and ATTR2 in keys and ATTR3 not in keys and "title" not in keys
    assert "question" in keys
    assert c.field("nope") is None


# ---------------------------------------------------------------- ordering

def test_natural_option_sort():
    c = build([frow(ATTR, manual="Increment")],
              [orow(ATTR, OPT1, manual="INC 10"), orow(ATTR, OPT2, manual="inc 2"),
               orow(ATTR, OPT3), orow(ATTR, "c0000000-0000-0000-0000-000000000001",
                                     manual="INC 1")])
    assert [o.name for o in c.field(ATTR).options] == ["INC 1", "inc 2", "INC 10", None]


def test_builtins_first_then_custom_by_name():
    c = build([frow(ATTR, manual="Zeta 10"), frow(ATTR2, imp="Zeta 9"),
               frow(ATTR3, first=T0 + timedelta(days=1)),
               frow("d0000000-0000-0000-0000-000000000001", first=T0),
               frow("d0000000-0000-0000-0000-000000000002", sync="alpha")])
    builtin = [f["key"] for f in BUILTIN_RFI_FIELDS]
    keys = [f.key for f in c.fields]
    assert keys[:len(builtin)] == builtin
    assert keys[len(builtin):] == ["d0000000-0000-0000-0000-000000000002", ATTR2, ATTR,
                                   "d0000000-0000-0000-0000-000000000001", ATTR3]
    f = c.field(ATTR)
    assert (f.origin, f.type, f.category) == ("custom", "string", "customAttributes")
    status = c.field("status")
    assert (status.origin, status.name, status.name_source, status.value_kind) == (
        "builtin", "Status", "builtin", "options")


def test_unnamed_numbering_stable_by_first_seen_then_key():
    """"Unnamed field N" is the place among all custom fields (first seen, then key), whatever
    order the rows come in; ids are never shown."""
    rows = [frow(ATTR3, first=T0 + timedelta(days=2)), frow(ATTR, first=T0),
            frow(ATTR2, first=T0), frow("d0000000-0000-0000-0000-000000000001", manual="Named")]
    c = build(rows)
    assert [(f.key, f.label) for f in c.unnamed_fields()] == [
        (ATTR, "Unnamed field 1"), (ATTR2, "Unnamed field 2"), (ATTR3, "Unnamed field 3")]
    again = build(list(reversed(rows)))
    assert {f.key: f.label for f in again.unnamed_fields()} == {
        f.key: f.label for f in c.unnamed_fields()}
    assert c.attribute_labels()[ATTR2] == "Unnamed field 2"
    assert ATTR2 not in c.attribute_names()  # names (for matching) stay real names only
    # a hidden unnamed field keeps its number but is not listed as needing a name
    hid = build([frow(ATTR, first=T0, hidden=True), frow(ATTR2, first=T0)])
    assert hid.field(ATTR2).label == "Unnamed field 2"
    assert [f.key for f in hid.unnamed_fields()] == [ATTR2]


def test_unnamed_options_numbered_per_field_by_first_seen():
    c = build([frow(ATTR, manual="Trade", kind="options"), frow(ATTR2, kind="options")],
              [orow(ATTR, OPT3, first=T0 + timedelta(days=1)), orow(ATTR, OPT2, first=T0),
               orow(ATTR, OPT1, manual="Schuff"), orow(ATTR2, OPT1, first=T0)])
    assert [o.label for o in c.field(ATTR).options] == [
        "Schuff", "Unnamed option 1", "Unnamed option 2"]
    assert c.field(ATTR).option(OPT3).label == "Unnamed option 2"
    assert c.field(ATTR2).option(OPT1).label == "Unnamed option 1"  # per field
    assert c.option_display_labels() == {
        ATTR: {OPT1: "Schuff", OPT2: "Unnamed option 1", OPT3: "Unnamed option 2"},
        ATTR2: {OPT1: "Unnamed option 1"}}
    assert c.option_labels() == {ATTR: {OPT1: "Schuff"}}  # matching: real names only


def test_naming_one_field_or_option_keeps_the_others_numbers(memory_store):
    """Numbers are positions among all custom fields (options: among the field's options) by
    first seen, then id; naming one leaves a gap instead of renumbering the rest (table,
    export headers, condition text and setup list would all shift)."""
    s = memory_store
    s.create_project(PID, "Catalog", "acc", "x@nyase.com")
    s.record_discovered(PID, "rfi", {
        ATTR: DiscoveredField(kinds={"text"}, options=set())}, T0)
    s.record_discovered(PID, "rfi", {
        ATTR2: DiscoveredField(kinds={"options"}, options={OPT1})}, T0 + timedelta(days=1))
    s.record_discovered(PID, "rfi", {
        ATTR2: DiscoveredField(kinds={"options"}, options={OPT2})}, T0 + timedelta(days=2))
    c = load_catalog(s, PID, source="catalog")
    assert (c.field(ATTR).label, c.field(ATTR2).label) == ("Unnamed field 1", "Unnamed field 2")
    assert [o.label for o in c.field(ATTR2).options] == ["Unnamed option 1", "Unnamed option 2"]
    v = s.get_catalog(PID, "rfi")["version"]
    v = s.update_catalog_field(PID, "rfi", ATTR, name="Vendor ref", expected_version=v, by="a@x")
    s.update_catalog_option(PID, "rfi", ATTR2, OPT1, name="Schuff", expected_version=v, by="a@x")
    c = load_catalog(s, PID, source="catalog")
    assert c.field(ATTR2).label == "Unnamed field 2"
    assert c.field(ATTR2).option(OPT2).label == "Unnamed option 2"
    assert catalog_json(c)["fields"][-1]["label"] == "Unnamed field 2"


def test_date_kind_custom_field_is_date_type():
    c = build([frow(ATTR, kind="date"), frow(ATTR2, kind="number", manual="Count")])
    assert c.field(ATTR).type == "date" and c.field(ATTR2).type == "string"
    assert c.date_keys() == frozenset({ATTR})


def test_catalog_json_counts_unnamed_fields_seen_with_values():
    c = build([frow(ATTR, first=T0), frow(ATTR2, first=T0, hidden=True), frow(ATTR3),
               frow("d0000000-0000-0000-0000-000000000001", manual="Named", first=T0)])
    assert catalog_json(c)["unnamedFields"] == 1
    assert catalog_json(c, all_=True)["unnamedFields"] == 1


def test_no_uuid_in_any_catalog_label():
    """An id that leaked into a name column counts as no name, so no label is ever an id."""
    c = build([frow(ATTR, first=T0), frow(ATTR2, sync=ATTR2)],
              [orow(ATTR, OPT1, imp=OPT1), orow(ATTR, OPT2, first=T0)], rfi_types=fx.RFI_TYPES)
    assert c.field(ATTR2).unnamed and c.field(ATTR).option(OPT1).name is None
    labels = [f.label for f in c.fields] + [o.label for f in c.fields for o in f.options]
    labels += list(c.attribute_labels().values())
    labels += [v for m in c.option_display_labels().values() for v in m.values()]
    for f in catalog_json(c, all_=True)["fields"]:
        labels.append(f["label"])
        labels += [o["label"] for o in f["options"]]
    assert labels and not [x for x in labels if UUID_RE.search(x)]


def test_rfi_type_options_from_config():
    c = build(rfi_types=fx.RFI_TYPES)
    f = c.field("rfiTypeId")
    assert {o.id: o.name for o in f.options} == {
        fx.TYPE_INC3: "INC 3 - Structural RFI", fx.TYPE_INC2: "INC 2 - Structural RFI",
        fx.TYPE_DEFAULT: "Default RFI workflow"}
    assert {o.name_source for o in f.options} == {"sync"}
    assert [o.name for o in f.options][0] == "Default RFI workflow"  # natural sort
    assert build().field("rfiTypeId").options == ()


def test_status_options_named():
    f = build().field("status")
    assert [(o.id, o.name) for o in f.options] == list(STATUS_OPTIONS)
    assert {o.name_source for o in f.options} == {"builtin"}
    assert f.option_text("openRev1") == "Open (Rev. 1)"
    assert build().field("priority").options == ()


def test_custom_rows_with_builtin_or_reserved_keys_ignored():
    c = build([frow("daysOpen", manual="Days"), frow("status", manual="Mine")])
    assert c.field("daysOpen") is None
    assert c.field("status").name == "Status"
    assert sum(1 for f in c.fields if f.key == "status") == 1


# ---------------------------------------------------------------- resolve / text

def test_resolve_named_unnamed_unknown():
    c = build([frow(ATTR, manual="Increment")], [orow(ATTR, OPT1, imp="INC 1"), orow(ATTR, OPT2)])
    r = c.resolve(ATTR, [OPT1, OPT2, OPT3, OPT1])
    assert isinstance(r, Resolution)
    assert r.field is c.field(ATTR)
    assert r.named == {OPT1: "INC 1"}
    assert r.unnamed == [OPT2]
    assert r.unknown == [OPT3]
    r = c.resolve("not-a-field", [OPT1])
    assert (r.field, r.named, r.unnamed, r.unknown) == (None, {}, [], [OPT1])


def test_option_text_neutral():
    f = increment_catalog()
    assert f.option_text(OPT1) == "INC 3"
    assert f.option_text(OPT2) == "Unnamed option 2"  # known, unnamed: numbered by place
    assert f.option_text(OPT3) == UNLABELLED_OPTION == "Unnamed option"  # unknown id


# ---------------------------------------------------------------- option matching

def test_matches_option_id_exact_case_sensitive():
    f = increment_catalog()
    assert f.matches_option(OPT1, OPT1)
    assert not f.matches_option(OPT1, OPT1.upper())
    assert not f.matches_option(OPT1, OPT2)
    assert not f.matches_option(OPT1, None)
    assert not f.matches_option(OPT1, 3)


def test_matches_option_label_folded():
    f = increment_catalog()
    assert f.matches_option(OPT1, "  inc   3 ")
    assert f.matches_option(OPT1, "INC 3")
    assert not f.matches_option(OPT1, "INC-3")
    assert not f.matches_option(OPT1, "INC 30")


def test_matches_option_unnamed_id_only():
    f = increment_catalog()
    assert f.matches_option(OPT2, OPT2)
    assert not f.matches_option(OPT2, "")
    assert not f.matches_option(OPT2, "Unnamed option")
    assert not f.matches_option(OPT3, "anything")  # unknown option: id only
    assert f.matches_option(OPT3, OPT3)


def test_matches_option_hidden_still_matches():
    f = increment_catalog(hidden=True)
    assert f.option(OPT1).hidden
    assert f.matches_option(OPT1, OPT1)
    assert f.matches_option(OPT1, "inc 3")


def test_matches_option_after_rename():
    before = increment_catalog()
    after = build([frow(ATTR, manual="Increment")],
                  [orow(ATTR, OPT1, manual="Increment 3"), orow(ATTR, OPT2)]).field(ATTR)
    assert before.matches_option(OPT1, "INC 3")
    assert not after.matches_option(OPT1, "INC 3")
    assert after.matches_option(OPT1, "increment  3")
    assert after.matches_option(OPT1, OPT1)


# ---------------------------------------------------------------- name maps

def test_attribute_names_include_hidden_named_only():
    c = build([frow(ATTR, manual="Increment", hidden=True), frow(ATTR2), frow(ATTR3, sync="S")],
              [orow(ATTR, OPT1, manual="INC 1", hidden=True), orow(ATTR, OPT2),
               orow(ATTR2, OPT3)])
    assert c.attribute_names() == {ATTR: "Increment", ATTR3: "S"}
    assert c.option_labels() == {ATTR: {OPT1: "INC 1"}}


# ---------------------------------------------------------------- JSON

def test_catalog_json_visible_vs_all_has_no_unnamed_in_visible():
    c = build([frow(ATTR, manual="Increment", kind="options"), frow(ATTR2),
               frow(ATTR3, manual="Hidden one", hidden=True)],
              [orow(ATTR, OPT1, manual="INC 1"), orow(ATTR, OPT2),
               orow(ATTR, OPT3, manual="INC 9", hidden=True)], version=42)
    vis = catalog_json(c)
    assert (vis["projectId"], vis["itemKind"], vis["version"]) == (PID, "rfi", 42)
    by_key = {f["key"]: f for f in vis["fields"]}
    assert ATTR3 not in by_key  # hidden by an admin
    assert by_key[ATTR2]["name"] is None and by_key[ATTR2]["unnamed"] is True
    assert by_key[ATTR2]["label"] == "Unnamed field 2"
    inc = by_key[ATTR]
    assert inc == {"key": ATTR, "origin": "custom", "name": "Increment", "label": "Increment",
                   "unnamed": False, "nameSource": "manual",
                   "type": "string", "valueKind": "options", "category": "customAttributes",
                   "hidden": False,
                   "options": [{"id": OPT1, "name": "INC 1", "label": "INC 1", "unnamed": False,
                                "nameSource": "manual", "hidden": False},
                               {"id": OPT2, "name": None, "label": "Unnamed option 2",
                                "unnamed": True, "nameSource": None, "hidden": False}]}
    assert by_key["status"]["options"][0] == {"id": "draft", "name": "Draft", "label": "Draft",
                                              "unnamed": False, "nameSource": "builtin",
                                              "hidden": False}
    assert all(f["label"] and not UUID_RE.search(f["label"]) for f in vis["fields"])
    assert vis["unnamedFields"] == 0  # ATTR2 was never seen carrying a value
    assert "usage" not in inc
    json.dumps(vis)

    usage = {ATTR: Usage(2, ("05891", "05887"), ()),
             f"{ATTR}\x00{OPT1}": Usage(1, ("05891",), ())}
    full = catalog_json(c, all_=True, usage=usage)
    by_key = {f["key"]: f for f in full["fields"]}
    assert by_key[ATTR2]["name"] is None and by_key[ATTR2]["nameSource"] is None
    assert by_key[ATTR3]["hidden"] is True
    assert [o["id"] for o in by_key[ATTR]["options"]] == [OPT1, OPT3, OPT2]
    assert by_key[ATTR]["usage"] == {"rfis": 2, "examples": ["05891", "05887"], "samples": []}
    assert by_key[ATTR]["options"][0]["usage"] == {"rfis": 1, "examples": ["05891"],
                                                   "samples": []}
    assert by_key[ATTR2]["usage"] == {"rfis": 0, "examples": [], "samples": []}
    json.dumps(full)


# ---------------------------------------------------------------- usage

def _attr(aid, *values):
    return {"id": aid, "values": list(values)}


def test_catalog_usage_counts_examples_samples(memory_store):
    s = memory_store
    s.create_project(PID, "Catalog", "acc", "x@nyase.com")
    s.record_discovered(PID, "rfi", {
        ATTR: DiscoveredField(kinds={"options"}, options={OPT1, OPT2}),
        ATTR2: DiscoveredField(kinds={"text"}, options=set())}, T0)
    rows = [
        fx.make_rfi(customIdentifier="05887", customAttributes=[_attr(ATTR, OPT1),
                                                                _attr(ATTR2, "Level 1")]),
        fx.make_rfi(customIdentifier="05891", customAttributes=[_attr(ATTR, OPT1, OPT2),
                                                                _attr(ATTR2, "Level 2")]),
        fx.make_rfi(customIdentifier="05900", customAttributes=[_attr(ATTR, OPT2),
                                                                _attr(ATTR2, "Level 1")]),
        fx.make_rfi(customIdentifier="05950", customAttributes=[_attr(ATTR2, OPT3),
                                                                _attr(ATTR, "")]),
        fx.make_rfi(customIdentifier="05960", customAttributes=[_attr(ATTR2, "Level 4")]),
        fx.make_rfi(customIdentifier="05970", customAttributes=[_attr(ATTR2, "Level 5")]),
    ]
    s.upsert_detail_rows(PID, rows)
    u = catalog_usage(s, PID)
    assert u[ATTR] == Usage(3, ("05900", "05891"), ())  # options field: no samples
    assert u[f"{ATTR}\x00{OPT1}"] == Usage(2, ("05891", "05887"), ())
    assert u[f"{ATTR}\x00{OPT2}"] == Usage(2, ("05900", "05891"), ())
    assert u[ATTR2].rfis == 6
    assert u[ATTR2].examples == ("05970", "05960")
    assert len(u[ATTR2].samples) == 3
    assert len(set(u[ATTR2].samples)) == 3
    assert all(not UUID_RE.fullmatch(x) for x in u[ATTR2].samples)
    assert set(u[ATTR2].samples) <= {"Level 1", "Level 2", "Level 4", "Level 5"}
    assert catalog_usage(s, "other-project") == {}


# ---------------------------------------------------------------- source switch / load

def test_default_source_env(monkeypatch):
    monkeypatch.delenv("FIELD_CATALOG_SOURCE", raising=False)
    assert default_source() == "catalog"
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "catalog")
    assert default_source() == "catalog"
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "bogus")
    with pytest.raises(ValueError):
        default_source()


def test_load_catalog_catalog_source(memory_store, monkeypatch):
    s = memory_store
    s.create_project(PID, "Catalog", "acc", "x@nyase.com")
    s.set_config(PID, "rfi_types", {fx.TYPE_INC3: "INC 3 - Structural RFI"})
    s.set_catalog_names(PID, "rfi", "import", {ATTR: "Increment"}, {ATTR: {OPT1: "INC 1"}},
                        "import")
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "catalog")
    c = load_catalog(s, PID)
    assert (c.project_id, c.item_kind, c.version) == (PID, "rfi", 1)
    assert c.attribute_names() == {ATTR: "Increment"}
    assert c.field("rfiTypeId").option_text(fx.TYPE_INC3) == "INC 3 - Structural RFI"
    with pytest.raises(ValueError):
        load_catalog(s, PID, source="bogus")


def test_load_catalog_legacy_source_delegates(memory_store, monkeypatch):
    sentinel = build()
    calls = []

    class FakeLegacy:
        @staticmethod
        def legacy_catalog(store, pid):
            calls.append((store, pid))
            return sentinel

    import sys
    monkeypatch.setitem(sys.modules, "backend.catalog_legacy", FakeLegacy)
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "legacy")
    assert load_catalog(memory_store, PID) is sentinel
    assert calls == [(memory_store, PID)]


def test_catalog_module_has_no_increment_policy():
    # User decision: Increment options stay field-list-only until piece 3; the catalog
    # offers names, never an increment-option map of its own.
    assert not [n for n in dir(cat_mod) if "increment" in n.lower()]
