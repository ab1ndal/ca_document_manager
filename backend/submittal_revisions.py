"""Pure per-revision submittal rules (one table row per (submittal, revision number); plan
`docs/superpowers/plans/2026-12-06-submittals-per-revision.md`, Definitions). No I/O.

- The row key (`row_key` / `parse_row_key`) is a table row's identity wherever the view path,
  decisions, internal values, cell locks and live events key on an "item id". Only these two
  functions build or read it.
- `current_revision`: the source's current revision (stored revision rows never count).
- `revision_numbers`: the revision rows an item has (current, stored revisions, stored rows;
  a stored row the source withdrew is "vanished": kept, never current, warned).
- `parties_in` / `took_part_in` / `revision_seen_by`: NYA's part in one revision (ball: the
  current revision only; manager: that revision's manager, else the record's for the current
  one; a started reviewer task of that revision) and the `nya_seen_by` keys of exactly those
  parties.
- `revision_group` / `row_ignored`: void / inaccessible blank every row; a draft item state
  blanks the current row only; an earlier (superseded or vanished) row is "Closed".
- `revision_dates`: Received / Responded by NYA in that revision.
- `derive_revisions`: every row of one item, planned with `store.plan_submittal_derivation`
  (the store still only adds marks / keys and clears them by compare-and-set).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from backend import submittal_parties, submittal_rules
from backend.submittal_rules import NyaParties

SEP = "~"
REVIEW_DAYS_KEY = "review_business_days:submittal"
REVIEW_DAYS_DEFAULT = 21
REVIEW_DAYS_MIN, REVIEW_DAYS_MAX = 1, 90
# run warnings
REVISION_MISSING = "revision_missing"
REVISION_AHEAD = "revision_ahead"
REVISION_VANISHED = "revision_vanished"   # + ":<n>"
_CANONICAL_REV = re.compile(r"0|[1-9][0-9]*")


def row_key(sid: str, revision: int) -> str:
    """The table row's key: `<submittal id>~<revision>`."""
    return f"{sid}{SEP}{int(revision)}"


def parse_row_key(key: str) -> tuple[str, int | None]:
    """`(submittal id, revision)`; a bare id (no `~`) -> `(id, None)`; a malformed key
    (empty id, a non-numeric revision, or one `row_key` never writes: "~02", "~+2", a
    non-ASCII digit) -> ValueError, so one row has exactly one key everywhere."""
    sid, sep, rev = str(key).rpartition(SEP)
    if not sep:
        return str(key), None
    if not sid or not _CANONICAL_REV.fullmatch(rev):
        raise ValueError("bad row key")
    return sid, int(rev)


def submittal_revision_label(number: str | None, revision: int) -> str:
    """How the UI names a revision row: "03 30 00-12 rev 2" (never the key)."""
    return f"{number or 'No number'} rev {int(revision)}"


def review_days(value) -> int:
    """The NYA review time setting (`REVIEW_DAYS_KEY`): an int 1..90, else the default."""
    if isinstance(value, bool) or not isinstance(value, int):
        return REVIEW_DAYS_DEFAULT
    if not REVIEW_DAYS_MIN <= value <= REVIEW_DAYS_MAX:
        return REVIEW_DAYS_DEFAULT
    return value


def _numbers(revisions_stored) -> list[int]:
    out = []
    for rev in revisions_stored or ():
        n = rev.get("number") if isinstance(rev, dict) else None
        if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
            out.append(n)
    return out


def current_revision(item_revision, revisions_stored) -> tuple[int, list[str]]:
    """`cur = max(item revision or 0, stored revision numbers)` and the run warnings
    (`revision_missing`: the source gave none; `revision_ahead`: a stored revision above the
    listed one)."""
    warnings: list[str] = []
    base = item_revision if isinstance(item_revision, int) and item_revision >= 0 else None
    if base is None:
        warnings.append(REVISION_MISSING)
    nums = _numbers(revisions_stored)
    top = max(nums, default=0)
    cur = max(base or 0, top)
    if base is not None and top > base:
        warnings.append(REVISION_AHEAD)
    return cur, warnings


