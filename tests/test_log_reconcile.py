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


# ====================================================================== submittals per revision

from backend.log_reconcile import LogPair  # noqa: E402
from tests import submittal_log_sample as sample  # noqa: E402


def write_sub_log(path, rows, headers=("Submittal No.", "version"), sheet="Submittals"):
    return write_log(path, [["Submittals"], list(headers), *rows], sheet=sheet)


def test_read_log_pairs_headers(tmp_path):
    path = write_sub_log(tmp_path / "a.xlsx", [["03 30 00-12", 1], [None, 2],
                                               ["05 12 00-3", 0], ["03 30 00-12", 1]],
                         headers=(" Submittal  No. ", "Rev"))
    assert log_reconcile.read_log_pairs(path) == [LogPair("03 30 00-12", 1),
                                                  LogPair("05 12 00-3", 0)]
    for number, version in (("Submittal #", "Revision"), ("Submittal Number", "version")):
        path = write_sub_log(tmp_path / "b.xlsx", [["1", 0]], headers=(number, version))
        assert log_reconcile.read_log_pairs(path) == [LogPair("1", 0)]
    path = write_sub_log(tmp_path / "c.xlsx", [["1", 0]], headers=("Number", "version"))
    with pytest.raises(ValueError) as e:
        log_reconcile.read_log_pairs(path)
    assert "submittal number" in str(e.value) and "Number" in str(e.value)
    path = write_sub_log(tmp_path / "d.xlsx", [["1", 0]], headers=("Submittal No.", "Desc"))
    with pytest.raises(ValueError) as e:
        log_reconcile.read_log_pairs(path)
    assert "version" in str(e.value) and "Desc" in str(e.value)
    with pytest.raises(ValueError):
        log_reconcile.read_log_pairs(path, sheet="Nope")


def test_read_log_pairs_versions(tmp_path):
    path = write_sub_log(tmp_path / "v.xlsx", [
        ["A1", 0], ["A1", 1.0], ["A1", "2"], ["A2", "0 (reopened)"], ["A2", 0],
        ["A3", "1 (Reopened)"], ["A4", "rev A"], ["A5", ""], ["A6", None]])
    assert log_reconcile.read_log_pairs(path) == [
        LogPair("A1", 0), LogPair("A1", 1), LogPair("A1", 2), LogPair("A2", 0, True),
        LogPair("A3", 1, True), LogPair("A4", None), LogPair("A5", None), LogPair("A6", None)]


def test_fold_submittal_number():
    fold = log_reconcile.fold_submittal_number
    assert fold(" 03  30 00-12 ") == fold("03 30 00-12") == "03 30 00-12"
    assert fold("SUB-1a") == fold("sub-1A")


def _synced(store, clock):
    from tests.test_sync_submittals import env as sub_env, sync
    sub_env(store)
    sample.sync_sample(store, sync, clock)


def _pairs(*items):
    return [LogPair(n, v) for n, v in items]


def test_reconcile_submittal_classes(store, clock):
    from tests.test_sync_submittals import P as SP
    _synced(store, clock)
    got = log_reconcile.reconcile_submittals(store, SP, _pairs(
        ("03 30 00-12", 2), ("99 99 99-9", 1), ("TBD", 0), ("08 71 00-4", 2),
        ("05 12 00-3", 0), ("07 92 00-1", 0), ("05 12 00-3", None)))
    assert got == {"in_all": ["03 30 00-12 rev 2"], "not_in_acc": ["99 99 99-9 rev 1"],
                   "unofficial_number": ["TBD rev 0"],
                   "revision_not_read": ["08 71 00-4 rev 2"],
                   "nya_not_party": ["05 12 00-3 rev 0"],
                   "void_draft_or_private": ["07 92 00-1 rev 0"],
                   "bad_version": ["05 12 00-3 (version unreadable)"], "unexplained": []}


