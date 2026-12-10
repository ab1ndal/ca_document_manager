"""Pure review-round rules (`backend/rfi_rounds.py`; plan 2026-12-09-rfi-review-rounds.md,
Task 1)."""
from __future__ import annotations

import dataclasses
import itertools
from datetime import datetime, timedelta, timezone

import pytest

from backend import rfi_rounds as rr
from backend.rfi_rounds import RfiRound

UTC = timezone.utc
T0 = datetime(2026, 8, 24, 15, 0, tzinfo=UTC)
NYA = "NYAUSER00001"
OTHER = "OTHER0001"


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


def iso(days: float) -> str:
    return at(days).isoformat().replace("+00:00", "Z")


def status_entry(days: float, old: str, new: str, **extra) -> dict:
    return {"published": iso(days), "model": "rfi",
            "differences": [{"propertyName": "status", "oldValue": old, "newValue": new}],
            **extra}


def assign_entry(days: float, who: str = NYA) -> dict:
    return {"published": iso(days), "model": "rfi",
            "differences": [{"propertyName": "assignedTo", "oldValue": None,
                             "newValue": [{"id": who, "type": "user"}]}]}


def response(days: float, who: str = NYA, text: str = "answer") -> dict:
    return {"id": f"r{days}", "createdBy": who, "createdAt": iso(days), "text": text}


# ---------------------------------------------------------------- keys and labels

def test_row_key_round_one_is_the_bare_id():
    assert rr.row_key("abc", 1) == "abc"
    assert rr.row_key("abc", 2) == "abc~2"
    assert rr.parse_row_key("abc") == ("abc", 1)
    assert rr.parse_row_key(rr.row_key("abc", 3)) == ("abc", 3)


@pytest.mark.parametrize("key", ["abc~1", "abc~0", "abc~02", "abc~+2", "~2", "a~b~2", "",
                                 "abc~", "abc~２"])
def test_parse_row_key_refuses_keys_row_key_never_writes(key):
    with pytest.raises(ValueError):
        rr.parse_row_key(key)


@pytest.mark.parametrize("rid,n", [("a~b", 1), ("", 1), ("abc", 0)])
def test_row_key_refuses_bad_input(rid, n):
    with pytest.raises(ValueError):
        rr.row_key(rid, n)


def test_round_label():
    assert rr.round_label("4487.1", 1) == "4487.1"
    assert rr.round_label("4487.1", 2) == "4487.1 (reopened)"
    assert rr.round_label("4487.1", 3) == "4487.1 (reopened 2)"


def test_is_reopen():
    assert rr.is_reopen("answered", "open")
    assert rr.is_reopen("answeredRev1", "openRev2")
    assert rr.is_reopen("closed", "openRev1")
    assert not rr.is_reopen("openRev1", "openRev2")  # same round
    assert not rr.is_reopen("submitted", "open")  # the first opening
    assert not rr.is_reopen("draft", "open")
    assert not rr.is_reopen("answered", "closed")


# ---------------------------------------------------------------- detection and planning

def test_reopen_starts_reads_only_reopens():
    log = [status_entry(0, "submitted", "open"), status_entry(2, "open", "answered"),
           status_entry(15, "answered", "open"), status_entry(15.5, "openRev1", "openRev2"),
           {"published": "not a date", "differences": [
               {"propertyName": "status", "oldValue": "closed", "newValue": "open"}]},
           status_entry(20, {"name": "answered"}, {"name": "openRev1"})]
    assert rr.reopen_starts(log) == [at(15), at(20)]


def test_plan_without_stored_rounds_numbers_from_the_log():
    plan = rr.plan_rounds([], [at(15)])
    assert [(r.round_no, r.started_at, r.start_source) for r in plan.rounds] == [
        (1, None, "first"), (2, at(15), "log")]
    assert plan.added == 2


def test_plan_single_round_writes_nothing():
    assert rr.plan_rounds([], []).rounds == []
    assert rr.plan_rounds([], None).rounds == []


