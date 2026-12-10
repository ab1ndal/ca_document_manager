"""engr_backfill_cli: the Excel log's Engr column -> the project Person column (synthetic data
only; memory store, Postgres variant marked `db`)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import openpyxl
import pytest

from backend import cell_locks as cl
from backend import engr_backfill_cli as eb
from backend import internal_columns as ic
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


def write_log(path, rows, sheet="RFIs", title_rows=3):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for n in range(title_rows):
        ws.append([f"Synthetic log title {n}"])
    ws.append(["Hot", "RFI Number", "Description", "Engr"])
    for number, engr in rows:
        ws.append([None, number, "x", engr])
    wb.save(path)
    return str(path)


def setup(store, numbers=("01001", "01002", "01003", "01004", "01005", "01006", "01007",
                          "05323.2", "01009", "01010")):
    rfis = {n: fx.make_rfi(customIdentifier=n) for n in numbers}
    store.upsert_search_rows(P, list(rfis.values()))
    people = {}
    for name, initials in (("Ann Moss", "AM"), ("Al Green", "AG"), ("Ana Zhou", "AZ"),
                           ("Yu Han", "YH"), ("Cy Bell", "CB"), ("Jo Park", "JP"),
                           ("Mia Pell", "MP")):
        p = store.add_directory_person(P, "outside_person", name=name, initials=initials, by=BY)
        people[initials] = p["id"]
    hdr = store.add_directory_person(P, "company", name="HDR", by=BY)
    people["HDR"] = hdr["id"]
    col, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "Engineer assigned", "type": "person", "scope": "project"}), by=BY)
    return rfis, people, col


def _ids(rfis, people, store, col):
    return {c["rfiId"]: c["value"] for c in store.internal_column_values(P, col["id"])}


def _run(monkeypatch, store, argv, capsys):
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    code = eb.main(argv)
    out = capsys.readouterr()
    text = out.out
    body = json.loads(text[text.index("{"):])
    return code, body, text, out.err


def test_read_log_finds_header_and_numbers(tmp_path):
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM"), (1002.0, "AG, AZ"), (None, "x"),
                                           ("05323.2", " cb "), ("1004 reopened", None)])
    rows = eb.read_log(path)
    assert [(r.number, r.key, r.engr) for r in rows] == [
        ("01001", "1001", "AM"), ("1002", "1002", "AG, AZ"), ("05323.2", "5323.2", "cb"),
        ("1004", "1004", "")]
    assert rows[0].row == 5


def test_read_log_refusals(tmp_path):
    path = write_log(tmp_path / "l.xlsx", [("1", "AM")])
    with pytest.raises(ValueError, match="no sheet"):
        eb.read_log(path, "Nope")
    wb = openpyxl.Workbook()
    wb.active.title = "RFIs"
    wb.active.append(["RFI Number", "Description"])
    wb.save(tmp_path / "noengr.xlsx")
    with pytest.raises(ValueError, match="Engr"):
        eb.read_log(tmp_path / "noengr.xlsx")
    deep = write_log(tmp_path / "deep.xlsx", [("1", "AM")], title_rows=20)
    with pytest.raises(ValueError, match="first 15 rows"):
        eb.read_log(deep)


def test_dry_run_plans_and_writes_nothing(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    store.set_internal_value(P, column_id=col["id"], rfi_id=rfis["01006"]["id"],
                             value=[people["YH"]], expected_version=None, by=BY, by_name=None,
                             audit={"column": col["id"], "rfi": rfis["01006"]["id"]})
    store.set_internal_value(P, column_id=col["id"], rfi_id=rfis["01007"]["id"],
                             value=[people["AM"]], expected_version=None, by=BY, by_name=None,
                             audit={"column": col["id"], "rfi": rfis["01007"]["id"]})
    path = write_log(tmp_path / "l.xlsx", [
        ("01001", "AM"), ("1002", "AG, AZ"), ("01003", "YH, AM, HDR"), ("01004", "JP/CB"),
        ("01005", "SJ YH"),            # SJ unknown: the whole cell is unmatched
        ("01006", "YH"),               # already the same
        ("01007", "AG"),               # stored AM: conflict
        ("05323.2", "cb"),             # case folded
        ("01009", "MP, AMa"),          # AMA is nobody: never folded into AM
        ("01010", "AM"), ("01010", "AG"),  # review rounds: teams merged
        ("09999", "AM"),               # not in ACC
        ("01001", "am"),               # duplicate row, same team
    ])
    before = _ids(rfis, people, store, col)
    code, body, text, _err = _run(monkeypatch, store,
                                  ["--project", P, "--xlsx", path, "--merge-rounds"], capsys)
    assert code == 1 and body["dryRun"] is True
    c = body["counts"]
    assert body["rowsRead"] == 13
    assert c["cellsToWrite"] == 6  # 1001, 1002, 1003, 1004, 5323.2, 1010 (merged)
    assert c["alreadySame"] == 1 and c["conflictsStored"] == 1
    assert c["conflictsDuplicateRows"] == 0 and c["notFound"] == 1
    assert c["roundsMerged"] == 1
    assert body["roundsMerged"][0]["rfi"] == "01010"
    assert body["roundsMerged"][0]["team"] == "Ann Moss (AM); Al Green (AG)"
    assert c["unmatched"] == 2 and c["rfisMatched"] == 10
    tokens = {t["token"]: t for t in body["unmatchedTokens"]}
    assert set(tokens) == {"SJ", "AMA"} and tokens["AMA"]["examples"] == ["01009"]
    assert body["conflictsStored"] == [{"rfi": "01007", "engr": "AG", "log": "Al Green (AG)",
                                        "stored": "Ann Moss (AM)"}]
    assert body["notFound"] == ["09999"]
    assert "database:" not in text
    for pid in people.values():
        assert pid not in text  # labels only, never ids
    assert _ids(rfis, people, store, col) == before


def test_whitespace_split_matches_full_cell(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01005", "AG YH"), ("01001", "Ann Moss")])
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY],
                                   capsys)
    assert code == 0 and body["written"] == 2
    got = _ids(rfis, people, store, col)
    assert got[rfis["01005"]["id"]] == [people["AG"], people["YH"]]
    assert got[rfis["01001"]["id"]] == [people["AM"]]


@pytest.mark.parametrize("mode", [[], ["--bulk"], ["--per-cell"]])
def test_confirm_writes_audits_and_skips_locked(store, tmp_path, monkeypatch, capsys, mode):
    rfis, people, col = setup(store)
    store.set_directory_active(P, people["CB"], False, expected_version=None, by=BY)
    store.acquire_cell_lock(P, column_id=col["id"], item_id=rfis["01002"]["id"],
                            lease_id=cl.new_lease(), holder_key="oid-b|bo@nya.com",
                            holder_name="Bo", session_id="sessionB-0000000001",
                            view_id=None, ttl_s=20, max_hold_s=900, max_per_user=4)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM"), ("1002", "AG, AZ"),
                                           ("01004", "JP/CB")])
    code, body, text, _err = _run(monkeypatch, store,
                                  ["--project", P, "--xlsx", path, "--confirm", "--by", BY,
                                   *mode], capsys)
    assert text.startswith("database: localhost / cadocmgr_test")
    assert body["mode"] == ("per_cell" if mode == ["--per-cell"] else "bulk")
    assert code == 1 and body["written"] == 2 and body["locked"] == ["01002"]
    assert body["inactivePeopleUsed"] == [{"person": "Cy Bell (CB)", "status": "inactive",
                                           "cells": 1}]
    got = _ids(rfis, people, store, col)
    assert got == {rfis["01001"]["id"]: [people["AM"]],
                   rfis["01004"]["id"]: [people["JP"], people["CB"]]}
    actions = [a["action"] for a in store.search_audit(AuditQuery(project_id=P), 200)]
    assert actions.count("engr_backfill") == 1
    if mode == ["--per-cell"]:
        assert actions.count("internal_value_set") == 2
        assert actions.count("inactive_person_assigned") == 1
        assert actions.count("internal_values_bulk_set") == 0
    else:
        assert actions.count("internal_value_set") == 0
        [bulk] = [a for a in store.search_audit(AuditQuery(project_id=P), 200)
                  if a["action"] == "internal_values_bulk_set"]
        assert (bulk["detail"]["count"], bulk["detail"]["locked"]) == (2, 1)
        assert bulk["detail"]["inactivePeople"] == [
            {"person": people["CB"], "status": "inactive", "cells": 1}]
        assert bulk["detail"]["run"]["file"] == "l.xlsx"
    run = next(a for a in store.search_audit(AuditQuery(project_id=P), 200)
               if a["action"] == "engr_backfill")
    assert run["detail"]["written"] == 2 and run["detail"]["locked"] == ["01002"]
    assert run["detail"]["file"] == "l.xlsx"
    assert run["detail"]["mode"] == body["mode"]
    # a second run: nothing to write, the written cells are already the same
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY,
                                    *mode], capsys)
    assert body["counts"]["alreadySame"] == 2 and body["written"] == 0


def test_emptied_cell_is_filled(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    rid = rfis["01001"]["id"]
    cell = store.set_internal_value(P, column_id=col["id"], rfi_id=rid, value=[people["YH"]],
                                    expected_version=None, by=BY, by_name=None,
                                    audit={"column": col["id"], "rfi": rid})
    store.set_internal_value(P, column_id=col["id"], rfi_id=rid, value=None,
                             expected_version=cell["version"], by=BY, by_name=None,
                             audit={"column": col["id"], "rfi": rid})
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM")])
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY],
                                   capsys)
    assert code == 0 and body["written"] == 1
    assert _ids(rfis, people, store, col)[rid] == [people["AM"]]


def test_exit_2_cases(store, tmp_path, monkeypatch, capsys):
    setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM")])
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    assert eb.main(["--project", "nope", "--xlsx", path]) == 2
    assert eb.main(["--project", P, "--xlsx", path, "--column", "Nope"]) == 2
    assert eb.main(["--project", P, "--xlsx", str(tmp_path / "missing.xlsx")]) == 2
    assert eb.main(["--project", P, "--xlsx", path, "--sheet", "Other"]) == 2
    assert eb.main(["--project", P, "--xlsx", path, "--confirm"]) == 2  # no --by
    err = capsys.readouterr().err
    assert "not found" in err and "Person column" in err and "--by" in err


def test_column_by_id(store, tmp_path, monkeypatch, capsys):
    _rfis, _people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM")])
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--column", col["id"]],
                                   capsys)
    assert code == 0 and body["counts"]["cellsToWrite"] == 1


def test_ambiguous_number_listed(memory_store, tmp_path, monkeypatch, capsys):
    store = memory_store
    store.create_project(P, "Proj", "acc", BY)
    setup(store, numbers=("01001", "1001"))
    path = write_log(tmp_path / "l.xlsx", [("1001", "AM")])
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path],
                                   capsys)
    assert code == 1 and body["numberMatchesSeveralRfis"] == ["1001"]


def test_mixed_cell_keeps_resolved_name(store, tmp_path, monkeypatch, capsys):
    # "Ann Moss, AG YH": the separator means no space split, so "Ann Moss" is never split into
    # other people's initials; the unspaced part stays unmatched (listed, nothing written)
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "Ann Moss, AG YH")])
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY],
                                   capsys)
    assert code == 1 and body["written"] == 0
    assert _ids(rfis, people, store, col) == {}


def test_same_value_written_meanwhile_counts_as_already_same(store, tmp_path, monkeypatch,
                                                              capsys):
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM")])
    real = eb.plan

    def plan_then_someone_writes(*a, **k):
        out = real(*a, **k)
        store.set_internal_value(P, column_id=col["id"], rfi_id=rfis["01001"]["id"],
                                 value=[people["AM"]], expected_version=None, by="x@nya.com",
                                 by_name=None, audit={"rfi": rfis["01001"]["id"]})
        return out

    monkeypatch.setattr(eb, "plan", plan_then_someone_writes)
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY],
                                   capsys)
    assert body["written"] == 0 and body["alreadySameAtWrite"] == 1


def test_aliases_rewrite_tokens(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "MP, AMa"), ("01002", "ag-yh")])
    code, body, _text, _err = _run(monkeypatch, store,
                                   ["--project", P, "--xlsx", path, "--confirm", "--by", BY,
                                    "--alias", "AMa=AM", "--alias", "AG-YH=AG, YH"], capsys)
    assert code == 0 and body["written"] == 2
    got = _ids(rfis, people, store, col)
    assert got[rfis["01001"]["id"]] == [people["MP"], people["AM"]]
    assert got[rfis["01002"]["id"]] == [people["AG"], people["YH"]]


def test_bad_alias_exits_2(monkeypatch, capsys):
    assert eb.main(["--project", P, "--xlsx", "x.xlsx", "--alias", "AMa"]) == 2


def test_apply_aliases_whole_tokens_only():
    assert eb.apply_aliases("AM, AMa/SIDEPLATE", {"AMA": "AM", "SIDEPLATE": "SP"}) == "AM, AM/SP"
    assert eb.apply_aliases("AMAX", {"AMA": "AM"}) == "AMAX"
    assert eb.apply_aliases("AG-YH AM", {"AG-YH": "AG, YH"}) == "AG, YH, AM"


def test_rounds_listed_unless_merged(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01010", "AM"), ("01010", "AG")])
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 1 and body["counts"]["conflictsDuplicateRows"] == 1
    assert body["counts"]["cellsToWrite"] == 0 and body["counts"]["roundsMerged"] == 0


@pytest.mark.parametrize("mode", [[], ["--per-cell"]])
def test_written_meanwhile_same_or_conflict(store, tmp_path, monkeypatch, capsys, mode):
    """Cells filled between the plan and the write: the same team counts as already same, a
    different one is a conflict (never overwritten), in both modes."""
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM"), ("01002", "AG"), ("01003", "AZ")])
    real = eb.plan

    def plan_then_someone_writes(*a, **k):
        out = real(*a, **k)
        for n, who in (("01001", "AM"), ("01002", "YH")):
            store.set_internal_value(P, column_id=col["id"], rfi_id=rfis[n]["id"],
                                     value=[people[who]], expected_version=None,
                                     by="x@nya.com", by_name=None, audit={"rfi": n})
        return out

    monkeypatch.setattr(eb, "plan", plan_then_someone_writes)
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                        "--confirm", "--by", BY, *mode], capsys)
    assert code == 1
    assert (body["written"], body["alreadySameAtWrite"], body["conflictsAtWrite"]) == (
        1, 1, ["01002"])
    got = _ids(rfis, people, store, col)
    assert got[rfis["01002"]["id"]] == [people["YH"]]
    assert got[rfis["01003"]["id"]] == [people["AZ"]]


def test_bulk_batches_and_refused_batch_falls_back(store, tmp_path, monkeypatch, capsys):
    """BULK_BATCH cells per call (one bulk audit each); a batch the store refuses as a whole is
    retried cell by cell, so only the refused cell is listed as failed."""
    from backend.store import UnknownPerson

    rfis, people, col = setup(store)
    monkeypatch.setattr(eb, "BULK_BATCH", 2)
    path = write_log(tmp_path / "l.xlsx", [("01001", "AM"), ("01002", "AG"), ("01003", "AZ"),
                                           ("01004", "YH"), ("01005", "JP")])
    real_bulk = store.set_internal_values_bulk
    real_one = store.set_internal_value
    bad = rfis["01004"]["id"]

    def bulk(*a, **k):
        if any(i == bad for i, _ in k["items"]):
            raise UnknownPerson()
        return real_bulk(*a, **k)

    def one(*a, **k):
        if k["rfi_id"] == bad:
            raise UnknownPerson()
        return real_one(*a, **k)

    monkeypatch.setattr(store, "set_internal_values_bulk", bulk)
    monkeypatch.setattr(store, "set_internal_value", one)
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                        "--confirm", "--by", BY], capsys)
    assert code == 1 and body["written"] == 4
    assert [f["rfi"] for f in body["failed"]] == ["01004"]
    actions = [a["action"] for a in store.search_audit(AuditQuery(project_id=P), 200)]
    assert actions.count("internal_values_bulk_set") == 2  # batches 1 and 3 (01005 alone)
    assert actions.count("internal_value_set") == 1  # 01003 of the refused batch
    assert len(_ids(rfis, people, store, col)) == 4


FIVE = [("01001", "AM"), ("01002", "AG"), ("01003", "AZ"), ("01004", "YH"), ("01005", "JP")]


def _run_audit(store):
    return next(a for a in store.search_audit(AuditQuery(project_id=P), 200)
                if a["action"] == "engr_backfill")


def test_bulk_batch_error_listed_and_next_batch_runs(store, tmp_path, monkeypatch, capsys):
    """A batch lost to an error (a deadlock, a dropped connection) lists its RFIs as failed;
    the run goes on, reports and audits."""
    rfis, people, col = setup(store)
    monkeypatch.setattr(eb, "BULK_BATCH", 2)
    path = write_log(tmp_path / "l.xlsx", FIVE)
    real = store.set_internal_values_bulk
    calls = []

    def bulk(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("deadlock detected")
        return real(*a, **k)

    monkeypatch.setattr(store, "set_internal_values_bulk", bulk)
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                        "--confirm", "--by", BY], capsys)
    assert code == 1 and body["written"] == 3
    assert body["failed"] == [{"rfi": n, "error": "RuntimeError: deadlock detected"}
                              for n in ("01003", "01004")]
    assert _run_audit(store)["detail"]["written"] == 3


def test_bulk_column_archived_mid_run_stops(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    monkeypatch.setattr(eb, "BULK_BATCH", 2)
    path = write_log(tmp_path / "l.xlsx", FIVE)
    real = store.set_internal_values_bulk
    calls = []

    def bulk(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            store.set_internal_column_archived(P, col["id"], True,
                                               expected_version=col["version"], by=BY)
        return real(*a, **k)

    monkeypatch.setattr(store, "set_internal_values_bulk", bulk)
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                        "--confirm", "--by", BY], capsys)
    assert code == 1 and body["written"] == 2 and len(calls) == 2
    assert [f["rfi"] for f in body["failed"]] == ["01003", "01004", "01005"]
    assert {f["error"] for f in body["failed"]} == {"column archived"}
    assert _run_audit(store)["detail"]["failed"] == 3


def test_per_cell_error_still_reports_and_audits(store, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    path = write_log(tmp_path / "l.xlsx", FIVE)
    real = store.set_internal_value
    calls = []

    def one(*a, **k):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("connection lost")
        return real(*a, **k)

    monkeypatch.setattr(store, "set_internal_value", one)
    code, body, _text, _err = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                        "--confirm", "--by", BY, "--per-cell"],
                                   capsys)
    assert code == 1 and body["written"] == 2
    assert body["stopped"] == "RuntimeError: connection lost"
    run = _run_audit(store)["detail"]
    assert run["written"] == 2 and run["stopped"] == "RuntimeError: connection lost"


def test_conflicts_at_write_alone_exit_1():
    counts = {k: 0 for k in ("conflictsStored", "conflictsDuplicateRows", "unmatched",
                             "ambiguous", "tooMany", "numberMatchesSeveralRfis")}
    assert not eb.listed({"counts": counts})
    assert eb.listed({"counts": counts, "conflictsAtWrite": ["01002"]})
    assert eb.listed({"counts": counts, "stopped": "RuntimeError"})


# ====================================================================== submittals per revision
# Made-up numbers and people only (the log-shaped sample of `tests/submittal_log_sample.py`).

from tests import submittal_log_sample as sample  # noqa: E402

SUB_FLT = {"v": 1, "kind": "submittal", "root": {"all": []}}
SUB_HEADERS = ("Submittal No.", "Spec No.", "version", "Rec'd", "Description", "Engr")


def write_sub_log(path, rows, sheet="Submittals", title_rows=6, headers=SUB_HEADERS):
    """A Submittals sheet whose header is row `title_rows + 1` (row 7 by default); `rows` =
    (number, version, engr)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for n in range(title_rows):
        ws.append([f"Synthetic submittal log title {n}"])
    ws.append(list(headers))
    for number, version, engr in rows:
        if number is None and version is None and engr is None:
            ws.append([None, None, None, None, None, " "])  # a blank row (a space only)
            continue
        ws.append([number, "00 00 00", version, None, "item", engr])
    wb.save(path)
    return str(path)