def revision_numbers(cur: int, revisions_stored, stored_rows: Iterable[int], *,
                     has_detail: bool) -> tuple[list[int], list[str]]:
    """The item's revision rows (ascending) and `revision_vanished:<n>` warnings: a stored row
    above `cur`, or missing from a read detail's non-empty `revisions`. A stored row below
    `cur` on an unread item is a plain superseded row (no warning)."""
    listed = set(_numbers(revisions_stored))
    stored = {int(n) for n in stored_rows}
    warnings = []
    read = bool(has_detail) and bool(listed)
    for n in sorted(stored):
        if n == cur:
            continue
        if n > cur or (read and n not in listed):
            warnings.append(f"{REVISION_VANISHED}:{n}")
    return sorted({cur} | listed | stored), warnings


def row_ignored(state: str, inaccessible: bool, is_current: bool) -> bool:
    """Void or inaccessible -> every row; a draft item state -> the current row only."""
    return (bool(inaccessible) or state == "void"
            or (is_current and state in submittal_rules.IGNORED_STATES))


def item_hidden(state: str, inaccessible: bool, earlier_marked: bool) -> bool:
    """The item is out of the crawls, coverage notices and Find: void or inaccessible, or a
    draft state with no earlier (not current) revision row NYA took part in (such a row
    stays listed in "Closed" and needs its detail, files and Find)."""
    if bool(inaccessible) or state == "void":
        return True
    return state in submittal_rules.IGNORED_STATES and not earlier_marked


def _revision(revisions_stored, r: int) -> dict | None:
    return next((rev for rev in revisions_stored or ()
                 if isinstance(rev, dict) and rev.get("number") == r), None)


def parties_in(r: int, cur: int, parties: Iterable[dict], revisions_stored,
               record_data: dict | None, nya: NyaParties) -> list[dict]:
    """The party dicts (stored shape) that make revision `r` one NYA took part in."""
    out: list[dict] = []
    parties = list(parties or ())
    current = r == cur
    if current:
        out += [dict(p) for p in parties
                if p.get("role") == "ball" and submittal_rules.matches(p, nya)]
    rev = _revision(revisions_stored, r)
    manager = (rev or {}).get("manager")
    if manager:
        if submittal_rules.matches(manager, nya):
            out.append({"role": "manager", "kind": manager.get("kind"), "id": manager.get("id"),
                        "name": manager.get("name"), "revision": r, "open": current})
    elif current:
        listed = [dict(p) for p in parties if p.get("role") == "manager"]
        if not listed:
            m = (record_data or {}).get("manager")
            if isinstance(m, dict) and m.get("id"):
                listed = [{"role": "manager", "kind": m.get("kind"), "id": m.get("id"),
                           "name": m.get("name"), "revision": r, "open": True}]
        out += [p for p in listed if submittal_rules.matches(p, nya)]
    for p in parties:
        if p.get("role") != "reviewer" or not submittal_rules.matches(p, nya):
            continue
        prev = p.get("revision")
        if (prev == r or (prev is None and current)) and submittal_rules._started(p):
            out.append(dict(p))
    return out


def took_part_in(r: int, cur: int, parties, revisions_stored, record_data,
                 nya: NyaParties) -> bool:
    return bool(parties_in(r, cur, parties, revisions_stored, record_data, nya))


def revision_seen_by(r_parties: Iterable[dict], account: NyaParties,
                     setup: NyaParties) -> list[str]:
    """`nya_seen_by` keys of one revision's parties (`parties_in`), tagged as today."""
    return submittal_parties.seen_by_keys(r_parties, account, setup, lambda p: True)


def revision_group(r: int, cur: int, state: str, parties, nya: NyaParties, *,
                   inaccessible: bool) -> int | None:
    """None = ignored row; an earlier row = Closed; the current row = today's group."""
    current = r == cur
    if row_ignored(state, inaccessible, current):
        return None
    if not current:
        return submittal_rules.GROUP_CLOSED
    with_nya = submittal_rules.with_nya_now(state, parties, cur, nya)
    return submittal_rules.view_group(state, with_nya, inaccessible=inaccessible)


def _manager_received(r: int, cur: int, revisions_stored, record_data: dict | None,
                      nya: NyaParties) -> datetime | None:
    """Revision r's received-from-submitter time when NYA is its manager (no stored revision
    r: the record's, for the current revision only)."""
    rev = _revision(revisions_stored, r)
    rec = record_data or {}
    if rev is None:
        if r != cur:
            return None
        manager, when = rec.get("manager"), rec.get("receivedFromSubmitter")
    else:
        manager = rev.get("manager") or (rec.get("manager") if r == cur else None)
        when = rev.get("receivedFromSubmitter") or (
            rec.get("receivedFromSubmitter") if r == cur else None)
    if not manager or not submittal_rules.matches(manager, nya) or not when:
        return None
    return submittal_rules._ts(when)


