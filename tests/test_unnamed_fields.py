"""Unnamed ACC custom fields are shown, never hidden for lack of a name (user rule: "hidden info
will be treated as missing info"), under stable neutral labels and never as their ids; date
fields ACC stores as epoch milliseconds read as dates."""
from __future__ import annotations

import re
from datetime import UTC, date, datetime

import pytest

from backend.acc.fields import discover_rfi, infer_value_kind
from backend.app_conditions import schema_json
from backend.catalog import catalog_usage, load_catalog
from backend.conditions import fields as cfields
from backend.discovery import rescan
from backend.fields import date_value_text, epoch_ms_date, flatten_custom_attributes
from backend.history import activity_timeline
from backend.inc3_log import log_row
from backend.store import DiscoveredField
from backend.views import ViewService
from tests import fixtures as fx
from tests.fakes import force_conditions_mode
from tests.test_activity import entry
from tests.test_views import ALICE, P, row_of, seed

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
TEXT_ATTR = "aaaaaaaa-0000-4000-8000-000000000001"     # unnamed free text
OPTION_ATTR = "aaaaaaaa-0000-4000-8000-000000000002"   # unnamed dropdown
DATE_ATTR = "aaaaaaaa-0000-4000-8000-000000000003"     # unnamed, epoch-ms dates
NAMED_ATTR = "aaaaaaaa-0000-4000-8000-000000000004"
OPT_A = "bbbbbbbb-0000-4000-8000-000000000001"
OPT_B = "bbbbbbbb-0000-4000-8000-000000000002"
OCT_30 = 1793318400000  # 2026-10-30T00:00:00Z, as ACC stores a date picker value
T0 = datetime(2026, 11, 1, tzinfo=UTC)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def no_uuid(obj, allowed=()) -> list[str]:
    return [s for s in _strings(obj) if UUID_RE.search(s) and s not in allowed]


# ---------------------------------------------------------------- epoch-ms dates

@pytest.mark.parametrize("value, day", [
    (OCT_30, date(2026, 10, 30)), (float(OCT_30), date(2026, 10, 30)),
    (OCT_30 + 86_400_000, date(2026, 10, 31)),
    # Only numbers at midnight UTC (how ACC stores a date-only value) are dates: a 13-digit
    # code ("PO 2024010112345") or an ordinary large number is not.
    (str(OCT_30), None), (" 1793318400000 ", None), ("2024010112345", None),
    (2024010112345, None), (OCT_30 + 25 * 3600 * 1000, None), (OCT_30 + 1, None),
    (-OCT_30, None), (-86_400_000 * 20_000, None), (86_400_000 * 11, None),
    (999_999_999_999, None), (10 ** 13, None), (86_400_000 * 120_000, None),
    (1793318400000.5, None), (True, None),
    ("2026-10-30", None), ("12345", None), (42, None), (None, None)])
def test_epoch_ms_date(value, day):
    assert epoch_ms_date(value) == day


def test_date_value_text_and_kind():
    assert date_value_text(OCT_30) == "2026-10-30"
    assert date_value_text("2026-10-30T00:00:00Z") == "2026-10-30T00:00:00Z"
    assert infer_value_kind(OCT_30) == "date"
    assert infer_value_kind(float(OCT_30)) == "date"
    assert infer_value_kind(str(OCT_30)) == "number"     # text is never an epoch date
    assert infer_value_kind("2024010112345") == "number"  # a 13-digit code
    assert infer_value_kind(2024010112345) == "number"    # not midnight UTC
    assert infer_value_kind(OCT_30 + 1) == "number"
    assert infer_value_kind(42) == "number"
    found = discover_rfi({"customAttributes": [{"id": DATE_ATTR, "values": [OCT_30]}]})
    assert found[DATE_ATTR].kinds == {"date"}


def test_rescan_turns_a_number_field_of_epoch_values_into_a_date_field(memory_store):
    """UCSF: a field recorded as `number` before epoch ms were read as dates becomes `date`
    on the next rescan (stored RFI data is never changed)."""
    s = memory_store
    s.create_project(P, "Dates", "acc", "x@nyase.com")
    force_conditions_mode(s, P, "legacy")  # legacy path until Phase C
    s.record_discovered(P, "rfi", {DATE_ATTR: DiscoveredField(kinds={"number"}, options=set())}, T0)
    assert load_catalog(s, P, source="catalog").field(DATE_ATTR).value_kind == "number"
    rfi = fx.make_rfi(customAttributes=[{"id": DATE_ATTR, "values": [OCT_30]}])
    s.upsert_detail_rows(P, [rfi])
    rescan(s, P, T0)
    f = load_catalog(s, P, source="catalog").field(DATE_ATTR)
    assert (f.value_kind, f.type) == ("date", "date")
    assert s.get_rfi(P, rfi["id"]).data["customAttributes"][0]["values"] == [OCT_30]


