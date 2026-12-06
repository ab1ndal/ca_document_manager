"""Pure dashboard metrics (`backend.dashboard_metrics`): per-RFI facts and their aggregation."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from backend.dashboard_metrics import (
    assignee_labels, build_fact, business_days)
from backend.nya_ball import observed_entry
from backend.rfi_columns import parse_ts
from tests.fixtures import BASE_TIME, NYA_USER_ID, OTHER_USER_ID, iso, make_rfi

OLD_ACCOUNT = "OLDNYA000001"


def day(n: float) -> datetime:
    return BASE_TIME + timedelta(days=n)


def resp(by: str, at, text: str = "answer", **extra) -> dict:
    return {"createdBy": by, "createdAt": iso(at) if isinstance(at, datetime) else at,
            "text": text, **extra}


def fact(rfi: dict, **kw):
    args = {"received_at": day(2), "received_reason": None, "view_group": 1,
            "became_candidate_at": None, "first_seen_at": day(0), "conditions_since": None,
            "user_id": NYA_USER_ID, "people": {}}
    args.update(kw)
    return build_fact(rfi, **args)


# ------------------------------------------------------------------------------ Task 1: facts

def test_business_days_counts_weekdays_after_start():
    assert business_days(date(2026, 12, 4), date(2026, 12, 4)) == 0   # same day
    assert business_days(date(2026, 12, 4), date(2026, 12, 7)) == 1   # Fri -> Mon
    assert business_days(date(2026, 12, 5), date(2026, 12, 7)) == 1   # Sat -> Mon
    assert business_days(date(2026, 12, 1), date(2026, 12, 15)) == 10
    assert business_days(date(2026, 12, 7), date(2026, 12, 4)) == 0   # never negative
    assert business_days(date(2026, 12, 4), date(2026, 12, 6)) == 0   # Fri -> Sun


def test_fact_responded_first_nya_response_at_or_after_received():
    rfi = make_rfi(responses=[resp(OTHER_USER_ID, day(2)), resp(NYA_USER_ID, day(1)),
                              resp(NYA_USER_ID, day(5)), resp(NYA_USER_ID, day(3)),
                              resp(NYA_USER_ID, "garbage")])
    f = fact(rfi, received_at=day(2), view_group=2)
    assert f.responded_at == day(3) and f.state == "responded" and not f.early_response
    assert f.last_nya_response_at == day(5)


def test_fact_early_response_only_before_received():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(1))])
    f = fact(rfi, received_at=day(2), view_group=1)
    assert f.responded_at is None and f.early_response and f.state == "awaiting"


def test_fact_state_moved_on_for_groups_2_and_3():
    for group in (2, 3):
        f = fact(make_rfi(status="closed"), view_group=group)
        assert f.state == "moved_on" and not f.with_nya_now and not f.ball_with_nya


def test_fact_no_user_id_never_responded():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(1)), resp(NYA_USER_ID, day(3))])
    f = fact(rfi, user_id=None, view_group=2)
    assert f.responded_at is None and not f.early_response and f.state == "moved_on"
    assert f.responder_initials == "" and f.last_nya_response_at is None


def test_fact_no_received_date_never_responded():
    # the column: "Responded by NYA" is blank without a receipt date
    f = fact(make_rfi(responses=[resp(NYA_USER_ID, day(3))]), received_at=None, view_group=2)
    assert f.responded_at is None and not f.early_response and f.received_day is None
    assert f.business_days is None and f.calendar_days is None


def test_answered_in_group_1_is_not_ball_with_nya():
    rfi = make_rfi(assignedTo=[{"id": OTHER_USER_ID, "type": "user"}],
                   coReviewers=[{"id": NYA_USER_ID, "type": "user"}],
                   responses=[resp(NYA_USER_ID, day(3))])
    f = fact(rfi, received_at=day(1), became_candidate_at=day(1))
    assert f.with_nya_now and not f.ball_with_nya and f.nya_role == "co_reviewer"
    assert f.waiting_since is None and f.last_nya_response_at == day(3)


def test_ball_with_nya_again_after_reentry():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(3))])
    f = fact(rfi, received_at=day(2), became_candidate_at=day(6))
    assert f.ball_with_nya and f.waiting_since == day(6) and f.responded_at == day(3)


def test_ball_with_nya_falls_back_to_received_at():
    f = fact(make_rfi(), received_at=day(2), became_candidate_at=None)
    assert f.ball_with_nya and f.waiting_since == day(2)


def test_ball_with_nya_uses_later_of_stamp_and_received():
    early = make_rfi(responses=[resp(NYA_USER_ID, day(2))])
    f = fact(early, received_at=day(4), became_candidate_at=day(1))
    assert f.ball_with_nya and f.waiting_since == day(4) and f.state == "awaiting"
    answered_before_stamp = make_rfi(responses=[resp(NYA_USER_ID, day(5))])
    f = fact(answered_before_stamp, received_at=day(4), became_candidate_at=day(6))
    assert f.ball_with_nya and f.waiting_since == day(6)
    assert fact(make_rfi(), received_at=day(4), became_candidate_at=None).waiting_since == day(4)
    assert fact(make_rfi(), received_at=None, became_candidate_at=day(6)).waiting_since == day(6)
    f = fact(make_rfi(), received_at=None, became_candidate_at=None)
    assert f.ball_with_nya and f.waiting_since is None


def test_insert_stamp_is_not_an_entry():
    assert observed_entry(day(30), day(30), None) is None
    base = {"assignedTo": [{"id": OTHER_USER_ID, "type": "user"}],
            "coReviewers": [{"id": NYA_USER_ID, "type": "user"}],
            "dueDate": iso(day(10))}
    answered = make_rfi(**base, responses=[resp(NYA_USER_ID, day(5))])
    f = fact(answered, received_at=day(2), became_candidate_at=day(30), first_seen_at=day(30))
    assert not f.ball_with_nya and f.with_nya_now          # answered, waiting on others
    assert f.waiting_since is None and f.waiting_since_estimated
    f = fact(make_rfi(**base), received_at=day(2), became_candidate_at=day(30),
             first_seen_at=day(30))
    assert f.ball_with_nya and f.waiting_since == day(2)  # aging from received
    jitter = day(30) + timedelta(milliseconds=500)
    f = fact(answered, received_at=day(2), became_candidate_at=jitter, first_seen_at=day(30))
    assert not f.ball_with_nya and f.waiting_since_estimated


def test_new_rfi_inserted_with_nya_not_estimated():
    r = day(10)
    stored = r + timedelta(minutes=10)
    f = fact(make_rfi(), received_at=r, became_candidate_at=stored, first_seen_at=stored)
    assert f.ball_with_nya and f.waiting_since == r and not f.waiting_since_estimated
    overnight = r + timedelta(hours=13)
    f = fact(make_rfi(), received_at=r, became_candidate_at=overnight, first_seen_at=overnight)
    assert not f.waiting_since_estimated
    late = r + timedelta(hours=15)
    f = fact(make_rfi(), received_at=r, became_candidate_at=late, first_seen_at=late)
    assert f.waiting_since_estimated
    f = fact(make_rfi(), received_at=None, became_candidate_at=stored, first_seen_at=stored)
    assert f.waiting_since_estimated and f.waiting_since is None
    # only with NYA now
    f = fact(make_rfi(), received_at=None, became_candidate_at=stored, first_seen_at=stored,
             view_group=2)
    assert not f.waiting_since_estimated


def test_legacy_stamp_before_conditions_mode_is_not_an_entry():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(5))])
    f = fact(rfi, received_at=day(2), became_candidate_at=day(20), first_seen_at=day(1),
             conditions_since=day(25))
    assert not f.ball_with_nya and f.with_nya_now and f.waiting_since_estimated
    # conditions_since None -> the stamp counts (only the insert rule applies)
    f = fact(rfi, received_at=day(2), became_candidate_at=day(20), first_seen_at=day(1),
             conditions_since=None)
    assert f.ball_with_nya and f.waiting_since == day(20) and not f.waiting_since_estimated


def test_reentry_after_first_storage_still_counts():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(3))])
    f = fact(rfi, received_at=day(2), became_candidate_at=day(6), first_seen_at=day(1),
             conditions_since=day(4))
    assert f.ball_with_nya and f.waiting_since == day(6) and not f.waiting_since_estimated


def test_early_response_state_and_ball_agree():
    f = fact(make_rfi(responses=[resp(NYA_USER_ID, day(1))]), received_at=day(2))
    assert f.state == "awaiting" and f.ball_with_nya and f.early_response


def test_earlier_account_response_flag():
    rfi = make_rfi(responses=[resp(OLD_ACCOUNT, day(3))])
    f = fact(rfi, earlier_accounts=frozenset({OLD_ACCOUNT}))
    assert f.earlier_account_response and f.responded_at is None
    assert not fact(rfi).earlier_account_response


def test_no_user_id_every_with_nya_now_fact_is_awaiting():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(3))])
    f = fact(rfi, user_id=None, view_group=1)
    assert f.ball_with_nya and f.nya_role is None


def test_nya_role_from_assignee_and_co_reviewer_ids():
    nya = [{"id": NYA_USER_ID, "type": "user"}]
    other = [{"id": OTHER_USER_ID, "type": "user"}]
    assert fact(make_rfi(assignedTo=nya)).nya_role == "assignee"
    assert fact(make_rfi(assignedTo=other, coReviewers=nya)).nya_role == "co_reviewer"
    assert fact(make_rfi(assignedTo=nya, coReviewers=nya)).nya_role == "both"
    assert fact(make_rfi(assignedTo=other, coReviewers=other)).nya_role is None
    f = fact(make_rfi(assignedTo=nya), people={NYA_USER_ID: "NYA Engineer"})
    assert f.assignees == ("NYA (assignee)",)


def test_days_use_pacific_dates():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, "2026-12-07T17:00:00.000Z")])
    f = fact(rfi, received_at=parse_ts("2026-12-05T07:30:00Z"), view_group=2)
    assert f.received_day == date(2026, 12, 4) and f.responded_day == date(2026, 12, 7)
    assert f.business_days == 1 and f.calendar_days == 3


def test_due_day_is_utc_calendar_day():
    assert fact(make_rfi(dueDate="2026-12-10T00:00:00.000Z")).due_day == date(2026, 12, 10)
    assert fact(make_rfi(dueDate=None)).due_day is None


def test_assignee_labels_never_ids():
    assigned = [{"id": NYA_USER_ID, "type": "user"}, {"id": "R1", "type": "role", "name": "Architect"},
                {"id": "C1", "type": "company"}, {"id": "NOPE", "type": "user"}]
    assert assignee_labels(assigned, {NYA_USER_ID: "NYA Engineer"}, user_id=NYA_USER_ID) == (
        "NYA (assignee)", "Architect", "Company", "Unknown user")
    assert assignee_labels([{"id": "U2", "type": "user"}, "U2", None], {"U2": "Ann Lee"},
                           user_id=None) == ("Ann Lee",)
    assert assignee_labels(None, {}, user_id=NYA_USER_ID) == ()
    # no user_id: the NYA entry is a plain person
    assert assignee_labels(assigned[:1], {NYA_USER_ID: "NYA Engineer"}, user_id=None) == (
        "NYA Engineer",)


def test_response_uses_created_at_not_updated_at():
    rfi = make_rfi(responses=[resp(NYA_USER_ID, day(1), updatedAt=iso(day(4)))])
    f = fact(rfi, received_at=day(2), view_group=2)
    assert f.responded_at is None and f.early_response


def test_responder_initials_from_first_response_tag():
    rfi = make_rfi(responses=[
        resp(NYA_USER_ID, day(1), "<p>[ZZ] before received</p>"),
        resp(NYA_USER_ID, day(3), "<p>[JB w/ DPOR SN, 10/09/2025] Use detail 4</p>"),
        resp(NYA_USER_ID, day(4), "<p>[AG] later</p>")])
    assert fact(rfi, received_at=day(2), view_group=2).responder_initials == "JB"
    plain = make_rfi(responses=[resp(NYA_USER_ID, day(3), "<p>Use detail 4</p>")])
    assert fact(plain, received_at=day(2), view_group=2).responder_initials == ""


def test_fact_number_title_and_status_as_stored():
    rfi = make_rfi(customIdentifier="05887", title="Embed plate", status="openRev1")
    f = fact(rfi)
    assert (f.number, f.title, f.status, f.rfi_id) == ("05887", "Embed plate", "openRev1",
                                                       rfi["id"])
    assert fact(make_rfi(customIdentifier=None)).number == "No number"


def test_fact_is_slotted():  # memory: no __dict__ per fact
    f = fact(make_rfi())
    assert not hasattr(f, "__dict__")
    with pytest.raises(Exception):
        f.number = "x"