def test_sync_round_moves_to_the_log_time_and_keeps_its_number():
    stored = rr.observe_reopen([], at(14))  # the row's previous write: before the reopen
    assert [(r.round_no, r.start_source) for r in stored] == [(1, "first"), (2, "sync")]
    plan = rr.plan_rounds(stored, [at(15)])
    assert [(r.round_no, r.started_at, r.start_source) for r in plan.rounds] == [
        (1, None, "first"), (2, at(15), "log")]
    assert plan.moved == 1 and plan.added == 0 and not plan.warnings


def test_unread_log_keeps_stored_rounds():
    stored = rr.observe_reopen([], at(14))
    assert rr.plan_rounds(stored, None).rounds == stored


def test_observe_reopen_is_idempotent():
    one = rr.observe_reopen([], at(14))
    assert rr.observe_reopen(one, at(14)) == one
    assert rr.observe_reopen(one, at(10)) == one  # not after the latest start: counted
    two = rr.observe_reopen(one, at(30))
    assert [r.round_no for r in two] == [1, 2, 3]


def test_late_log_start_between_rounds_is_folded_with_a_warning():
    stored = [RfiRound(1, None, "first"), RfiRound(2, at(15), "log"),
              RfiRound(3, at(30), "log")]
    plan = rr.plan_rounds(stored, [at(15), at(20), at(30)])
    assert [r.round_no for r in plan.rounds] == [1, 2, 3]
    assert plan.warnings == [rr.ROUND_INSERTED_LATE]


def test_vanished_round_is_kept_with_a_warning():
    stored = [RfiRound(1, None, "first"), RfiRound(2, at(15), "log")]
    plan = rr.plan_rounds(stored, [])
    assert plan.rounds == stored
    assert plan.warnings == [f"{rr.ROUND_VANISHED}:2"]


def test_new_reopen_after_stored_rounds_is_the_next_number():
    stored = [RfiRound(1, None, "first"), RfiRound(2, at(15), "log")]
    plan = rr.plan_rounds(stored, [at(15), at(40)])
    assert [(r.round_no, r.started_at) for r in plan.rounds] == [
        (1, None), (2, at(15)), (3, at(40))]


@pytest.mark.parametrize("order", list(itertools.permutations([0, 1, 2])))
def test_plan_is_order_independent_and_idempotent(order):
    starts = [at(15), at(40), at(60)]
    log = [starts[i] for i in order]
    first = rr.plan_rounds([], log)
    again = rr.plan_rounds(first.rounds, list(reversed(log)))
    assert again.rounds == first.rounds and again.added == 0 and again.moved == 0
    assert [r.round_no for r in first.rounds] == [1, 2, 3, 4]


def test_plan_never_renumbers_or_drops():
    stored = [RfiRound(1, None, "first"), RfiRound(2, at(14), "sync"),
              RfiRound(3, at(50), "sync")]
    for starts in ([], [at(15)], [at(55)], [at(1), at(15), at(55), at(70)], None):
        plan = rr.plan_rounds(stored, starts)
        nums = [r.round_no for r in plan.rounds]
        assert nums[:3] == [1, 2, 3] and nums == sorted(nums)


# ---------------------------------------------------------------- values (the 4487.1 shape)

def _rule(entries):
    """The received rule: an entry assigning NYA (its earliest `published`)."""
    best = None
    for e in entries:
        for d in e.get("differences") or []:
            if d.get("propertyName") == "assignedTo" and any(
                    (v or {}).get("id") == NYA for v in d.get("newValue") or []):
                t = datetime.fromisoformat(e["published"].replace("Z", "+00:00"))
                best = t if best is None or t < best else best
    return best


def test_two_rounds_dates_and_responses_split():
    # round 1 received 8/24, returned 8/26 ("NMA required"); reopened 9/8, returned 9/8
    log = [assign_entry(0), status_entry(0, "submitted", "open"),
           status_entry(2, "open", "answered"), status_entry(15, "answered", "open"),
           assign_entry(15)]
    data = {"responses": [response(2, text="NMA required"), response(15.2, text="no NMA")]}
    plan = rr.plan_rounds([], rr.reopen_starts(log))
    got = rr.derive_values(plan.rounds, data=data, log=log, received_rule=_rule,
                           involved_now=False, accounts={NYA}, rfi_received=at(0),
                           rfi_mark=at(0), now=at(30))
    r1, r2 = got
    assert (r1.received_at, r1.nya_first_seen_at) == (at(0), at(0))
    assert (r2.received_at, r2.nya_first_seen_at) == (at(15), at(15))
    assert rr.round_responded(data, r1.received_at, r2.started_at, NYA) == at(2)
    assert rr.round_responded(data, r2.received_at, None, NYA) == at(15.2)
    assert [x["text"] for x in rr.round_responses(data, NYA, None, at(15))] == ["NMA required"]


