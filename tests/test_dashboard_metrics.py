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
    assert f.earlier_account_response
    assert not fact(rfi).earlier_account_response


def test_earlier_account_response_counts_as_nya_answer():
    """A response through an earlier NYA account answers the RFI: not "awaiting" (group 1)
    nor "moved_on" (closed); the flag still marks it (per-person numbers stay unattributed)."""
    rfi = make_rfi(responses=[resp(OLD_ACCOUNT, day(3), "[JB, 1/1/2026] ok")])
    earlier = frozenset({OLD_ACCOUNT})
    f = fact(rfi, earlier_accounts=earlier, view_group=1)
    assert f.responded_at == day(3) and f.state == "responded"
    assert not f.ball_with_nya and f.earlier_account_response
    assert f.last_nya_response_at == day(3)
    closed = fact(rfi, earlier_accounts=earlier, view_group=3)
    assert closed.state == "responded" and closed.responded_at == day(3)
    # without the earlier account known, the old answer is not NYA's
    assert fact(rfi, view_group=3).state == "moved_on"
    assert fact(rfi, view_group=1).ball_with_nya


def test_reopened_rfi_earlier_account_matches_current_account():
    """Answered (by either NYA account), then back with NYA: the same state and ball."""
    kw = {"received_at": day(2), "became_candidate_at": day(6), "first_seen_at": day(1)}
    old = fact(make_rfi(responses=[resp(OLD_ACCOUNT, day(3))]),
               earlier_accounts=frozenset({OLD_ACCOUNT}), **kw)
    cur = fact(make_rfi(responses=[resp(NYA_USER_ID, day(3))]), **kw)
    assert (old.state, old.ball_with_nya, old.responded_at, old.waiting_since) == \
        (cur.state, cur.ball_with_nya, cur.responded_at, cur.waiting_since)
    assert old.ball_with_nya and old.state == "responded"
    # answered again after the re-entry (through the earlier account): not awaiting
    again = fact(make_rfi(responses=[resp(OLD_ACCOUNT, day(3)), resp(OLD_ACCOUNT, day(7))]),
                 earlier_accounts=frozenset({OLD_ACCOUNT}), **kw)
    assert not again.ball_with_nya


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


# ------------------------------------------------------------------------ Task 2: aggregation

from datetime import timezone  # noqa: E402

from backend.dashboard_metrics import (  # noqa: E402
    ACC_ASSIGNEE, AGING_BUCKETS, RESPONDER_INITIALS, RfiFact, add_business_days, aging_bucket,
    list_of, nearest_rank, summarize, week_start)
from backend.views import status_words  # noqa: E402

TODAY = date(2026, 12, 4)  # Friday
_n = iter(range(1, 100000))


def at(d: date, hour: int = 20) -> datetime:
    """Noon Pacific on `d` (20:00 UTC)."""
    return datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)


def mk(**kw) -> RfiFact:
    n = next(_n)
    base = dict(rfi_id=f"id-{n}", number=f"{n:05d}", title=f"RFI {n}", status="open", group=1,
                received_at=None, received_reason=None, responded_at=None, early_response=False,
                ball_with_nya=False, nya_role=None, waiting_since=None,
                waiting_since_estimated=False, last_nya_response_at=None, due_day=None,
                assignees=(), responder_initials="", earlier_account_response=False)
    base.update(kw)
    return RfiFact(**base)


def awaiting(waiting: date | None, **kw) -> RfiFact:
    return mk(ball_with_nya=True, waiting_since=at(waiting) if waiting else None, **kw)


def summ(facts, **kw):
    args = dict(today=TODAY, weeks=26, dimensions=[ACC_ASSIGNEE, RESPONDER_INITIALS],
                detail=False, can_see_people=True, attributable=True, status_label=status_words,
                project_with_nya_now=0)
    args.update(kw)
    return summarize(facts, **args)