def _sync_batch(s, values, at):
    """One incremental sync batch: discover the RFIs' custom fields and record them."""
    found = discover_rfi({"customAttributes": [{"id": DATE_ATTR, "values": list(values)}]})
    s.record_discovered(P, "rfi", found, at)
    return load_catalog(s, P, source="catalog").field(DATE_ATTR).value_kind


def test_one_large_number_does_not_turn_a_number_field_into_a_date(memory_store):
    """A batch with one ordinary 13-digit number (not on a whole UTC day) leaves a number field
    a number, so the next ordinary number cannot widen it to text for good."""
    s = memory_store
    s.create_project(P, "Numbers", "acc", "x@nyase.com")
    force_conditions_mode(s, P, "legacy")  # legacy path until Phase C
    s.record_discovered(P, "rfi", {DATE_ATTR: DiscoveredField(kinds={"number"}, options=set())}, T0)
    assert _sync_batch(s, [2024010112345], T0) == "number"
    assert _sync_batch(s, [42], T0) == "number"


def test_a_number_field_of_midnight_epoch_values_becomes_a_date(memory_store):
    s = memory_store
    s.create_project(P, "Dates", "acc", "x@nyase.com")
    force_conditions_mode(s, P, "legacy")  # legacy path until Phase C
    s.record_discovered(P, "rfi", {DATE_ATTR: DiscoveredField(kinds={"number"}, options=set())}, T0)
    assert _sync_batch(s, [OCT_30, OCT_30 + 86_400_000], T0) == "date"


def test_flatten_reads_epoch_dates_only_for_date_fields():
    rfi = {"customAttributes": [{"id": DATE_ATTR, "values": [OCT_30]},
                                {"id": NAMED_ATTR, "values": [OCT_30]}]}
    out = flatten_custom_attributes(rfi, options={}, dates={DATE_ATTR})
    assert out[DATE_ATTR] == "2026-10-30" and out[NAMED_ATTR] == str(OCT_30)


def test_condition_date_leaf_reads_epoch_values(memory_store):
    s = discovered_store(memory_store, [])
    catalog = load_catalog(s, P, source="catalog")
    data = {"customAttributes": [{"id": DATE_ATTR, "values": [OCT_30]}]}
    assert cfields.date_values(data, DATE_ATTR, catalog) == [date(2026, 10, 30)]


# ---------------------------------------------------------------- views

def discovered_store(memory_store, rfis):
    """A project whose catalog was discovered from `rfis` (as a sync does); only NAMED_ATTR
    has a name."""
    s = seed(memory_store, rfis)
    if s.get_project(P) is None:
        s.create_project(P, "Unnamed", "acc", "x@nyase.com")
        force_conditions_mode(s, P, "legacy")  # legacy path until Phase C
    s.record_discovered(P, "rfi", {
        TEXT_ATTR: DiscoveredField(kinds={"text"}, options=set()),
        OPTION_ATTR: DiscoveredField(kinds={"options"}, options={OPT_A, OPT_B}),
        DATE_ATTR: DiscoveredField(kinds={"date"}, options=set()),
        NAMED_ATTR: DiscoveredField(kinds={"text"}, options=set(), name="Vendor ref")}, T0)
    return s


def rfi_with_everything():
    return fx.make_rfi(customIdentifier="05900", customAttributes=[
        fx.increment_attr(3),
        {"id": TEXT_ATTR, "values": ["Needs a site visit"]},
        {"id": OPTION_ATTR, "values": [OPT_B]},
        {"id": DATE_ATTR, "values": [OCT_30]},
        {"id": NAMED_ATTR, "values": ["V-7"]}])


def test_detail_panel_shows_unnamed_fields_marked_and_dates(memory_store):
    rfi = rfi_with_everything()
    s = discovered_store(memory_store, [rfi])
    d = ViewService(s, P, catalog_source="catalog").rfi_detail(rfi["id"])
    by_label = {f["label"]: f for f in d["customFields"]}
    unnamed = {k: v for k, v in by_label.items() if v.get("unnamed")}
    # numbered by the catalog's unnamed order (first seen, then key)
    assert set(unnamed) == {"Unnamed field 1", "Unnamed field 2", "Unnamed field 3"}
    assert by_label["Unnamed field 1"]["value"] == "Needs a site visit"
    assert by_label["Unnamed field 2"]["value"] == "Unnamed option 2"  # never the option id
    assert by_label["Unnamed field 3"] == {"label": "Unnamed field 3", "value": "2026-10-30",
                                           "unnamed": True, "type": "date"}
    assert by_label["Vendor ref"] == {"label": "Vendor ref", "value": "V-7"}
    assert no_uuid(d["customFields"]) == []


