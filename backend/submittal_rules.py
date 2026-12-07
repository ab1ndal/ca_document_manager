"""Pure submittal rules shared by the store, the submittal sync and the views: neutral states,
NYA party matching, "took part" (the sticky mark), "with NYA now", view groups, ignored items,
the Received / Responded by NYA dates and the decision / crawl signatures. No I/O.

Every rule takes plain dicts in the stored shapes (never source dataclasses), so the views and
the store read the same data:

- a party (`submittal_derived.parties`): `{"role": "ball"|"manager"|"reviewer"|"subcontractor"
  |"watcher", "kind": "user"|"company"|"role", "id": <source id>, "name": str|None,
  "revision": int|None, "open": bool}`; reviewer parties also carry `"started": bool` (their
  step has started) and `"status"` (`not_started|in_progress|completed|unknown`).
- a revision (`submittal_derived.revisions`): `{"number": int, "receivedFromSubmitter": ts,
  "steps": [{"number": int, "startedAt": ts, "completedAt": ts, "tasks": [{"party": {"kind",
  "id", "name"}, "status", "startedAt", "respondedAt", "completedAt", ...}]}]}`; a `ts` is an
  ISO-8601 string (as stored JSON) or a datetime.
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable

# Neutral states (definitions, binding); ACC's own words live only in the adapter.
# `superseded`: an earlier revision of a submittal (its table row once a newer revision exists;
# never an item state from the source).
STATES = ("draft", "awaiting_submission", "submitted", "in_review", "reviewed", "closed",
          "void", "unknown", "superseded")
STATE_WORDS: dict[str, str] = {
    "draft": "Draft",
    "awaiting_submission": "Waiting for submission",
    "submitted": "Submitted",
    "in_review": "In review",
    "reviewed": "Reviewed",
    "closed": "Closed",
    "void": "Void",
    "unknown": "Other",
    "superseded": "Superseded",
}
# Open = the states of a live review cycle (group 1 possible); `unknown` is non-terminal but
# never group 1 (it lands in "Open, with others", Review Focus 5).
OPEN_STATES = frozenset({"awaiting_submission", "submitted", "in_review", "reviewed"})
TERMINAL_STATES = frozenset({"closed", "void", "superseded"})
IGNORED_STATES = frozenset({"draft", "void"})
_NOT_WITH_NYA_STATES = frozenset({"closed", "void", "draft"})
# Condition-editor state groups, in display order; every state in exactly one group.
STATE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Open", ("awaiting_submission", "submitted", "in_review", "reviewed")),
    ("Closed", ("closed", "superseded")),
    ("Void", ("void",)),
    ("Draft", ("draft",)),
    ("Other", ("unknown",)),
)
# Stored `submittal_derived.view_group` values (the RFI numbers).
GROUP_WITH_NYA, GROUP_OPEN_OTHER, GROUP_CLOSED = 1, 2, 3
# Parties whose match marks "NYA took part" (watchers and subcontractors never do).
TOOK_PART_ROLES = frozenset({"ball", "manager", "reviewer"})

NyaParties = frozenset[tuple[str, str]]


def matches(party: dict, nya: NyaParties) -> bool:
    """The party is one of NYA's: same kind and same source id."""
    kind, pid = party.get("kind"), party.get("id")
    return bool(kind) and bool(pid) and (kind, pid) in nya


def _started(party: dict) -> bool:
    """A reviewer task counts once its step has started or the task itself moved on."""
    status = party.get("status")
    return bool(party.get("started")) or (status is not None and status != "not_started")


def _counts(party: dict) -> bool:
    role = party.get("role")
    if role not in TOOK_PART_ROLES:
        return False
    return role != "reviewer" or _started(party)


def took_part(parties: Iterable[dict], nya: NyaParties) -> bool:
    """NYA matches a ball / manager / started reviewer party (any revision)."""
    return any(_counts(p) and matches(p, nya) for p in parties)


def with_nya_now(state: str, parties: Iterable[dict], current_revision: int | None,
                 nya: NyaParties) -> bool:
    """State not closed / void / draft and NYA holds the ball now, or has an open reviewer
    task in a started step of the current revision (any revision when it is unknown)."""
    if state in _NOT_WITH_NYA_STATES:
        return False
    for p in parties:
        if not matches(p, nya):
            continue
        role = p.get("role")
        if role == "ball":
            return True
        if (role == "reviewer" and p.get("open") and _started(p)
                and (current_revision is None or p.get("revision") == current_revision)):
            return True
    return False


def is_ignored(state: str, inaccessible: bool) -> bool:
    """Void / draft, or refused by the source (403): stored, but in no group or count."""
    return state in IGNORED_STATES or bool(inaccessible)


def view_group(state: str, with_nya: bool, *, inaccessible: bool) -> int | None:
    """None = ignored; 3 = closed; 1 = an open state with NYA now; 2 = every other one
    (`unknown` included, whoever holds it)."""
    if is_ignored(state, inaccessible):
        return None
    if state in TERMINAL_STATES:
        return GROUP_CLOSED
    return GROUP_WITH_NYA if with_nya and state in OPEN_STATES else GROUP_OPEN_OTHER


# ---------------------------------------------------------------- Received / Responded by NYA

def _ts(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _current(revisions: list[dict], current: int | None) -> dict | None:
    if not revisions:
        return None
    if current is None:
        return max(revisions, key=lambda r: r.get("number") if r.get("number") is not None
                   else -1)
    return next((r for r in revisions if r.get("number") == current), None)


def received_responded(revisions: list[dict], current: int | None, nya: NyaParties, *,
                       manager_received: datetime | None
                       ) -> tuple[datetime | None, datetime | None]:
    """(Received, Responded) by NYA in the current revision (`current` None: the latest one).
    Received = the earliest start of a step holding an NYA task, else `manager_received` (the
    source's received-from-submitter date when NYA is the manager; the caller decides), else
    None. Responded = the earliest response (else completion) of an NYA task at or after
    Received; None without Received."""
    rev = _current(revisions, current)
    steps = [s for s in (rev or {}).get("steps") or []
             if any(matches(t.get("party") or {}, nya) for t in s.get("tasks") or [])]
    starts = [t for t in (_ts(s.get("startedAt")) for s in steps) if t is not None]
    received = min(starts) if starts else manager_received
    if received is None:
        return None, None
    answers = []
    for s in steps:
        for t in s.get("tasks") or []:
            if matches(t.get("party") or {}, nya):
                at = _ts(t.get("respondedAt")) or _ts(t.get("completedAt"))
                if at is not None and at >= received:
                    answers.append(at)
    return received, (min(answers) if answers else None)


# ---------------------------------------------------------------- signatures

def _part(value) -> str:
    if value is None:
        return "-"
    return value.isoformat() if isinstance(value, datetime) else str(value)


def signature_suffix(revision: int | None) -> str:
    """Appended to a submittal decision signature: a new review round makes it stale."""
    return f"|rev:{_part(revision)}"


def detail_sig(revision: int | None, source_updated_at: datetime | None,
               state: str | None) -> str:
    """The item's detail signature (`-` for a None part); the store computes the same string
    in SQL from the same columns."""
    return f"{_part(revision)}|{_part(source_updated_at)}|{_part(state)}"


def files_sig(revision: int | None, source_updated_at: datetime | None,
              *extra: datetime | None) -> str:
    """The item's files signature: revision + update time, plus any extra times the sync adds
    (e.g. the latest task response, when a response does not move the update time)."""
    return "|".join(_part(v) for v in (revision, source_updated_at, *extra))