def test_nearest_rank():
    assert nearest_rank([], 0.5) is None
    assert nearest_rank([4], 0.9) == 4
    assert nearest_rank([1, 2, 3, 4], 0.5) == 2 and nearest_rank(list(range(1, 11)), 0.9) == 9
    assert nearest_rank([9, 1, 5], 0.5) == 5  # unsorted input


def test_week_start_monday():
    assert week_start(date(2026, 12, 6)) == date(2026, 11, 30)   # Sunday -> Monday before
    assert week_start(date(2026, 11, 30)) == date(2026, 11, 30)


def test_add_business_days_and_aging_bucket():
    assert add_business_days(TODAY, 5) == date(2026, 12, 11)
    assert add_business_days(date(2026, 12, 5), 1) == date(2026, 12, 7)
    assert [aging_bucket(d) for d in (0, 2, 3, 5, 6, 10, 11, 20, 21, None)] == [
        "0-2", "0-2", "3-5", "3-5", "6-10", "6-10", "11-20", "11-20", "21+", "unknown"]
    assert [b[0] for b in AGING_BUCKETS] == ["0-2", "3-5", "6-10", "11-20", "21+"]


def test_list_of_caps():
    assert list_of(["1", "2"]) == {"count": 2, "numbers": ["1", "2"], "more": 0}
    big = list_of([str(i) for i in range(60)])
    assert big["count"] == 60 and len(big["numbers"]) == 50 and big["more"] == 10


def test_summarize_rejects_unknown_weeks():
    with pytest.raises(ValueError):
        summ([], weeks=10)


def test_series_weekly_keeps_empty_points():
    out = summ([], today=date(2026, 12, 5), weeks=13)["series"]
    assert out["unit"] == "week" and len(out["points"]) == 13
    assert all(p["received"] == 0 and p["medianDays"] is None for p in out["points"])
    assert out["points"][0]["start"] == "2026-09-07" and out["points"][-1]["start"] == "2026-11-30"
    assert out["points"][-1]["partial"] and not out["points"][0]["partial"]


def test_series_monthly_above_52_weeks():
    # December: business days 1, 2, 3 (median 2); November: 9, 9 (median of its responses)
    facts = [mk(group=2, received_at=at(date(2026, 12, 1)), responded_at=at(date(2026, 12, 2))),
             mk(group=2, received_at=at(date(2026, 12, 1)), responded_at=at(date(2026, 12, 3))),
             mk(group=2, received_at=at(date(2026, 11, 30)), responded_at=at(date(2026, 12, 3))),
             mk(group=2, received_at=at(date(2026, 11, 2)), responded_at=at(date(2026, 11, 13))),
             mk(group=2, received_at=at(date(2026, 11, 2)), responded_at=at(date(2026, 11, 13)))]
    out = summ(facts, today=date(2026, 12, 5), weeks=104)["series"]
    assert out["unit"] == "month" and out["points"][-1]["start"] == "2026-12-01"
    dec, nov = out["points"][-1], out["points"][-2]
    assert dec["partial"] and (dec["responses"], dec["medianDays"]) == (3, 2)
    assert (nov["start"], nov["received"], nov["responses"], nov["medianDays"]) == (
        "2026-11-01", 3, 2, 9)


def test_cohort_split_and_answered_rate():
    old = date(2026, 11, 2)
    facts = [mk(group=2, received_at=at(old), responded_at=at(date(2026, 11, 4))),
             mk(group=3, received_at=at(old), responded_at=at(date(2026, 11, 5))),
             awaiting(old, received_at=at(old)),
             mk(group=3, received_at=at(old)),                                # moved on
             awaiting(date(2026, 12, 2), received_at=at(date(2026, 12, 2))),  # too recent
             mk(group=2, received_at=at(date(2025, 1, 6)))]                   # outside
    w = summ(facts)["window"]
    assert (w["received"], w["answered"], w["awaiting"], w["movedOn"], w["tooRecent"]) == (
        5, 2, 2, 1, 1)
    assert w["answeredRate"] == pytest.approx(2 / 3)   # answered / (answered + settled awaiting)


