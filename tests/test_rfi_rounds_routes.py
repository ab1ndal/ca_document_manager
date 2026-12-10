"""Reopened RFIs as their own rows (review rounds; plan 2026-12-09-rfi-review-rounds.md, Tasks
3-5 and 8): an RFI NYA answered, ACC reopened and NYA answered again is listed as two rows
through the app's RFI routes, and `tests/golden/rfi_rounds_routes.json` pins those responses
(the single-round golden, `tests/golden/rfi_routes.json`, stays byte-identical).

Rewrite the file only on purpose:
`UPDATE_RFI_ROUNDS_GOLDEN=1 poetry run pytest tests/test_rfi_rounds_routes.py`.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import pytest

from backend import rfi_rounds, rounds_pass
from backend import views as views_mod
from backend.conditions import project as cp
from tests import fixtures as fx
from tests.test_app import AUTH, BASE, PM_AUTH, P, make
from tests.test_app_conditions import conditions
from tests.test_rfi_golden import _dump, _get, _scrub

GOLDEN = Path(__file__).parent / "golden" / "rfi_rounds_routes.json"
RID = "00000000-0000-0000-0000-000000004487"
NYA = fx.NYA_USER_ID
FIELDS = ("title,status,customIdentifier,receivedByNyaAt,respondedByNyaAt,nyaReviewDue,"
          "dueDate,nya:engr")


def _iso(t) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _rfi(status: str, responses: list, **extra) -> dict:
    return {**copy.deepcopy(fx.RFI_05887), "id": RID, "customIdentifier": "04487.1",
            "title": "INC 3 - Slab edge NMA question", "status": status,
            "responses": responses, "dueDate": "2026-12-20", **extra}


def _response(n: int, at, text: str) -> dict:
    return {"id": f"resp-{n}", "createdBy": NYA, "createdAt": _iso(at), "updatedAt": _iso(at),
            "text": text}


def _ALL(data) -> bool:  # the scope the test sets: every RFI assigned to the account
    return True


def _status(at, old: str, new: str) -> dict:
    return {"id": f"act-{_iso(at)}", "published": _iso(at), "model": "rfi",
            "differences": [{"propertyName": "status", "oldValue": old, "newValue": new}]}


@pytest.fixture(autouse=True)
def _rounds_on():
    before = rfi_rounds.ENABLED
    yield
    rfi_rounds.ENABLED = before


def build(clock):
    """The 4487.1 shape: round 1 received, answered 2 days later ("NMA required"); ACC
    reopened it 13 days later; NYA answered again the same day."""
    env = conditions(make(clock, views=False,
                          rfis=[*fx.real_rfis(), _rfi("open", [])]))
    v = env.store.get_settings_doc(P, "scope")["version"]
    env.store.put_settings_doc(P, "scope", {"rfi": {"v": 1, "kind": "rfi", "root": {
        "field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}}}, v,
        "admin@nya.com")
    cp.apply_rules(env.store, P, rederive_limit=None)
    received = clock()
    first = _response(1, answered := clock.advance(days=2), "NMA required")
    env.store.upsert_detail_rows(P, [_rfi("answered", [first])], scope=_ALL)
    reopened = clock.advance(days=13)
    env.store.upsert_detail_rows(P, [_rfi("open", [first])], scope=_ALL)  # reopen
    second = _response(2, clock.advance(hours=3), "No NMA required")
    env.store.upsert_detail_rows(P, [_rfi("answered", [first, second])], scope=_ALL)
    # the activity log read later: received, answered, reopened (moves round 2's start to it)
    env.store.set_activity_log(P, {RID: ("sig", received, [
        _status(received, "submitted", "open"), _status(answered, "open", "answered"),
        _status(reopened, "answered", "open"),
        _status(clock(), "open", "answered")])})
    cp.apply_rules(env.store, P, rederive_limit=None)
    got = rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=None,
                                user_id=NYA, now=clock())
    assert got.multi == 1 and got.written == 2
    return env


def _engr_column(env) -> dict:
    r = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH, json={
        "name": "Engr", "type": "text", "scope": "project"})
    assert r.status_code == 201, r.text
    col = r.json()["column"]
    v = env.store.get_view_def(P, "inc-3")
    env.store.update_view(P, "inc-3", {"columns": [*v["columns"],
                                                   {"key": col["key"], "enabled": True}]},
                          v["version"], "admin@nya.com")
    return col


def _put(env, item, col, value, version=None):
    return env.http.put(f"{BASE}/views/inc-3/internal-values", headers=AUTH, json={
        "rfiId": item, "columnId": col["id"], "value": value, "expectedVersion": version})


def capture(clock) -> dict:
    env = build(clock)
    http = env.http
    out: dict[str, dict] = {}
    col = _engr_column(env)
    r1, r2 = RID, rfi_rounds.row_key(RID, 2)
    out["put round 1"] = {"status": (r := _put(env, r1, col, "AG, AM, AZ")).status_code,
                          "body": r.json()}
    out["put round 2"] = {"status": (r := _put(env, r2, col, "AG, VK")).status_code,
                          "body": r.json()}
    for group in ("with_nya", "open_other", "closed", "all"):
        out[f"rows inc-3 {group}"] = _get(
            env, f"/views/inc-3/rows?group={group}&fields={FIELDS}", PM_AUTH)
    out["inc3 log rows"] = _get(env, "/views/inc-3/rows?group=all&fields=inc3Log", PM_AUTH)
    out["search reopened"] = _get(
        env, "/views/inc-3/rows?group=all&fields=title&q=4487.1%20(reopened)", PM_AUTH)
    out["detail round 1"] = _get(env, f"/rfis/{r1}")
    out["detail round 2"] = _get(env, f"/rfis/{r2}")
    out["detail round 9"] = _get(env, f"/rfis/{rfi_rounds.row_key(RID, 9)}")
    out["overlay round 2"] = _get(env, f"/views/inc-3/internal-values?rfiId={r2}")
    out["coverage unlisted"] = _get(env, "/coverage/unlisted", PM_AUTH)
    out["find 4487"] = _get(env, "/rfis/find?number=4487")
    rows = http.get(f"{BASE}/views/inc-3/rows?group=all&fields=title", headers=AUTH).json()
    row = next(x for b in ("review", "items") for x in rows[b] if x["id"] == r2)
    r = http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "rejected",
        "expectedVersion": row["decisionVersion"], "signature": row["signature"]})
    out["decide round 2 (per RFI)"] = {"status": r.status_code, "body": r.json()}
    out["rows inc-3 all after decide"] = _get(
        env, f"/views/inc-3/rows?group=all&fields={FIELDS}", PM_AUTH)
    off = build(clock)  # the kill switch is read at startup (create_app): a fresh app
    rfi_rounds.ENABLED = False
    out["rows inc-3 all, RFI_ROUNDS=0"] = _get(
        off, f"/views/inc-3/rows?group=all&fields={FIELDS}", PM_AUTH)
    return _scrub(out, {})


def test_rounds_routes_match_golden(clock):
    got = _dump(capture(clock))
    if os.environ.get("UPDATE_RFI_ROUNDS_GOLDEN") == "1":
        GOLDEN.write_text(got, encoding="utf-8", newline="\n")
    want = GOLDEN.read_text(encoding="utf-8")
    assert got == want, "a review-round route response changed (rfi_rounds_routes.json)"


def _rows(env, group="all", fields=FIELDS, headers=PM_AUTH):
    body = env.http.get(f"{BASE}/views/inc-3/rows?group={group}&fields={fields}",
                        headers=headers).json()
    return body, [x for b in ("items", "review", "rejected") for x in body[b]]


def test_reopened_rfi_lists_two_rows_with_their_own_dates(clock):
    env = build(clock)
    body, rows = _rows(env)
    mine = [x for x in rows if (x.get("rfiId") or x["id"]) == RID]
    assert [x["id"] for x in mine] == [rfi_rounds.row_key(RID, 2), RID]  # current first
    cur, earlier = mine
    assert (cur["round"], cur["roundCount"], cur["isCurrentRound"]) == (2, 2, True)
    assert (earlier["round"], earlier["isCurrentRound"]) == (1, False)
    assert earlier["status"] == rfi_rounds.EARLIER_STATUS and earlier["dueDate"] is None
    assert earlier["_blank"]["dueDate"] == rfi_rounds.EARLIER_BLANK_REASON
    assert cur["dueDate"] == "2026-12-20"
    assert earlier["respondedByNyaAt"] < cur["receivedByNyaAt"] <= cur["respondedByNyaAt"]
    # counts count rows; the earlier round is "Closed", never "With NYA now"
    with_nya, _ = _rows(env, "with_nya")
    closed, closed_rows = _rows(env, "closed")
    assert RID in [x["id"] for x in closed_rows]
    assert all(x.get("rfiId") != RID for b in ("items", "review", "rejected")
               for x in with_nya[b])
    assert body["groupCounts"]["all"] == sum(
        body["groupCounts"][k] for k in ("with_nya", "open_other", "closed"))


def test_single_round_rfis_carry_no_round_keys(clock):
    env = build(clock)
    _, rows = _rows(env)
    for x in rows:
        if (x.get("rfiId") or x["id"]) != RID:
            assert not {"round", "roundCount", "isCurrentRound", "rfiId", "_blank"} & set(x)


def test_kill_switch_lists_one_row_per_rfi(clock):
    env = build(clock)
    rfi_rounds.ENABLED = False
    _, rows = _rows(env)
    mine = [x for x in rows if x["id"] == RID or x.get("rfiId") == RID]
    assert len(mine) == 1 and "round" not in mine[0]


def test_round_values_are_their_own_and_round_one_keeps_the_bare_id(clock):
    env = build(clock)
    col = _engr_column(env)
    assert _put(env, RID, col, "AG, AM, AZ").status_code == 200
    assert _put(env, rfi_rounds.row_key(RID, 2), col, "AG, VK").status_code == 200
    _, rows = _rows(env)
    by = {x["id"]: x for x in rows}
    assert by[RID][col["key"]] == "AG, AM, AZ"
    assert by[rfi_rounds.row_key(RID, 2)][col["key"]] == "AG, VK"
    # a round NYA never had (or a malformed key) is not a cell target
    assert _put(env, rfi_rounds.row_key(RID, 3), col, "x").status_code in (404, 409)
    assert _put(env, f"{RID}~1", col, "x").status_code == 404


def test_carry_forward_copies_round_one_into_empty_round_two_cells(clock):
    env = build(clock)
    col = _engr_column(env)
    assert _put(env, RID, col, "AG, AM, AZ").status_code == 200
    r2 = rfi_rounds.row_key(RID, 2)
    r = env.http.post(f"{BASE}/views/inc-3/internal-values/carry-forward", headers=AUTH,
                      json={"itemId": r2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fromRound"] == 1 and [c["column"] for c in body["copied"]] == [col["id"]]
    _, rows = _rows(env)
    assert {x["id"]: x for x in rows}[r2][col["key"]] == "AG, AM, AZ"
    r = env.http.post(f"{BASE}/views/inc-3/internal-values/carry-forward/undo", headers=AUTH,
                      json={"itemId": r2, "cells": body["copied"]})
    assert r.status_code == 200 and r.json()["cleared"]
    # round 1 has no earlier round
    r = env.http.post(f"{BASE}/views/inc-3/internal-values/carry-forward", headers=AUTH,
                      json={"itemId": RID})
    assert r.status_code == 409 and r.json()["error"] == "no_previous_round"


def test_decision_is_per_rfi(clock):
    env = build(clock)
    _, rows = _rows(env, fields="title")
    row = next(x for x in rows if x["id"] == rfi_rounds.row_key(RID, 2))
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "rejected",
        "expectedVersion": row["decisionVersion"], "signature": row["signature"]})
    assert r.status_code == 200, r.text
    assert r.json()["row"]["id"] == row["id"] and r.json()["bucket"] == "rejected"
    body, _ = _rows(env, fields="title")
    rejected = [x["id"] for x in body["rejected"]]
    assert RID in rejected and rfi_rounds.row_key(RID, 2) in rejected
    assert env.store.get_view_decision(P, "inc-3", RID).decision == "rejected"


def test_rounds_pass_is_quiet_when_nothing_changed(clock):
    env = build(clock)
    gen = env.store.view_generation(P)
    got = rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=None,
                                user_id=NYA, now=clock())
    assert got.written == 0 and env.store.view_generation(P) == gen


def test_detail_opens_on_the_round(clock):
    env = build(clock)
    body = env.http.get(f"{BASE}/rfis/{rfi_rounds.row_key(RID, 2)}", headers=AUTH).json()
    assert body["focusRound"] == 2
    assert [r["label"] for r in body["rounds"]] == ["04487.1", "04487.1 (reopened)"]
    one = env.http.get(f"{BASE}/rfis/{RID}", headers=AUTH).json()
    assert one["focusRound"] == 1 and one["receivedByNyaAt"] < body["receivedByNyaAt"]


def test_reconcile_rounds_pairs_log_rows_with_rounds(clock):
    from backend import log_reconcile
    from backend.store import number_key

    env = build(clock)
    key = number_key("04487.1")
    got = log_reconcile.reconcile_rounds(env.store, P, [key, "05887", key, key])
    assert got["round_listed"] == ["04487.1 (reopened)"]
    assert got["no_reopen_in_acc"] == ["04487.1 (reopened 2)"]
    got = log_reconcile.reconcile_rounds(env.store, P, [key])
    assert got["round_not_in_log"] == ["04487.1 (reopened)"]


def test_snapshot_moves_note_new_round_rows():
    from backend import snapshot_cli as sc
    from tests.test_snapshot_cli import _gsnap, _gview

    before = _gsnap(**{"INC 3": _gview([RID])})
    after = _gsnap(**{"INC 3": _gview([rfi_rounds.row_key(RID, 2)], closed=([RID], [], []))})
    failures, lines = sc.moves(before, after)
    assert not failures, failures
    assert any("new review round row" in x for x in lines)


def test_inc3_log_round_response_has_mentions_resolved(clock):
    env = build(clock)
    rfi = env.store.get_rfi(P, RID).data
    second = {**rfi["responses"][1], "text": 'No NMA @{"type": "user", "id": "SECRETUSER01", '
                                             '"name": "Ann Lee"} please'}
    env.store.upsert_detail_rows(P, [{**rfi, "responses": [rfi["responses"][0], second]}],
                                 scope=_ALL)
    body, rows = _rows(env, fields="inc3Log")
    log = {x["id"]: x["inc3Log"] for x in rows}[rfi_rounds.row_key(RID, 2)]
    assert "SECRETUSER01" not in str(log) and "@{" not in str(log)
    assert "Ann Lee" in log["Response"]


def test_tally_reads_each_round_rows_values(clock):
    from backend import people_tally
    from backend.views import ViewService
    from tests.test_snapshot_cli import USER

    env = build(clock)
    got = ViewService(env.store, P).group_items(env.store.get_view_def(P, "inc-3"), USER,
                                               "all")
    ids = [people_tally.row_id(i) for i in got.items]
    assert rfi_rounds.row_key(RID, 2) in ids and RID in ids  # each round row its own id


def test_attachment_routes_accept_a_round_key(clock):
    from backend.app import _attachment_rfi
    assert _attachment_rfi(rfi_rounds.row_key(RID, 2)) == RID
    assert _attachment_rfi(RID) == RID and _attachment_rfi("a~b~c") == "a~b~c"


def test_dashboard_counts_round_rows(clock):
    env = build(clock)
    r = env.http.get(f"{BASE}/dashboard?view=inc-3&weeks=13&detail=1", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    mine = [x for x in r.json()["rfis"] if x["number"].startswith("04487.1")]
    assert sorted(x["number"] for x in mine) == ["04487.1", "04487.1 (reopened)"]
    one = next(x for x in mine if x["number"] == "04487.1")
    two = next(x for x in mine if x["number"] == "04487.1 (reopened)")
    assert one["answered"] < two["received"] <= two["answered"]
    assert not one["awaitingNya"]


# ---------------------------------------------------------------- unconfirmed rounds (B4 / B6)

def _build_unconfirmed(clock):
    """Round 1 answered; ACC reopened it (seen by the sync only, no activity log yet) and NYA
    wrote a response after the sync's early round start: the round is not confirmed, so the
    answer does not count yet."""
    env = conditions(make(clock, views=False,
                          rfis=[*fx.real_rfis(), _rfi("open", [])]))
    v = env.store.get_settings_doc(P, "scope")["version"]
    env.store.put_settings_doc(P, "scope", {"rfi": {"v": 1, "kind": "rfi", "root": {
        "field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}}}, v,
        "admin@nya.com")
    cp.apply_rules(env.store, P, rederive_limit=None)
    received = clock()
    first = _response(1, answered := clock.advance(days=2), "NMA required")
    env.store.upsert_detail_rows(P, [_rfi("answered", [first])], scope=_ALL)
    reopened = clock.advance(days=13)
    env.store.upsert_detail_rows(P, [_rfi("open", [first])], scope=_ALL)  # reopen (sync)
    second = _response(2, clock.advance(hours=3), "No NMA required")
    env.store.upsert_detail_rows(P, [_rfi("open", [first, second])], scope=_ALL)
    cp.apply_rules(env.store, P, rederive_limit=None)
    rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=None,
                          user_id=NYA, now=clock())
    rounds = env.store.get_rfi(P, RID).rounds
    assert [r.start_source for r in rounds] == ["first", "sync"]
    log = [_status(received, "submitted", "open"), _status(answered, "open", "answered"),
           _status(reopened, "answered", "open")]
    return env, log


def _row(body: dict, key: str) -> dict | None:
    return next((x for b in ("items", "review", "rejected") for x in body.get(b) or []
                 if x["id"] == key), None)


def test_unconfirmed_round_is_not_answered_and_counted_for_everyone(clock):
    env, log = _build_unconfirmed(clock)
    r2 = rfi_rounds.row_key(RID, 2)
    for auth in (AUTH, PM_AUTH):  # Staff and managers alike
        body = env.http.get(f"{BASE}/views/inc-3/rows?group=with_nya&fields={FIELDS}",
                            headers=auth).json()
        assert body["roundsUnconfirmed"] == 1
        assert "roundsUnsplit" not in (body.get("notices") or {})
        row = _row(body, r2)
        assert row is not None and row["respondedByNyaAt"] is None
    detail = env.http.get(f"{BASE}/rfis/{r2}", headers=AUTH).json()
    assert detail["respondedByNyaAt"] is None
    assert detail["rounds"][-1]["isCurrent"] and detail["rounds"][-1]["respondedByNyaAt"] is None
    # the log confirms the reopen: the round counts its answer, the count is gone
    env.store.set_activity_log(P, {RID: ("sig2", None, log)})
    got = rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=None,
                                user_id=NYA, now=clock())
    assert got.moved == 1 and got.regrouped == 1  # open_round_at moved to the log's reopen
    assert [r.start_source for r in env.store.get_rfi(P, RID).rounds] == ["first", "log"]
    views_mod.forget_generation(P)  # a store write outside the app: the next read sees it
    body = env.http.get(f"{BASE}/views/inc-3/rows?group=all&fields={FIELDS}",
                        headers=AUTH).json()
    assert "roundsUnconfirmed" not in body
    assert _row(body, r2)["respondedByNyaAt"] is not None
    detail = env.http.get(f"{BASE}/rfis/{r2}", headers=AUTH).json()
    assert detail["respondedByNyaAt"] is not None


def test_unconfirmed_count_follows_the_kill_switch(clock):
    env, _ = _build_unconfirmed(clock)
    env.http.get(f"{BASE}/views", headers=PM_AUTH)  # the app is up (it sets the switch)
    rfi_rounds.ENABLED = False
    body = env.http.get(f"{BASE}/views/inc-3/rows?group=with_nya&fields={FIELDS}",
                        headers=PM_AUTH).json()
    assert "roundsUnconfirmed" not in body


# ------------------------------------------- unconfirmed round: awaiting everywhere (follow-up 1)

OTHER_ID = "OTHERUSER0001"


def _co(data) -> bool:  # the received rule of this test: NYA a co-reviewer
    return any(isinstance(x, dict) and x.get("id") == NYA for x in data.get("coReviewers") or [])


def _co_rfi(status: str, responses: list) -> dict:
    return _rfi(status, responses, assignedTo=[{"id": OTHER_ID, "type": "user"}],
                coReviewers=[{"id": NYA, "type": "user"}])


def _build_coreviewer(clock):
    """A co-reviewer RFI NYA answered; the sync saw ACC reopen it, and NYA's response written
    between the row's previous write and the reopen (the sync's early round window) is on it.
    The round is only the sync's (no activity log)."""
    env = conditions(make(clock, views=False, rfis=[*fx.real_rfis()]))
    cp.apply_rules(env.store, P, rederive_limit=None)
    env.store.upsert_detail_rows(P, [_co_rfi("open", [])], scope=_ALL, involved=_co)
    first = _response(1, clock.advance(days=2), "NMA required")
    env.store.upsert_detail_rows(P, [_co_rfi("answered", [first])], scope=_ALL, involved=_co)
    early = _response(2, clock.advance(days=5), "Still no NMA")  # inside the sync window
    clock.advance(days=8)
    env.store.upsert_detail_rows(P, [_co_rfi("open", [first, early])], scope=_ALL,
                                 involved=_co)  # the sync sees the reopen
    rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=_co, user_id=NYA,
                          now=clock())
    assert [r.start_source for r in env.store.get_rfi(P, RID).rounds] == ["first", "sync"]
    return env