def sub_setup(store, clock):
    """The synced sample (project `sub-1`), its people and an RFI "Engineer assigned" (the
    other kind's column, which a submittal run must never find)."""
    from tests.test_sync_submittals import P as SP, env as sub_env, sync

    sub_env(store)
    sample.sync_sample(store, sync, clock)
    people = {}
    for name, initials in (("Ann Moss", "AM"), ("Al Green", "AG"), ("Yu Han", "YH"),
                           ("Cy Bell", "CB")):
        p = store.add_directory_person(SP, "outside_person", name=name, initials=initials,
                                       by=BY)
        people[initials] = p["id"]
    rfi_col, _ = store.create_internal_column(SP, ic.check_new_column(
        {"name": "Engineer assigned", "type": "person", "scope": "project"}), by=BY)
    return SP, people, rfi_col


def sub_column(store, pid):
    col, _ = store.create_internal_column(pid, ic.check_new_column(
        {"name": "Engineer assigned", "type": "person", "scope": "project",
         "itemKind": "submittal"}), by=BY)
    return col


def _values(store, pid, col):
    return {c["rfiId"]: c["value"] for c in store.internal_column_values(pid, col["id"])}


def _no_ids(text, people):
    assert "~" not in text  # never a revision row key
    for sid, *_ in sample.ITEMS:
        assert f'"{sid}' not in text and f" {sid}" not in text
    for pid in people.values():
        assert pid not in text