def test_answered_rate_none_when_settled_cohort_empty():
    recent = date(2026, 12, 3)
    w = summ([awaiting(recent, received_at=at(recent))])["window"]
    assert w["answeredRate"] is None and w["tooRecent"] == 1
    assert summ([])["window"]["answeredRate"] is None


def test_not_attributable_nulls_response_numbers():
    facts = [mk(group=2, received_at=at(date(2026, 11, 2)), responded_at=at(date(2026, 11, 4)),
                due_day=date(2026, 11, 10), responder_initials="JB")]
    out = summ(facts, attributable=False)
    assert out["window"]["answeredRate"] is None and out["window"]["answered"] is None
    assert out["responseTime"]["medianDays"] is None and out["window"]["received"] == len(facts)
    assert all(p["answered"] is None and p["medianDays"] is None
               for p in out["series"]["points"])
    assert out["window"]["onTime"] is None and out["byInitials"] is None


def test_aging_buckets_and_overdue_for_awaiting_nya_only():
    facts = [awaiting(TODAY, due_day=date(2026, 12, 3)),               # 0, overdue
             awaiting(date(2026, 12, 2), due_day=TODAY),               # 2, due today
             awaiting(date(2026, 12, 1), due_day=date(2026, 12, 30)),  # 3
             awaiting(date(2026, 11, 5)),                              # 21
             awaiting(None),                                           # unknown
             mk(group=2, due_day=date(2026, 11, 1))]                   # not with NYA
    now = summ(facts)["now"]
    assert now["aging"] == {"0-2": 2, "3-5": 1, "6-10": 0, "11-20": 0, "21+": 1, "unknown": 1}
    assert (now["overdue"], now["dueToday"], now["noDueDate"]) == (1, 1, 2)
    assert now["oldestAgeDays"] == 21 and now["awaitingNya"] == 5 and now["withNyaNow"] == 5


def test_answered_co_reviewer_not_overdue():
    f = mk(group=1, nya_role="co_reviewer", ball_with_nya=False,
           responded_at=at(date(2026, 11, 20)), last_nya_response_at=at(date(2026, 11, 20)),
           due_day=TODAY - timedelta(days=10))
    now = summ([f])["now"]
    assert now["withNyaNow"] == 1 and now["awaitingNya"] == 0 and now["overdue"] == 0
    assert now["answeredWaitingOnOthers"]["count"] == 1 and sum(now["aging"].values()) == 0
    assert now["oldestAgeDays"] is None


def test_due_soon_next_five_business_days():
    facts = [awaiting(TODAY, due_day=date(2026, 12, d)) for d in (7, 8, 9, 10, 11)]
    facts += [awaiting(TODAY, due_day=TODAY), awaiting(TODAY, due_day=date(2026, 12, 14)),
              mk(group=1, due_day=date(2026, 12, 7))]  # answered-waiting
    now = summ(facts)["now"]
    assert now["dueSoon"] == 5 and now["dueToday"] == 1


def test_by_role_over_awaiting():
    facts = [awaiting(TODAY, nya_role="assignee"), awaiting(TODAY, nya_role="assignee"),
             awaiting(TODAY, nya_role="co_reviewer"), mk(group=1, nya_role="both")]
    assert summ(facts)["now"]["byRole"] == {"assignee": 2, "coReviewer": 1, "both": 0,
                                           "unknown": 0}


