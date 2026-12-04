"""backend.catalog_legacy: the legacy catalog source (fieldList.json + learned labels) must
name every field and option exactly as today's `backend.fields` helpers do."""
from __future__ import annotations

import re

import pytest

from backend import fields
from tests import fixtures as fx
from backend.catalog import load_catalog
from backend.catalog_legacy import legacy_catalog, legacy_rows

PID = "legacy-1"
INCREMENT = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
TRADE = "20860698-83f4-4cd7-9268-12a26b829820"
CCD_NO = "eb5a579a-543a-4241-ac84-c12be28a7d67"
NEW_ATTR = "c0000000-0000-0000-0000-000000000001"
OPT_ONLY_ATTR = "c0000000-0000-0000-0000-000000000002"
NEW_OPT = "d0000000-0000-0000-0000-000000000001"
NEW_OPT2 = "d0000000-0000-0000-0000-000000000002"
INC10 = "d0000000-0000-0000-0000-000000000010"
WEBCOR = "3cdac403-6f2e-4aaa-a55b-8f818f210252"

# Learned labels (an ACC export import): a new field with options, a field the list already
# names (list wins), an option the list names (list wins), a new option on a list field, a
# new Increment option, and options of a field whose name was never learned.
LEARNED = {
    "attributes": {NEW_ATTR: "Impact To Ongoing Work", TRADE: "Trade (export name)",
                   CCD_NO: "CCD number (export)"},
    "options": {NEW_ATTR: {NEW_OPT: "Yes", NEW_OPT2: "No"},
                TRADE: {WEBCOR: "Webcor (export)", NEW_OPT: "New Partner"},
                INCREMENT: {INC10: "INC 10"},
                OPT_ONLY_ATTR: {NEW_OPT: "Orphan option"}},
}


def _nonempty(m: dict) -> dict:
    # Reconciliation: today's `fields.option_labels` keeps an empty map for a `custom_groups`
    # entry without options; `Catalog.option_labels` leaves such fields out. Both mean "no
    # named option" to every consumer (`.get(key, {})`), so empty maps are filtered here.
    return {k: v for k, v in m.items() if v}


@pytest.fixture
def store(memory_store):
    memory_store.create_project(PID, "Legacy", "acc", "x@nyase.com")
    return memory_store


@pytest.mark.parametrize("learned", [{}, LEARNED], ids=["field-list-only", "learned"])
def test_legacy_names_equal_today(store, learned):
    if learned:
        store.merge_attribute_labels(PID, learned["attributes"], learned["options"])
    got = store.get_attribute_labels(PID)
    catalog = legacy_catalog(store, PID)
    assert catalog.attribute_names() == fields.attribute_labels(got)
    assert catalog.option_labels() == _nonempty(fields.option_labels(got))


def test_legacy_field_list_wins_over_learned(store):
    store.merge_attribute_labels(PID, LEARNED["attributes"], LEARNED["options"])
    catalog = legacy_catalog(store, PID)
    trade = catalog.field(TRADE)
    assert (trade.name, trade.name_source) == ("Trade Partner", "manual")
    assert trade.option(WEBCOR).name == "Webcor Concrete"
    assert trade.option(NEW_OPT).name_source == "import"
    assert catalog.field(NEW_ATTR).name_source == "import"
    assert catalog.field(OPT_ONLY_ATTR).name is None  # options only: named options, no name


@pytest.mark.parametrize("learned", [{}, LEARNED], ids=["field-list-only", "learned"])
def test_legacy_visible_set_equals_field_catalog(learned):
    catalog = legacy_catalog_from(learned)
    got = {(f.key, f.name) for f in catalog.visible_fields() if f.name}
    assert got == {(g["key"], g["label"]) for g in fields.field_catalog(learned)}
    # an unnamed field is shown too, under its neutral label (never hidden for lack of a name)
    unnamed = [f for f in catalog.visible_fields() if not f.name]
    labels = [f.label for f in unnamed]
    assert len(set(labels)) == len(labels)
    assert all(re.fullmatch(r"Unnamed field [1-9]\d*", label) for label in labels)


def test_legacy_visible_types_and_categories_equal_field_catalog():
    catalog = legacy_catalog_from(LEARNED)
    got = {(f.key, f.name, f.type, f.category) for f in catalog.visible_fields() if f.name}
    assert got == {(g["key"], g["label"], g["type"], g["category"])
                   for g in fields.field_catalog(LEARNED)}


def test_legacy_increment_options_superset_of_field_list():
    catalog = legacy_catalog_from(LEARNED)
    inc = {o.id: o.name for o in catalog.field(INCREMENT).options}
    assert inc.items() >= fields.increment_options(fx.INCREMENT_ATTR).items()
    assert inc[INC10] == "INC 10"  # learned, but views still read fields.increment_options


def test_legacy_rows_shape_and_value_kind():
    rows = legacy_rows(LEARNED)
    by_key = {r["field_key"]: r for r in rows["fields"]}
    assert all(r["origin"] == "custom" and r["hidden"] is False for r in rows["fields"])
    assert by_key[INCREMENT]["value_kind"] == "options"
    assert by_key[CCD_NO]["value_kind"] == "unknown"
    assert by_key[NEW_ATTR]["value_kind"] == "options"
    assert by_key[CCD_NO]["name_manual"] == "CCD #, NMA/ACD #"
    assert by_key[CCD_NO]["name_import"] == "CCD number (export)"
    opts = {(o["field_key"], o["option_id"]): o for o in rows["options"]}
    assert opts[(TRADE, WEBCOR)]["name_manual"] == "Webcor Concrete"
    assert opts[(TRADE, WEBCOR)]["name_import"] == "Webcor (export)"
    assert opts[(NEW_ATTR, NEW_OPT)]["name_manual"] is None


def test_legacy_rows_skip_invalid_names():
    rows = legacy_rows({"attributes": {NEW_ATTR: "   "}, "options": {NEW_ATTR: {NEW_OPT: ""}}})
    by_key = {r["field_key"]: r for r in rows["fields"]}
    assert NEW_ATTR not in by_key
    assert not any(o["field_key"] == NEW_ATTR for o in rows["options"])


def test_load_catalog_legacy_source(store):
    store.set_config(PID, "rfi_types", {"t1": "General"})
    catalog = load_catalog(store, PID, source="legacy")
    assert catalog.version == -1
    assert catalog.field(INCREMENT).name == "Increment"
    assert [(o.id, o.name) for o in catalog.field("rfiTypeId").options] == [("t1", "General")]


def legacy_catalog_from(learned: dict):
    class _Store:
        def get_attribute_labels(self, project_id):
            return learned

        def get_config(self, project_id, key):
            return None

    return legacy_catalog(_Store(), PID)