def _run_audit_of(store, pid):
    return next(a for a in store.search_audit(AuditQuery(project_id=pid), 200)
                if a["action"] == "engr_backfill")


def test_read_submittal_log_header_pairs_and_no_number(tmp_path):
    path = write_sub_log(tmp_path / "s.xlsx", [
        ("03 30 00-12", 0, "AM"), ("03 30 00-12", 1.0, "AG"),
        ("03 30 00-12", "1 (Reopened)", "ag"),
        (None, 2, "YH"),            # no number: counted
        (None, None, None),         # an empty row: not counted
        ("05 12 00-3", "rev B", "CB")])
    rows, no_number = eb.read_submittal_log(path)
    assert no_number == 1
    assert [(r.row, r.pair.number, r.pair.version, r.pair.reopened, r.engr) for r in rows] == [
        (8, "03 30 00-12", 0, False, "AM"), (9, "03 30 00-12", 1, False, "AG"),
        (10, "03 30 00-12", 1, True, "ag"), (13, "05 12 00-3", None, False, "CB")]
    assert rows[1].key == rows[2].key  # "1 (reopened)" folds into 1
    assert [p.version for p in eb.log_pairs(rows)] == [0, 1, None]


def test_read_submittal_log_refusals(tmp_path):
    path = write_sub_log(tmp_path / "s.xlsx", [("1", 0, "AM")])
    with pytest.raises(ValueError, match="no sheet"):
        eb.read_submittal_log(path, "Nope")
    noengr = write_sub_log(tmp_path / "e.xlsx", [("1", 0, "AM")],
                           headers=("Submittal No.", "Spec No.", "version", "Rec'd", "x", "y"))
    with pytest.raises(ValueError, match="Engr"):
        eb.read_submittal_log(noengr)
    nover = write_sub_log(tmp_path / "v.xlsx", [("1", 0, "AM")],
                          headers=("Submittal No.", "Spec No.", "x", "Rec'd", "y", "Engr"))
    with pytest.raises(ValueError, match="version"):
        eb.read_submittal_log(nover)
    deep = write_sub_log(tmp_path / "d.xlsx", [("1", 0, "AM")], title_rows=15)
    with pytest.raises(ValueError, match="first 15 rows"):
        eb.read_submittal_log(deep)
    # the RFI default does not read a Submittals sheet
    with pytest.raises(ValueError, match="no sheet 'RFIs'"):
        eb.read_log(path)


