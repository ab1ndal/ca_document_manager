"""Pure RFI review-round rules (one table row per review round of a reopened RFI; plan
`docs/superpowers/plans/2026-12-09-rfi-review-rounds.md`, Definitions). No I/O.

- A **round** is one period the RFI was with its reviewers. Round 1 starts with the RFI's first
  opening; a **reopen** (a status move from an answered / closed / rejected status into
  `OPEN_STATUSES`, `is_reopen`) starts the next one. openRev1 <-> openRev2 is the same round;
  the first draft / submitted -> open move is round 1's start, never a reopen.
- The **row key** (`row_key` / `parse_row_key`, the only code that builds or reads it): round 1
  keeps the bare RFI id (decisions, NYA values, cell locks and live events of today's rows keep
  matching without a data change); round n >= 2 is `<rfi id>~<n>`.
- Rounds are stored (`rfi_rounds`, migration 30) only for RFIs with two or more rounds; an RFI
  with one round has no stored rounds and its single row is exactly today's (byte-identical).
- Round numbers are assigned once and never renumber or vanish (`plan_rounds`): a start the log
  reveals between stored rounds is folded into the round it falls in (`round_inserted_late`),
  a stored round the log no longer shows is kept (`round_vanished:<n>`). A round the sync saw
  reopen (`observe_reopen`, source `sync`: started at the row's previous write, the last time it
  was stored non-open) moves to the log's reopen time once the log is read (later, never
  earlier: the sync's stamp is a lower bound).
- Per round: Received by NYA (`derive_values`; round 1 = the RFI's own), the sticky NYA mark
  (never cleared), Responded by NYA and NYA's response (`round_responded` / `round_response`,
  from the stored responses on read). A round NYA took no part in has no mark and so no row.
- Earlier rounds are "Earlier round" rows (`overlay_data`): group 3 "Closed", never "With NYA
  now", the open round's ACC fields blank with a reason (`EARLIER_BLANK_KEYS`).
- Accept / Reject stays per RFI (user decision 2026-12-09): every round row of an RFI reads the
  RFI's one decision (keyed by the bare id), so nothing here keys a decision.
- `ENABLED` is the `RFI_ROUNDS` kill switch (set by the app from settings): off = every view,
  export, dashboard and tally path reads one row per RFI, exactly as before; the sync keeps
  writing rounds.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable, Iterable

from backend.rfi_columns import parse_ts
from backend.rfi_rules import (OPEN_STATUSES, answer_ids, answered_as_reviewer,
                               fallback_involved, round_start, view_group)

SEP = "~"
# the `RFI_ROUNDS` kill switch (backend.settings: default on); the app sets it at startup
# The kill switch (`RFI_ROUNDS`): set by `create_app` from Settings; None (a CLI, a script) =
# read from the environment each time (the CLIs load the env file when they open the store)
ENABLED: bool | None = None
# statuses a move into OPEN_STATUSES from which is a reopen (a new round)
REOPEN_FROM = ("answered", "answeredManager", "answeredRev1", "answeredRev2", "closed",
               "rejected")
SOURCES = ("first", "log", "sync")
# an earlier round's status (data overlay): "Earlier round", in the Closed status group
EARLIER_STATUS = "earlierRound"
EARLIER_STATUS_WORDS = "Earlier round"
# the open round's ACC fields: ACC keeps them only for the current round (blank + reason on an
# earlier round row)
EARLIER_BLANK_KEYS = ("dueDate", "answeredAt", "officialResponse", "assignedTo", "coReviewers",
                      "ballInCourt")
EARLIER_BLANK_REASON = "Earlier round: ACC keeps this only for the current round"
# run warnings
ROUND_INSERTED_LATE = "round_inserted_late"
ROUND_VANISHED = "round_vanished"  # + ":<n>"
_CANONICAL = re.compile(r"[1-9][0-9]*")


def enabled() -> bool:
    """Whether reopened RFIs list one row per review round (`RFI_ROUNDS`, default on)."""
    if ENABLED is not None:
        return bool(ENABLED)
    return (os.environ.get("RFI_ROUNDS") or "1").strip().lower() not in (
        "0", "false", "off", "no")


# ---------------------------------------------------------------- row keys and labels

def row_key(rfi_id: str, round_no: int) -> str:
    """The table row's key: the bare RFI id for round 1, `<rfi id>~<n>` for n >= 2. An id
    containing `~` (never an ACC id) or a round below 1 -> ValueError."""
    rid = str(rfi_id)
    n = int(round_no)
    if not rid or SEP in rid or n < 1:
        raise ValueError("bad round key")
    return rid if n == 1 else f"{rid}{SEP}{n}"


def parse_row_key(key: str) -> tuple[str, int]:
    """`(rfi id, round)`; a bare id -> `(id, 1)`. A key `row_key` never writes ("~1", "~0",
    "~02", "~+2", an empty id, a non-ASCII digit) -> ValueError, so one row has one key."""
    rid, sep, n = str(key).rpartition(SEP)
    if not sep:
        if not rid and not n:
            raise ValueError("bad round key")
        return str(key), 1
    if not rid or SEP in rid or not n.isascii() or not _CANONICAL.fullmatch(n) or n == "1":
        raise ValueError("bad round key")
    return rid, int(n)


def round_label(number: str | None, round_no: int) -> str:
    """How the UI names a round row: "4487.1" (round 1), "4487.1 (reopened)" (round 2),
    "4487.1 (reopened 2)" (round 3), ... never the row key."""
    base = str(number or "").strip()
    n = int(round_no)
    if n <= 1:
        return base
    tail = "(reopened)" if n == 2 else f"(reopened {n - 1})"
    return f"{base} {tail}".strip()


def is_reopen(prev_status, new_status) -> bool:
    """A status move that starts a new round (an answered / closed / rejected RFI opened
    again)."""
    return prev_status in REOPEN_FROM and new_status in OPEN_STATUSES


# ---------------------------------------------------------------- stored rounds

@dataclass(frozen=True)
class RfiRound:
    """One stored round (`rfi_rounds`). `started_at` None only for round 1 (its start is the
    RFI's first opening, never needed). `received_at` / `nya_first_seen_at`: NYA's part in
    that round (None = not part of it: no row)."""
    round_no: int
    started_at: datetime | None
    start_source: str
    received_at: datetime | None = None
    nya_first_seen_at: datetime | None = None
    first_seen_at: datetime | None = None
    # read side only (never written): the RFI's activity log (current format) was stored
    # at/after this round was first seen, so a 'sync' round is as confirmed as it gets
    log_read: bool = field(default=False, compare=False)

    def same_values(self, other: "RfiRound") -> bool:
        return (self.started_at, self.start_source, self.received_at,
                self.nya_first_seen_at) == (other.started_at, other.start_source,
                                            other.received_at, other.nya_first_seen_at)


def current_unconfirmed(rounds: Iterable[RfiRound] | None,
                        log_read_at: datetime | None = None) -> bool:
    """Whether an RFI's current (latest stored) round is only the sync's (`start_source`
    'sync': its start is the row's previous write, not yet confirmed by the activity log).
    Until the log confirms it the round counts as not answered by NYA (it stays in "With NYA
    now", awaiting / overdue, its Responded by NYA blank), so nobody skips an RFI they think
    was already answered.
    Once the RFI's activity log was read after the round was first seen (`log_read`, or
    `log_read_at` at/after its `first_seen_at`) it is never unconfirmed: the sync's start is
    the best known (ACC's log may lag, or our stamp be later than ACC's reopen)."""
    latest = max(rounds or (), key=lambda r: r.round_no, default=None)
    if latest is None or latest.round_no < 2 or latest.start_source != "sync" or latest.log_read:
        return False
    return not (log_read_at is not None and latest.first_seen_at is not None
                and log_read_at >= latest.first_seen_at)


def with_log_read(rounds, log_read_at: datetime | None) -> tuple:
    """`rounds` with `log_read` set from the time the RFI's (current-format) activity log was
    last stored (None: not read / old format)."""
    return tuple(replace(r, log_read=log_read_at is not None and r.first_seen_at is not None
                         and log_read_at >= r.first_seen_at) for r in rounds or ())


def row_answer_unknown(rfi) -> bool:
    """A table row (`StoredRfi`) whose NYA answer can't count yet: its round row's
    `RoundView.answer_unknown`, or the plain row of an RFI whose current round is unconfirmed
    (no round marked yet, so `listed_rounds` lists none); `RFI_ROUNDS` on only."""
    rv = getattr(rfi, "round_view", None)
    if rv is not None:
        return rv.answer_unknown
    rounds = getattr(rfi, "rounds", None)
    return bool(rounds) and enabled() and current_unconfirmed(rounds)


def regroup_plan(rounds: Iterable[RfiRound] | None, data: dict, status: str | None,
                 received: datetime | None, open_round_at: datetime | None, *,
                 involved: Callable[[dict], bool] | None, user_id: str | None,
                 answerers) -> tuple[int, datetime | None] | None:
    """`Store.regroup_after_rounds` for one stored RFI: (view group, open_round_at) after its
    rounds were planned, or None (fewer than two stored rounds: nothing to do). A current round
    the log confirmed (`log`) sets `open_round_at` to its start (the sync's stamp is earlier
    than ACC's real reopen); the group is today's rule (`view_group` + #53
    `answered_as_reviewer` from `round_start`) except that a current round only the sync saw
    counts as not answered (`current_unconfirmed`). `involved(data)`: the received rule on
    current data (None: the fallback, assigned to `user_id`; a rule that raises counts as
    not involved)."""
    rounds = sorted(rounds or (), key=lambda r: r.round_no)
    if not rounds or rounds[-1].round_no < 2:
        return None
    latest = rounds[-1]
    orr = open_round_at
    if latest.start_source == "log" and latest.started_at is not None:
        orr = latest.started_at
    try:
        inv = (bool(involved(data)) if involved is not None
               else fallback_involved(data, user_id))
    except Exception:  # noqa: BLE001 - as the rounds pass: a broken rule is not involved
        inv = False
    since = None if current_unconfirmed(rounds) else round_start(received, orr)
    return view_group(status, inv, inv and answered_as_reviewer(data, answerers, since)), orr


def _ts(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return parse_ts(value)
    except (TypeError, ValueError):
        return None


def round_from_json(item) -> RfiRound | None:
    """A stored round read back as JSON (`[round_no, started, source, received, mark,
    first_seen]`, the store's aggregate); anything else -> None."""
    if not isinstance(item, (list, tuple)) or len(item) < 6:
        return None
    try:
        n = int(item[0])
    except (TypeError, ValueError):
        return None
    return RfiRound(n, _ts(item[1]), str(item[2] or "log"), _ts(item[3]), _ts(item[4]),
                    _ts(item[5]), log_read=bool(item[6]) if len(item) > 6 else False)


def rounds_from_json(items) -> tuple[RfiRound, ...]:
    out = [r for r in (round_from_json(i) for i in items or ()) if r is not None]
    return tuple(sorted(out, key=lambda r: r.round_no))


def _status_code(value):
    return value.get("name") if isinstance(value, dict) else value


def reopen_starts(entries) -> list[datetime]:
    """The `published` times (sorted, distinct) of the log's reopen entries: a `status`
    difference from REOPEN_FROM into OPEN_STATUSES. Entries without a readable `published`
    are skipped."""
    found: set[datetime] = set()
    for e in entries or []:
        if not isinstance(e, dict) or not isinstance(e.get("differences"), list):
            continue
        at = _ts(e.get("published"))
        if at is None:
            continue
        for d in e["differences"]:
            if (isinstance(d, dict) and d.get("propertyName") == "status"
                    and is_reopen(_status_code(d.get("oldValue")),
                                  _status_code(d.get("newValue")))):
                found.add(at)
    return sorted(found)


def observe_reopen(stored: Iterable[RfiRound], start: datetime | None,
                   first_seen: datetime | None = None) -> list[RfiRound]:
    """The rounds after the sync saw a reopen whose round started after `start` (the row's
    previous write): `stored` plus a new round (source `sync`), with round 1 first when none is
    stored. A start not after the latest known start adds nothing (already counted)."""
    rounds = sorted(stored, key=lambda r: r.round_no)
    if start is None:
        return rounds
    if not rounds:
        rounds = [RfiRound(1, None, "first", first_seen_at=first_seen)]
    latest = max((r.started_at for r in rounds if r.started_at is not None), default=None)
    if latest is not None and start <= latest:
        return rounds
    return [*rounds, RfiRound(rounds[-1].round_no + 1, start, "sync", first_seen_at=first_seen)]


@dataclass
class RoundPlan:
    """`plan_rounds`' answer: every round (stored ones first, never renumbered), how many were
    added / moved, and the run warnings."""
    rounds: list[RfiRound]
    added: int = 0
    moved: int = 0
    warnings: list[str] | None = None


def plan_rounds(stored: Iterable[RfiRound], log_starts: list[datetime] | None, *,
                first_seen: datetime | None = None, renumber: bool = False) -> RoundPlan:
    """Stored rounds + the log's reopen starts (None = the log is not read / not current:
    the stored rounds stay as they are). Never renumbers or drops a stored round:
    - no stored rounds: round 1 + one round per reopen (none when the log has no reopen);
    - a `sync` round takes the earliest unused log start at/after its own start (and before the
      next stored round's), source `log` (moved);
    - a `log` round keeps its start when the log still has it, else `round_vanished:<n>`;
    - a log start after every stored start is the next round; one between stored rounds that
      no round took is folded into the round it falls in (`round_inserted_late`).
    `renumber` (the caller checked no later round holds NYA values): while every later stored
    round is still only the sync's (`sync`), the rounds are numbered from the log instead, so a
    reopen the sync saw before the log was read never folds an earlier reopen for good; a sync
    round after the log's last reopen is kept as the next round."""
    rounds = sorted(stored, key=lambda r: r.round_no)
    warnings: list[str] = []
    if log_starts is None:
        return RoundPlan(rounds, 0, 0, warnings)
    starts = sorted(set(log_starts))
    later = [r for r in rounds if r.round_no > 1]
    if (renumber and starts and later and all(r.start_source == "sync" for r in later)
            and any(s < later[0].started_at for s in starts if later[0].started_at)):
        fresh = plan_rounds([], starts, first_seen=first_seen).rounds
        first = rounds[0] if rounds[0].round_no == 1 else fresh[0]
        out = [first, *fresh[1:]]
        for r in later:  # a sync reopen after the log's last one: the next round
            if r.started_at is not None and r.started_at > out[-1].started_at:
                out.append(replace(r, round_no=out[-1].round_no + 1))
        old = {r.round_no: r for r in rounds}
        added = sum(1 for r in out if r.round_no not in old)
        moved = sum(1 for r in out if r.round_no in old and r != old[r.round_no])
        return RoundPlan(out, added, moved, warnings)
    if not rounds:
        if not starts:
            return RoundPlan([], 0, 0, warnings)
        out = [RfiRound(1, None, "first", first_seen_at=first_seen)]
        out += [RfiRound(i + 2, s, "log", first_seen_at=first_seen)
                for i, s in enumerate(starts)]
        return RoundPlan(out, len(out), 0, warnings)
    used: set[datetime] = set()
    moved = 0
    out: list[RfiRound] = []
    for i, r in enumerate(rounds):
        if r.round_no == 1 or r.started_at is None:
            out.append(r)
            continue
        nxt = next((x.started_at for x in rounds[i + 1:] if x.started_at is not None), None)
        if r.start_source == "sync":
            match = next((s for s in starts if s not in used and s >= r.started_at
                          and (nxt is None or s < nxt)), None)
            if match is None:  # our stamp after ACC's reopen (clock / index lag): the
                # nearest unused reopen of the window (after the previous round's start)
                prev = next((x.started_at for x in reversed(out) if x.started_at is not None),
                            None)
                match = max((s for s in starts if s not in used and s <= r.started_at
                             and (prev is None or s > prev)), default=None)
            if match is not None:
                used.add(match)
                moved += match != r.started_at or r.start_source != "log"
                out.append(replace(r, started_at=match, start_source="log"))
            else:
                out.append(r)
            continue
        if r.started_at in starts and r.started_at not in used:
            used.add(r.started_at)
        else:
            warnings.append(f"{ROUND_VANISHED}:{r.round_no}")
        out.append(r)
    latest = max((r.started_at for r in out if r.started_at is not None), default=None)
    added = 0
    for s in starts:
        if s in used:
            continue
        if latest is None or s > latest:
            out.append(RfiRound(out[-1].round_no + 1, s, "log", first_seen_at=first_seen))
            latest = s
            added += 1
        else:
            warnings.append(ROUND_INSERTED_LATE)
    return RoundPlan(out, added, moved, sorted(set(warnings)) if warnings else warnings)


# ---------------------------------------------------------------- windows and values

def round_end(rounds: list[RfiRound], i: int) -> datetime | None:
    """Round `rounds[i]`'s end: the next round's start; None for the current round."""
    for r in rounds[i + 1:]:
        if r.started_at is not None:
            return r.started_at
    return None


def _in(at: datetime | None, start: datetime | None, end: datetime | None) -> bool:
    return at is not None and (start is None or at >= start) and (end is None or at < end)


def round_from_iso(value) -> datetime | None:
    """An ISO time of `summary` back as a datetime (None stays None)."""
    return _ts(value) if value else None


def in_window(value, start: datetime | None, end: datetime | None) -> bool:
    """Whether an ACC timestamp (ISO text or datetime) falls in the round window
    `[start, end)`; an unreadable time never does."""
    return _in(_ts(value), start, end)


def window_entries(entries, start: datetime | None, end: datetime | None) -> list[dict]:
    """The log entries published in `[start, end)` (no start = from the beginning)."""
    return [e for e in entries or [] if isinstance(e, dict)
            and _in(_ts(e.get("published")), start, end)]


def responses_in(data: dict, accounts, start: datetime | None, end: datetime | None
                 ) -> list[dict]:
    """Responses by any of `accounts` (NYA's ACC accounts) created in `[start, end)`, oldest
    first."""
    ids = {a for a in accounts or () if a}
    if not ids:
        return []
    out = [r for r in (data or {}).get("responses") or []
           if isinstance(r, dict) and r.get("createdBy") in ids
           and _in(_ts(r.get("createdAt")), start, end)]
    return sorted(out, key=lambda r: _ts(r.get("createdAt")))


def derive_values(rounds: list[RfiRound], *, data: dict, log: list | None,
                  received_rule: Callable[[list], datetime | None] | None,
                  involved_now: bool, accounts, rfi_received: datetime | None,
                  rfi_mark: datetime | None, now: datetime,
                  keep_first: bool = False) -> list[RfiRound]:
    """Received by NYA and the sticky NYA mark of every round (`rounds` in order):
    - round 1: Received = the RFI's own (`rfi_received`, today's value); marked when NYA took
      part before round 2: the received rule on the window's log entries, a NYA response in it,
      or the RFI's received date / mark before round 2's start; also whenever `keep_first`
      (the bare-id row already holds NYA values or a decision: it stays listed so they are
      never hidden, even when NYA joined only after the reopen);
    - round n >= 2: Received = the earliest entry of its window where the received rule holds
      (`received_rule` over the window's entries; the reopen entry's own snapshot counts), else
      the round start when NYA is involved now (current round only) or wrote a response in it;
      marked from that time;
    - a stored mark is never cleared or moved later (the earlier of stored and found)."""
    out: list[RfiRound] = []
    if not rounds:
        return out
    last = len(rounds) - 1
    for i, r in enumerate(rounds):
        start = r.started_at if r.round_no > 1 else None
        end = round_end(rounds, i)
        found: datetime | None = None
        entries = window_entries(log, start, end) if log is not None else None
        if entries and received_rule is not None:
            found = received_rule(entries)
        replied = responses_in(data, accounts, start, end)
        if r.round_no == 1:
            received = rfi_received
            # the earliest sign NYA took part before round 2 (history, a response, the RFI's
            # own received date or mark)
            seen = [t for t in (found, _ts(replied[0].get("createdAt")) if replied else None,
                                rfi_received, rfi_mark) if _in(t, None, end)]
            mark = min(seen) if seen else None
            if mark is None and i == last and involved_now:
                mark = rfi_mark or now
            if mark is None and keep_first:
                mark = rfi_mark or rfi_received or now
        else:
            received = found
            if received is None and ((i == last and involved_now) or replied):
                received = r.started_at
            mark = received
        if r.nya_first_seen_at is not None and (mark is None or r.nya_first_seen_at < mark):
            mark = r.nya_first_seen_at
        if r.round_no > 1 and received is None and r.received_at is not None:
            received = r.received_at  # never lost once found
        out.append(replace(r, received_at=received, nya_first_seen_at=mark))
    return out


def round_responded(data: dict, received: datetime | None, end: datetime | None,
                    user_id: str | None) -> datetime | None:
    """NYA's (`user_id`) first response created at/after the round's `received` and before its
    `end`; None without a received date or a response."""
    if received is None or not user_id:
        return None
    got = responses_in(data, tuple(answer_ids(user_id)), received, end)
    return _ts(got[0].get("createdAt")) if got else None


def round_responses(data: dict, user_id: str | None, start: datetime | None,
                    end: datetime | None) -> list[dict]:
    """NYA's (`user_id`) responses created in the round window, oldest first."""
    return responses_in(data, tuple(answer_ids(user_id)), start, end) if user_id else []


# ---------------------------------------------------------------- the view rows

@dataclass(frozen=True)
class RoundView:
    """One listed round row of a multi-round RFI: its number, how many rounds the RFI has, the
    window, NYA's Received date of the round (None for round 1: the RFI's own, read as today),
    whether it is the current round, and its row key."""
    round_no: int
    count: int
    start: datetime | None
    end: datetime | None
    received: datetime | None
    is_current: bool
    key: str
    mark: datetime | None = None  # the round's own NYA mark
    # False for a round only the sync saw (`start_source` 'sync', not confirmed by the log):
    # the current one counts as not answered (`answer_unknown`)
    confirmed: bool = True
    # the RFI's stored data (an earlier row's `data` is `overlay_data`): the label rules,
    # decision signature and responses read it, so every round row places alike
    rfi_data: Any = field(default=None, compare=False, repr=False)

    @property
    def answer_unknown(self) -> bool:
        """The current round, not confirmed by the activity log yet (`current_unconfirmed`):
        no NYA response counts in it (Responded by NYA blank, the dashboard's not answered)."""
        return self.is_current and not self.confirmed


def listed_rounds(rfi_id: str, rounds: Iterable[RfiRound]) -> list[RoundView]:
    """The round rows an RFI with stored rounds lists, in round order: every round with its own
    NYA mark (none for a round NYA took no part in). Fewer than two stored rounds: [] (the RFI's
    one row is today's)."""
    rounds = sorted(rounds, key=lambda r: r.round_no)
    if len(rounds) < 2:
        return []
    count = rounds[-1].round_no
    out = []
    for i, r in enumerate(rounds):
        if r.nya_first_seen_at is None:
            continue
        out.append(RoundView(r.round_no, count, r.started_at if r.round_no > 1 else None,
                             round_end(rounds, i),
                             (r.received_at or r.started_at) if r.round_no > 1 else None,
                             i == len(rounds) - 1, row_key(rfi_id, r.round_no),
                             r.nya_first_seen_at, confirmed=r.start_source != "sync" or r.log_read))
    return out


def overlay_data(data: dict) -> dict:
    """An earlier round's data: status "Earlier round", the open round's ACC fields blank;
    everything else (title, question, type, custom attributes, location, ...) as stored (ACC
    keeps no per-round history of them)."""
    out = dict(data or {})
    out["status"] = EARLIER_STATUS
    for key in EARLIER_BLANK_KEYS:
        if key in out:
            out[key] = [] if isinstance(out[key], list) else None
    return out


def blank_reasons(data: dict) -> dict[str, str]:
    """`_blank` of an earlier round row: each blanked key the RFI has -> the reason."""
    return {k: EARLIER_BLANK_REASON for k in EARLIER_BLANK_KEYS if k in (data or {})}


def summary(rounds: Iterable[RfiRound], number: str | None) -> list[dict[str, Any]]:
    """The detail panel's rounds (every stored round, listed or not): `{round, label,
    startedAt, endsAt, receivedByNyaAt, nyaPart, isCurrent}` (ISO times; no ids)."""
    rounds = sorted(rounds, key=lambda r: r.round_no)
    out = []
    for i, r in enumerate(rounds):
        end = round_end(rounds, i)
        out.append({"round": r.round_no, "label": round_label(number, r.round_no),
                    "startedAt": r.started_at.isoformat() if r.started_at else None,
                    "endsAt": end.isoformat() if end else None,
                    "receivedByNyaAt": (r.received_at.isoformat() if r.received_at else None),
                    "nyaPart": r.nya_first_seen_at is not None,
                    "isCurrent": i == len(rounds) - 1})
    return out


def check_plans(plans: dict) -> None:
    """A store write's input (`upsert_rfi_rounds`): every RFI id and round makes a key
    (`row_key`), every source is known and a later round has its start; else ValueError
    (nothing written)."""
    for rid, rounds in plans.items():
        for r in rounds:
            row_key(rid, r.round_no)
            if r.start_source not in SOURCES:
                raise ValueError("bad round source")
            if r.round_no > 1 and r.started_at is None:
                raise ValueError("a later round needs its start")
