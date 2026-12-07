"""The shared "ball with NYA" rules (`backend.nya_ball`): observed entries, waiting since,
awaiting vs answered-waiting, overdue, due day, "Back with NYA"."""
from __future__ import annotations

from datetime import date, timedelta

from backend.nya_ball import (
    INSERT_SETTLE_GAP, STAMP_TOLERANCE, back_with_nya_since, ball_state, due_day, is_overdue,
    observed_entry, waiting_since_estimated, with_nya_since)
from backend.rfi_columns import parse_ts
from tests.fixtures import BASE_TIME, NYA_USER_ID, OTHER_USER_ID, iso

NYA = NYA_USER_ID


def day(n: float):
    return BASE_TIME + timedelta(days=n)


def resp(by: str, at, text: str = "x") -> dict:
    return {"createdBy": by, "createdAt": iso(at) if not isinstance(at, str) else at,
            "text": text}


def test_due_day_is_utc_calendar_day_not_pacific():
    assert due_day({"dueDate": "2026-12-10T00:00:00.000Z"}) == date(2026, 12, 10)  # PT: Dec 9
    assert due_day({"dueDate": "2026-12-10"}) == date(2026, 12, 10)
    assert due_day({}) is None and due_day({"dueDate": "garbage"}) is None
    assert due_day({"dueDate": None}) is None


def test_is_overdue_only_awaiting_and_strictly_before_today():
    t = date(2026, 12, 10)
    assert is_overdue("awaiting", date(2026, 12, 9), t)
    assert not is_overdue("awaiting", t, t)                     # due today
    assert not is_overdue("answered_waiting", date(2026, 12, 1), t)
    assert not is_overdue("awaiting", None, t)
    assert is_overdue("awaiting", date(2026, 12, 9), t, "open")
    for ended in ("closed", "void", "rejected"):              # an ended RFI is never overdue
        assert not is_overdue("awaiting", date(2026, 12, 9), t, ended)


def test_back_with_nya_since_shares_observed_entry():
    first = parse_ts("2026-03-01T00:00:00Z")
    became = parse_ts("2026-03-20T00:00:00Z")
    data = {"responses": [
        resp(NYA, "2026-03-05T18:00:00.000Z", "a"),
        resp(NYA, "2026-03-10T18:00:00.000Z", "b"),
        resp("OTHER", "2026-03-25T18:00:00.000Z", "theirs")]}

    def back(d, b, f, user, group, since=None):
        return back_with_nya_since(d, view_group=group, became=b, first_seen=f,
                                   conditions_since=since, user_id=user)

    # internal-columns' cases
    assert back(data, became, first, NYA, 1) == became
    assert back(data, first, first, NYA, 1) is None            # first import, not a return
    assert back(data, None, first, NYA, 1) is None
    assert back({"responses": []}, became, first, NYA, 1) is None  # never answered
    late = {"responses": [*data["responses"], resp(NYA, "2026-03-21T00:00:00Z", "c")]}
    assert back(late, became, first, NYA, 1) is None           # answered this round
    assert back(data, became, first, "OTHER", 1) is None       # theirs after the return
    assert back(data, became, first, None, 1) is None
    for group in (2, 3, None):
        assert back(data, became, first, NYA, group) is None
    # legacy-era stamp: first_seen < S < conditions_since, received < answered < S -> None
    since = parse_ts("2026-03-22T00:00:00Z")
    assert back(data, became, first, NYA, 1, since) is None
    # insert stamp within STAMP_TOLERANCE -> None
    assert back(data, first + STAMP_TOLERANCE, first, NYA, 1) is None
    assert back(data, first + timedelta(milliseconds=500), first, NYA, 1) is None
    # S >= conditions_since -> S
    assert back(data, became, first, NYA, 1, became) == became
    assert back(data, became, first, NYA, 1, parse_ts("2026-03-15T00:00:00Z")) == became
    # conditions_since None -> S (only the insert rule applies)
    assert back(data, became, first, NYA, 1, None) == became
    # flagged implies awaiting in ball_state
    assert ball_state(data, received_at=parse_ts("2026-03-02T00:00:00Z"),
                      became_candidate_at=became, first_seen_at=first, conditions_since=None,
                      user_id=NYA) == "awaiting"