SUB_LOG = [
    ("03 30 00-12", 0, "AM"),
    ("03 30 00-12", 1.0, "AG"),
    ("03 30 00-12", "1 (reopened)", "ag"),   # the same pair, the same team: one cell
    ("03 30 00-12", "2", "AG, YH"),
    ("05 12 00-3", 0, "AM"),                 # NYA not a party in rev 0
    ("05 12 00-3", 1, "YH"),
    ("07 92 00-1", 0, "AM"),                 # void in ACC
    ("08 71 00-4", 0, "CB"), ("08 71 00-4", "0 (reopened)", "AM"),  # rounds, other teams
    ("08 71 00-4", 2, "AM"),                 # a revision not read yet
    ("TBD", 0, "AM"),                        # unofficial number
    ("99 99 99-9", 1, "AM"),                 # never in ACC
    ("05 12 00-3", "rev B", "AM"),           # version unreadable
    (None, 1, "AM"),                         # no number
]
# without the version-unreadable row (that one fails the run)
SUB_LOG_OK = [r for r in SUB_LOG if r[1] != "rev B"]


def test_submittal_dry_run_pairs_reasons_and_rounds(store, clock, tmp_path, monkeypatch,
                                                    capsys):
    pid, people, rfi_col = sub_setup(store, clock)
    col = sub_column(store, pid)
    path = write_sub_log(tmp_path / "s.xlsx", SUB_LOG)
    code, body, text, _err = _run(monkeypatch, store, ["--project", pid, "--kind", "submittal",
                                                       "--xlsx", path], capsys)
    assert code == 1 and body["dryRun"] is True  # the rounds are listed
    assert body["kind"] == "submittal" and body["sheet"] == "Submittals"
    c = body["counts"]
    assert body["rowsRead"] == 13 and body["logPairs"] == 11
    assert c["noNumber"] == 1 and c["notListed"] == 5
    assert c["versionUnreadable"] == 1 and c["pairsUnexplained"] == 0
    assert body["versionUnreadable"] == ["05 12 00-3 (version unreadable)"]
    assert c["revisionRowsMatched"] == 5 and c["cellsToWrite"] == 4
    assert c["conflictsDuplicateRows"] == 1 and c["roundsMerged"] == 0
    assert body["notListed"] == {
        "NYA not a party in that revision (ball history unknown)": ["05 12 00-3 rev 0"],
        "void, draft or private": ["07 92 00-1 rev 0"],
        "revision not read yet": ["08 71 00-4 rev 2"],
        "unofficial number": ["TBD rev 0"],
        "not in ACC (never synced, or deleted there)": ["99 99 99-9 rev 1"]}
    assert body["conflictsDuplicateRows"] == [
        {"submittal": "08 71 00-4 rev 0", "engr": ["CB", "AM"], "rows": [15, 16]}]
    _no_ids(text, people)
    assert _values(store, pid, col) == {} and _values(store, pid, rfi_col) == {}