def test_window_on_time_rate():
    def answered(due):
        return mk(group=2, received_at=at(date(2026, 11, 2)),
                  responded_at=at(date(2026, 11, 10)), due_day=due)
    facts = [answered(date(2026, 11, 10)), answered(date(2026, 11, 12)),
             answered(date(2026, 11, 20)), answered(date(2026, 11, 9)), answered(None)]
    ot = summ(facts)["window"]["onTime"]
    assert ot == {"onTime": 3, "late": 1, "noDueDate": 1, "rate": pytest.approx(0.75)}
    assert summ([])["window"]["onTime"]["rate"] is None      # never 0%
    assert summ(facts, attributable=False)["window"]["onTime"] is None
    points = summ(facts)["series"]["points"]
    assert sum(p["onTime"] for p in points) == 3 and sum(p["late"] for p in points) == 1


def test_open_rows_uncapped_oldest_first():
    facts = [awaiting(TODAY - timedelta(days=i % 300)) for i in range(499)] + [awaiting(None)]
    rows = summ(facts)["open"]
    assert len(rows) == 500 and rows[-1]["waitingSince"] is None
    known = [r["waitingSince"] for r in rows[:-1]]
    assert known == sorted(known)
    answered = mk(group=1, last_nya_response_at=at(date(2026, 11, 1)))
    rows = summ([answered, awaiting(TODAY)])["open"]
    assert [r["awaiting"] for r in rows] == [True, False]
    assert rows[1]["ageDays"] is None and rows[1]["bucket"] is None


def test_by_assignee_counts_rfi_under_each_assignee_total_once():
    a = awaiting(date(2026, 11, 5), number="05001", assignees=("Ann Lee", "Bob Ray"),
                 due_day=date(2026, 12, 1))
    b = mk(group=1, number="05002", assignees=("Ann Lee",),
           last_nya_response_at=at(date(2026, 11, 20)))
    out = summ([a, b], dimensions=[ACC_ASSIGNEE])["byAssignee"]
    assert out["rows"][0] == {"label": "Ann Lee", "awaitingNya": 1, "answeredWaitingOnOthers": 1,
                              "overdue": 1, "oldestAgeDays": 21,
                              "rfis": {"count": 2, "numbers": ["05001", "05002"], "more": 0}}
    assert out["rows"][1]["label"] == "Bob Ray"
    assert out["total"]["awaitingNya"] == 1  # an RFI assigned to Ann and Bob counted once
    rows = summ([awaiting(TODAY)], dimensions=[ACC_ASSIGNEE])["byAssignee"]["rows"]
    assert rows[0]["label"] == "Unassigned"


def test_by_assignee_rfi_list_capped_with_500_open():
    facts = [awaiting(TODAY, assignees=("Ann Lee",)) for _ in range(500)]
    r = summ(facts)["byAssignee"]["rows"][0]["rfis"]
    assert r["count"] == 500 and len(r["numbers"]) == 50 and r["more"] == 450


def test_by_initials_only_when_allowed():
    facts = [mk(group=2, received_at=at(date(2026, 11, 2)), responded_at=at(date(2026, 11, 4)),
                responder_initials="JB"),
             mk(group=2, received_at=at(date(2026, 11, 2)), responded_at=at(date(2026, 11, 6)))]
    assert "byInitials" not in summ(facts, can_see_people=False)
    assert "byEngineer" not in summ(facts, can_see_people=False)
    assert all("initials" not in r and "engineers" not in r
               for r in summ(facts, detail=True, can_see_people=False)["rfis"])
    rows = {r["label"]: r for r in summ(facts)["byInitials"]["rows"]}
    assert rows["JB"]["responded"] == 1 and rows["JB"]["medianDays"] == 2
    assert rows["No initials in the response"]["responded"] == 1