def _awaiting_everywhere(env) -> dict:
    from backend import people_tally
    from backend.views import ViewService
    from tests.test_snapshot_cli import USER

    views_mod.forget_generation(P)
    r2 = rfi_rounds.row_key(RID, 2)
    svc = ViewService(env.store, P)
    got = svc.group_items(env.store.get_view_def(P, "inc-3"), USER, "with_nya")
    item = next(i for i in got.items if people_tally.row_id(i) == r2)
    ctx = {"user_id": NYA, "conditions_since": env.store.conditions_since(P)}
    from backend.conditions.engine import NYA_AWAITING_KEY
    dash = env.http.get(f"{BASE}/dashboard?view=inc-3&weeks=13&detail=1", headers=PM_AUTH)
    assert dash.status_code == 200, dash.text
    return {
        "group": env.store.get_rfi_derived(P, [RID])[RID]["viewGroup"],
        "tally": people_tally.item_state(item, got.ball),
        "highlight": svc.highlight_data(item.rfi, item.received_at, None,
                                        ctx)[NYA_AWAITING_KEY],
        "detail": env.http.get(f"{BASE}/rfis/{r2}", headers=AUTH).json()["nyaAwaiting"],
        "dashboard": next(x["awaitingNya"] for x in dash.json()["rfis"]
                          if x["number"] == "04487.1 (reopened)"),
    }


