"""log_text_import_cli: a text column of the Excel log -> a project NYA Text column (synthetic
data only; memory store, Postgres variant marked `db`)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import openpyxl
import pytest

from backend import engr_backfill_cli as eb
from backend import internal_columns as ic
from backend import log_text_import_cli as lt
from backend.store import AuditQuery
from tests import fixtures as fx

P = fx.PROJECT_ID
BY = "admin@nyase.com"
SETTINGS = SimpleNamespace(pg_host="localhost", pg_db="cadocmgr_test")


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    s = request.getfixturevalue(request.param)
    if s.get_project(P) is None:
        s.create_project(P, "Proj", "acc", BY)
    return s


def write_log(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "RFIs"
    ws.append(["Synthetic log title"])
    ws.append(["RFI Number", "Description", "Engr", "Detail Ref"])
    for number, ref in rows:
        ws.append([number, "x", "AM", ref])
    wb.save(path)
    return str(path)


def setup(store, numbers=("01001", "01002", "01003", "01004")):
    rfis = {n: fx.make_rfi(customIdentifier=n) for n in numbers}
    store.upsert_search_rows(P, list(rfis.values()))
    col, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "Reference detail", "type": "text", "scope": "project"}), by=BY)
    return rfis, col


def _values(store, col):
    return {c["rfiId"]: c["value"] for c in store.internal_column_values(P, col["id"])}


def _run(monkeypatch, store, argv, capsys):
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    code = lt.main(argv)
    text = capsys.readouterr().out
    return code, json.loads(text[text.index("{"):])


def test_read_log_reads_the_named_column(tmp_path):
    path = write_log(tmp_path / "l.xlsx", [("01001", "3/S-501"), ("01002", None)])
    rows = eb.read_log(path, "RFIs", value_headers=("detail ref",))
    assert [(r.key, r.engr) for r in rows] == [("1001", "3/S-501"), ("1002", "")]
    with pytest.raises(ValueError, match="'nope'"):
        eb.read_log(path, "RFIs", value_headers=("nope",))


def test_dry_run_then_confirm_fills_empty_cells_only(store, tmp_path, monkeypatch, capsys):
    rfis, col = setup(store)
    a, b, c = (rfis[n]["id"] for n in ("01001", "01002", "01003"))
    store.set_internal_value(P, column_id=col["id"], rfi_id=c, value="9/A-1", expected_version=None, audit={},
                             by=BY, by_name=None)
    path = write_log(tmp_path / "l.xlsx", [
        ("01001", "3/S-501"), ("01001", "4/S-502"), ("01001", "3/s-501 "),
        ("01002", None), ("01003", "1/S-1"), ("01009", "2/S-2")])
    argv = ["--project", P, "--xlsx", path]
    code, body = _run(monkeypatch, store, argv, capsys)
    [rep] = body["columns"]
    assert code == 1 and body["dryRun"] is True
    assert rep["counts"]["wouldWrite"] == 1
    assert rep["alreadyDifferent"] == [{"rfi": "01003", "stored": "9/A-1", "log": "1/S-1"}]
    assert rep["notFound"] == ["01009"]
    assert _values(store, col) == {c: "9/A-1"}

    code, body = _run(monkeypatch, store, argv + ["--confirm", "--by", BY], capsys)
    assert code == 1 and body["columns"][0]["written"] == 1
    assert _values(store, col) == {a: "3/S-501; 4/S-502", c: "9/A-1"}
    assert b not in _values(store, col)
    audits = [e for e in store.search_audit(AuditQuery(project_id=P), 200)
              if e["action"] == lt.AUDIT_ACTION]
    assert len(audits) == 1 and audits[0]["detail"]["columns"][0]["written"] == 1


def test_same_value_is_not_a_conflict_and_wrong_column_refused(store, tmp_path, monkeypatch,
                                                               capsys):
    rfis, col = setup(store)
    a = rfis["01001"]["id"]
    store.set_internal_value(P, column_id=col["id"], rfi_id=a, value="3/S-501",
                             expected_version=None, by=BY, by_name=None, audit={})
    path = write_log(tmp_path / "l.xlsx", [("01001", "3 / s-501")])
    code, body = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 0 and body["columns"][0]["counts"]["alreadySame"] == 1
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    assert lt.main(["--project", P, "--xlsx", path, "--column", "Nope"]) == 2
    assert lt.main(["--project", P, "--xlsx", path, "--confirm"]) == 2


def test_too_long_is_listed():
    rows = [eb.LogRow(2, "01001", "1001", "")]
    marks = [{"id": "r1", "number": "01001", "deleted": False}]
    spec = lt.Spec("Detail Ref", "Reference detail", "detail_ref")
    got = lt.plan_column(spec, {"type": "text"}, rows, ["x" * 600], marks, {}, None)
    assert got["writes"] == {} and got["report"]["invalid"] == [{"rfi": "01001", "reason": "too_long"}]


# ---------------------------------------------------------------- the INC 3 log mapping

LOG_HEADERS = ["RFI Number", "INFO/NMA/ACD/RFI", "CCD #", "Drawing / Spec Impact", "Addl Notes",
               "Detail Ref", "SEQ", "Critical enough to merit R&R request (synthetic tail)",
               "SSK#"]


def write_full_log(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "RFIs"
    ws.append(["Synthetic log title"])
    ws.append(LOG_HEADERS)
    for r in rows:
        ws.append(list(r) + [None] * (len(LOG_HEADERS) - len(r)))
    wb.save(path)
    return str(path)


def mapping_file(tmp_path, view_name="Synthetic INC 3"):
    doc = {"sheet": "RFIs", "columns": [
        {"header": "INFO/NMA/ACD/RFI", "column": "INFO / NMA / ACD / RFI", "clean": "choice",
         "view": view_name},
        {"header": "CCD #", "column": "CCD#", "clean": "number", "view": view_name},
        {"header": "Drawing / Spec Impact", "column": "Drawing / Spec Impacted",
         "clean": "drawing_impact"},
        {"header": "Addl Notes", "column": "Additional Notes", "clean": "notes"},
        {"header": "Detail Ref", "column": "Reference detail", "clean": "detail_ref",
         "skip": ["01004"]},
        {"header": "SEQ", "column": "Sequence", "clean": "seq", "view": view_name},
        {"header": "Critical enough to merit R&R request",
         "column": "Critical enough to merit R&R", "clean": "yes_no", "create": True}]}
    path = tmp_path / "map.json"
    path.write_text(json.dumps(doc))
    return str(path)


def setup_mapping(store):
    rfis, ref = setup(store)
    view = store.create_view(P, "rfi", {
        "name": "Synthetic INC 3", "id": "syn-inc-3", "visibility": "shared",
        "owner_key": None, "filter": {"v": 1, "kind": "rfi", "root": {"all": []}},
        "columns": [{"key": "customIdentifier", "label": "RFI", "enabled": True}]}, BY)
    vid = view["id"]

    def mk(name, type_, scope="project", **extra):
        body = {"name": name, "type": type_, "scope": scope, **extra}
        if scope == "view":
            body["viewId"] = vid
        return store.create_internal_column(P, ic.check_new_column(body), by=BY)[0]

    cols = {"ref": ref,
            "kind": mk("INFO / NMA / ACD / RFI", "choice", "view",
                       options=[{"label": x} for x in ("RFI", "ACD", "INFO", "NMA")]),
            "ccd": mk("CCD#", "number", "view"),
            "impact": mk("Drawing / Spec Impacted", "text"),
            "notes": mk("Additional Notes", "notes"),
            "seq": mk("Sequence", "text", "view")}
    return rfis, cols


ROWS = [
    ("01001", "rfi", "12", "BB Studio: S7.236-3_261015.pdf\nyes", "line one\nline two",
     "6/S7.236\n12/S7.001", "1,2", "Y", "SSK-01.pdf; SSK-02"),
    ("01002", "maybe", "12a", None, None, None, "all", "N", "SSK-09"),
    ("01003", "INFO", None, "see EOR note", None, None, None, "sometimes"),
    ("01004", None, None, None, None, "f4"),
    ("01009", "RFI"),
]


def test_mapping_dry_run_lists_per_column_then_confirm_writes_and_creates(
        store, tmp_path, monkeypatch, capsys):
    rfis, cols = setup_mapping(store)
    a, b, c = (rfis[n]["id"] for n in ("01001", "01002", "01003"))
    store.set_internal_value(P, column_id=cols["seq"]["id"], rfi_id=b, value="1, 2",
                             expected_version=None, audit={}, by=BY, by_name=None)
    opt = {o["label"]: o["id"] for o in cols["kind"]["options"]}
    store.set_internal_value(P, column_id=cols["kind"]["id"], rfi_id=c, value=opt["NMA"],
                             expected_version=None, audit={}, by=BY, by_name=None)
    log = write_full_log(tmp_path / "l.xlsx", ROWS)
    argv = ["--project", P, "--xlsx", log, "--mapping", mapping_file(tmp_path)]
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    assert lt.main(argv) == 2  # the R&R column is missing: --create-column creates it
    assert "--create-column" in capsys.readouterr().err

    code, body = _run(monkeypatch, store, argv + ["--create-column"], capsys)
    assert code == 1 and body["dryRun"] is True
    rep = {c["column"]: c for c in body["columns"]}
    kind = rep["INFO / NMA / ACD / RFI"]
    assert kind["counts"]["wouldWrite"] == 1
    # a Choice conflict names the options as people read them, never their ids
    assert kind["alreadyDifferent"] == [{"rfi": "01003", "stored": "NMA", "log": "INFO"}]
    assert [u["rfi"] for u in kind["unparseable"]] == ["01002"] and kind["notFound"] == ["01009"]
    assert rep["CCD#"]["unparseable"][0]["reason"] == "not_a_number"
    impact = rep["Drawing / Spec Impacted"]
    assert impact["notesAsWritten"] == [{"rfi": "01003", "notes": ["see EOR note"]}]
    assert rep["Reference detail"]["skipped"] == ["01004"]
    assert rep["Sequence"]["alreadyDifferent"] == [{"rfi": "01002", "stored": "1, 2", "log": "All"}]
    crit = rep["Critical enough to merit R&R"]
    assert crit["columnState"] == "would create" and crit["counts"]["wouldWrite"] == 2
    assert [u["rfi"] for u in crit["unparseable"]] == ["01003"]
    assert not any(c["name"] == "Critical enough to merit R&R"
                   for c in store.list_internal_columns(P, kind="rfi"))

    code, body = _run(monkeypatch, store, argv + ["--create-column", "--confirm", "--by", BY],
                      capsys)
    assert code == 1 and body["dryRun"] is False
    v = {k: _values(store, col) for k, col in cols.items()}
    assert v["kind"] == {a: opt["RFI"], c: opt["NMA"]}
    assert v["ccd"] == {a: 12}
    assert v["impact"] == {a: "S7.236-3; Yes", c: "see EOR note"}
    assert v["notes"] == {a: "line one\nline two"}
    assert v["ref"] == {a: "6/S7.236; 12/S7.001"}
    assert v["seq"] == {a: "1, 2", b: "1, 2"}
    [crit_col] = [x for x in store.list_internal_columns(P, kind="rfi")
                  if x["name"] == "Critical enough to merit R&R"]
    assert crit_col["type"] == "yesno" and crit_col["scope"] == "project"
    assert _values(store, crit_col) == {a: True, b: False}
    actions = [e["action"] for e in store.search_audit(AuditQuery(project_id=P), 200)]
    assert actions.count("internal_column_created") >= 1 and actions.count(lt.AUDIT_ACTION) == 1

    # a re-run writes nothing new (empty cells only)
    code, body = _run(monkeypatch, store, argv + ["--create-column"], capsys)
    assert all(c["counts"]["wouldWrite"] == 0 for c in body["columns"])


def test_a_refused_creation_writes_no_cell(store, tmp_path, monkeypatch, capsys):
    """Every missing column is created before the first write: a refused creation (the last
    mapping column here) leaves the other columns untouched, not written without a report."""
    rfis, cols = setup_mapping(store)
    log = write_full_log(tmp_path / "l.xlsx", ROWS)
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))

    def refuse(*a, **kw):
        raise eb.Refused("cannot create the column")

    monkeypatch.setattr(lt, "_create", refuse)
    argv = ["--project", P, "--xlsx", log, "--mapping", mapping_file(tmp_path),
            "--create-column", "--confirm", "--by", BY]
    assert lt.main(argv) == 2
    assert all(_values(store, col) == {} for col in cols.values())


def test_bad_mapping_refused(tmp_path, monkeypatch, store, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"columns": [{"header": "SEQ", "column": "S", "clean": "nope"}]}))
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    log = write_full_log(tmp_path / "l.xlsx", ROWS)
    assert lt.main(["--project", P, "--xlsx", log, "--mapping", str(bad)]) == 2
    assert "unknown clean" in capsys.readouterr().err
    assert lt.main(["--project", P, "--xlsx", log, "--mapping", str(bad), "--header", "x"]) == 2


def test_ssk_check_compares_files_with_the_log(store, tmp_path, monkeypatch, capsys):
    rfis, _ = setup(store)
    a, b, c, d = (rfis[n]["id"] for n in ("01001", "01002", "01003", "01004"))
    files, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "SSK#", "type": "files", "scope": "project"}), by=BY)

    def put(item, *names):
        store.set_internal_value(P, column_id=files["id"], rfi_id=item, expected_version=None,
                                 value=[{"src": "acc", "ref": n, "name": n} for n in names],
                                 audit={}, by=BY, by_name=None)

    put(a, "ssk-01.pdf", "SSK-02.pdf")
    put(b, "SSK-07.pdf")
    put(d, "SSK-11.pdf")
    log = write_full_log(tmp_path / "l.xlsx", [
        ("01001",) + (None,) * 7 + ("SSK-01; SSK-02.pdf",),
        ("01002",) + (None,) * 7 + ("SSK-09",),
        ("01003",) + (None,) * 7 + ("SSK-03",),
        ("01004",)])
    code, body = _run(monkeypatch, store, ["--project", P, "--xlsx", log, "--ssk-check"], capsys)
    assert code == 1
    assert body["counts"]["match"] == 1
    assert body["differ"] == [{"rfi": "01002", "onlyInLog": ["SSK-09"], "onlyInAcc": ["SSK-07"]}]
    assert body["onlyInLog"] == [{"rfi": "01003", "log": ["SSK-03"]}]
    assert body["onlyInAcc"] == [{"rfi": "01004", "acc": ["SSK-11"]}]
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    assert lt.main(["--project", P, "--xlsx", log, "--ssk-check", "--confirm", "--by", BY]) == 2


def test_ssk_check_fails_on_a_log_number_not_found(store, tmp_path, monkeypatch, capsys):
    rfis, _ = setup(store)
    files, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "SSK#", "type": "files", "scope": "project"}), by=BY)
    store.set_internal_value(P, column_id=files["id"], rfi_id=rfis["01001"]["id"],
                             expected_version=None, audit={}, by=BY, by_name=None,
                             value=[{"src": "acc", "ref": "r", "name": "SSK-01.pdf"}])
    log = write_full_log(tmp_path / "l.xlsx", [
        ("01001",) + (None,) * 7 + ("SSK-01",), ("01009",) + (None,) * 7 + ("SSK-05",)])
    code, body = _run(monkeypatch, store, ["--project", P, "--xlsx", log, "--ssk-check"], capsys)
    assert (body["counts"]["match"], body["notFound"]) == (1, ["01009"])
    assert code == 1


def test_the_committed_inc3_mapping_loads():
    from pathlib import Path

    sheet, specs = lt.load_mapping(Path(__file__).parent.parent / "docs" / "mappings"
                                   / "inc3-log-backfill-19361.json")
    assert sheet == "RFIs" and len(specs) == 8
    assert [s.column for s in specs if s.create] == ["Critical enough to merit R&R"]