def test_no_log_round_two_from_the_sync_with_nya_involved_now():
    stored = rr.observe_reopen([], at(14))
    got = rr.derive_values(stored, data={"responses": [response(2)]}, log=None,
                           received_rule=None, involved_now=True, accounts={NYA},
                           rfi_received=at(0), rfi_mark=at(0), now=at(16))
    assert got[0].nya_first_seen_at == at(0)
    assert got[1].received_at == at(14) and got[1].nya_first_seen_at == at(14)


def test_reopen_with_nya_no_longer_a_party_has_no_mark():
    log = [assign_entry(0), status_entry(2, "open", "answered"),
           status_entry(15, "answered", "open"), assign_entry(15, OTHER)]
    plan = rr.plan_rounds([], rr.reopen_starts(log))
    got = rr.derive_values(plan.rounds, data={"responses": [response(2)]}, log=log,
                           received_rule=_rule, involved_now=False, accounts={NYA},
                           rfi_received=at(0), rfi_mark=at(0), now=at(30))
    assert got[1].nya_first_seen_at is None
    views = rr.listed_rounds("x", got)
    assert [v.round_no for v in views] == [1]  # no row for round 2


def test_mark_is_sticky():
    stored = [RfiRound(1, None, "first", at(0), at(0)), RfiRound(2, at(15), "log", at(15),
                                                                  at(15))]
    got = rr.derive_values(stored, data={}, log=[], received_rule=_rule, involved_now=False,
                           accounts={NYA}, rfi_received=None, rfi_mark=None, now=at(30))
    assert [r.nya_first_seen_at for r in got] == [at(0), at(15)]
    assert got[1].received_at == at(15)


def test_listed_rounds_and_overlay():
    rounds = [RfiRound(1, None, "first", at(0), at(0)), RfiRound(2, at(15), "log", at(15),
                                                                  at(15))]
    v1, v2 = rr.listed_rounds("abc", rounds)
    assert (v1.key, v1.is_current, v1.end, v1.received) == ("abc", False, at(15), None)
    assert (v2.key, v2.is_current, v2.start, v2.count) == ("abc~2", True, at(15), 2)
    data = {"id": "abc", "status": "open", "dueDate": "2026-09-10", "assignedTo": [{"id": NYA}],
            "title": "t"}
    out = rr.overlay_data(data)
    assert out["status"] == rr.EARLIER_STATUS and out["dueDate"] is None
    assert out["assignedTo"] == [] and out["title"] == "t" and out["id"] == "abc"
    assert set(rr.blank_reasons(data)) == {"dueDate", "assignedTo"}
    assert rr.listed_rounds("abc", rounds[:1]) == []


def test_renumber_from_the_log_while_later_rounds_are_only_the_syncs():
    # the sync saw the 2nd reopen (day 40) before the log was read: rounds 1 + 2 (sync)
    stored = rr.observe_reopen([], at(39))
    log = [at(15), at(40)]
    folded = rr.plan_rounds(stored, log)
    assert folded.warnings == [rr.ROUND_INSERTED_LATE]  # without renumber: folded
    plan = rr.plan_rounds(stored, log, renumber=True)
    assert [(r.round_no, r.started_at, r.start_source) for r in plan.rounds] == [
        (1, None, "first"), (2, at(15), "log"), (3, at(40), "log")]
    assert not plan.warnings and plan.added == 1
    # a later round already from the log: never renumbered
    settled = [RfiRound(1, None, "first"), RfiRound(2, at(40), "log")]
    assert [r.round_no for r in rr.plan_rounds(settled, log, renumber=True).rounds] == [1, 2]


