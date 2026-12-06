"""Response dashboard metrics (pure, no I/O).

Each listed RFI becomes one compact `RfiFact` (`build_fact`); the ball / overdue / due-day
rules come from `backend.nya_ball` (never redefined here). Times are UTC, days Pacific
(`_pt_day`), ACC due dates their UTC calendar day. Status words come in from the caller
(`status_label`), so this module never imports `views`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from backend import inc3_log, nya_ball
from backend.conditions.fields import PT
from backend.rfi_columns import parse_ts, people_ids

RECEIVED_REASONS = ("history_unread", "legacy_rule", "rule_not_in_history")

NYA_ASSIGNEE = "NYA (assignee)"
UNKNOWN_USER = "Unknown user"
NO_NUMBER = "No number"
_MEMBER_KIND = {"role": "Role", "company": "Company"}


def _ts(value) -> datetime | None:
    try:
        return parse_ts(value)
    except (TypeError, ValueError):
        return None


def _pt_day(at: datetime | None) -> date | None:
    """The Pacific calendar day of a time (the one place UTC becomes a day)."""
    return at.astimezone(PT).date() if at is not None else None


def business_days(start: date, end: date) -> int:
    """Mon-Fri days in (`start`, `end`] (same day = 0; Fri -> Mon = 1; never negative).
    No holidays (phase 1)."""
    if end <= start:
        return 0
    weeks, rest = divmod((end - start).days, 7)
    wd = start.weekday()
    return weeks * 5 + sum(1 for i in range(1, rest + 1) if (wd + i) % 7 < 5)


def assignee_labels(assigned, people: dict[str, str], *,
                    user_id: str | None) -> tuple[str, ...]:
    """ACC `assignedTo` as labels, never ids: the connected account -> "NYA (assignee)", else
    the stored person name, the entry's name, "Role" / "Company", else "Unknown user"
    (mirrors the frontend's `memberLabel`). Each label once, in order."""
    out: list[str] = []
    for entry in assigned or []:
        if entry is None or entry == "":
            continue
        if isinstance(entry, dict):
            eid = str(entry.get("id") or "")
            kind = _MEMBER_KIND.get(str(entry.get("type") or "").lower())
            if user_id and eid == user_id:
                label = NYA_ASSIGNEE
            else:
                label = people.get(eid) or entry.get("name") or kind or UNKNOWN_USER
        else:
            eid = str(entry)
            label = NYA_ASSIGNEE if user_id and eid == user_id else (
                people.get(eid) or UNKNOWN_USER)
        label = str(label)
        if label not in out:
            out.append(label)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class RfiFact:
    """One listed RFI's response facts (compact: slotted, no per-fact `__dict__`)."""
    rfi_id: str
    number: str
    title: str
    status: str
    group: int
    received_at: datetime | None
    received_reason: str | None
    responded_at: datetime | None
    early_response: bool
    ball_with_nya: bool
    nya_role: str | None
    waiting_since: datetime | None
    waiting_since_estimated: bool
    last_nya_response_at: datetime | None
    due_day: date | None
    assignees: tuple[str, ...]
    responder_initials: str
    earlier_account_response: bool

    @property
    def received_day(self) -> date | None:
        return _pt_day(self.received_at)

    @property
    def responded_day(self) -> date | None:
        return _pt_day(self.responded_at)

    @property
    def business_days(self) -> int | None:
        rd, sd = self.received_day, self.responded_day
        return business_days(rd, sd) if rd is not None and sd is not None else None

    @property
    def calendar_days(self) -> int | None:
        rd, sd = self.received_day, self.responded_day
        return (sd - rd).days if rd is not None and sd is not None else None

    @property
    def with_nya_now(self) -> bool:
        return self.group == 1

    @property
    def state(self) -> str:
        """Cohort state: "responded", "awaiting" (no response, with NYA now) or "moved_on"."""
        if self.responded_at is not None:
            return "responded"
        return "awaiting" if self.group == 1 else "moved_on"


def _nya_role(data: dict, user_id: str | None) -> str | None:
    if not user_id:
        return None
    assignee = user_id in people_ids(data.get("assignedTo"))
    reviewer = user_id in people_ids(data.get("coReviewers"))
    if assignee and reviewer:
        return "both"
    return "assignee" if assignee else ("co_reviewer" if reviewer else None)


def build_fact(data: dict, *, received_at: datetime | None, received_reason: str | None,
               view_group: int, became_candidate_at: datetime | None, first_seen_at: datetime,
               conditions_since: datetime | None = None, user_id: str | None,
               people: dict[str, str],
               earlier_accounts: frozenset[str] = frozenset()) -> RfiFact:
    """One RFI's facts. `responded_at` is exactly the "Responded by NYA" column (NYA's first
    response at/after "Received by NYA"; blank without a received date); `earlier_accounts`
    are the project's NYA accounts other than `user_id`."""
    mine = inc3_log.nya_responses(data, user_id)
    responded_at = None
    initials = ""
    if received_at is not None:
        for r in mine:
            if _ts(r.get("createdAt")) >= received_at:
                responded_at = _ts(r.get("createdAt"))
                initials = inc3_log.engineer_initials(r.get("text"))
                break
    early = bool(mine) and received_at is not None and responded_at is None
    with_nya = view_group == 1
    ball = with_nya and nya_ball.ball_state(
        data, received_at=received_at, became_candidate_at=became_candidate_at,
        first_seen_at=first_seen_at, conditions_since=conditions_since,
        user_id=user_id) == "awaiting"
    waiting = (nya_ball.with_nya_since(
        nya_ball.observed_entry(became_candidate_at, first_seen_at, conditions_since),
        received_at) if ball else None)
    earlier = {a for a in earlier_accounts if a and a != user_id}
    return RfiFact(
        rfi_id=str(data.get("id") or ""),
        number=str(data.get("customIdentifier") or "") or NO_NUMBER,
        title=str(data.get("title") or ""),
        status=str(data.get("status") or ""),
        group=view_group,
        received_at=received_at,
        received_reason=received_reason,
        responded_at=responded_at,
        early_response=early,
        ball_with_nya=ball,
        nya_role=_nya_role(data, user_id),
        waiting_since=waiting,
        waiting_since_estimated=with_nya and nya_ball.waiting_since_estimated(
            became_candidate_at, first_seen_at, conditions_since, received_at),
        last_nya_response_at=_ts(mine[-1].get("createdAt")) if mine else None,
        due_day=nya_ball.due_day(data),
        assignees=assignee_labels(data.get("assignedTo"), people, user_id=user_id),
        responder_initials=initials,
        earlier_account_response=bool(earlier) and any(
            isinstance(r, dict) and r.get("createdBy") in earlier
            for r in data.get("responses") or []),
    )