def test_submittal_confirm_writes_revision_rows(store, clock, tmp_path, monkeypatch, capsys):
    from backend.submittal_revisions import row_key

    pid, people, rfi_col = sub_setup(store, clock)
    col = sub_column(store, pid)
    path = write_sub_log(tmp_path / "s.xlsx", SUB_LOG_OK)
    argv = ["--project", pid, "--kind", "submittal", "--xlsx", path, "--merge-rounds",
            "--confirm", "--by", BY]
    code, body, text, _err = _run(monkeypatch, store, argv, capsys)
    assert code == 0 and body["written"] == 5, body
    assert text.startswith("database: localhost / cadocmgr_test")
    assert body["roundsMerged"] == [{"submittal": "08 71 00-4 rev 0", "engr": ["CB", "AM"],
                                     "rows": [15, 16], "team": "Cy Bell (CB); Ann Moss (AM)"}]
    assert _values(store, pid, col) == {
        row_key("s-a", 0): [people["AM"]], row_key("s-a", 1): [people["AG"]],
        row_key("s-a", 2): [people["AG"], people["YH"]], row_key("s-b", 1): [people["YH"]],
        row_key("s-d", 0): [people["CB"], people["AM"]]}
    assert _values(store, pid, rfi_col) == {}  # the RFI column is another column
    _no_ids(text, people)
    run = _run_audit_of(store, pid)
    assert run["detail"]["kind"] == "submittal" and run["detail"]["written"] == 5
    # again: all already the same, nothing written
    code, body, _text, _err = _run(monkeypatch, store, argv, capsys)
    assert code == 0 and body["written"] == 0 and body["counts"]["alreadySame"] == 5


def test_submittal_per_cell_audits_item_labels(store, clock, tmp_path, monkeypatch, capsys):
    pid, _people, _rfi_col = sub_setup(store, clock)
    col = sub_column(store, pid)
    path = write_sub_log(tmp_path / "s.xlsx", [("03 30 00-12", 2, "AM"),
                                               ("05 12 00-3", 1, "AG")])
    code, body, _text, _err = _run(monkeypatch, store, [
        "--project", pid, "--kind", "submittal", "--xlsx", path, "--per-cell", "--confirm",
        "--by", BY], capsys)
    assert code == 0 and body["written"] == 2 and body["mode"] == "per_cell"
    sets = [a["detail"] for a in store.search_audit(AuditQuery(project_id=pid), 200)
            if a["action"] == "internal_value_set"]
    assert sorted((d["itemKind"], d["itemNumber"]) for d in sets) == [
        ("submittal", "03 30 00-12 rev 2"), ("submittal", "05 12 00-3 rev 1")]
    assert all("rfiNumber" not in d and d["column"] == col["id"] for d in sets)


def test_submittal_column_kept_apart_from_rfi_column(store, clock, tmp_path, monkeypatch,
                                                     capsys):
    pid, _people, _rfi_col = sub_setup(store, clock)
    path = write_sub_log(tmp_path / "s.xlsx", [("03 30 00-12", 2, "AM")])
    monkeypatch.setattr(eb, "_store_from_env", lambda: (store, None, SETTINGS))
    # only the RFI "Engineer assigned" exists: a submittal run does not find it
    assert eb.main(["--project", pid, "--kind", "submittal", "--xlsx", path]) == 2
    assert "--create-column" in capsys.readouterr().err
    # --create-column is for submittals only
    assert eb.main(["--project", pid, "--xlsx", path, "--create-column"]) == 2
    # submittals off: refused
    store.set_item_kinds(pid, ["rfi"], BY)
    assert eb.main(["--project", pid, "--kind", "submittal", "--xlsx", path]) == 2
    assert "turned off" in capsys.readouterr().err