def test_keep_first_lists_round_one_when_nya_joined_after_the_reopen():
    log = [status_entry(2, "open", "answered"), status_entry(15, "answered", "open"),
           assign_entry(15)]
    plan = rr.plan_rounds([], rr.reopen_starts(log))
    kw = dict(data={"responses": [response(16)]}, log=log, received_rule=_rule,
              involved_now=True, accounts={NYA}, rfi_received=at(15), rfi_mark=at(15),
              now=at(30))
    got = rr.derive_values(plan.rounds, **kw)
    assert got[0].nya_first_seen_at is None  # no part in round 1: no row
    got = rr.derive_values(plan.rounds, **kw, keep_first=True)
    assert got[0].nya_first_seen_at is not None
    assert [v.round_no for v in rr.listed_rounds("x", got)] == [1, 2]


def test_kill_switch_read_from_the_environment_outside_the_app(monkeypatch):
    monkeypatch.setattr(rr, "ENABLED", None)  # a CLI: no create_app
    monkeypatch.setenv("RFI_ROUNDS", "0")
    assert rr.enabled() is False
    monkeypatch.setenv("RFI_ROUNDS", "1")
    assert rr.enabled() is True
    monkeypatch.delenv("RFI_ROUNDS")
    assert rr.enabled() is True
    monkeypatch.setattr(rr, "ENABLED", False)  # the app's Settings win
    monkeypatch.setenv("RFI_ROUNDS", "1")
    assert rr.enabled() is False


def test_check_plans():
    rr.check_plans({"a": [RfiRound(2, at(1), "log")]})
    for bad in ({"a~b": [RfiRound(1, None, "first")]}, {"a": [RfiRound(2, None, "log")]},
                {"a": [RfiRound(2, at(1), "guess")]}):
        with pytest.raises(ValueError):
            rr.check_plans(bad)


# ---------------------------------------------------------------- unconfirmed rounds (B1-B4)

def test_current_unconfirmed_reads_only_the_latest_round():
    first = RfiRound(1, None, "first")
    assert not rr.current_unconfirmed(None) and not rr.current_unconfirmed([])
    assert not rr.current_unconfirmed([first])
    assert rr.current_unconfirmed([first, RfiRound(2, at(1), "sync")])
    assert not rr.current_unconfirmed([first, RfiRound(2, at(1), "log")])
    # an earlier sync round under a confirmed latest one: the current round is confirmed
    assert not rr.current_unconfirmed([RfiRound(3, at(5), "log"), first,
                                       RfiRound(2, at(1), "sync")])
    assert rr.current_unconfirmed([first, RfiRound(2, at(1), "log"),
                                   RfiRound(3, at(5), "sync")])


def test_listed_rounds_mark_an_unconfirmed_current_round():
    rounds = [RfiRound(1, None, "first", nya_first_seen_at=at(0)),
              RfiRound(2, at(3), "sync", at(3), at(3))]
    one, two = rr.listed_rounds("rfi-1", rounds)
    assert one.confirmed and not one.answer_unknown
    assert not two.confirmed and two.answer_unknown
    confirmed = rr.listed_rounds("rfi-1", [rounds[0], RfiRound(2, at(3), "log", at(3), at(3))])
    assert not confirmed[1].answer_unknown


def _coreviewer(*responses) -> dict:
    return {"id": "rfi-1", "status": "open", "assignedTo": [{"id": OTHER}],
            "coReviewers": [{"id": NYA}], "responses": list(responses)}


