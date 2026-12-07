"""ACC RFI export importer: header detection, joining, attribute/option/people learning."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from backend import import_acc_export as imp
from tests import fixtures as fx
from tests.fakes import InMemoryStore

P = fx.PROJECT_ID
SAMPLE = Path(__file__).parent / "data" / "acc_rfi_export_sample.csv"

IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
NOISE = "b0220a1d-d88a-452c-9356-1120091e6178"
CCD = "187a59c9-0c02-4722-a779-14e01fce52b0"
TRADE = "20860698-83f4-4cd7-9268-12a26b829820"
VENDOR = "281a18b1-0f0a-441b-b5a8-cdb9059c7639"
INC = fx.INCREMENT_ATTR

REBAR = "00000000-0000-4000-8000-00000000a001"
STAIRS = "00000000-0000-4000-8000-00000000a002"
DECK = "00000000-0000-4000-8000-00000000a003"
CONCRETE = "00000000-0000-4000-8000-00000000a004"
ERECTION = "00000000-0000-4000-8000-00000000a005"
MISC = "00000000-0000-4000-8000-00000000a006"
N1 = "00000000-0000-4000-8000-00000000b001"
N2 = "00000000-0000-4000-8000-00000000b002"

CCD_ACD_REQ = "d3e01455-7f02-49de-922f-68129ce1dcec"
CCD_NMA_REQ = "41343baa-4845-4f00-8b45-daa185774f5f"
CCD_NONE = "bae46532-8231-48c4-adab-a681504a0956"
CCD_EXPECTED = "00000000-0000-4000-8000-00000000c001"  # not named in the catalog
SCHUFF = "8af270ff-380b-44d9-ad25-f54c57a9f9c8"
HBW = "dec83d83-0013-4963-af00-1026edc7d2a3"


KNOWN_NAMES = {VENDOR: "Vendor's RFI Number"}


def attrs(**by_id):
    return [{"id": k, "values": v if isinstance(v, list) else [v]} for k, v in by_id.items()]


def user(*ids):
    return [{"id": i, "type": "user"} for i in ids]


def stored_rfis():
    I = fx.INCREMENT_OPTIONS  # noqa: E741
    rows = [
        ("00310", user("U1"), "U2", "U3",
         {IMPACT: REBAR, CCD: CCD_ACD_REQ, INC: I[3], TRADE: SCHUFF, VENDOR: "V-1", NOISE: N1}),
        ("00311", user("U1"), "U2", "U3",
         {IMPACT: STAIRS, CCD: CCD_NMA_REQ, INC: I[3], TRADE: HBW, VENDOR: "V-2", NOISE: N2}),
        ("00312", user("U4"), "U2", "U1",
         {IMPACT: [REBAR, STAIRS], CCD: CCD_NONE, INC: I[2], TRADE: SCHUFF, NOISE: N1}),
        ("00313", user("U1", "U4"), "U2", "U3",
         {IMPACT: [REBAR, DECK], INC: I[3], VENDOR: "V-4", NOISE: N2}),
        ("00316.1", user("U1"), "U2", "U3",
         {IMPACT: CONCRETE, CCD: CCD_ACD_REQ, INC: I[4], TRADE: SCHUFF, VENDOR: "V-5", NOISE: N2}),
        ("00314", user("U4"), "U2", "U3",
         {IMPACT: ERECTION, CCD: CCD_EXPECTED, INC: I[3], TRADE: HBW, VENDOR: "V-6", NOISE: N1}),
        ("00317", [], None, None, {IMPACT: MISC}),
        ("00999", user("U1"), "U2", "U3", {}),  # in ACC, not in the export
    ]
    return [fx.make_rfi(customIdentifier=ident, assignedTo=assigned, managerId=mgr,
                        createdBy=creator, customAttributes=attrs(**ca), status="closed")
            for ident, assigned, mgr, creator, ca in rows]


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(P, "Import", "acc", "x@nyase.com")
    s.upsert_detail_rows(P, stored_rfis())
    # the project's catalog already names the vendor field (the export calls it otherwise)
    s.set_catalog_names(P, "rfi", "sync", KNOWN_NAMES, {}, "test")
    return s


# ====================================================================== pure helpers

def test_norm_ident():
    assert imp.norm_ident("0310") == "310"
    assert imp.norm_ident("00316.1") == "316.1"
    assert imp.norm_ident(310.0) == "310"
    assert imp.norm_ident(316.1) == "316.1"
    assert imp.norm_ident("RFI #0317") == "317"
    assert imp.norm_ident(" #12 ") == "12"
    assert imp.norm_ident(None) == ""
    assert imp.norm_ident("A-12") == "A-12"


def test_find_header_skips_title_rows():
    rows = [["Report"], [], ["", "x"], ["No.", "Title", "Status"], ["1", "a", "b"]]
    assert imp.find_header(rows) == (3, 0)
    assert imp.find_header([["Title", "Status", "Due"]]) is None
    assert imp.find_header([["Title", "RFI #", "Status"]]) == (0, 1)


def test_cell_text_never_raises():
    class Bad:
        def __str__(self):
            raise RuntimeError("boom")

    assert imp.cell_text(Bad()) == ""
    assert imp.cell_text(float("nan")) == ""
    assert imp.cell_text(3.0) == "3"
    assert imp.cell_text(datetime(2026, 1, 2)) == "2026-01-02T00:00:00"
    assert imp.cell_text(True) == "Yes"


# ====================================================================== learning

def test_learn_from_sample_csv(store):
    learned = imp.learn(imp.read_rows(SAMPLE), store.list_rfis(P), known_names=KNOWN_NAMES)
    assert (learned.rows, learned.joined, learned.unmatched) == (8, 7, 1)
    assert learned.attributes[IMPACT] == "14 - Impact To Ongoing Work"
    assert learned.attributes[CCD] == "02 - CCD Status"
    assert learned.attributes[INC] == "04 - Increment"
    assert learned.attributes[TRADE] == "Trade Partner"
    assert learned.attributes[VENDOR] == "Vendor Ref"  # text attribute, matched by values
    assert NOISE not in learned.attributes  # co-varies with nothing
    assert "Weird Column" in learned.unused_columns
    assert learned.options[IMPACT] == {REBAR: "Rebar", STAIRS: "Stairs", DECK: "Metal Deck",
                                       CONCRETE: "Concrete", ERECTION: "Steel Erection",
                                       MISC: "Misc Metal"}
    assert learned.options[CCD][CCD_EXPECTED] == "CCD Expected"
    assert learned.people == {"U1": "Ann Lee", "U2": "Bo Chu", "U3": "Cy Dee", "U4": "Di Ng"}
    assert any("Vendor Ref" in c and "Vendor's RFI Number" in c for c in learned.conflicts)


def test_learn_option_conflict_reported():
    rows = [["ID", "Title", "Impact"], ["1", "a", "Rebar"], ["2", "b", "Rebar"],
            ["3", "c", "Re-bar"], ["4", "d", "Stairs"]]
    stored = [{"customIdentifier": f"000{i}", "customAttributes": attrs(**{IMPACT: o})}
              for i, o in ((1, REBAR), (2, REBAR), (3, REBAR), (4, STAIRS))]
    # 3 of 4 cells agree: below the bar for an unnamed column, enough for a named one
    assert imp.learn(rows, stored, known_names={}, known_options={}).attributes == {}
    learned = imp.learn(rows, stored, known_names={IMPACT: "14 - Impact"}, known_options={})
    assert learned.options[IMPACT][REBAR] == "Rebar"
    assert any("Re-bar" in c for c in learned.conflicts)


def test_learn_requires_id_header():
    with pytest.raises(ValueError):
        imp.learn([["Title", "Status", "Due"], ["a", "b", "c"]], [])


def test_unknown_headers_and_ragged_rows_are_harmless():
    rows = [["RFI #", "Mystery", "Another"], ["1"], ["2", "x", "y", "extra"], [None, None, None]]
    stored = [{"customIdentifier": "1"}, {"customIdentifier": "2"}]
    learned = imp.learn(rows, stored, known_names={}, known_options={})
    assert learned.joined == 2 and learned.attributes == {} and learned.people == {}


# ====================================================================== apply

def test_import_export_merges_and_is_idempotent(store):
    store.merge_people(P, {"U1": "Ann (seed)"}, "seed")
    summary = imp.import_export(SAMPLE, store, P)
    assert summary["joined"] == 7 and summary["unmatched"] == 1
    assert summary["catalogFieldsNamed"] >= 5
    assert summary["catalogOptionsNamed"] >= 7
    assert summary["peopleLearned"] == 4
    assert "attributesLearned" not in summary and "optionsLearned" not in summary
    assert _cat_fields(store)[IMPACT]["name_import"] == "14 - Impact To Ongoing Work"
    assert _cat_options(store)[(IMPACT, DECK)]["name_import"] == "Metal Deck"
    assert store.get_people(P)["U1"] == "Ann Lee"  # export outranks seed
    again = imp.import_export(SAMPLE, store, P)
    assert (again["catalogFieldsNamed"], again["catalogOptionsNamed"],
            again["peopleLearned"]) == (0, 0, 0)
    json.dumps(summary)  # printable


def test_dry_run_stores_nothing(store):
    summary = imp.import_export(SAMPLE, store, P, dry_run=True)
    assert summary["optionsFound"] >= 7
    assert store.get_attribute_labels(P) == {"attributes": {}, "options": {}}
    assert set(_cat_fields(store)) == set(KNOWN_NAMES)  # only the fixture's row


def test_xlsx_picks_sheet_with_header(store, tmp_path):
    from openpyxl import Workbook

    rows = imp.read_rows(SAMPLE)
    wb = Workbook()
    wb.active.title = "Summary"
    wb.active.append(["Exported RFIs"])
    ws = wb.create_sheet("RFIs")
    for r in rows:
        ws.append([float(c) if c in ("311",) else c for c in r])  # a numeric RFI number cell
    ws.append(["315", datetime(2026, 1, 1), "Open"])  # odd cells, unmatched
    path = tmp_path / "export.xlsx"
    wb.save(path)
    summary = imp.import_export(path, store, P)
    assert summary["joined"] == 7
    assert _cat_options(store)[(IMPACT, STAIRS)]["name_import"] == "Stairs"


def test_cli(store, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(imp, "_store_from_env", lambda: (store, None))
    assert imp.main(["--project", P, str(SAMPLE)]) == 0
    assert _cat_fields(store)[IMPACT]["name_import"]
    out = json.loads(capsys.readouterr().out)
    assert out["joined"] == 7
    assert imp.main(["--project", P, str(tmp_path / "missing.xlsx")]) == 2
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    assert imp.main(["--project", P, str(bad)]) == 2


# ====================================================================== catalog (Task 9)

_UUID_ANY = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
VENDOR_HEADER = "Vendor Ref"
IMPACT_HEADER = "14 - Impact To Ongoing Work"


def _cat_fields(store):
    return {r["field_key"]: r for r in store.get_catalog(P, "rfi")["fields"]}


def _cat_options(store):
    return {(r["field_key"], r["option_id"]): r for r in store.get_catalog(P, "rfi")["options"]}


def test_import_fills_name_import(store):
    summary = imp.import_export(SAMPLE, store, P, by="ann@example.com")
    fields = _cat_fields(store)
    assert fields[IMPACT]["name_import"] == IMPACT_HEADER
    assert fields[IMPACT]["name_manual"] is None
    assert fields[IMPACT]["updated_by"] == "ann@example.com"
    assert _cat_options(store)[(IMPACT, DECK)]["name_import"] == "Metal Deck"
    ui = summary["ui"]
    assert ui["fieldsNamed"] >= 5 and ui["optionsNamed"] >= 7 and ui["peopleNamed"] == 4
    assert {"header": IMPACT_HEADER, "field": IMPACT_HEADER} in ui["columns"]
    assert ui["kept"] == []
    again = imp.import_export(SAMPLE, store, P)["ui"]
    assert (again["fieldsNamed"], again["optionsNamed"]) == (0, 0)


def test_import_never_overwrites_manual_and_reports_kept(store):
    imp.import_export(SAMPLE, store, P)
    version = store.get_catalog(P, "rfi")["version"]
    store.update_catalog_field(P, "rfi", IMPACT, name="Impact", expected_version=version,
                               by="pm@example.com")
    ui = imp.import_export(SAMPLE, store, P)["ui"]
    row = _cat_fields(store)[IMPACT]
    assert row["name_manual"] == "Impact"
    assert row["name_import"] == IMPACT_HEADER
    assert {"header": IMPACT_HEADER, "name": "Impact"} in ui["kept"]
    assert {"header": IMPACT_HEADER, "field": "Impact"} in ui["columns"]


def test_import_catalog_manual_name_is_known(store):
    # the catalog's manual name wins over the field list's name for the same attribute
    store.set_catalog_names(P, "rfi", "sync", {VENDOR: "x"}, {}, "sync")
    version = store.get_catalog(P, "rfi")["version"]
    store.update_catalog_field(P, "rfi", VENDOR, name=VENDOR_HEADER, expected_version=version,
                               by="pm@example.com")
    summary = imp.import_export(SAMPLE, store, P, dry_run=True)
    assert not any(VENDOR_HEADER in c for c in summary["conflicts"])


def test_import_creates_unseen_field(store):
    assert set(_cat_fields(store)) == set(KNOWN_NAMES)
    imp.import_export(SAMPLE, store, P)
    row = _cat_fields(store)[TRADE]
    assert row["origin"] == "custom" and row["name_import"] == "Trade Partner"
    assert row["first_seen_at"] is None and row["value_kind"] == "unknown"


def test_import_dry_run_writes_nothing_to_catalog(store):
    before = store.get_catalog(P, "rfi")
    summary = imp.import_export(SAMPLE, store, P, dry_run=True)
    assert store.get_catalog(P, "rfi") == before
    ui = summary["ui"]
    assert ui["dryRun"] is True
    assert ui["fieldsNamed"] >= 5 and ui["optionsNamed"] >= 7
    assert {"header": IMPACT_HEADER, "field": IMPACT_HEADER} in ui["columns"]


def test_import_ui_summary_has_no_uuid(store):
    for dry in (True, False):
        ui = imp.import_export(SAMPLE, store, P, dry_run=dry)["ui"]
        assert not _UUID_ANY.search(json.dumps(ui)), ui
        assert set(ui) == {"dryRun", "rows", "joined", "unmatched", "ambiguous", "columns",
                           "fieldsNamed", "optionsNamed", "peopleNamed", "kept", "conflicts",
                           "unusedColumns"}


def test_import_ui_drops_text_carrying_ids():
    assert imp._id_free(["ok", f"has {IMPACT} id", "fine"]) == ["ok", "fine"]


def test_import_skips_reserved_and_builtin_keys(store, monkeypatch):
    real = imp.learn

    def fake_learn(*a, **kw):
        learned = real(*a, **kw)
        learned.attributes["daysOpen"] = "Days Open"
        learned.attributes["title"] = "Title"
        learned.options["anyText"] = {"o1": "x"}
        return learned

    monkeypatch.setattr(imp, "learn", fake_learn)
    imp.import_export(SAMPLE, store, P)
    assert not set(_cat_fields(store)) & {"daysOpen", "title", "anyText"}


def test_import_does_not_write_attribute_labels(store):
    """The legacy learned-labels table is no longer written (the catalog holds the names)."""
    imp.import_export(SAMPLE, store, P)
    assert store.get_attribute_labels(P) == {"attributes": {}, "options": {}}
    assert _cat_fields(store)[IMPACT]["name_import"] == IMPACT_HEADER


def test_import_known_names_from_catalog_only(store, monkeypatch):
    """Known names / options handed to `learn` are the project's catalog only: never the
    retired field list (UCSF's names in code) nor the learned-labels table."""
    store.merge_attribute_labels(P, {CCD: "Old learned name"}, {CCD: {CCD_NONE: "Old"}})
    seen = {}
    real = imp.learn

    def spy(*a, **kw):
        seen.update(names=kw["known_names"], options=kw["known_options"])
        return real(*a, **kw)

    monkeypatch.setattr(imp, "learn", spy)
    imp.import_export(SAMPLE, store, P, dry_run=True)
    assert seen["names"] == KNOWN_NAMES
    assert seen["options"] == {}


def test_import_other_project_does_not_see_ucsf_names(clock):
    """A new project's import starts from its own (empty) catalog: UCSF's field names
    (once in code via fieldList.json) are not known to it."""
    s = InMemoryStore(now=clock)
    s.create_project("p2", "Other", "acc", "x@nyase.com")
    s.upsert_detail_rows("p2", stored_rfis())
    learned = imp.learn(imp.read_rows(SAMPLE), s.list_rfis("p2"), known_names={},
                        known_options={})
    summary = imp.import_export(SAMPLE, s, "p2", dry_run=True)
    assert not any("Vendor's RFI Number" in c for c in summary["conflicts"])
    assert learned.attributes.get(INC) == "04 - Increment"


def test_conflict_text_names_the_catalog(store):
    summary = imp.import_export(SAMPLE, store, P, dry_run=True)
    vendor = [c for c in summary["conflicts"] if VENDOR_HEADER in c]
    assert vendor and all("the catalog calls" in c for c in vendor)
    assert not any("field list" in c for c in summary["conflicts"])


def test_read_rows_caps_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(imp, "MAX_ROWS", 40)
    path = tmp_path / "big.csv"
    path.write_text("ID,Title,Status\n" + "".join(f"{i},t,open\n" for i in range(40)),
                    encoding="utf-8")
    with pytest.raises(imp.ExportTooLarge):
        imp.read_rows(path)
    path.write_text("ID,Title,Status\n" + "".join(f"{i},t,open\n" for i in range(39)),
                    encoding="utf-8")
    assert len(imp.read_rows(path)) == 40


def test_read_rows_caps_cells(tmp_path, monkeypatch):
    monkeypatch.setattr(imp, "MAX_CELLS", 100)
    path = tmp_path / "wide.csv"
    path.write_text("ID,Title,Status\n" + "".join(f"{i},t,open\n" for i in range(40)),
                    encoding="utf-8")
    with pytest.raises(imp.ExportTooLarge) as e:
        imp.read_rows(path)
    assert isinstance(e.value, ValueError)  # the route and CLI treat it as unreadable
    # trailing blank cells are dropped, not counted
    path.write_text("ID,Title,Status" + "," * 500 + "\n1,t,open" + "," * 500 + "\n",
                    encoding="utf-8")
    assert imp.read_rows(path) == [["ID", "Title", "Status"], ["1", "t", "open"]]


def test_sheet_without_header_is_read_only_as_far_as_the_scan():
    def endless():
        while True:
            yield ("note", None, None)
    rows = imp._read_capped(endless(), scan_only=True)
    assert len(rows) == imp.HEADER_SCAN_ROWS


def test_xlsx_over_the_row_cap_is_refused(tmp_path, monkeypatch):
    from openpyxl import Workbook

    monkeypatch.setattr(imp, "MAX_ROWS", 50)
    wb = Workbook()
    ws = wb.active
    ws.append(["ID", "Title", "Status"])
    for i in range(60):
        ws.append([i, "t", "open"])
    path = tmp_path / "big.xlsx"
    wb.save(path)
    with pytest.raises(imp.ExportTooLarge):
        imp.read_rows(path)