def _sub_views(store, pid):
    shared = store.create_view(pid, "submittal", {
        "name": "Synthetic submittals", "id": "syn-subs", "visibility": "shared",
        "owner_key": None, "filter": SUB_FLT,
        "columns": [{"key": "number", "label": "Number", "enabled": True}]}, BY)
    private = store.create_view(pid, "submittal", {
        "name": "My submittals", "id": "my-subs", "visibility": "private",
        "owner_key": "oid-z|z@nya.com", "filter": SUB_FLT}, BY)
    return shared, private


def test_create_column_dry_run_then_confirm_idempotent(store, clock, tmp_path, monkeypatch,
                                                       capsys):
    pid, people, rfi_col = sub_setup(store, clock)
    _sub_views(store, pid)
    before = {v["id"]: v["version"] for v in store.list_all_views(pid, "submittal")}
    path = write_sub_log(tmp_path / "s.xlsx", [("03 30 00-12", 2, "AM")])
    argv = ["--project", pid, "--kind", "submittal", "--xlsx", path, "--create-column"]

    code, body, text, _err = _run(monkeypatch, store, argv, capsys)
    assert code == 0 and body["dryRun"] is True
    setup = body["createColumn"]
    assert setup["column"] == "would create" and setup["viewsDue"] == len(before)
    assert setup["views"] == {"Synthetic submittals (shared)": "added",
                              "My submittals (private)": "added"}
    assert body["counts"]["cellsToWrite"] == 1
    assert "database:" not in text
    assert store.list_internal_columns(pid, kind="submittal") == []
    assert {v["id"]: v["version"] for v in store.list_all_views(pid, "submittal")} == before

    code, body, text, _err = _run(monkeypatch, store, [*argv, "--confirm", "--by", BY], capsys)
    assert code == 0 and body["written"] == 1, body
    assert text.startswith("database: localhost / cadocmgr_test")
    assert body["createColumn"]["column"] == "created"
    assert body["createColumn"]["viewsUpdated"] == len(before)
    [col] = store.list_internal_columns(pid, kind="submittal")
    assert (col["name"], col["type"], col["scope"], ic.kind_of(col)) == (
        "Engineer assigned", "person", "project", "submittal")
    assert col["id"] != rfi_col["id"]
    for v in store.list_all_views(pid, "submittal"):
        entry = next(c for c in v["columns"] if c["key"] == ic.column_key(col["id"]))
        assert entry["enabled"] is True
    shared = next(v for v in store.list_all_views(pid, "submittal") if v["id"] == "syn-subs")
    assert shared["columns"][0]["key"] == "number"  # kept, the new one appended
    actions = [a["action"] for a in store.search_audit(AuditQuery(project_id=pid), 200)]
    assert actions.count("internal_column_created") == 2  # the RFI one + this one
    assert actions.count("view_updated") == 1  # the shared view only
    run = _run_audit_of(store, pid)["detail"]
    assert run["columnCreated"] is True and run["viewsUpdated"] == len(before)
    _no_ids(text, people)

    # again: the column exists, every view current, the cell already the same
    code, body, _text, _err = _run(monkeypatch, store, [*argv, "--confirm", "--by", BY], capsys)
    assert code == 0 and body["written"] == 0 and body["counts"]["alreadySame"] == 1
    assert body["createColumn"]["column"] == "exists"
    assert body["createColumn"]["viewsDue"] == 0
    assert set(body["createColumn"]["views"].values()) == {"current"}
    assert len(store.list_internal_columns(pid, kind="submittal")) == 1
    actions = [a["action"] for a in store.search_audit(AuditQuery(project_id=pid), 200)]
    assert actions.count("view_updated") == 1  # no view written by the re-run
    assert "viewsUpdated" not in body["createColumn"]


def test_create_column_leaves_a_hidden_listing_alone(store, clock, tmp_path, monkeypatch,
                                                    capsys):
    pid, _people, _rfi_col = sub_setup(store, clock)
    col = sub_column(store, pid)
    shared, _private = _sub_views(store, pid)
    hidden = {**ic.nya_entry(col), "enabled": False}
    shared = store.update_view(pid, shared["id"], {"columns": [*shared["columns"], hidden]},
                               shared["version"], BY)
    path = write_sub_log(tmp_path / "s.xlsx", [("03 30 00-12", 2, "AM")])
    argv = ["--project", pid, "--kind", "submittal", "--xlsx", path, "--create-column",
            "--confirm", "--by", BY]
    code, body, _text, _err = _run(monkeypatch, store, argv, capsys)
    assert code == 0
    assert body["createColumn"]["column"] == "exists"
    assert body["createColumn"]["views"] == {"Synthetic submittals (shared)": "listed (hidden)",
                                             "My submittals (private)": "added"}
    assert body["createColumn"]["viewsUpdated"] == 1
    views = {v["id"]: v for v in store.list_all_views(pid, "submittal")}
    assert views["syn-subs"]["version"] == shared["version"]  # untouched
    entry = next(c for c in views["syn-subs"]["columns"] if c["key"] == ic.column_key(col["id"]))
    assert entry["enabled"] is False  # stays hidden
    assert any(c["key"] == ic.column_key(col["id"]) and c["enabled"]
               for c in views["my-subs"]["columns"])
    versions = {k: v["version"] for k, v in views.items()}
    audits = len(store.search_audit(AuditQuery(project_id=pid), 200))
    # again: no view written, no view audit
    code, body, _text, _err = _run(monkeypatch, store, argv, capsys)
    assert code == 0 and body["createColumn"]["viewsDue"] == 0
    assert body["createColumn"]["views"] == {"Synthetic submittals (shared)": "listed (hidden)",
                                             "My submittals (private)": "current"}
    assert {v["id"]: v["version"] for v in store.list_all_views(pid, "submittal")} == versions
    new = store.search_audit(AuditQuery(project_id=pid), 200)[:-audits or None]
    assert [a["action"] for a in new] == ["engr_backfill"]