def test_table_rows_carry_unnamed_values_and_dates(memory_store):
    # placed by its type: the Increment field is not named in this catalog
    rfi = {**rfi_with_everything(), "rfiTypeId": fx.TYPE_INC3}
    s = discovered_store(memory_store, [rfi])
    svc = ViewService(s, P, catalog_source="catalog")
    res = svc.get_view("INC 3", ALICE, fields=[TEXT_ATTR, OPTION_ATTR, DATE_ATTR])
    row = row_of(res, rfi["id"])[1]
    assert row[TEXT_ATTR] == "Needs a site visit"
    assert row[OPTION_ATTR] == "Unnamed option 2"
    assert row[DATE_ATTR] == "2026-10-30"


def test_option_numbers_follow_first_seen(memory_store):
    s = discovered_store(memory_store, [])
    f = load_catalog(s, P, source="catalog").field(OPTION_ATTR)
    # both seen at T0: then by id
    assert [(o.id, o.label) for o in f.options] == [(OPT_A, "Unnamed option 1"),
                                                    (OPT_B, "Unnamed option 2")]


def test_activity_names_unnamed_and_date_fields(memory_store):
    s = discovered_store(memory_store, [])
    catalog = load_catalog(s, P, source="catalog")
    ctx = {"people": {}, "locations": {}, "types": {},
           "attr_labels": catalog.attribute_labels(),
           "option_map": catalog.option_display_labels(), "date_keys": catalog.date_keys()}
    out = activity_timeline([entry("2026-01-02T08:00:00Z", diffs=[
        {"customAttributeId": TEXT_ATTR, "oldValue": [], "newValue": ["Roof"]},
        {"customAttributeId": OPTION_ATTR, "oldValue": [OPT_A], "newValue": [OPT_B]},
        {"customAttributeId": DATE_ATTR, "oldValue": None, "newValue": [OCT_30]}])], ctx)
    changes = out[0]["changes"]
    assert {"field": "Unnamed field 1", "kind": "text", "from": None, "to": "Roof"} in changes
    assert {"field": "Unnamed field 2", "kind": "text", "from": "Unnamed option 1",
            "to": "Unnamed option 2"} in changes
    assert {"field": "Unnamed field 3", "kind": "date", "from": None,
            "to": "2026-10-30"} in changes
    assert no_uuid(out) == []


def test_condition_schema_lists_unnamed_fields_and_options(memory_store):
    s = discovered_store(memory_store, [])
    svc = ViewService(s, P, catalog_source="catalog")
    schema = schema_json(s, P, svc._conditions_context(svc._catalog()))
    by_name = {f["name"]: f for f in schema["fields"]}
    opt = by_name["Unnamed field 2"]
    assert opt["unnamed"] is True
    assert [o["name"] for o in opt["options"]] == ["Unnamed option 1", "Unnamed option 2"]
    assert by_name["Unnamed field 3"]["valueKind"] == "date"
    assert no_uuid([f["name"] for f in schema["fields"]]) == []


def test_inc3_trade_partner_unnamed_option_is_shown_not_blanked():
    from tests.test_inc3_log import UCSF_FIELDS, UCSF_TRADE_PARTNER
    row = {"customIdentifier": "07", UCSF_TRADE_PARTNER: "Unnamed option 2"}
    out = log_row(row, user_id=None, received=None, attachment_names=None, fields=UCSF_FIELDS)
    assert out["Trade Partner"] == "Unnamed option 2"


# ---------------------------------------------------------------- usage (setup page)

def test_usage_counts_and_examples_from_one_projection_query(memory_store, monkeypatch):
    rfis = [fx.make_rfi(customIdentifier=n, customAttributes=[
        {"id": TEXT_ATTR, "values": ["x"]}]) for n in ("05887", "05891", "05900")]
    s = discovered_store(memory_store, rfis)
    monkeypatch.setattr(s, "list_rfis", lambda *_: pytest.fail("full RFI read"))
    u = catalog_usage(s, P)
    assert (u[TEXT_ATTR].rfis, u[TEXT_ATTR].examples) == (3, ("05900", "05891"))
