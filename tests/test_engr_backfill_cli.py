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
