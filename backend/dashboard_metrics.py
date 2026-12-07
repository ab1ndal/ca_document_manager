"""Response dashboard metrics (pure, no I/O).

Each listed RFI becomes one compact `RfiFact` (`build_fact`); the ball / overdue / due-day
rules come from `backend.nya_ball` (never redefined here). Times are UTC, days Pacific
(`_pt_day`), ACC due dates their UTC calendar day. Status words come in from the caller
(`status_label`), so this module never imports `views`.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache

from backend import inc3_log, nya_ball, people_tally
from backend.people_directory import display_suffix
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
    return _pt_day_of(at) if at is not None else None


@lru_cache(maxsize=1 << 16)
def _pt_day_of(at: datetime) -> date:
    # memoised: a warm dashboard request re-reads every fact's days (~6.5k distinct times)
    return at.astimezone(PT).date()


@lru_cache(maxsize=1 << 16)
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
    are the project's NYA accounts other than `user_id`: their responses are NYA's too (an
    answered RFI is never "awaiting" / "moved_on"), flagged by `earlier_account_response` so
    per-person numbers stay unattributed."""
    earlier = frozenset(a for a in earlier_accounts if a and a != user_id)
    mine = inc3_log.responses_by_any(data, {user_id, *earlier}) if user_id else []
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
        user_id=user_id, earlier_accounts=earlier) == "awaiting"
    waiting = (nya_ball.with_nya_since(
        nya_ball.observed_entry(became_candidate_at, first_seen_at, conditions_since),
        received_at) if ball else None)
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


# ------------------------------------------------------------------------------- aggregation

WEEK_CHOICES = (13, 26, 52, 104)
AGING_BUCKETS = (("0-2", 0, 2), ("3-5", 3, 5), ("6-10", 6, 10), ("11-20", 11, 20),
                 ("21+", 21, None))
LIST_CAP = 50
SETTLE_BUSINESS_DAYS = 5
DUE_SOON_BUSINESS_DAYS = 5

# the same words as frontend/src/lib/viewGroups.js
GROUP_WORDS = {1: "With NYA now", 2: "Open, with others", 3: "Closed"}
RECEIVED_REASON_WORDS = {
    "history_unread": "Received date estimated: NYA's history for it not read yet",
    "legacy_rule": "Received date from the earlier received rule (history shows no receipt "
                   "under the current rule)",
    "rule_not_in_history": "Received date is the rule's fallback date, usually the RFI's opened "
                           "or created date (history shows no receipt under the current rule)",
}
ANSWERED_WAITING_WORDS = "Answered by NYA, still open in ACC (waiting on others)"
EARLIER_ACCOUNT_WORDS = ("Answered through an ACC account that is no longer connected "
                         "(not counted)")
UNASSIGNED = "Unassigned"
NO_INITIALS = "No initials in the response"
UNKNOWN_PERSON = "Unknown person"
NO_ENGINEER = "No engineer assigned"
NO_PERSON_COLUMN = {"column": None, "reason": "no_person_column"}
# a team entry standing for a stored value that is not an id list (never shown)
BAD_PERSON_VALUE = "\0bad"


@dataclass(frozen=True)
class Dimension:
    """A breakdown of the facts by labels (`values`: one fact -> its labels; a fact with
    several labels counts under each). `payload_key` names it in the payload (default `key`);
    `kind` "holders" = over the with-NYA-now facts (now), "responses" = over NYA's responses in
    the window; `people` = only for viewers who may see per-person numbers."""
    key: str
    label: str
    values: Callable[[RfiFact], tuple[str, ...]]
    payload_key: str = ""
    kind: str = "holders"
    people: bool = False


ACC_ASSIGNEE = Dimension("acc_assignee", "Who holds it in ACC",
                         lambda f: f.assignees or (UNASSIGNED,), payload_key="byAssignee")