AWAITING = {"group": 1, "tally": "awaiting", "highlight": True, "detail": True,
            "dashboard": True}


def test_unconfirmed_coreviewer_round_is_awaiting_after_a_fresh_upsert(clock):
    env = _build_coreviewer(clock)
    assert _awaiting_everywhere(env) == AWAITING


def test_unconfirmed_coreviewer_round_healed_by_regroup_is_awaiting(clock):
    """A row grouped by the old rule (answered as co-reviewer in the sync's window: group 2,
    its round-1 entry stamp kept) is moved back into "With NYA now" by the rounds pass with a
    fresh entry stamp, so it reads awaiting, never "answered, waiting"."""
    from tests.fakes import InMemoryStore
    env = _build_coreviewer(clock)
    store = env.store
    while not isinstance(store, InMemoryStore):
        store = store._store
    with store._lock:  # what the old rule stored
        store._derived[P][RID]["view_group"] = 2
        row = store._rfis[(P, RID)]
        row.became_candidate_at = row.first_seen_at
        store._moved(rows=True)
    now = clock.advance(minutes=5)
    assert env.store.regroup_after_rounds(P, [RID], involved=_co) == 1
    assert env.store.get_rfi(P, RID).became_candidate_at == now
    assert _awaiting_everywhere(env) == AWAITING