def revision_dates(r: int, revisions_stored, record_data: dict | None, cur: int,
                   nya: NyaParties) -> tuple[datetime | None, datetime | None]:
    """(Received, Responded) by NYA in revision r."""
    return submittal_rules.received_responded(
        list(revisions_stored or []), r, nya,
        manager_received=_manager_received(r, cur, revisions_stored, record_data, nya))


@dataclass(frozen=True)
class RevisionDerivation:
    """One revision row as a writer plans it. The store COALESCEs the mark with the stored
    one and unions `seen_by` with the stored keys; it clears the mark and replaces the keys
    only when `unmark` and the stored keys still equal `expected_seen_by` (compare-and-set)."""
    revision: int
    is_current: bool
    took_part: bool
    nya_first_seen_at: datetime | None
    seen_by: list[str]
    unmark: bool
    expected_seen_by: list[str] | None
    view_group: int | None
    received_at: datetime | None
    responded_at: datetime | None


@dataclass(frozen=True)
class _Plan:
    """The fields `store.plan_submittal_derivation` reads."""
    took_part: bool
    seen_by: list[str]
    unmark: bool


def derive_revisions(*, state: str, item_revision, parties, revisions_stored,
                     record_data: dict | None, stored_rows: dict[int, dict], ctx,
                     inaccessible: bool, has_detail: bool, now: datetime,
                     removed_setup_keys: Iterable[str] = frozenset()
                     ) -> tuple[list[RevisionDerivation], list[str]]:
    """Every revision row of one item and the run warnings. `ctx`: `nya`, `account`, `setup`
    (a `sync_submittals.NyaContext`). `stored_rows`: `{revision: {"nya_first_seen_at",
    "nya_seen_by", "received_at", "responded_at", ...}}` (`Store.submittal_revision_marks`);
    it only plans."""
    from backend.store import plan_submittal_derivation

    removed = frozenset(removed_setup_keys or ())
    parties = list(parties or ())
    cur, warnings = current_revision(item_revision, revisions_stored)
    nums, vanished = revision_numbers(cur, revisions_stored, (stored_rows or {}).keys(),
                                      has_detail=has_detail)
    warnings += vanished
    out = []
    for r in nums:
        stored = (stored_rows or {}).get(r) or {}
        mark = stored.get("nya_first_seen_at")
        stored_keys = sorted(set(stored.get("nya_seen_by") or ()))
        r_parties = parties_in(r, cur, parties, revisions_stored, record_data, ctx.nya)
        took = bool(r_parties)
        keys = revision_seen_by(r_parties, ctx.account, ctx.setup)
        unmark = (mark is not None and not took and bool(stored_keys)
                  and set(stored_keys) <= removed)
        new_mark, _src, _acc, _obs, seen_by = plan_submittal_derivation(
            _Plan(took, keys, unmark), now, None, mark, None, None, None, stored_keys)
        received = responded = None
        if (took or mark is not None) and not unmark:
            if r != cur and _revision(revisions_stored, r) is None and stored:
                # an earlier row whose revision the detail has not given yet (a bump before
                # the first detail read): its dates came from the record while it was
                # current; nothing here knows better, so the stored ones are kept
                received, responded = stored.get("received_at"), stored.get("responded_at")
            else:
                received, responded = revision_dates(r, revisions_stored, record_data, cur,
                                                     ctx.nya)
        out.append(RevisionDerivation(
            revision=r, is_current=r == cur, took_part=took, nya_first_seen_at=new_mark,
            seen_by=list(seen_by or []), unmark=unmark,
            expected_seen_by=stored_keys if unmark else None,
            view_group=revision_group(r, cur, state, parties, ctx.nya,
                                      inaccessible=inaccessible),
            received_at=received, responded_at=responded))
    return out, warnings


def mark_changes(before: dict[tuple[str, int], bool],
                 after: dict[tuple[str, int], bool]) -> tuple[int, int]:
    """(revision rows newly marked, revision rows unmarked) between two reads of the rows'
    marks (`(item id, revision) -> marked`; a row missing before counts as unmarked)."""
    marked = sum(1 for k, m in after.items() if m and not before.get(k, False))
    unmarked = sum(1 for k, m in before.items() if m and not after.get(k, False))
    return marked, unmarked