RESPONDER_INITIALS = Dimension("responder_initials", "Response initials",
                               lambda f: (f.responder_initials or NO_INITIALS,),
                               payload_key="byInitials", kind="responses", people=True)


def add_business_days(d: date, n: int) -> date:
    """The `n`-th Mon-Fri day after `d`."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def week_start(d: date) -> date:
    """The Monday of `d`'s week."""
    return d - timedelta(days=d.weekday())


def nearest_rank(values: list[int], p: float) -> int | None:
    """The nearest-rank percentile (value at rank ceil(p*n)); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = min(max(math.ceil(p * len(ordered) - 1e-9), 1), len(ordered))
    return ordered[rank - 1]


def aging_bucket(days: int | None) -> str:
    if days is None:
        return "unknown"
    for name, low, high in AGING_BUCKETS:
        if days >= low and (high is None or days <= high):
            return name
    return AGING_BUCKETS[0][0]


def list_of(numbers: list[str]) -> dict:
    """`{count, numbers (first LIST_CAP), more}`."""
    return {"count": len(numbers), "numbers": list(numbers[:LIST_CAP]),
            "more": max(len(numbers) - LIST_CAP, 0)}


def _ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _median_p90(values: list[int]) -> tuple[int | None, int | None]:
    return nearest_rank(values, 0.5), nearest_rank(values, 0.9)


def _on_time(f: RfiFact) -> bool | None:
    if f.responded_day is None or f.due_day is None:
        return None
    return f.responded_day <= f.due_day


class _Now:
    """Per-request "right now" values of the with-NYA-now facts (today is never in a fact)."""

    def __init__(self, today: date):
        self.today = today
        self.soon = add_business_days(today, DUE_SOON_BUSINESS_DAYS)

    def age(self, f: RfiFact) -> int | None:
        if not f.ball_with_nya or f.waiting_since is None:
            return None
        return business_days(_pt_day(f.waiting_since), self.today)

    def overdue(self, f: RfiFact) -> bool:
        return f.ball_with_nya and nya_ball.is_overdue("awaiting", f.due_day, self.today,
                                                         f.status)

    def due_today(self, f: RfiFact) -> bool:
        return f.ball_with_nya and f.due_day == self.today

    def due_soon(self, f: RfiFact) -> bool:
        return f.ball_with_nya and f.due_day is not None and self.today < f.due_day <= self.soon


def _open_order(f: RfiFact):
    """Awaiting first, oldest waiting first (unknown last), then answered-waiting by NYA's
    latest response."""
    at = f.waiting_since if f.ball_with_nya else f.last_nya_response_at
    return (0 if f.ball_with_nya else 1, at is None, at or datetime.min.replace(tzinfo=PT))


def _period_starts(today: date, weeks: int) -> tuple[str, list[date], date]:
    first = week_start(today) - timedelta(days=7 * (weeks - 1))
    if weeks <= 52:
        return "week", [first + timedelta(days=7 * i) for i in range(weeks)], first
    starts, d = [], first.replace(day=1)
    while d <= today:
        starts.append(d)
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return "month", starts, first


def _period_of(unit: str, d: date) -> date:
    return week_start(d) if unit == "week" else d.replace(day=1)


def _series(facts, unit, starts, first, today, attributable) -> dict:
    points = {s: {"received": 0, "answered": 0, "days": [], "onTime": 0, "late": 0}
              for s in starts}

    def bucket(d: date | None):
        return points.get(_period_of(unit, d)) if d is not None and first <= d <= today else None

    for f in facts:
        p = bucket(f.received_day)
        if p is not None:
            p["received"] += 1
            p["answered"] += f.state == "responded"
        p = bucket(f.responded_day)
        if p is not None:
            p["days"].append(f.business_days)
            on = _on_time(f)
            if on is not None:
                p["onTime" if on else "late"] += 1
    out = []
    for i, s in enumerate(starts):
        p = points[s]
        out.append({"start": s.isoformat(), "received": p["received"],
                    "answered": p["answered"] if attributable else None,
                    "medianDays": nearest_rank(p["days"], 0.5) if attributable else None,
                    "responses": len(p["days"]) if attributable else None,
                    "onTime": p["onTime"] if attributable else None,
                    "late": p["late"] if attributable else None,
                    "partial": i == len(starts) - 1})
    return {"unit": unit, "points": out}


def _holders(dim: Dimension, with_nya: list[RfiFact], now: _Now) -> dict:
    rows: dict[str, list[RfiFact]] = {}
    for f in with_nya:
        for label in dim.values(f):
            rows.setdefault(label, []).append(f)

    def entry(fs: list[RfiFact]) -> dict:
        ages = [a for a in (now.age(f) for f in fs) if a is not None]
        return {"awaitingNya": sum(f.ball_with_nya for f in fs),
                "answeredWaitingOnOthers": sum(not f.ball_with_nya for f in fs),
                "overdue": sum(now.overdue(f) for f in fs),
                "oldestAgeDays": max(ages) if ages else None,
                "rfis": list_of([f.number for f in fs])}

    out = [{"label": label, **entry(fs)} for label, fs in rows.items()]
    out.sort(key=lambda r: (-r["awaitingNya"], -r["answeredWaitingOnOthers"], r["label"]))
    return {"label": dim.label, "rows": out, "total": entry(with_nya)}


def _responses_by(dim: Dimension, answered: list[RfiFact], attributable: bool) -> dict | None:
    if not attributable:
        return None
    rows: dict[str, list[RfiFact]] = {}
    for f in answered:
        for label in dim.values(f):
            rows.setdefault(label, []).append(f)
    out = []
    for label, fs in rows.items():
        on = [_on_time(f) for f in fs]
        out.append({"label": label, "responded": len(fs),
                    "medianDays": nearest_rank([f.business_days for f in fs], 0.5),
                    "onTime": sum(o is True for o in on), "late": sum(o is False for o in on)})
    out.sort(key=lambda r: (-r["responded"], r["label"]))
    return {"label": dim.label, "rows": out}


def _person(pid: str, labels: dict[str, dict]) -> dict:
    """A team member's row head: the directory label with its status words ("(inactive)"
    for project- or firm-inactive, "(left NYA)" for former), never an id."""
    info = labels.get(pid)
    if not info or info.get("status") == "unknown":
        return {"label": UNKNOWN_PERSON, "initials": "", "status": "unknown"}
    status = str(info.get("status") or "active")
    name = str(info.get("name") or info.get("label") or UNKNOWN_PERSON)
    return {"label": name + display_suffix(status),
            "initials": str(info.get("initials") or ""), "status": status}


def _by_engineer(awaiting: list[RfiFact], now: _Now, column: dict | None,
                 engineers: dict[str, tuple[str, ...]] | None,
                 labels: dict[str, dict] | None) -> dict:
    """Open RFIs per engineer over awaiting-NYA facts: every team member of a cell counts the
    RFI, `lead` = first in the cell; ids the directory does not know -> "Unknown person"."""
    if column is None:
        return dict(NO_PERSON_COLUMN)
    engineers, labels = engineers or {}, labels or {}

    def stats(fs: list[RfiFact]) -> dict:
        ages = [a for a in (now.age(f) for f in fs) if a is not None]
        return {"awaitingNya": len(fs), "overdue": sum(now.overdue(f) for f in fs),
                "dueSoon": sum(now.due_soon(f) for f in fs),
                "oldestAgeDays": max(ages) if ages else None,
                "rfis": list_of([f.number for f in fs])}

    people: dict[str, dict] = {}
    unassigned: list[RfiFact] = []
    for f in awaiting:
        cell = [p for p in engineers.get(f.rfi_id) or () if p]
        if not cell:
            unassigned.append(f)
            continue
        seen: set[str] = set()
        for i, pid in enumerate(cell):
            person = _person(pid, labels)
            key = pid if person["status"] != "unknown" else "\0unknown"
            if key in seen:
                continue
            seen.add(key)
            row = people.setdefault(key, {**person, "facts": [], "lead": 0})
            row["facts"].append(f)
            row["lead"] += i == 0
    rows = []
    for row in people.values():
        fs = row.pop("facts")
        s = stats(fs)
        rows.append({**row, "member": s["awaitingNya"] - row["lead"], **s})
    rows.sort(key=lambda r: people_tally.sort_key(r["awaitingNya"], r["label"]))
    return {"column": {"id": column.get("id"), "name": column.get("name")}, "rows": rows,
            "unassigned": {"label": NO_ENGINEER, **stats(unassigned)},
            "total": stats(awaiting)}


def summarize(facts: Sequence[RfiFact], *, today: date, weeks: int,
              dimensions: list[Dimension], detail: bool, can_see_people: bool,
              attributable: bool, status_label: Callable[[str], str],
              project_with_nya_now: int, engineers: dict[str, tuple[str, ...]] | None = None,
              engineer_column: dict | None = None,
              engineer_labels: dict[str, dict] | None = None) -> dict:
    """The dashboard payload body (Spec "Metrics"): `window`, `responseTime`, `series`, `now`,
    `open`, one key per dimension (`byAssignee`, `byInitials` when allowed), `byEngineer` (when
    `can_see_people`), `dataQuality`, and `rfis` when `detail`. `attributable=False` (no NYA
    account, or answers through an earlier account) nulls every response number, never 0."""
    if weeks not in WEEK_CHOICES:
        raise ValueError(f"weeks must be one of {WEEK_CHOICES}")
    unit, starts, first = _period_starts(today, weeks)
    now = _Now(today)

    def in_window(d: date | None) -> bool:
        return d is not None and first <= d <= today

    cohort = [f for f in facts if in_window(f.received_day)]
    settled = [f for f in cohort
               if business_days(f.received_day, today) >= SETTLE_BUSINESS_DAYS]
    answered_cohort = sum(f.state == "responded" for f in cohort)
    s_answered = sum(f.state == "responded" for f in settled)
    s_awaiting = sum(f.state == "awaiting" for f in settled)
    answered = [f for f in facts if in_window(f.responded_day)]
    on = [_on_time(f) for f in answered]
    on_time = {"onTime": sum(o is True for o in on), "late": sum(o is False for o in on),
               "noDueDate": sum(o is None for o in on)}
    on_time["rate"] = _ratio(on_time["onTime"], on_time["onTime"] + on_time["late"])
    window = {
        "start": first.isoformat(), "received": len(cohort),
        "answered": answered_cohort if attributable else None,
        "awaiting": sum(f.state == "awaiting" for f in cohort),
        "movedOn": sum(f.state == "moved_on" for f in cohort),
        "tooRecent": len(cohort) - len(settled),
        "answeredRate": _ratio(s_answered, s_answered + s_awaiting) if attributable else None,
        "onTime": on_time if attributable else None,
    }
    days = [f.business_days for f in answered]
    median, p90 = _median_p90(days)
    response_time = {"respondedInWindow": len(days) if attributable else None,
                     "responses": len(days) if attributable else None,
                     "medianDays": median if attributable else None,
                     "p90Days": p90 if attributable else None}

    with_nya = sorted((f for f in facts if f.with_nya_now), key=_open_order)
    awaiting = [f for f in with_nya if f.ball_with_nya]
    ages = [now.age(f) for f in awaiting]
    aging = {name: 0 for name, _, _ in AGING_BUCKETS} | {"unknown": 0}
    for a in ages:
        aging[aging_bucket(a)] += 1
    known = [a for a in ages if a is not None]
    roles = {"assignee": 0, "coReviewer": 0, "both": 0, "unknown": 0}
    role_keys = {"assignee": "assignee", "co_reviewer": "coReviewer", "both": "both"}
    for f in awaiting:
        roles[role_keys.get(f.nya_role, "unknown")] += 1
    now_out = {
        "withNyaNow": len(with_nya), "projectWithNyaNow": project_with_nya_now,
        "awaitingNya": len(awaiting),
        "answeredWaitingOnOthers": list_of(
            [f.number for f in with_nya if not f.ball_with_nya]),
        "byRole": roles,
        "overdue": sum(now.overdue(f) for f in awaiting),
        "dueToday": sum(now.due_today(f) for f in awaiting),
        "dueSoon": sum(now.due_soon(f) for f in awaiting),
        "noDueDate": sum(f.due_day is None for f in awaiting),
        "oldestAgeDays": max(known) if known else None,
        "aging": aging,
    }
    open_rows = []
    for f in with_nya:
        age = now.age(f)
        open_rows.append({
            "number": f.number, "title": f.title, "awaiting": f.ball_with_nya,
            "nyaRole": f.nya_role,
            "waitingSince": _iso(f.waiting_since if f.ball_with_nya else f.last_nya_response_at),
            "ageDays": age, "bucket": aging_bucket(age) if f.ball_with_nya else None,
            "due": _iso(f.due_day), "overdue": now.overdue(f), "dueToday": now.due_today(f),
            "dueSoon": now.due_soon(f), "assignees": list(f.assignees)})

    out: dict = {"window": window, "responseTime": response_time,
                 "series": _series(facts, unit, starts, first, today, attributable),
                 "now": now_out, "open": open_rows}
    for dim in dimensions:
        if dim.people and not can_see_people:
            continue
        key = dim.payload_key or dim.key
        out[key] = (_responses_by(dim, answered, attributable) if dim.kind == "responses"
                    else _holders(dim, with_nya, now))
    if can_see_people:
        out["byEngineer"] = _by_engineer(awaiting, now, engineer_column, engineers,
                                         engineer_labels)

    def dq(pred) -> dict:
        return list_of([f.number for f in facts if pred(f)])

    out["dataQuality"] = {
        "historyUnread": dq(lambda f: f.received_reason == "history_unread"),
        "legacyRule": dq(lambda f: f.received_reason == "legacy_rule"),
        "ruleNotInHistory": dq(lambda f: f.received_reason == "rule_not_in_history"),
        "noReceivedDate": dq(lambda f: f.received_at is None),
        "earlyResponse": dq(lambda f: f.early_response),
        "waitingSinceUnknown": dq(lambda f: f.ball_with_nya and f.waiting_since is None),
        "waitingSinceEstimated": dq(lambda f: f.with_nya_now and f.waiting_since_estimated),
        "earlierAccount": dq(lambda f: f.earlier_account_response),
    }
    if detail:
        out["rfis"] = [_detail_row(f, now, status_label, can_see_people, engineers,
                                   engineer_labels) for f in facts]
    return out


def _detail_row(f: RfiFact, now: _Now, status_label, can_see_people: bool,
                engineers, labels) -> dict:
    row = {"number": f.number, "title": f.title, "status": status_label(f.status),
           "group": GROUP_WORDS.get(f.group, ""),
           "awaitingNya": f.ball_with_nya,
           "received": _iso(f.received_at),
           "receivedReason": RECEIVED_REASON_WORDS.get(f.received_reason or ""),
           "answered": _iso(f.responded_at), "businessDays": f.business_days,
           "calendarDays": f.calendar_days, "due": _iso(f.due_day),
           "overdue": now.overdue(f), "onTime": _on_time(f),
           "waitingSince": _iso(f.waiting_since), "ageDays": now.age(f),
           "assignees": list(f.assignees)}
    if can_see_people:
        row["initials"] = f.responder_initials
        if engineers is not None:
            row["engineers"] = [_person(p, labels or {})["label"]
                                for p in engineers.get(f.rfi_id) or () if p]
    return row