def test_inc3_log_blanks_the_answer_of_an_unconfirmed_round(clock):
    env, log = _build_unconfirmed(clock)
    r2 = rfi_rounds.row_key(RID, 2)

    def logged() -> dict:
        views_mod.forget_generation(P)
        body = env.http.get(f"{BASE}/views/inc-3/rows?group=all&fields=inc3Log",
                            headers=PM_AUTH).json()
        return _row(body, r2)["inc3Log"]

    got = logged()
    assert (got["Returned"], got["Response"], got["Engr"], got["Days Held"]) == (
        None, "", "", None)
    env.store.set_activity_log(P, {RID: ("sig2", None, log)})
    rounds_pass.plan_rfis(env.store, P, [RID], received_rule=None, involved=None,
                          user_id=NYA, now=clock())
    got = logged()
    assert got["Returned"] is not None and "No NMA required" in got["Response"]


def test_plain_row_of_an_unconfirmed_round_before_the_rounds_pass(clock):
    """Right after the reopening upsert (no round marked yet: the RFI's plain row, no
    RoundView) the previous round's answer never shows: Responded blank, awaiting, no NYA
    response in the dashboard or the INC 3 log."""
    env = conditions(make(clock, views=False, rfis=[*fx.real_rfis(), _rfi("open", [])]))
    cp.apply_rules(env.store, P, rederive_limit=None)
    first = _response(1, clock.advance(days=2), "NMA required")
    env.store.upsert_detail_rows(P, [_rfi("answered", [first])], scope=_ALL)
    clock.advance(days=13)
    env.store.upsert_detail_rows(P, [_rfi("open", [first])], scope=_ALL)  # reopen (sync)
    rounds = env.store.get_rfi(P, RID).rounds
    assert len(rounds) == 2 and all(r.nya_first_seen_at is None for r in rounds)
    views_mod.forget_generation(P)
    body = env.http.get(f"{BASE}/views/inc-3/rows?group=with_nya&fields={FIELDS},inc3Log",
                        headers=AUTH).json()
    row = _row(body, RID)
    assert row is not None and "round" not in row  # the plain row
    assert body["roundsUnconfirmed"] == 1
    assert row["respondedByNyaAt"] is None
    assert (row["inc3Log"]["Returned"], row["inc3Log"]["Response"]) == (None, "")
    detail = env.http.get(f"{BASE}/rfis/{RID}", headers=AUTH).json()
    assert detail["respondedByNyaAt"] is None and detail["nyaAwaiting"] is True
    dash = env.http.get(f"{BASE}/dashboard?view=inc-3&weeks=13&detail=1", headers=PM_AUTH)
    mine = next(x for x in dash.json()["rfis"] if x["number"] == "04487.1")
    assert mine["awaitingNya"] is True
