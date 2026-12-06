"""Pure RFI rules shared by the stores, the sync and the views: status sets, view groups
(`view_group`, `enters_with_nya`, `is_ignored`), the detail-stale rule, the fallback
received/scope rules (an unusable rule) and RFI-number matching. No I/O; `backend.store` re-exports every name."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterable

from backend.rfi_columns import extract_columns

if TYPE_CHECKING:
    from backend.store import StoredRfi

OPEN_STATUSES = ("open", "openRev1", "openRev2")
# Closed RFIs in the views: statuses that end an RFI (group 3), and the known codes that do
# not (the seed of the sync's narrow search filter). Unknown codes count as non-terminal:
# test with `not is_terminal(...)`, never with membership in NON_TERMINAL_STATUSES.
TERMINAL_STATUSES = ("closed", "void", "rejected")
NON_TERMINAL_STATUSES = ("draft", "submitted", "open", "openRev1", "openRev2", "answered",
                         "answeredManager", "answeredRev1", "answeredRev2")
# Ignored RFIs (closed-RFIs spec, Revision 2): draft/void ones and those ACC refuses as not visible
# to NYA's account (`history_inaccessible_at`, private). Kept stored (void stays terminal for
# the detail queue / sync), but excluded from views and coverage (`StoredRfi.ignored`).
# Private rows are still retried by id.
IGNORED_STATUSES = ("void", "draft")
# Condition-editor status groups (piece 4 wording), in display order. Every ACC status code the app
# knows (acc.fields.STATUS_OPTIONS) is in exactly one group; a code outside them is shown under
# "Other" by the schema route, never dropped.
STATUS_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Open", OPEN_STATUSES),
    ("Answered", ("answered", "answeredManager", "answeredRev1", "answeredRev2")),
    ("Closed", ("closed",)),
    ("Void", ("void",)),
    ("Draft", ("draft",)),
    ("Submitted", ("submitted",)),
    ("Rejected", ("rejected",)),
)
# Stored `rfi_derived.view_group` per group key; "all" = groups 1 + 2 + 3.
GROUP_WITH_NYA, GROUP_OPEN_OTHER, GROUP_CLOSED = 1, 2, 3
VIEW_GROUPS = {"with_nya": GROUP_WITH_NYA, "open_other": GROUP_OPEN_OTHER,
               "closed": GROUP_CLOSED}
GROUP_KEYS = ("with_nya", "open_other", "closed", "all")


def is_candidate(columns: dict, deleted: bool, user_id: str | None) -> bool:
    """Open, non-deleted, and assigned to the connected ACC identity."""
    return (
        user_id is not None
        and not deleted
        and columns.get("status") in OPEN_STATUSES
        and user_id in (columns.get("assigned_ids") or [])
    )


def is_terminal(status) -> bool:
    return status in TERMINAL_STATUSES


def is_ignored(status, history_inaccessible_at=None) -> bool:
    """Void/draft (IGNORED_STATUSES) or refused by ACC as not visible (marked inaccessible)."""
    return status in IGNORED_STATUSES or history_inaccessible_at is not None


def view_group(status: str | None, involved_now: bool) -> int:
    """3 = terminal; 1 = open (OPEN_STATUSES) and NYA involved now; 2 = everything else
    (answered/draft/submitted/unknown codes whatever the assignee, open rows not with NYA)."""
    if is_terminal(status):
        return GROUP_CLOSED
    return GROUP_WITH_NYA if status in OPEN_STATUSES and involved_now else GROUP_OPEN_OTHER


def enters_with_nya(group: int, *, is_new: bool, prev_group: int | None,
                    prev_deleted: bool) -> bool:
    """Conditions mode: stamp `became_candidate_at` now? A written row entering group 1 -
    inserted into it, or updated into it from another group or from deleted."""
    return group == GROUP_WITH_NYA and (is_new or prev_group != GROUP_WITH_NYA or prev_deleted)


def detail_stale_after(*, detail: bool, is_new: bool, prev_status: str | None,
                       new_status: str | None, prev_stale: bool) -> bool:
    """`detail_stale` of a written row: a detail read (or a new row) clears it; a search row
    that flips the status across terminal / non-terminal sets it; otherwise it is kept."""
    if detail or is_new:
        return False
    return True if is_terminal(prev_status) != is_terminal(new_status) else bool(prev_stale)


def fallback_involved(data: dict, user_id: str | None) -> bool:
    """The fallback received rule on current data (the project's rule can't be used):
    assigned to the connected ACC user (any status)."""
    return user_id is not None and user_id in (extract_columns(data).get("assigned_ids") or [])


def fallback_in_scope(data: dict, user_id: str | None) -> bool:
    """The fallback scope rule on a (merged) RFI (the project's scope can't be used): open
    and assigned to the connected ACC user (`is_candidate`)."""
    return is_candidate(extract_columns(data), False, user_id)


# ---------------------------------------------------------------- find an RFI by its number

FIND_LIMIT = 10
FIND_CANDIDATES = 50  # rows a store reads for `rank_number_matches` (exact/suffix ones first)
RFI_NUMBER_MAX = 40
_RFI_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/-]*")
_LEADING_ZEROS = re.compile(r"^0+([0-9])")  # SQL mirror in PostgresStore.find_rfis_by_number
NUMBER_MATCH_KINDS = ("exact", "suffix", "prefix")


def check_rfi_number(text) -> str:
    """A typed RFI number -> the text to look up (trimmed, one leading '#' dropped). Empty,
    longer than RFI_NUMBER_MAX or with characters other than letters, digits, space and
    `._/-` (after a letter or digit) -> ValueError."""
    value = str(text or "").strip()
    if value.startswith("#"):
        value = value[1:].strip()
    if not value or len(value) > RFI_NUMBER_MAX or not _RFI_NUMBER.fullmatch(value):
        raise ValueError("bad_number")
    return value


def number_text(value) -> str:
    return str(value or "").strip(" ").lower()  # SQL: lower(btrim(...))


def number_key(value) -> str:
    """An RFI number without case and without leading zeros before a digit
    ("02027.1" -> "2027.1", "000" -> "0")."""
    return _LEADING_ZEROS.sub(r"\1", number_text(value))


def number_match(identifier, text) -> str | None:
    """How a stored `customIdentifier` matches a typed number: "exact" (same text, or the same
    number with other leading zeros: "2027" -> "02027"), "suffix" (the number with a suffix:
    "2027" -> "02027.1"), "prefix" (starts with it: "0202" -> "02021") or None. A zero-led text
    shorter than the stored number ("0202" vs "00202") is the start of a number, not RFI 202."""
    lit, q = number_text(identifier), number_text(text)
    if not lit or not q:
        return None
    if lit == q:
        return "exact"
    key, qkey = number_key(lit), number_key(q)
    padded_start = q.startswith("0") and len(q) < len(lit.split(".", 1)[0])
    if not padded_start and key == qkey:
        return "exact"
    # A typed text with a dot has no suffix matches. The Postgres candidate order
    # (`split_part(k, '.', 1) = key` first) then never matches either, but the exact row is
    # still first there: no candidate starting with the text is shorter than it.
    if not padded_start and "." in key and key.split(".", 1)[0] == qkey:
        return "suffix"
    if key.startswith(qkey) or lit.startswith(q):
        return "prefix"
    return None


def rank_number_matches(rows: Iterable[tuple[str, "StoredRfi"]], text: str,
                        limit: int = FIND_LIMIT) -> list[tuple[str, "StoredRfi"]]:
    """(customIdentifier, row) candidates -> [(kind, row)], at most `limit`: the exact and
    suffix matches when there are any (exact first), else the prefix matches; within a kind
    the shortest number first, then byte order of the number, then RFI id."""
    found = []
    for ident, row in rows:
        kind = number_match(ident, text)
        if kind is not None:
            key = number_key(ident)
            found.append((NUMBER_MATCH_KINDS.index(kind), len(key), key,
                          str(row.data.get("id") or ""), kind, row))
    if any(f[0] < 2 for f in found):
        found = [f for f in found if f[0] < 2]
    found.sort(key=lambda f: f[:4])
    return [(f[4], f[5]) for f in found[:max(0, limit)]]
