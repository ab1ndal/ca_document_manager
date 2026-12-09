"""Whose court an RFI is in: the one definition of the "ball with NYA" rules (pure).

Shared by the response dashboard and the table's "Back with NYA" rule (and, later, the people
directory), so every surface says the same thing:

- `observed_entry`: `became_candidate_at` only when it is evidence of an entry into "With NYA
  now" seen after the row was first stored. The sync's INSERT stamps `first_seen_at` and
  `became_candidate_at` from the same clock (every new group-1 row is "entering"), and before
  conditions mode the stamp meant "entered the legacy scope": neither is an arrival.
- `with_nya_since`: the later of the observed entry and "Received by NYA".
- `ball_state`: a group-1 RFI is "awaiting" NYA unless NYA answered at/after `with_nya_since`.
- `is_overdue` / `due_day`: ACC's date-only due date as its UTC calendar day (as the UI shows);
  `overdue_day`: that, or "NYA due (calculated)", per the project's "Overdue by".
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from backend import inc3_log, review_time
from backend.rfi_rules import is_terminal

STAMP_TOLERANCE = timedelta(seconds=1)
# the no-sync night (20:00-06:00 PT) plus margin: a new RFI stored by the next sync after it
# reached NYA ages from its exact received date
INSERT_SETTLE_GAP = timedelta(hours=14)

BallState = Literal["awaiting", "answered_waiting"]


def _insert_stamp(stamp: datetime, first_seen_at: datetime | None) -> bool:
    return first_seen_at is not None and stamp <= first_seen_at + STAMP_TOLERANCE


def _legacy_stamp(stamp: datetime, conditions_since: datetime | None) -> bool:
    return conditions_since is not None and stamp < conditions_since


def observed_entry(stamp: datetime | None, first_seen_at: datetime | None,
                   conditions_since: datetime | None) -> datetime | None:
    """The observed (re-)entry into "With NYA now": `stamp` unless it is None, an insert stamp
    (`<= first_seen_at + STAMP_TOLERANCE`) or a legacy-era stamp (before `conditions_since`)."""
    if stamp is None or _insert_stamp(stamp, first_seen_at) \
            or _legacy_stamp(stamp, conditions_since):
        return None
    return stamp


def waiting_since_estimated(stamp: datetime | None, first_seen_at: datetime | None,
                            conditions_since: datetime | None,
                            received_at: datetime | None) -> bool:
    """True when the stamp is not an observed entry and the received date cannot stand in for
    the real arrival: a legacy-era stamp, or an insert stamp whose received date is unknown or
    more than `INSERT_SETTLE_GAP` before the row was first stored (onboarding). False for no
    stamp or an observed entry."""
    if stamp is None or observed_entry(stamp, first_seen_at, conditions_since) is not None:
        return False
    if _legacy_stamp(stamp, conditions_since):
        return True
    return received_at is None or (first_seen_at is not None
                                   and received_at < first_seen_at - INSERT_SETTLE_GAP)


def with_nya_since(entry_at: datetime | None, received_at: datetime | None) -> datetime | None:
    """The later of the observed entry and the received date (the one that is set; None when
    both are None). Call it with `observed_entry(...)`, never the raw stamp."""
    if entry_at is None:
        return received_at
    if received_at is None:
        return entry_at
    return max(entry_at, received_at)


def nya_answered_since(data: dict, since: datetime | None, user_id: str | None) -> bool:
    """NYA (`user_id`) wrote a response at/after `since` (any response when `since` is None);
    always False without a `user_id` (nothing can be attributed)."""
    if not user_id:
        return False
    return inc3_log.first_response_at(data, since, user_id) is not None


def ball_state(data: dict, *, received_at: datetime | None, became_candidate_at: datetime | None,
               first_seen_at: datetime | None, conditions_since: datetime | None,
               user_id: str | None,
               earlier_accounts: frozenset[str] = frozenset()) -> BallState:
    """For a group-1 ("With NYA now") RFI: "awaiting" when NYA (`user_id`, or one of its
    `earlier_accounts`) has no response created at/after `with_nya_since` (always without a
    `user_id`: nothing can be attributed), else "answered_waiting" (answered, still open in
    ACC)."""
    if not user_id:
        return "awaiting"
    since = with_nya_since(observed_entry(became_candidate_at, first_seen_at, conditions_since),
                           received_at)
    for r in inc3_log.responses_by_any(data, {user_id, *earlier_accounts}):
        if since is None or inc3_log._ts(r.get("createdAt")) >= since:
            return "answered_waiting"
    return "awaiting"


def is_overdue(state: str, due_day: date | None, today: date, status: str | None = None) -> bool:
    """Awaiting NYA and due before `today` (due today is not overdue); never for an RFI that
    has ended (`status` closed / void / rejected)."""
    return (state == "awaiting" and due_day is not None and due_day < today
            and not is_terminal(status))


def due_day(data: dict) -> date | None:
    """ACC's current due date as its UTC calendar day (never a Pacific conversion)."""
    return inc3_log.calendar_date(data.get("dueDate"))


def overdue_day(data: dict, received_at: datetime | None, by: str = review_time.ACC,
                rt: review_time.ReviewTime | None = None) -> date | None:
    """The due day "overdue" is measured against (the project's "Overdue by",
    `review_time.overdue_by`): `review_time.REVIEW` = "NYA due (calculated)" (the Pacific
    date of `received_at` + `rt`, None = the RFI default; None without a received date),
    else ACC's due date (`due_day`)."""
    if by == review_time.REVIEW:
        return review_time.due_date(inc3_log.pt_date(received_at),
                                    rt or review_time.DEFAULTS["rfi"])
    return due_day(data)


def back_with_nya_since(data: dict, *, view_group: int | None, became: datetime | None,
                        first_seen: datetime | None, conditions_since: datetime | None,
                        user_id: str | None) -> datetime | None:
    """"Back with NYA": the observed entry `e` when the RFI is in "With NYA now" (group 1), NYA
    answered it before and its latest response was created before `e`; else None. An insert
    or legacy-era stamp is never "back" (as the dashboard never treats it as an entry)."""
    if view_group != 1 or not user_id or first_seen is None:
        return None
    e = observed_entry(became, first_seen, conditions_since)
    if e is None or not inc3_log.nya_responses(data, user_id):
        return None
    return e if inc3_log.first_response_at(data, e, user_id) is None else None
