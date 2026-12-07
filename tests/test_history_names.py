"""history_names: custom field/option names from RFI activity logs (pure + in-memory store)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend import history_names as hn
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
F1 = "f0000000-0000-0000-0000-000000000001"
F2 = "f0000000-0000-0000-0000-000000000002"
O1 = "a0000000-0000-0000-0000-000000000001"
O2 = "a0000000-0000-0000-0000-000000000002"
SEEN = datetime(2026, 1, 1, tzinfo=timezone.utc)
T = hn.norm_ts


def diff_entry(published, key, prop, new=(), old=()):
    return {"published": published,
            "differences": [{"customAttributeId": key, "propertyName": prop,
                             "oldValue": list(old), "newValue": list(new)}]}


def snap_entry(published, *attrs):
    return {"published": published, "rfi": {"customAttributes": list(attrs)}}


# ---------------------------------------------------------------- harvest

def test_harvest_differences_and_snapshot():
    fields, options = hn.harvest([
        diff_entry("2026-01-01T00:00:00Z", F1, "Materiality  ",
                   new=[{"name": "Non-Material", "id": O1}],
                   old=[{"name": "Material", "id": O2}]),
        snap_entry("2026-01-02T00:00:00Z",
                   {"id": F2, "name": "Area", "values": [{"name": "Area 4", "id": O1}]}),
    ])
    assert fields == {F1: (T("2026-01-01T00:00:00Z"), "Materiality"),
                      F2: (T("2026-01-02T00:00:00Z"), "Area")}
    assert options == {(F1, O1): (T("2026-01-01T00:00:00Z"), "Non-Material"),
                       (F1, O2): (T("2026-01-01T00:00:00Z"), "Material"),
                       (F2, O1): (T("2026-01-02T00:00:00Z"), "Area 4")}


def test_harvest_latest_published_wins_in_any_order():
    fields, options = hn.harvest([
        snap_entry("2026-03-01T00:00:00Z",
                   {"id": F1, "name": "02 - CCD Status",
                    "values": [{"name": "Area 10", "id": O1}]}),
        snap_entry("2026-01-01T00:00:00Z",
                   {"id": F1, "name": "CCD Status", "values": [{"name": "Area 4", "id": O1}]}),
    ])
    assert fields[F1] == (T("2026-03-01T00:00:00Z"), "02 - CCD Status")
    assert options[(F1, O1)] == (T("2026-03-01T00:00:00Z"), "Area 10")


def test_harvest_skips_text_values_bare_ids_bad_names_and_builtins():
    fields, options = hn.harvest([
        diff_entry("2026-01-01T00:00:00Z", F1, "Notes", new=[{"name": "free text"}]),
        snap_entry("2026-01-01T00:00:00Z", {"id": F2, "values": [O1]},
                   {"id": "title", "name": "Title", "values": []},
                   {"id": "daysOpen", "name": "Days", "values": []}),
        diff_entry("2026-01-01T00:00:00Z", F2, "bad\x00name",
                   new=[{"name": "   ", "id": O2}]),
        diff_entry(None, F2, "No time"),
        {"published": "2026-01-01T00:00:00Z", "differences": "junk", "rfi": None},
        "junk",
    ])
    assert fields == {F1: (T("2026-01-01T00:00:00Z"), "Notes")}
    assert options == {}


def test_merge_latest_wins():
    a = {F1: ("2026-01-01", "Old"), F2: ("2026-05-01", "Kept")}
    b = {F1: ("2026-02-01", "New"), F2: ("2026-04-01", "Older")}
    assert hn.merge_latest(a, b) == {F1: (T("2026-02-01"), "New"), F2: (T("2026-05-01"), "Kept")}


def test_state_round_trip():
    fields = {F1: (T("2026-01-01"), "A")}
    options = {(F1, O1): (T("2026-01-02"), "B")}
    assert hn.state_from_json(hn.state_json(fields, options)) == (fields, options)
    assert hn.state_from_json(None) == ({}, {})
    assert hn.state_from_json({"fields": "junk", "options": {F1: "junk"}}) == ({}, {})


# ---------------------------------------------------------------- apply (store)

@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    return s


def seed(store, fields=(F1, F2), options=((F1, O1), (F1, O2))):
    """Unnamed custom rows, as discovery records them."""
    from backend.discovery import DiscoveredField

    found = {k: DiscoveredField(name=None, kinds={"options"},
                                options={o for kk, o in options if kk == k})
             for k in fields}
    store.record_discovered(PID, "rfi", found, SEEN)


def rows(store):
    cat = store.get_catalog(PID, "rfi")
    return ({r["field_key"]: r for r in cat["fields"]},
            {(r["field_key"], r["option_id"]): r for r in cat["options"]})


def test_apply_writes_name_sync_and_remembers(store):
    seed(store)
    out = hn.apply(store, PID, {F1: ("2026-01-01", "Materiality")},
                   {(F1, O1): ("2026-01-01", "Non-Material")})
    assert out == {"fieldsNamed": 1, "optionsNamed": 1, "cleared": 0}
    fields, options = rows(store)
    assert fields[F1]["name_sync"] == "Materiality" and fields[F1]["updated_by"] == "sync"
    assert options[(F1, O1)]["name_sync"] == "Non-Material"
    assert hn.state_from_json(store.get_config(PID, hn.CONFIG_KEY)) == (
        {F1: (T("2026-01-01"), "Materiality")}, {(F1, O1): (T("2026-01-01"), "Non-Material")})
    again = hn.apply(store, PID, {F1: ("2026-01-01", "Materiality")}, {})
    assert again == {"fieldsNamed": 0, "optionsNamed": 0, "cleared": 0}


def test_apply_older_name_crawled_later_does_not_overwrite(store):
    seed(store)
    hn.apply(store, PID, {F1: ("2026-03-01", "02 - CCD Status")}, {})
    hn.apply(store, PID, {F1: ("2026-01-01", "CCD Status")}, {})
    assert rows(store)[0][F1]["name_sync"] == "02 - CCD Status"
    hn.apply(store, PID, {F1: ("2026-04-01", "03 - CCD Status")}, {})  # newer: renames
    assert rows(store)[0][F1]["name_sync"] == "03 - CCD Status"


def test_apply_dry_run_writes_nothing(store):
    seed(store)
    version = store.get_catalog(PID, "rfi")["version"]
    out = hn.apply(store, PID, {F1: ("2026-01-01", "A")}, {(F1, O1): ("2026-01-01", "B")},
                   dry_run=True)
    assert out == {"fieldsNamed": 1, "optionsNamed": 1, "cleared": 0}
    assert store.get_catalog(PID, "rfi")["version"] == version
    assert store.get_config(PID, hn.CONFIG_KEY) is None


def test_apply_keeps_precedence_and_other_sync_names(store):
    seed(store)
    store.set_catalog_names(PID, "rfi", "import", {F1: "Imported"}, {}, "t")
    store.set_catalog_names(PID, "rfi", "sync", {F2: "From search"}, {}, "sync")
    out = hn.apply(store, PID, {F1: ("2026-01-01", "Hist 1"), F2: ("2026-01-01", "Hist 2")},
                   {})
    fields, _ = rows(store)
    assert fields[F1]["name_import"] == "Imported"  # untouched; history not needed
    assert fields[F2]["name_sync"] == "From search"  # ACC's current name is not replaced
    assert out["fieldsNamed"] == 0


def test_apply_skips_rows_not_in_catalog_until_they_exist(store):
    seed(store, fields=(F1,), options=())
    out = hn.apply(store, PID, {F2: ("2026-01-01", "Later")}, {})
    assert out["fieldsNamed"] == 0 and F2 not in rows(store)[0]
    seed(store, fields=(F2,), options=())
    assert hn.apply(store, PID, {}, {})["fieldsNamed"] == 1  # remembered name now lands
    assert rows(store)[0][F2]["name_sync"] == "Later"


def test_duplicate_option_names_newest_only(store):
    seed(store)
    out = hn.apply(store, PID, {}, {(F1, O1): ("2026-01-01", "Area 4"),
                                    (F1, O2): ("2026-02-01", "area  4")})
    _, options = rows(store)
    assert options[(F1, O2)]["name_sync"] == "area  4"
    assert options[(F1, O1)]["name_sync"] is None  # never guess
    assert out["optionsNamed"] == 1


def test_duplicate_tie_names_neither(store):
    seed(store)
    hn.apply(store, PID, {}, {(F1, O1): ("2026-01-01", "X"), (F1, O2): ("2026-01-01", "x")})
    _, options = rows(store)
    assert options[(F1, O1)]["name_sync"] is None and options[(F1, O2)]["name_sync"] is None


def test_duplicate_with_existing_name_not_given(store):
    seed(store)
    store.set_catalog_names(PID, "rfi", "import", {F2: "Materiality"}, {F1: {O1: "Yes"}}, "t")
    hn.apply(store, PID, {F1: ("2026-05-01", "materiality")},
             {(F1, O2): ("2026-05-01", "YES")})
    fields, options = rows(store)
    assert fields[F1]["name_sync"] is None
    assert options[(F1, O2)]["name_sync"] is None


def test_duplicate_fields_newest_and_builtin(store):
    seed(store, options=())
    hn.apply(store, PID, {F1: ("2026-01-01", "Area"), F2: ("2026-02-01", "Area")}, {})
    fields, _ = rows(store)
    assert fields[F1]["name_sync"] is None and fields[F2]["name_sync"] == "Area"
    hn.apply(store, PID, {F1: ("2026-03-01", "Title")}, {})  # a built-in's name
    assert rows(store)[0][F1]["name_sync"] is None


def test_unnamed_counts(store):
    seed(store)
    hn.apply(store, PID, {F1: ("2026-01-01", "A")}, {(F1, O1): ("2026-01-01", "B")})
    assert hn.unnamed(store.get_catalog(PID, "rfi")) == ({F2}, {(F1, O2)})


# ---------------------------------------------------------------- review fixes

def test_harvest_compares_times_not_strings():
    fields, _ = hn.harvest([
        diff_entry("2026-01-01T10:00:56.500Z", F1, "Later (millis)"),
        diff_entry("2026-01-01T10:00:56Z", F1, "Earlier"),
        diff_entry("2026-01-01T12:00:56+02:00", F1, "Earliest (offset)"),
    ])
    assert fields[F1][1] == "Later (millis)"
    assert fields[F1][0] == hn.norm_ts("2026-01-01T10:00:56.500Z")
    assert hn.norm_ts("2026-01-01T10:00:56Z") == "2026-01-01T10:00:56.000000+00:00"


def test_harvest_skips_unparseable_published():
    fields, _ = hn.harvest([diff_entry("garbage", F1, "Garbage"),
                            diff_entry("2026-01-01T00:00:00Z", F1, "Real")])
    assert fields[F1][1] == "Real"
    raw = {"fields": {F1: ["garbage", "Garbage"], F2: ["2026-01-01T00:00:00Z", "B"]}}
    got, _ = hn.state_from_json(raw)
    assert got == {F2: (hn.norm_ts("2026-01-01T00:00:00Z"), "B")}


def test_lost_contest_clears_history_name(store):
    seed(store, options=())
    hn.apply(store, PID, {F1: ("2026-01-01", "Area")}, {})
    assert rows(store)[0][F1]["name_sync"] == "Area"
    out = hn.apply(store, PID, {F2: ("2026-02-01", "Area")}, {})
    fields, _ = rows(store)
    assert fields[F2]["name_sync"] == "Area" and fields[F1]["name_sync"] is None
    assert out["cleared"] == 1


def test_clash_with_new_search_name_clears_history_name(store):
    seed(store)
    hn.apply(store, PID, {}, {(F1, O1): ("2026-01-01", "Yes")})
    store.set_catalog_names(PID, "rfi", "sync", {}, {F1: {O2: "yes"}}, "sync")  # recreated
    hn.apply(store, PID, {}, {})
    _, options = rows(store)
    assert options[(F1, O1)]["name_sync"] is None and options[(F1, O2)]["name_sync"] == "yes"


def test_hidden_rows_names_count_as_taken(store):
    seed(store, options=())
    store.set_catalog_names(PID, "rfi", "import", {F2: "Area"}, {}, "t")
    store.update_catalog_field(PID, "rfi", F2, hidden=True,
                               expected_version=store.get_catalog(PID, "rfi")["version"],
                               by="t")
    hn.apply(store, PID, {F1: ("2026-01-01", "Area")}, {})
    assert rows(store)[0][F1]["name_sync"] is None
