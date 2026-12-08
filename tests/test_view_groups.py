"""Closed RFIs in the views: status groups and the fallback involvement rule (pure helpers)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.store import (GROUP_KEYS, NON_TERMINAL_STATUSES, OPEN_STATUSES, TERMINAL_STATUSES,
                           VIEW_GROUPS, answered_as_reviewer, fallback_involved, is_terminal,
                           reopen_stamp, round_start, view_group)
from tests import fixtures as fx

ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID


@pytest.mark.parametrize("status,inv,g", [
    ("open", True, 1), ("openRev2", True, 1), ("open", False, 2),
    ("answered", True, 2), ("draft", True, 2), ("submitted", False, 2), ("weirdNew", True, 2),
    ("closed", True, 3), ("void", False, 3), ("rejected", True, 3), (None, True, 2)])
def test_view_group(status, inv, g):
    assert view_group(status, inv) == g


def test_group_constants():
    assert TERMINAL_STATUSES == ("closed", "void", "rejected")
    assert set(OPEN_STATUSES) <= set(NON_TERMINAL_STATUSES)
    assert not set(TERMINAL_STATUSES) & set(NON_TERMINAL_STATUSES)
    assert VIEW_GROUPS == {"with_nya": 1, "open_other": 2, "closed": 3}
    assert GROUP_KEYS == ("with_nya", "open_other", "closed", "all")


def test_is_terminal_unknown_code_is_non_terminal():
    assert is_terminal("rejected") and is_terminal("void")
    assert not is_terminal("weirdNew") and not is_terminal(None) and not is_terminal("open")


def test_fallback_involved_any_status(rfi_factory):
    assert fallback_involved(rfi_factory(status="closed"), ME) is True
    assert fallback_involved(rfi_factory(status="answered"), ME) is True
    assert fallback_involved(rfi_factory(status="open"), OTHER) is False
    assert fallback_involved(rfi_factory(assignedTo=[{"id": OTHER}]), ME) is False
    assert fallback_involved(rfi_factory(), None) is False


T0 = datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize("status,g", [("open", 2), ("openRev1", 2), ("answered", 2),
                                      ("closed", 3)])
def test_view_group_answered_as_reviewer_leaves_group_1(status, g):
    assert view_group(status, True, True) == g


def test_round_start_is_the_later_known_time():
    later = T0 + timedelta(days=3)
    assert round_start(None, None) is None
    assert round_start(T0, None) == T0 and round_start(None, T0) == T0
    assert round_start(T0, later) == later and round_start(later, T0) == later


def _co(responses, assigned=OTHER):
    return {"status": "open", "assignedTo": [{"id": assigned}], "coReviewers": [{"id": ME}],
            "responses": responses}


def test_answered_as_reviewer_needs_a_nya_response_in_the_round():
    mine = {"createdBy": ME, "createdAt": _iso(T0)}
    theirs = {"createdBy": OTHER, "createdAt": _iso(T0 + timedelta(days=1))}
    assert answered_as_reviewer(_co([mine]), ME, None) is False  # round start unknown
    assert answered_as_reviewer(_co([mine]), ME, T0) is True  # at the round start counts
    assert answered_as_reviewer(_co([mine]), ME, T0 + timedelta(seconds=1)) is False
    assert answered_as_reviewer(_co([theirs]), ME, T0) is False
    assert answered_as_reviewer(_co([]), ME, T0) is False
    assert answered_as_reviewer(_co([mine]), None, T0) is False  # nothing attributable


def test_answered_as_reviewer_never_for_an_assignee():
    mine = {"createdBy": ME, "createdAt": _iso(T0)}
    assert answered_as_reviewer(_co([mine], assigned=ME), ME, T0) is False


def test_answered_as_reviewer_skips_unreadable_responses():
    rows = ["text", {"createdBy": ME}, {"createdBy": ME, "createdAt": "not a time"}]
    assert answered_as_reviewer(_co(rows), ME, T0 - timedelta(days=1)) is False


def test_reopen_stamp_only_on_a_move_into_open():
    prev, kept = T0, T0 - timedelta(days=9)
    assert reopen_stamp("answered", "openRev1", prev, None) == prev
    assert reopen_stamp("closed", "open", prev, kept) == prev
    assert reopen_stamp("answeredRev1", "openRev2", prev, kept) == prev
    assert reopen_stamp("openRev1", "openRev2", prev, kept) == kept  # next workflow step
    assert reopen_stamp("openRev2", "openRev1", prev, kept) == kept  # sent back: same round
    assert reopen_stamp("open", "answered", prev, kept) == kept
    assert reopen_stamp(None, "open", prev, None) is None  # a new row: no observed reopen
    assert reopen_stamp("answered", "open", None, kept) == kept
