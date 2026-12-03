"""Excel log reconcile (spec Revision 1, R8.3): every RFI number in NYA's log is in the app's
All group or explained."""
from __future__ import annotations

import openpyxl
import pytest

from backend import log_reconcile, snapshot_cli
from backend.activity import activity_signature
from tests import fixtures as fx

P = fx.PROJECT_ID
ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID


def write_log(path, rows, sheet="RFIs"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def test_read_log_numbers_finds_header(tmp_path):
    path = write_log(tmp_path / "log.xlsx", [
        ["Nabih Youssef & Associates", "Today:"],
        ["RFI directory:", "P:\\x"],
        ["Hot RFIs", " RFI  Number ", "Description"],
        [None, 310, "a"],
        [None, None, "blank row skipped"],
        [None, 316.1, "b"],
        [None, 590.0, "c"],
        [None, "0042", "d"],
        [None, "5209 reopened", "e"],
        [None, "3112\nreturned", "f"],
        [None, 310, "repeat kept once"],
    ])
    assert log_reconcile.read_log_numbers(path) == [
        "310", "316.1", "590", "42", "5209", "3112"]


@pytest.mark.parametrize("header", ["RFI #", "rfi no.", "RFI No", "RFI number"])
def test_read_log_numbers_header_spellings(tmp_path, header):
    path = write_log(tmp_path / "log.xlsx", [["Title"], [header], [7]])
    assert log_reconcile.read_log_numbers(path) == ["7"]


def test_read_log_numbers_missing_header_errors(tmp_path):
    path = write_log(tmp_path / "log.xlsx", [["Number", "Description"], [1, "a"]])
    with pytest.raises(ValueError) as e:
        log_reconcile.read_log_numbers(path)
    assert "Number" in str(e.value) and "Description" in str(e.value)
    with pytest.raises(ValueError):
        log_reconcile.read_log_numbers(path, sheet="Nope")


def _x_scope(data):
    return str(data.get("title") or "").startswith("X")


def reconcile_fixture(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    rows = {
        "in": rfi_factory(status="open", title="X in", customIdentifier="0101"),
        "closed": rfi_factory(status="closed", title="X closed", customIdentifier="102"),
        "never": rfi_factory(status="open", title="X never", customIdentifier="103",
                             assignedTo=[{"id": OTHER}]),
        "gone": rfi_factory(status="open", title="X gone", customIdentifier="104"),
        "out": rfi_factory(status="open", title="Y out", customIdentifier="105"),
        "unread": rfi_factory(status="open", title="X unread", customIdentifier="106",
                              assignedTo=[{"id": OTHER}]),
        "stale": rfi_factory(status="open", title="X stale", customIdentifier="107",
                             assignedTo=[{"id": OTHER}]),
        "inlog": rfi_factory(status="open", title="X inlog", customIdentifier="108",
                             assignedTo=[{"id": OTHER}]),
        # Revision 2: void and private RFIs are ignored (stored, in no group)
        "void": rfi_factory(status="void", title="X void", customIdentifier="109"),
        "private": rfi_factory(status="open", title="X private", customIdentifier="110"),
        "void_other": rfi_factory(status="void", title="X void other", customIdentifier="111",
                                  assignedTo=[{"id": OTHER}]),
    }
    store.upsert_search_rows(P, list(rows.values()), scope=_x_scope)
    store.mark_deleted(P, {rows["gone"]["id"]})
    other = {"id": "e1", "published": "2026-01-01T00:00:00Z",
             "differences": [{"propertyName": "assignedTo", "newValue": OTHER}]}
    mine = {"id": "e2", "published": "2026-01-02T00:00:00Z",
            "differences": [{"propertyName": "assignedTo", "newValue": ME}]}
    for key, entries in (("never", [other]), ("stale", [other]), ("inlog", [other, mine])):
        r = rows[key]
        # `model` = the current log format (history.log_is_current)
        store.set_activity_log(P, {r["id"]: (activity_signature(r), None,
                                             [dict(e, model="rfi") for e in entries])})
    store.mark_history_stale(P, {rows["stale"]["id"]})
    store.set_history_inaccessible(P, {rows["private"]["id"]})
    return rows


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


@pytest.mark.parametrize("status", ["void", "draft"])
def test_reconcile_classes(store, rfi_factory, status):
    rows = reconcile_fixture(store, rfi_factory)
    store.upsert_search_rows(P, [{**rows["void"], "status": status}], scope=_x_scope)
    got = log_reconcile.reconcile(store, P, ["101", "102", "103", "104", "105", "999",
                                             "106", "107", "108", "109", "110", "111"])
    # 106 log never read, 107 log stale, 108 the received rule holds in the log but the row
    # is unmarked (a broken mark): unproven -> unexplained, never "never with NYA"
    assert got == {"in_all": ["101", "102"], "not_in_acc": ["999"],
                   "never_with_nya": ["103"], "gone_from_acc": ["104"],
                   "draft_void_or_private": ["109", "110", "111"],
                   "unexplained": ["105", "106", "107", "108"]}


def test_reconcile_cli_exit_codes(memory_store, rfi_factory, tmp_path, monkeypatch, capsys):
    memory_store.create_project(P, "UCSF", "acc", "admin@nya.com")
    rows = reconcile_fixture(memory_store, rfi_factory)
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (memory_store, None))
    ok = write_log(tmp_path / "ok.xlsx", [["RFI #"], [101], [103], [104], [999], [109]])
    assert snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(ok)]) == 0
    out = capsys.readouterr().out
    assert "draft, void or private: 1" in out
    assert "in All: 1" in out and "not in ACC: 1" in out and "999" in out
    assert "unexplained: 0" in out
    assert not any(r["id"] in out for r in rows.values())  # numbers only, never ids
    bad = write_log(tmp_path / "bad.xlsx", [["RFI #"], [101], [105]])
    assert snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(bad)]) == 1
    assert "unexplained: 1" in capsys.readouterr().out
    unread = write_log(tmp_path / "unread.xlsx", [["RFI #"], [106]])
    assert snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(unread)]) == 1
    assert "unexplained: 1" in capsys.readouterr().out
    assert snapshot_cli.main(["reconcile-log", "--project", "nope", "--xlsx", str(ok)]) == 2
    assert snapshot_cli.main(["reconcile-log", "--project", P,
                              "--xlsx", str(tmp_path / "missing.xlsx")]) == 2
    assert snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(ok),
                              "--sheet", "Nope"]) == 2
    noheader = write_log(tmp_path / "nh.xlsx", [["Number"], [1]])
    assert snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(noheader)]) == 2
