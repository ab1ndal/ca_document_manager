"""The "Engr" tally strip's pure counts (`backend.people_tally`, people-directory Task 9b)."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

from backend import review_time
from backend.people_tally import Ball, TallyItem, choice_counts, counts
from backend.store import StoredRfi
from tests.fixtures import BASE_TIME, NYA_USER_ID, iso

TODAY = date(2026, 11, 20)
BALL = Ball(user_id=NYA_USER_ID)
ES, AZ, JD, HDR = "a" * 12, "b" * 12, "c" * 12, "d" * 12
GHOST = "e" * 12
PEOPLE = {ES: {"label": "Eleanor Siow (ES)", "initials": "ES", "status": "active"},
          AZ: {"label": "Ana Zhou (AZ)", "initials": "AZ", "status": "active"},
          JD: {"label": "Jane Doe (JD)", "initials": "JD", "status": "inactive"},
          HDR: {"label": "SCHUFF", "initials": "SCHUFF", "status": "active"},
          GHOST: {"label": "Unknown person", "initials": "", "status": "unknown"}}


def item(rid: str, *, due: str | None = None, answered: bool = False,
         status: str = "open") -> TallyItem:
    data = {"id": rid, "status": status, "customIdentifier": rid}
    if due:
        data["dueDate"] = due
    if answered:
        data["responses"] = [{"createdBy": NYA_USER_ID, "createdAt": iso(BASE_TIME + timedelta(
            days=2)), "text": "answer"}]
    rfi = StoredRfi(data=data, first_seen_at=BASE_TIME, became_candidate_at=BASE_TIME,
                    acc_updated_at=None, has_detail=True, deleted_at=None, view_group=1)
    return TallyItem(rfi, BASE_TIME + timedelta(days=1))


def by_label(out) -> dict:
    return {p["label"]: p for p in out["people"]}


def test_tally_counts_each_team_member():
    items = [item("r1"), item("r2"), item("r3")]
    out = counts(items, {"r1": [ES, AZ], "r2": [ES], "r3": [AZ]}, PEOPLE, today=TODAY,
                 ball=BALL)
    got = by_label(out)
    assert got["Eleanor Siow (ES)"]["awaiting"] == 2 and got["Ana Zhou (AZ)"]["awaiting"] == 2
    assert got["Eleanor Siow (ES)"]["rfiIds"] == ["r1", "r2"]
    assert [p["label"] for p in out["people"]] == ["Ana Zhou (AZ)", "Eleanor Siow (ES)"]


def test_tally_lead_counted():
    out = counts([item("r1"), item("r2")], {"r1": [ES, AZ], "r2": [AZ, ES]}, PEOPLE,
                 today=TODAY, ball=BALL)
    got = by_label(out)
    assert got["Eleanor Siow (ES)"]["lead"] == 1 and got["Ana Zhou (AZ)"]["lead"] == 1


def test_tally_unassigned():
    out = counts([item("r1", due="2026-11-10"), item("r2")], {"r2": [ES]}, PEOPLE,
                 today=TODAY, ball=BALL)
    assert out["unassigned"]["label"] == "Unassigned"
    assert (out["unassigned"]["awaiting"], out["unassigned"]["overdue"]) == (1, 1)
    assert out["unassigned"]["overdueIds"] == ["r1"]


def test_tally_answered_waiting_apart():
    out = counts([item("r1", answered=True, due="2026-11-10"), item("r2")],
                 {"r1": [ES], "r2": [ES]}, PEOPLE, today=TODAY, ball=BALL)
    es = by_label(out)["Eleanor Siow (ES)"]
    assert (es["awaiting"], es["answeredWaiting"], es["overdue"]) == (1, 1, 0)
    assert es["rfiIds"] == ["r2"] and es["answeredIds"] == ["r1"]
    assert out["answeredWaiting"] == {"count": 1, "rfiIds": ["r1"]}


def test_tally_overdue_strictly_before_today_and_never_closed():
    out = counts([item("r1", due="2026-11-19"), item("r2", due="2026-11-20"),
                  item("r3", due="2026-11-01", status="closed")],
                 {"r1": [ES], "r2": [ES], "r3": [ES]}, PEOPLE, today=TODAY, ball=BALL)
    assert by_label(out)["Eleanor Siow (ES)"]["overdueIds"] == ["r1"]


def test_tally_no_account_every_rfi_awaiting():
    out = counts([item("r1", answered=True)], {"r1": [ES]}, PEOPLE, today=TODAY,
                 ball=Ball(user_id=None))
    assert by_label(out)["Eleanor Siow (ES)"]["awaiting"] == 1


def test_tally_inactive_person_kept_with_marker():
    out = counts([item("r1")], {"r1": [JD]}, PEOPLE, today=TODAY, ball=BALL)
    jd = by_label(out)["Jane Doe (JD)"]
    assert jd["status"] == "inactive" and jd["awaiting"] == 1


def test_tally_company_label_chip():
    out = counts([item("r1")], {"r1": [HDR]}, PEOPLE, today=TODAY, ball=BALL)
    (row,) = out["people"]
    assert (row["label"], row["initials"]) == ("SCHUFF", "SCHUFF")


def test_tally_unknown_id_no_id_shown(caplog):
    caplog.set_level(logging.WARNING, logger="backend.people_tally")
    out = counts([item("r1"), item("r2"), item("r3")],
                 {"r1": [GHOST], "r2": {"not": "a list"}, "r3": [ES, "not-an-id"]}, PEOPLE,
                 today=TODAY, ball=BALL)
    assert out["unknown"]["label"] == "Unknown person"
    assert out["unknown"]["rfiIds"] == ["r1", "r2", "r3"]
    assert [p["label"] for p in out["people"]] == ["Eleanor Siow (ES)"]
    text = json.dumps({k: v for k, v in out.items() if k != "people"})
    assert GHOST not in text and "not-an-id" not in text
    assert "Unknown person" in caplog.text and GHOST not in caplog.text


COLUMN = {"id": "status", "type": "choice", "options": [
    {"id": "o1", "label": "Ready for PM review", "retired": False},
    {"id": "o2", "label": "DPOR reviewed, needs follow-up", "retired": False},
    {"id": "o3", "label": "Old state", "retired": True},
    {"id": "o4", "label": "Gone state", "retired": True}]}


def test_choice_counts_option_order_retired_unknown_novalue():
    items = [item(f"r{i}") for i in range(6)]
    out = choice_counts(items, {"r0": "o2", "r1": "o1", "r2": "o1", "r3": "o3", "r4": "o99"},
                        COLUMN)
    assert [(o["label"], o["retired"], o["count"]) for o in out["options"]] == [
        ("Ready for PM review", False, 2), ("DPOR reviewed, needs follow-up", False, 1),
        ("Old state", True, 1)]
    assert out["noValue"] == {"key": "none", "label": "No status", "count": 1,
                              "rfiIds": ["r5"]}
    assert out["unknown"] == {"key": "unknown", "label": "Unknown option", "count": 1,
                              "rfiIds": ["r4"]}
    keys = [o["key"] for o in out["options"]] + ["none", "unknown"]
    assert len(set(keys)) == len(keys)  # typed, distinct keys
    total = (sum(o["count"] for o in out["options"]) + out["noValue"]["count"]
             + out["unknown"]["count"])
    assert total == len(items)


def test_choice_counts_no_option_id():
    out = choice_counts([item("r1"), item("r2")], {"r1": "o1", "r2": "o77"}, COLUMN)
    text = json.dumps(out)
    assert '"o1"' not in text and '"o77"' not in text and "o2" not in text


def test_choice_counts_keys_distinct_when_option_named_no_status():
    column = {"id": "c", "options": [{"id": "x1", "label": "No status"},
                                     {"id": "x2", "label": "Done", "retired": True}]}
    out = choice_counts([item("r1"), item("r2"), item("r3")],
                        {"r1": "x1", "r2": "x2"}, column)
    assert [o["key"] for o in out["options"]] == ["s1", "s2"]
    assert out["options"][0]["label"] == out["noValue"]["label"] == "No status"
    assert out["noValue"]["key"] == "none"


def test_tally_people_carry_local_keys_not_ids():
    out = counts([item("r1"), item("r2")], {"r1": [ES, AZ], "r2": [AZ]}, PEOPLE,
                 today=TODAY, ball=BALL)
    assert [(p["key"], p["label"]) for p in out["people"]] == [
        ("p1", "Ana Zhou (AZ)"), ("p2", "Eleanor Siow (ES)")]
    assert out["unassigned"]["key"] == "unassigned"
    text = json.dumps(out)
    assert ES not in text and AZ not in text and "personId" not in text


def test_tally_overdue_summary_team_rfi_once():
    out = counts([item("r1", due="2026-11-10"), item("r2", due="2026-11-18"), item("r3")],
                 {"r1": [ES, AZ], "r2": [ES]}, PEOPLE, today=TODAY, ball=BALL)
    assert out["overdue"] == {"count": 2, "rfiIds": ["r1", "r2"],
                              "daysLate": {"r1": 10, "r2": 2}, "oldestDays": 10}
    assert by_label(out)["Ana Zhou (AZ)"]["overdueIds"] == ["r1"]


def test_tally_overdue_summary_includes_unassigned_excludes_answered_and_closed():
    out = counts([item("r1", due="2026-11-10"), item("r2", due="2026-11-10", answered=True),
                  item("r3", due="2026-11-10", status="closed")], {}, PEOPLE, today=TODAY,
                 ball=BALL)
    assert out["overdue"]["rfiIds"] == ["r1"]


def test_tally_overdue_summary_empty():
    out = counts([item("r1", due="2026-11-20")], {}, PEOPLE, today=TODAY, ball=BALL)
    assert out["overdue"] == {"count": 0, "rfiIds": [], "daysLate": {}, "oldestDays": None}


RT5 = review_time.ReviewTime(5, review_time.BUSINESS)
BALL_RT = Ball(user_id=NYA_USER_ID, overdue_by=review_time.REVIEW, review_time=RT5)


def test_tally_overdue_summary_review_time():
    # item() received = BASE_TIME + 1 day = 2026-11-02 (PT); ACC due ignored under review time
    out = counts([item("r1", due="2026-11-19")], {}, PEOPLE, today=TODAY, ball=BALL_RT)
    due = review_time.due_date(date(2026, 11, 2), RT5)
    assert out["overdue"]["daysLate"] == {"r1": (TODAY - due).days}


def test_tally_overdue_summary_review_time_without_received():
    it = item("r1", due="2026-11-01")
    out = counts([TallyItem(it.rfi, None)], {}, PEOPLE, today=TODAY, ball=BALL_RT)
    assert out["overdue"]["count"] == 0


def test_tally_overdue_summary_uses_row_key():
    it = item("r1", due="2026-11-10")
    out = counts([TallyItem(it.rfi, it.received_at, row_id="r1~2")], {}, PEOPLE,
                 today=TODAY, ball=BALL)
    assert out["overdue"]["rfiIds"] == ["r1~2"]