def test_regroup_plan():
    first = RfiRound(1, None, "first")
    data = _coreviewer(response(2))  # NYA answered after the sync's early start (day 1)
    yes = lambda d: True  # noqa: E731
    assert rr.regroup_plan([first], data, "open", at(0), None, involved=yes, user_id=NYA,
                           answerers=NYA) is None  # one round: nothing to do
    sync = [first, RfiRound(2, at(1), "sync")]
    # only the sync saw the round: not answered (group 1), the stamp kept
    assert rr.regroup_plan(sync, data, "open", at(0), at(1), involved=yes, user_id=NYA,
                           answerers=NYA) == (1, at(1))
    # the log puts the reopen after NYA's response: still not answered, start moved
    late = [first, RfiRound(2, at(3), "log")]
    assert rr.regroup_plan(late, data, "open", at(0), at(1), involved=yes, user_id=NYA,
                           answerers=NYA) == (1, at(3))
    # the log confirms a reopen before the response: answered as co-reviewer (group 2)
    early = [first, RfiRound(2, at(1.5), "log")]
    assert rr.regroup_plan(early, data, "open", at(0), at(1), involved=yes, user_id=NYA,
                           answerers=NYA) == (2, at(1.5))
    # not involved: group 2; a rule that raises counts as not involved
    assert rr.regroup_plan(late, data, "open", at(0), None, involved=lambda d: False,
                           user_id=NYA, answerers=NYA) == (2, at(3))
    assert rr.regroup_plan(late, data, "open", at(0), None, involved=lambda d: 1 / 0,
                           user_id=NYA, answerers=NYA) == (2, at(3))
    # the fallback rule (assigned to the account) without `involved`
    assert rr.regroup_plan(late, {**data, "assignedTo": [{"id": NYA}]}, "open", at(0), None,
                           involved=None, user_id=NYA, answerers=NYA) == (1, at(3))
    assert rr.regroup_plan(late, data, "closed", at(0), None, involved=yes, user_id=NYA,
                           answerers=NYA) == (3, at(3))


def test_dashboard_round_inputs_drop_answers_of_an_unconfirmed_round():
    from types import SimpleNamespace

    from backend.dashboard import _round_inputs
    data = {**_coreviewer(response(0.5), response(4)), "customIdentifier": "0100"}
    rounds = [RfiRound(1, None, "first", nya_first_seen_at=at(0)),
              RfiRound(2, at(3), "sync", at(3), at(3))]
    two = rr.listed_rounds("rfi-1", rounds)[1]
    row = SimpleNamespace(data=data, round_view=_with_data(two, data))
    got, received, _ = _round_inputs(row, {}, None)
    assert got["responses"] == [] and received == at(3) and got["id"] == "rfi-1~2"
    confirmed = _with_data(rr.listed_rounds("rfi-1", [
        rounds[0], RfiRound(2, at(3), "log", at(3), at(3))])[1], data)
    got, _, _ = _round_inputs(SimpleNamespace(data=data, round_view=confirmed), {}, None)
    assert [r["id"] for r in got["responses"]] == ["r4"]


def _with_data(view, data):
    from dataclasses import replace
    return replace(view, rfi_data=data)


def test_sync_stamp_after_the_logs_reopen_adopts_it():
    """Our stamp (10:05, the previous write / our clock) is after ACC's reopen (10:02): the
    round takes the log's reopen, source 'log', no phantom round."""
    sync_at = T0.replace(hour=10, minute=5)
    log_at = T0.replace(hour=10, minute=2)
    stored = [RfiRound(1, None, "first"), RfiRound(2, sync_at, "sync")]
    plan = rr.plan_rounds(stored, [log_at])
    assert [(r.round_no, r.started_at, r.start_source) for r in plan.rounds] == [
        (1, None, "first"), (2, log_at, "log")]
    assert not plan.warnings
    # never a reopen of an earlier round's window
    three = [*plan.rounds, RfiRound(3, at(1), "sync")]
    got = rr.plan_rounds(three, [log_at])
    assert got.rounds[2].start_source == "sync"


def test_unconfirmed_ends_once_the_log_is_read_after_the_round():
    first = RfiRound(1, None, "first")
    two = RfiRound(2, at(1), "sync", first_seen_at=at(2))
    assert rr.current_unconfirmed([first, two])
    assert rr.current_unconfirmed([first, two], log_read_at=at(1.5))  # read before: stale
    assert not rr.current_unconfirmed([first, two], log_read_at=at(2))
    assert not rr.current_unconfirmed(rr.with_log_read([first, two], at(3)))
    assert rr.listed_rounds("x", rr.with_log_read(
        [dataclasses.replace(first, nya_first_seen_at=at(0)),
         dataclasses.replace(two, nya_first_seen_at=at(2))], at(3)))[1].confirmed