def test_reconcile_submittal_unexplained(store, clock, monkeypatch):
    """A row NYA took part in but that is unmarked fails (a broken mark never passes)."""
    from tests.test_sync_submittals import P as SP
    _synced(store, clock)
    real = store.submittal_revision_marks

    def unmarked(pid, ids):
        out = real(pid, ids)
        out["s-b"][1] = {**out["s-b"][1], "nya_first_seen_at": None}
        return out
    monkeypatch.setattr(store, "submittal_revision_marks", unmarked)
    got = log_reconcile.reconcile_submittals(store, SP, _pairs(("05 12 00-3", 1)))
    assert got["unexplained"] == ["05 12 00-3 rev 1"]


def test_reconcile_submittal_reads_once(store, clock, monkeypatch):
    from tests.test_sync_submittals import P as SP
    _synced(store, clock)
    calls = {"rows": 0, "marks": 0}
    rows, marks = store.submittal_rederive_rows, store.submittal_revision_marks

    def count_rows(pid):
        calls["rows"] += 1
        return rows(pid)

    def count_marks(pid, ids):
        calls["marks"] += 1
        return marks(pid, ids)
    monkeypatch.setattr(store, "submittal_rederive_rows", count_rows)
    monkeypatch.setattr(store, "submittal_revision_marks", count_marks)
    pairs = [LogPair(n, v) for n, v in (("03 30 00-12", r) for r in range(3))] * 5
    log_reconcile.reconcile_submittals(store, SP, pairs)
    assert calls == {"rows": 1, "marks": 1}


def test_reconcile_submittal_pairs(memory_store, clock, tmp_path, monkeypatch, capsys):
    """The log-shaped fixture: every pair in All or explained (exit 0); one unexplained pair
    more -> exit 1."""
    from tests.test_sync_submittals import P as SP
    _synced(memory_store, clock)
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (memory_store, None))
    path = tmp_path / "log.xlsx"
    path.write_bytes(sample.workbook())
    code = snapshot_cli.main(["reconcile-log", "--project", SP, "--kind", "submittal",
                              "--xlsx", str(path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "log pairs: 11" in out and "in All: 6" in out and "unexplained: 0" in out
    assert "NYA not a party in that revision (ball history unknown): 05 12 00-3 rev 0" in out
    assert "s-a" not in out and "~" not in out  # labels only, never ids or row keys
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(sample.workbook(sample.LOG_ROWS + (("03 30 00-12", "rev B"),)))
    assert snapshot_cli.main(["reconcile-log", "--project", SP, "--kind", "submittal",
                              "--xlsx", str(bad)]) == 1
    assert "version unreadable: 03 30 00-12 (version unreadable)" in capsys.readouterr().out


def test_reconcile_log_rfi_output_unchanged(memory_store, rfi_factory, tmp_path, monkeypatch,
                                            capsys):
    """The RFI run (no --kind, or --kind rfi): the output and exit code of before --kind
    (text frozen from the code before the submittal half)."""
    memory_store.create_project(P, "UCSF", "acc", "admin@nya.com")
    reconcile_fixture(memory_store, rfi_factory)
    monkeypatch.setattr(snapshot_cli, "_store_from_env", lambda: (memory_store, None))
    log = write_log(tmp_path / "x.xlsx", [["RFI #"], [101], [103], [104], [105], [999], [109]])
    frozen = (
        "log numbers: 6\n"
        "in All: 1\n"
        "not in ACC: 1\n"
        "never with NYA account: 1\n"
        "gone from ACC: 1\n"
        "draft, void or private: 1\n"
        "unexplained: 1\n"
        "not in ACC: 999\n"
        "never with NYA account: 103\n"
        "gone from ACC: 104\n"
        "draft, void or private: 109\n"
        "unexplained: 105\n"
    )
    for extra in ([], ["--kind", "rfi"], ["--kind", "rfi", "--sheet", "RFIs"]):
        code = snapshot_cli.main(["reconcile-log", "--project", P, "--xlsx", str(log), *extra])
        assert (code, capsys.readouterr().out) == (1, frozen), extra
