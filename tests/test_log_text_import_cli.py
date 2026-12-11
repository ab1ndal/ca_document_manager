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
    assert code == 1 and body["dryRun"] is True
    assert body["counts"]["toWrite"] == 1
    assert body["conflictsStored"] == [{"rfi": "01003", "stored": "9/A-1", "log": "1/S-1"}]
    assert body["notFound"] == ["01009"]
    assert _values(store, col) == {c: "9/A-1"}

    code, body = _run(monkeypatch, store, argv + ["--confirm", "--by", BY], capsys)
    assert code == 1 and body["written"] == 1
    assert _values(store, col) == {a: "3/S-501; 4/S-502", c: "9/A-1"}
    assert b not in _values(store, col)
    audits = [e for e in store.search_audit(AuditQuery(project_id=P), 200)
              if e["action"] == lt.AUDIT_ACTION]
    assert len(audits) == 1 and audits[0]["detail"]["written"] == 1


def test_same_value_is_not_a_conflict_and_wrong_column_refused(store, tmp_path, monkeypatch,
                                                               capsys):
    rfis, col = setup(store)
    a = rfis["01001"]["id"]
    store.set_internal_value(P, column_id=col["id"], rfi_id=a, value="3/S-501",
                             expected_version=None, by=BY, by_name=None, audit={})
    path = write_log(tmp_path / "l.xlsx", [("01001", "3 / s-501")])
    code, body = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 0 and body["counts"]["alreadySame"] == 1
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    assert lt.main(["--project", P, "--xlsx", path, "--column", "Nope"]) == 2
    assert lt.main(["--project", P, "--xlsx", path, "--confirm"]) == 2


def test_too_long_is_listed():
    rows = [eb.LogRow(2, "01001", "1001", "x" * 20)]
    marks = [{"id": "r1", "number": "01001", "deleted": False}]
    got = lt.plan(rows, marks, {}, None, max_len=10)
    assert got["writes"] == {} and got["report"]["tooLong"] == ["01001"]