def test_observed_entry_rules():
    first = day(1)
    assert observed_entry(None, first, None) is None
    assert observed_entry(first, first, None) is None
    assert observed_entry(first + STAMP_TOLERANCE, first, None) is None
    assert observed_entry(first + timedelta(milliseconds=500), first, None) is None
    later = first + STAMP_TOLERANCE + timedelta(milliseconds=1)
    assert observed_entry(later, first, None) == later
    assert observed_entry(day(5), first, day(6)) is None       # before conditions mode
    assert observed_entry(day(6), first, day(6)) == day(6)     # at the switch counts
    assert observed_entry(day(7), first, day(6)) == day(7)


def test_with_nya_since_later_of_two_none_safe():
    assert with_nya_since(day(1), day(4)) == day(4)
    assert with_nya_since(day(6), day(4)) == day(6)
    assert with_nya_since(None, day(4)) == day(4)
    assert with_nya_since(day(6), None) == day(6)
    assert with_nya_since(None, None) is None


def test_ball_state_awaiting_vs_answered_waiting():
    first = day(0)

    def state(data, *, received, became, user=NYA, since=None):
        return ball_state(data, received_at=received, became_candidate_at=became,
                          first_seen_at=first, conditions_since=since, user_id=user)

    answered_after = {"responses": [resp(NYA, day(7))]}
    answered_before = {"responses": [resp(NYA, day(3)), resp(OTHER_USER_ID, day(8))]}
    assert state(answered_after, received=day(2), became=day(6)) == "answered_waiting"
    assert state(answered_before, received=day(2), became=day(6)) == "awaiting"
    assert state({"responses": []}, received=day(2), became=day(6)) == "awaiting"
    assert state(answered_after, received=day(2), became=day(6), user=None) == "awaiting"
    # insert stamp (== first_seen_at) ignored: received_at used -> NYA's day-3 answer counts
    assert state(answered_before, received=day(2), became=first) == "answered_waiting"


def test_waiting_since_estimated_rules():
    r = day(10)
    assert not waiting_since_estimated(None, r, None, r)                         # no stamp
    assert not waiting_since_estimated(day(12), day(1), None, r)                 # observed
    assert waiting_since_estimated(day(5), day(1), day(6), r)                    # legacy era
    stored = r + timedelta(minutes=10)
    assert not waiting_since_estimated(stored, stored, None, r)                  # next sync
    assert not waiting_since_estimated(r + timedelta(hours=13), r + timedelta(hours=13), None, r)
    late = r + INSERT_SETTLE_GAP + timedelta(hours=1)
    assert waiting_since_estimated(late, late, None, r)                          # onboarding
    assert waiting_since_estimated(stored, stored, None, None)                   # no received


# ---------------------------------------------------------------- people-directory Task 9b

def test_nya_answered_since_none_user_false():
    from backend.nya_ball import nya_answered_since

    data = {"responses": [resp(NYA, day(1))]}
    assert not nya_answered_since(data, None, None)
    assert not nya_answered_since(data, day(0), "")


def test_nya_answered_since_at_or_after():
    from backend.nya_ball import nya_answered_since

    data = {"responses": [resp(OTHER_USER_ID, day(3)), resp(NYA, day(1))]}
    assert nya_answered_since(data, None, NYA)
    assert nya_answered_since(data, day(1), NYA)                 # at: counts
    assert not nya_answered_since(data, day(1) + timedelta(seconds=1), NYA)
    assert not nya_answered_since(data, day(0), OTHER_USER_ID + "x")
    assert not nya_answered_since({}, None, NYA)