def test_by_engineer_open_workload():
    a = awaiting(TODAY, rfi_id="A", due_day=date(2026, 12, 1))
    b = awaiting(TODAY, rfi_id="B")
    c = awaiting(TODAY, rfi_id="C")
    d = mk(group=1, rfi_id="D")  # answered-waiting: not workload
    engineers = {"A": ("AG", "AZ"), "B": ("AG", "XX"), "D": ("AZ",)}
    labels = {"AG": {"name": "Ann Green", "initials": "AG", "status": "active"},
              "AZ": {"name": "Al Zed", "initials": "AZ", "status": "inactive"}}
    e = summ([a, b, c, d], engineer_column={"id": "c1", "name": "Engr"}, engineers=engineers,
             engineer_labels=labels)["byEngineer"]
    assert e["column"] == {"id": "c1", "name": "Engr"}
    ag = next(r for r in e["rows"] if r["initials"] == "AG")
    assert (ag["awaitingNya"], ag["lead"], ag["overdue"]) == (2, 2, 1)
    az = next(r for r in e["rows"] if r["initials"] == "AZ")
    assert az["awaitingNya"] == 1 and az["lead"] == 0 and az["label"].endswith("(inactive)")
    assert e["unassigned"]["awaitingNya"] == 1 and e["total"]["awaitingNya"] == 3  # each once
    assert any(r["label"] == "Unknown person" for r in e["rows"])                   # never the id
    assert all("XX" not in str(r) for r in e["rows"])
    assert summ([a], engineer_column=None)["byEngineer"] == {
        "column": None, "reason": "no_person_column"}


def test_project_with_nya_now_passed_through():
    now = summ([awaiting(TODAY), awaiting(TODAY), mk(group=1), mk(group=2)],
               project_with_nya_now=43)["now"]
    assert now["withNyaNow"] == 3 and now["projectWithNyaNow"] == 43


def test_waiting_since_estimated_counted():
    facts = [awaiting(TODAY, waiting_since_estimated=True),
             mk(group=1, waiting_since_estimated=True), awaiting(TODAY)]
    assert summ(facts)["dataQuality"]["waitingSinceEstimated"]["count"] == 2


def test_earlier_account_listed_in_data_quality():
    facts = [mk(group=2, number="05001", received_at=at(date(2026, 11, 2)),
                earlier_account_response=True),
             mk(group=3, number="05002", received_at=at(date(2026, 11, 2)),
                earlier_account_response=True)]
    out = summ(facts, attributable=False)
    assert out["dataQuality"]["earlierAccount"] == {"count": 2, "numbers": ["05001", "05002"],
                                                    "more": 0}
    w = out["window"]
    assert w["answeredRate"] is None and w["onTime"] is None and w["received"] == 2
    assert out["responseTime"]["medianDays"] is None


def test_data_quality_reasons_counted_separately_and_capped():
    facts = ([mk(received_reason="history_unread", received_at=at(TODAY)) for _ in range(60)]
             + [mk(received_reason="legacy_rule", received_at=at(TODAY)) for _ in range(2)]
             + [mk(received_reason="rule_not_in_history", received_at=at(TODAY)),
                mk(), mk(early_response=True), awaiting(None)])
    dq = summ(facts)["dataQuality"]
    assert dq["historyUnread"]["count"] == 60 and len(dq["historyUnread"]["numbers"]) == 50
    assert dq["historyUnread"]["more"] == 10
    assert dq["legacyRule"]["count"] == 2 and dq["ruleNotInHistory"]["count"] == 1
    assert dq["noReceivedDate"]["count"] == 3 and dq["earlyResponse"]["count"] == 1
    assert dq["waitingSinceUnknown"]["count"] == 1


def test_detail_rows_have_words_not_codes():
    f = mk(status="open", received_at=at(date(2026, 11, 2)), received_reason="history_unread",
           responded_at=at(date(2026, 11, 4)), due_day=date(2026, 11, 3),
           assignees=("Ann Lee",), responder_initials="JB")
    r = summ([f], detail=True, status_label=status_words)["rfis"][0]
    assert r["status"] == "Open" and r["group"] == "With NYA now" and "rfiId" not in r
    assert r["receivedReason"].startswith("Received date estimated")
    assert r["businessDays"] == 2 and r["onTime"] is False and r["initials"] == "JB"
    assert "rfis" not in summ([f])
