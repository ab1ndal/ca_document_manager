"""Pure submittal rules (`backend.submittal_rules`, submittals plan Task 1)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend import submittal_rules as sr

UTC = timezone.utc
NYA = frozenset({("user", "U1"), ("company", "C1")})


def party(role, kind="user", id_="U1", **kw) -> dict:
    return {"role": role, "kind": kind, "id": id_, "name": None, "revision": None,
            "open": False, **kw}


def test_states_and_words():
    assert sr.STATES == ("draft", "awaiting_submission", "submitted", "in_review", "reviewed",
                         "closed", "void", "unknown", "superseded")
    assert set(sr.STATE_WORDS) == set(sr.STATES)
    assert sr.STATE_WORDS["awaiting_submission"] == "Waiting for submission"
    assert sr.STATE_WORDS["unknown"] == "Other"
    assert sr.TERMINAL_STATES == frozenset({"closed", "void", "superseded"})
    assert sr.IGNORED_STATES == frozenset({"draft", "void"})
    grouped = [s for _, group in sr.STATE_GROUPS for s in group]
    assert sorted(grouped) == sorted(sr.STATES)  # every state in exactly one group


def test_nya_matches_company_and_role():
    nya = frozenset({("user", "U1"), ("company", "C1")})
    assert sr.matches({"kind": "company", "id": "C1"}, nya) is True
    assert sr.matches({"kind": "user", "id": "U1"}, nya) is True
    assert sr.matches({"kind": "role", "id": "R9"}, nya) is False
    assert sr.matches({"kind": "role", "id": "C1"}, nya) is False  # same id, other kind
    assert sr.matches({"kind": "role", "id": "R9"},
                      nya | {("role", "R9")}) is True
    assert sr.matches({"kind": "user", "id": None}, nya) is False
    assert sr.matches({}, nya) is False


def test_took_part_roles():
    for role in ("ball", "manager"):
        assert sr.took_part([party(role)], NYA) is True
    assert sr.took_part([party("ball", "company", "C1")], NYA) is True
    assert sr.took_part([party("subcontractor")], NYA) is False
    assert sr.took_part([party("ball", id_="U2")], NYA) is False
    assert sr.took_part([], NYA) is False


def test_watcher_does_not_take_part():
    assert sr.took_part([{"role": "watcher", "kind": "user", "id": "U1"}],
                        frozenset({("user", "U1")})) is False
    assert sr.took_part([{"role": "reviewer", "kind": "user", "id": "U1", "started": True}],
                        frozenset({("user", "U1")})) is True


def test_future_step_task_does_not_mark():
    future = party("reviewer", revision=1, started=False, status="not_started")
    assert sr.took_part([future], NYA) is False
    assert sr.took_part([{**future, "started": True}], NYA) is True
    # a task already under way counts even when its step's start is unknown
    assert sr.took_part([{**future, "status": "in_progress"}], NYA) is True
    assert sr.took_part([{**future, "status": "completed", "open": False}], NYA) is True


def test_with_nya_now_ball_or_open_task():
    ball = party("ball")
    task = party("reviewer", revision=2, open=True, started=True, status="in_progress")
    assert sr.with_nya_now("in_review", [ball], 2, NYA) is True
    assert sr.with_nya_now("in_review", [task], 2, NYA) is True
    assert sr.with_nya_now("in_review", [{**task, "open": False}], 2, NYA) is False
    assert sr.with_nya_now("in_review", [{**task, "revision": 1}], 2, NYA) is False
    assert sr.with_nya_now("closed", [ball], 2, NYA) is False
    # an open task on a step not started yet is not with NYA now
    assert sr.with_nya_now("in_review", [{**task, "started": False,
                                          "status": "not_started"}], 2, NYA) is False
    assert sr.with_nya_now("in_review", [party("ball", id_="U2")], 2, NYA) is False
    assert sr.with_nya_now("in_review", [party("manager")], 2, NYA) is False
    for state in ("void", "draft"):
        assert sr.with_nya_now(state, [ball], 2, NYA) is False
    assert sr.with_nya_now("unknown", [ball], 2, NYA) is True


def test_view_group_table():
    assert sr.view_group("in_review", True, inaccessible=False) == 1
    assert sr.view_group("submitted", False, inaccessible=False) == 2
    assert sr.view_group("unknown", False, inaccessible=False) == 2
    # an unknown state lands in "Open, with others" even with the ball at NYA (Review Focus 5)
    assert sr.view_group("unknown", True, inaccessible=False) == 2
    assert sr.view_group("closed", True, inaccessible=False) == 3
    assert sr.view_group("closed", False, inaccessible=False) == 3
    for with_nya in (True, False):
        assert sr.view_group("void", with_nya, inaccessible=False) is None
        assert sr.view_group("draft", with_nya, inaccessible=False) is None
        assert sr.view_group("in_review", with_nya, inaccessible=True) is None


def test_is_ignored():
    assert sr.is_ignored("void", False) and sr.is_ignored("draft", False)
    assert sr.is_ignored("in_review", True)
    assert not sr.is_ignored("closed", False) and not sr.is_ignored("unknown", False)


def _task(kind, id_, started, responded=None, completed=None):
    return {"party": {"kind": kind, "id": id_, "name": None}, "status": "completed",
            "startedAt": started, "respondedAt": responded, "completedAt": completed}


def _revisions():
    return [
        {"number": 1, "receivedFromSubmitter": "2026-01-02T17:00:00Z", "steps": [
            {"number": 1, "startedAt": "2026-01-05T17:00:00Z", "completedAt": None,
             "tasks": [_task("company", "C1", "2026-01-05T17:00:00Z",
                             "2026-01-08T18:00:00Z")]}]},
        {"number": 2, "receivedFromSubmitter": "2026-02-20T17:00:00Z", "steps": [
            {"number": 1, "startedAt": "2026-03-01T17:00:00Z",
             "completedAt": "2026-03-06T17:00:00Z",
             "tasks": [_task("user", "OTHER", "2026-03-01T17:00:00Z", "2026-03-02T17:00:00Z"),
                       _task("company", "C1", "2026-03-01T17:00:00Z",
                             "2026-03-05T18:00:00Z")]},
            {"number": 2, "startedAt": None, "completedAt": None, "tasks": []}]},
    ]


def test_received_responded_current_revision():
    got = sr.received_responded(_revisions(), 2, NYA, manager_received=None)
    assert got == (datetime(2026, 3, 1, 17, tzinfo=UTC), datetime(2026, 3, 5, 18, tzinfo=UTC))
    # rev 1 when it is the current one
    assert sr.received_responded(_revisions(), 1, NYA, manager_received=None) == \
        (datetime(2026, 1, 5, 17, tzinfo=UTC), datetime(2026, 1, 8, 18, tzinfo=UTC))


def test_received_responded_response_before_received_is_none():
    revs = _revisions()
    revs[1]["steps"][0]["tasks"][1]["respondedAt"] = "2026-02-27T17:00:00Z"
    assert sr.received_responded(revs, 2, NYA, manager_received=None) == \
        (datetime(2026, 3, 1, 17, tzinfo=UTC), None)


def test_received_responded_completed_when_no_response():
    revs = _revisions()
    revs[1]["steps"][0]["tasks"][1].update(respondedAt=None,
                                            completedAt="2026-03-04T17:00:00Z")
    assert sr.received_responded(revs, 2, NYA, manager_received=None)[1] == \
        datetime(2026, 3, 4, 17, tzinfo=UTC)


def test_received_responded_manager_fallback_and_blank():
    x = datetime(2026, 4, 1, 16, tzinfo=UTC)
    other = frozenset({("user", "NOBODY")})
    assert sr.received_responded(_revisions(), 2, other, manager_received=x) == (x, None)
    assert sr.received_responded(_revisions(), 2, other, manager_received=None) == (None, None)
    assert sr.received_responded([], None, NYA, manager_received=None) == (None, None)
    # an unknown current revision number: nothing read from other revisions
    assert sr.received_responded(_revisions(), 7, NYA, manager_received=None) == (None, None)


def test_received_responded_current_none_uses_latest_revision():
    assert sr.received_responded(_revisions(), None, NYA, manager_received=None)[0] == \
        datetime(2026, 3, 1, 17, tzinfo=UTC)


def test_received_accepts_datetimes():
    revs = _revisions()
    revs[1]["steps"][0]["startedAt"] = datetime(2026, 3, 1, 17, tzinfo=UTC)
    assert sr.received_responded(revs, 2, NYA, manager_received=None)[0] == \
        datetime(2026, 3, 1, 17, tzinfo=UTC)


def test_signature_suffix():
    assert sr.signature_suffix(3) == "|rev:3"
    assert sr.signature_suffix(0) == "|rev:0"
    assert sr.signature_suffix(None) == "|rev:-"


def test_detail_sig():
    assert sr.detail_sig(2, datetime(2026, 12, 4, 3, tzinfo=UTC), "in_review") == \
        "2|2026-12-04T03:00:00+00:00|in_review"
    assert sr.detail_sig(None, None, "closed") == "-|-|closed"
    assert sr.detail_sig(0, None, None) == "0|-|-"


def test_files_sig():
    t = datetime(2026, 12, 4, 3, tzinfo=UTC)
    assert sr.files_sig(2, t) == "2|2026-12-04T03:00:00+00:00"
    assert sr.files_sig(None, None) == "-|-"
    assert sr.files_sig(2, t, None, t) == \
        "2|2026-12-04T03:00:00+00:00|-|2026-12-04T03:00:00+00:00"


@pytest.mark.parametrize("state", ["draft", "void"])
def test_ignored_never_with_nya(state):
    assert sr.view_group(state, sr.with_nya_now(state, [party("ball")], None, NYA),
                         inaccessible=False) is None
