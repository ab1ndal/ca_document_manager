"""The "Engr" tally strip (people-directory Task 9b), pure: per-person counts of a view's "With
NYA now" RFIs from a Person column, and per-option counts of one Choice column.

Every RFI's state comes from `backend.nya_ball` (the response dashboard's rules, never
redefined here): `awaiting` (NYA owes an answer this round, may be overdue) or
`answered_waiting` (answered, still open in ACC: shown apart, never in the workload number).
A team counts the RFI for each member; the first member is the lead. Labels come from the
caller's `people` map (`internal_overlay.people_map`: an id the directory does not know is
already "Unknown person"). The payload never carries a person id or an option id: entries
carry response-local keys (`p1`, `p2`, ... in the listed order; `s<n>` = the n-th option of the
column, `none`, `unknown`, `unassigned`), which only tie a chip to its RFI ids."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime

from backend import nya_ball, rfi_rounds
from backend.internal_columns import PERSON_ID_RE, UNKNOWN_PERSON
from backend.store import StoredRfi

log = logging.getLogger(__name__)

UNASSIGNED = "Unassigned"
NO_STATUS = "No status"
UNKNOWN_OPTION = "Unknown option"
_UNKNOWN_KEY = "\0unknown"


@dataclass(frozen=True, slots=True)
class TallyItem:
    """One listed RFI of the group: its stored row and the "Received by NYA" the view's
    column shows."""
    rfi: StoredRfi
    received_at: datetime | None
    # the table row id (a review round's row key, `rfi_rounds.row_key`); None = the RFI id
    row_id: str | None = None


@dataclass(frozen=True, slots=True)
class Ball:
    """What the per-RFI state needs besides the RFI: the connected NYA account (None: every
    RFI is awaiting), its earlier accounts and when the project switched to conditions
    mode."""
    user_id: str | None
    conditions_since: datetime | None = None
    earlier_accounts: frozenset = field(default_factory=frozenset)
    # the project's "Overdue by" (`review_time.overdue_by`) and its RFI review time
    overdue_by: str = "acc"
    review_time: object = None


def item_state(item: TallyItem, ball: Ball) -> str:
    """`nya_ball.ball_state` of one group-1 RFI; a current review round the activity log has
    not confirmed yet (`RoundView.answer_unknown`) is always awaiting."""
    rfi = item.rfi
    if rfi_rounds.row_answer_unknown(rfi):  # a round row or the plain row alike
        return "awaiting"
    return nya_ball.ball_state(
        rfi.data, received_at=item.received_at, became_candidate_at=rfi.became_candidate_at,
        first_seen_at=rfi.first_seen_at, conditions_since=ball.conditions_since,
        user_id=ball.user_id, earlier_accounts=ball.earlier_accounts)


def row_id(item: TallyItem) -> str:
    """The id the item's NYA values and the table row use: a review round's row key, else
    the RFI id."""
    return str(item.row_id or item.rfi.data.get("id") or "")


_rid = row_id


def _team(value) -> tuple[list[str], bool]:
    """(the ids of a stored Person value in order, each once; the value is malformed: not
    an id list, or an entry that is not a directory id)."""
    if value is None:
        return [], False
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return [], True
    out: list[str] = []
    bad = False
    for v in value:
        if not isinstance(v, str) or not PERSON_ID_RE.match(v):
            bad = True
        elif v not in out:
            out.append(v)
    return out, bad


class _Entry:
    __slots__ = ("awaiting", "overdue", "answered", "lead")

    def __init__(self):
        self.awaiting: list[str] = []
        self.overdue: list[str] = []
        self.answered: list[str] = []
        self.lead = 0

    def add(self, rid: str, state: str, overdue: bool, lead: bool) -> None:
        if state == "awaiting":
            self.awaiting.append(rid)
            self.lead += lead
            if overdue:
                self.overdue.append(rid)
        else:
            self.answered.append(rid)

    def out(self) -> dict:
        return {"awaiting": len(self.awaiting), "overdue": len(self.overdue),
                "answeredWaiting": len(self.answered), "lead": self.lead,
                "rfiIds": list(self.awaiting), "overdueIds": list(self.overdue),
                "answeredIds": list(self.answered)}


def counts(items: list[TallyItem], values: dict[str, object], people: dict[str, dict], *,
           today: date, ball: Ball) -> dict:
    """The Person part: `{people: [{personId, label, initials, status, awaiting, overdue,
    answeredWaiting, lead, rfiIds, overdueIds, answeredIds}], unassigned: {label, ...},
    unknown?: {label, ...}, answeredWaiting: {count, rfiIds}, overdue: {count, rfiIds,
    daysLate, oldestDays}}` (`overdue` = every overdue RFI once, whoever holds it, most late
    first; `daysLate` = calendar days past the due day; no due date is sent). `values`: rfi id ->
    the stored Person value; `people`: `people_map` of those ids. `rfiIds` are the awaiting
    RFIs (the chip's number), `answeredIds` the answered-waiting ones (apart). People sorted
    by `sort_key` (shared with the dashboard's rows); inactive / left people kept with their
    status. `key` = `p<n>` in that order, local to this answer (no person id leaves the
    server)."""
    entries: dict[str, _Entry] = {}
    unassigned = _Entry()
    answered_all: list[str] = []
    days_late: dict[str, int] = {}
    unknown_values = 0
    for item in items:
        rid = _rid(item)
        state = item_state(item, ball)
        due = nya_ball.overdue_day(item.rfi.data, item.received_at, ball.overdue_by,
                                   ball.review_time)
        overdue = nya_ball.is_overdue(state, due, today, item.rfi.data.get("status"))
        if state != "awaiting":
            answered_all.append(rid)
        if overdue:
            days_late[rid] = (today - due).days
        team, bad = _team(values.get(rid))
        if bad:
            unknown_values += 1
        if not team and not bad:
            unassigned.add(rid, state, overdue, False)
            continue
        seen: set[str] = set()
        keys = [pid if (people.get(pid) or {}).get("status", "unknown") != "unknown"
                else _UNKNOWN_KEY for pid in team]
        if bad:
            keys.append(_UNKNOWN_KEY)
        for i, key in enumerate(keys):
            if key in seen:
                continue
            seen.add(key)
            entries.setdefault(key, _Entry()).add(rid, state, overdue, i == 0)
    if unknown_values or _UNKNOWN_KEY in entries:
        log.warning("column tally: %d malformed Person value(s), %d RFI(s) under %s",
                    unknown_values, len((entries.get(_UNKNOWN_KEY) or _Entry()).awaiting),
                    UNKNOWN_PERSON)
    rows = []
    for key, e in entries.items():
        if key == _UNKNOWN_KEY:
            continue
        info = people.get(key) or {}
        rows.append((key, {"label": str(info.get("label") or UNKNOWN_PERSON),
                           "initials": str(info.get("initials") or ""),
                           "status": str(info.get("status") or "active"), **e.out()}))
    rows.sort(key=lambda kr: (*sort_key(kr[1]["awaiting"], kr[1]["label"]), kr[0]))
    people_out = [{"key": f"p{n}", **row} for n, (_, row) in enumerate(rows, 1)]
    late_ids = sorted(days_late, key=lambda r: (-days_late[r], r))
    out = {"people": people_out,
           "unassigned": {"key": "unassigned", "label": UNASSIGNED, **unassigned.out()},
           "answeredWaiting": {"count": len(answered_all), "rfiIds": answered_all},
           "overdue": {"count": len(late_ids), "rfiIds": late_ids,
                       "daysLate": {r: days_late[r] for r in late_ids},
                       "oldestDays": days_late[late_ids[0]] if late_ids else None}}
    if _UNKNOWN_KEY in entries:
        out["unknown"] = {"key": "unknown", "label": UNKNOWN_PERSON,
                          **entries[_UNKNOWN_KEY].out()}
    return out


def sort_key(awaiting: int, label: str) -> tuple:
    """People order shared with the dashboard's "Open RFIs per engineer" rows: most awaiting
    first, then the label casefolded, then the label."""
    return (-awaiting, label.casefold(), label)


def choice_counts(items: list[TallyItem], values: dict[str, object], column: dict) -> dict:
    """The Status part: `{options: [{key, label, retired, count, rfiIds}], noValue: {key,
    label, count, rfiIds}, unknown?: {key, label, count, rfiIds}}` (keys `s<n>` = the n-th
    option of the column, `none`, `unknown`: distinct even when an option is labelled "No
    status"), options in the column's order (a retired option
    only while it holds RFIs). A value matching no option -> "Unknown option" (WARNING);
    never an option id in the answer."""
    options = [o for o in column.get("options") or [] if isinstance(o, dict)]
    by_id: dict[str, list[str]] = {str(o.get("id")): [] for o in options}
    none: list[str] = []
    unknown: list[str] = []
    for item in items:
        rid = _rid(item)
        v = values.get(rid)
        if v is None:
            none.append(rid)
        elif isinstance(v, str) and v in by_id:
            by_id[v].append(rid)
        else:
            unknown.append(rid)
    if unknown:
        log.warning("column tally: %d value(s) of column %s match no option", len(unknown),
                    column.get("id"))
    out_opts = []
    for n, o in enumerate(options, 1):
        ids = by_id[str(o.get("id"))]
        retired = bool(o.get("retired"))
        if retired and not ids:
            continue
        out_opts.append({"key": f"s{n}", "label": str(o.get("label") or ""),
                         "retired": retired, "count": len(ids), "rfiIds": ids})
    out = {"options": out_opts,
           "noValue": {"key": "none", "label": NO_STATUS, "count": len(none), "rfiIds": none}}
    if unknown:
        out["unknown"] = {"key": "unknown", "label": UNKNOWN_OPTION, "count": len(unknown),
                          "rfiIds": unknown}
    return out