@pytest.mark.parametrize("error", ["unknown_internal_column", "has_columns"])
def test_create_column_views_refused_reports_and_audits(store, clock, tmp_path, monkeypatch,
                                                         capsys, error):
    """`update_views` refusing (a view column refused, a private view owning columns): no
    traceback, no cell written, the report and the run audit still written, exit 1."""
    from backend.errors import ViewHasInternalColumns

    pid, _people, _rfi_col = sub_setup(store, clock)
    _sub_views(store, pid)

    def refuse(*_a, **_k):
        if error == "has_columns":
            raise ViewHasInternalColumns("my-subs", ["Notes"])
        raise ValueError(error)

    monkeypatch.setattr(store, "update_views", refuse)
    path = write_sub_log(tmp_path / "s.xlsx", [("03 30 00-12", 2, "AM")])
    code, body, text, _err = _run(monkeypatch, store, [
        "--project", pid, "--kind", "submittal", "--xlsx", path, "--create-column",
        "--confirm", "--by", BY], capsys)
    assert code == 1 and body["viewsError"] == "view_refused" and body["written"] == 0
    assert body["createColumn"]["column"] == "created"
    assert "my-subs" not in text
    [col] = store.list_internal_columns(pid, kind="submittal")
    assert _values(store, pid, col) == {}
    run = _run_audit_of(store, pid)["detail"]
    assert run["viewsError"] == "view_refused" and run["written"] == 0


def test_submittal_unexplained_pair_fails(store, clock, tmp_path, monkeypatch, capsys):
    """A revision row NYA took part in that is not in All (a broken mark): listed under
    `pairsUnexplained`, nothing written for it, exit 1 (as reconcile-log)."""
    pid, _people, _rfi_col = sub_setup(store, clock)
    col = sub_column(store, pid)
    real = store.submittal_revision_marks

    def unmarked(project_id, ids):
        out = real(project_id, ids)
        out["s-b"][1] = {**out["s-b"][1], "nya_first_seen_at": None}
        return out

    monkeypatch.setattr(store, "submittal_revision_marks", unmarked)
    path = write_sub_log(tmp_path / "s.xlsx", [("05 12 00-3", 1, "AM"),
                                               ("03 30 00-12", 2, "AG")])
    code, body, _text, _err = _run(monkeypatch, store, [
        "--project", pid, "--kind", "submittal", "--xlsx", path, "--confirm", "--by", BY],
        capsys)
    assert code == 1 and body["pairsUnexplained"] == ["05 12 00-3 rev 1"]
    assert body["counts"]["pairsUnexplained"] == 1 and body["written"] == 1
    assert "unexplained" not in body["notListed"]
    assert len(_values(store, pid, col)) == 1


# ------------------------------------------------------------------ review rounds (RFI_ROUNDS)

from datetime import UTC, date, datetime  # noqa: E402

from backend import rfi_rounds as rr  # noqa: E402

R2 = datetime(2026, 10, 1, 18, tzinfo=UTC)   # round 2 received (2026-10-01 PT)
R3 = datetime(2026, 11, 1, 18, tzinfo=UTC)   # round 3 received (2026-11-01 PT)


@pytest.fixture
def rounds_on(monkeypatch):
    monkeypatch.setattr(rr, "ENABLED", True)


def write_recd_log(path, rows, sheet="RFIs"):
    """rows = [(number, engr, Rec'd date or None)]; a curly apostrophe in the header."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(["Synthetic log title"])
    ws.append(["Hot", "RFI Number", "RFI Rec’d", "Description", "Engr"])
    for number, engr, recd in rows:
        ws.append([None, number, recd, "x", engr])
    wb.save(path)
    return str(path)


def add_rounds(store, rid, n=3):
    """Stored rounds 1..n, every one with an NYA mark (all listed)."""
    first = datetime(2026, 9, 1, 18, tzinfo=UTC)
    rounds = [rr.RfiRound(1, None, "first", None, first)]
    for i, at in enumerate((R2, R3)[:n - 1], start=2):
        rounds.append(rr.RfiRound(i, at, "log", at, at))
    store.upsert_rfi_rounds(P, {rid: rounds})


def _set(store, col, key, team):
    store.set_internal_value(P, column_id=col["id"], rfi_id=key, value=team,
                             expected_version=None, by=BY, by_name=None,
                             audit={"column": col["id"], "rfi": key})


def test_read_log_reads_recd_dates(tmp_path):
    path = write_recd_log(tmp_path / "l.xlsx", [("01001", "AM", datetime(2026, 9, 3)),
                                               ("01002", "AG", "10/02/2026"),
                                               ("01003", "AZ", None)])
    rows = eb.read_log(path)
    assert [r.recd for r in rows] == [date(2026, 9, 3), date(2026, 10, 2), None]
    # a log without the column reads blank dates (today's logs keep working)
    rows = eb.read_log(write_log(tmp_path / "m.xlsx", [("01001", "AM")]))
    assert rows[0].recd is None


def test_rounds_map_rows_by_recd_and_write_row_keys(store, rounds_on, tmp_path, monkeypatch,
                                                    capsys):
    rfis, people, col = setup(store)
    rid = rfis["01010"]["id"]
    add_rounds(store, rid, 3)
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01010", "AZ", None),                     # blank date: last -> round 3
        ("01010", "AG", datetime(2026, 10, 2)),    # round 2
        ("01010", "AM", datetime(2026, 9, 1)),     # earliest -> round 1
        ("01001", "JP", datetime(2026, 9, 1)),     # no rounds: as today
    ])
    code, body, text, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 0 and body["reviewRounds"] is True
    assert body["counts"]["cellsToWrite"] == 4
    assert body["counts"]["moreLogRowsThanRounds"] == 0
    assert body["roundsWithoutLogRow"] == [] and "lateValues" not in body
    code, body, text, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                    "--confirm", "--by", BY], capsys)
    assert code == 0 and body["written"] == 4
    got = _ids(rfis, people, store, col)
    assert got[rid] == [people["AM"]]
    assert got[rr.row_key(rid, 2)] == [people["AG"]]
    assert got[rr.row_key(rid, 3)] == [people["AZ"]]
    assert got[rfis["01001"]["id"]] == [people["JP"]]
    assert rid not in text
    code, body, _t, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 0 and body["counts"]["cellsToWrite"] == 0
    assert body["counts"]["alreadySame"] == 4


def test_rounds_more_rows_or_far_dates_listed(store, rounds_on, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    a, b = rfis["01009"]["id"], rfis["01010"]["id"]
    add_rounds(store, a, 2)
    add_rounds(store, b, 2)
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01009", "AM", datetime(2026, 9, 1)), ("01009", "AG", datetime(2026, 10, 1)),
        ("01009", "AZ", datetime(2026, 10, 5)),            # 3 rows, 2 rounds
        ("01010", "AM", datetime(2026, 9, 1)),
        ("01010", "AG", datetime(2026, 10, 5)),            # 4 days after round 2 received
    ])
    code, body, text, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                    "--confirm", "--by", BY], capsys)
    assert code == 1 and body["written"] == 0
    assert body["moreLogRowsThanRounds"] == [{
        "rfi": "01009", "rows": [3, 4, 5], "engr": ["AM", "AG", "AZ"],
        "rounds": ["01009", "01009 (reopened)"]}]
    assert body["recdFarFromRound"] == [{"rfi": "01010 (reopened)", "row": 7, "engr": "AG",
                                         "logRecd": "2026-10-05",
                                         "roundReceived": "2026-10-01"}]
    assert _ids(rfis, people, store, col) == {}
    assert a not in text and b not in text


def test_rounds_fewer_rows_written_and_reported(store, rounds_on, tmp_path, monkeypatch,
                                                capsys):
    rfis, people, col = setup(store)
    rid = rfis["01010"]["id"]
    add_rounds(store, rid, 3)
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01010", "AG", datetime(2026, 10, 3)), ("01010", "AM", datetime(2026, 9, 2))])
    code, body, _t, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                  "--confirm", "--by", BY], capsys)
    assert code == 0 and body["written"] == 2
    assert body["roundsWithoutLogRow"] == ["01010 (reopened 2)"]
    got = _ids(rfis, people, store, col)
    assert got == {rid: [people["AM"]], rr.row_key(rid, 2): [people["AG"]]}


def test_rounds_single_row(store, rounds_on, tmp_path, monkeypatch, capsys):
    rfis, people, col = setup(store)
    a, b, c = rfis["01007"]["id"], rfis["01009"]["id"], rfis["01010"]["id"]
    for rid in (a, b, c):
        add_rounds(store, rid, 2)
    _set(store, col, b, [people["CB"]])   # an earlier backfill put b's one row on round 1
    _set(store, col, c, [people["CB"]])
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01007", "AM", datetime(2026, 10, 2)),   # round 1 empty: the current round
        ("01009", "AG", datetime(2026, 10, 1)),   # round 1 filled, log row at round 2
        ("01010", "AZ", datetime(2026, 9, 1)),    # round 1 filled, log row before round 2
    ])
    code, body, text, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                    "--late-values", "--confirm", "--by", BY],
                               capsys)
    assert code == 0 and body["written"] == 1
    assert body["roundsWithoutLogRow"] == ["01007"]
    assert [e["rfi"] for e in body["singleRowMultiRound"]] == ["01009", "01010"]
    assert body["singleRowMultiRound"][0]["reason"] == "round 1 holds a value"
    assert body["lateValues"] == [{"rfi": "01009", "row": 4, "engr": "AG",
                                   "logRecd": "2026-10-01", "laterRound": "01009 (reopened)",
                                   "laterRoundReceived": "2026-10-01"}]
    got = _ids(rfis, people, store, col)
    assert got == {rr.row_key(a, 2): [people["AM"]], b: [people["CB"]], c: [people["CB"]]}
    for rid in (a, b, c):
        assert rid not in text
    _code, body, _t, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert "lateValues" not in body and body["counts"]["singleRowMultiRound"] == 2


@pytest.mark.parametrize("merge", [False, True])
def test_rounds_off_keeps_todays_behaviour(store, tmp_path, monkeypatch, capsys, merge):
    monkeypatch.setattr(rr, "ENABLED", False)
    rfis, people, col = setup(store)
    rid = rfis["01010"]["id"]
    add_rounds(store, rid, 2)
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01010", "AM", datetime(2026, 9, 1)), ("01010", "AG", datetime(2026, 10, 1))])
    argv = ["--project", P, "--xlsx", path, "--confirm", "--by", BY]
    code, body, _t, _ = _run(monkeypatch, store, argv + (["--merge-rounds"] if merge else []),
                             capsys)
    assert "reviewRounds" not in body and "moreLogRowsThanRounds" not in body["counts"]
    if merge:
        assert code == 0 and body["counts"]["roundsMerged"] == 1
        assert _ids(rfis, people, store, col) == {rid: [people["AM"], people["AG"]]}
    else:
        assert code == 1 and body["counts"]["conflictsDuplicateRows"] == 1
        assert _ids(rfis, people, store, col) == {}


def test_rounds_on_unreopened_rfi_keeps_merge(store, rounds_on, tmp_path, monkeypatch,
                                              capsys):
    """An RFI listed as one row (no stored rounds): several log rows as before."""
    rfis, people, col = setup(store)
    path = write_recd_log(tmp_path / "l.xlsx", [
        ("01010", "AM", datetime(2026, 9, 1)), ("01010", "AG", datetime(2026, 10, 1))])
    code, body, _t, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path], capsys)
    assert code == 1 and body["counts"]["conflictsDuplicateRows"] == 1
    code, body, _t, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                  "--merge-rounds"], capsys)
    assert code == 0 and body["counts"]["roundsMerged"] == 1


def test_rounds_later_round_listed_alone_keeps_its_row_key(store, rounds_on, tmp_path,
                                                           monkeypatch, capsys):
    """NYA took part in round 2 only: the one listed row is `<id>~2`, never the bare id."""
    rfis, people, col = setup(store)
    a = rfis["01007"]["id"]
    store.upsert_rfi_rounds(P, {a: [rr.RfiRound(1, None, "first", None, None),
                                    rr.RfiRound(2, R2, "log", R2, R2)]})
    listed = rr.listed_rounds(a, store.rfi_round_inputs(P, [a])[a].get("rounds") or ())
    assert [v.round_no for v in listed] == [2]
    path = write_recd_log(tmp_path / "l.xlsx", [("01007", "AM", datetime(2026, 10, 2))])
    code, body, text, _ = _run(monkeypatch, store, ["--project", P, "--xlsx", path,
                                                    "--confirm", "--by", BY], capsys)
    assert code == 0 and body["written"] == 1
    assert _ids(rfis, people, store, col) == {rr.row_key(a, 2): [people["AM"]]}
    assert a not in text
