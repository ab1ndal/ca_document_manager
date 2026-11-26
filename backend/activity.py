"""RFI activity log: people harvest and the "received by NYA" time (pure helpers).

An activity entry (live shape, `GET rfis/{id}/activities`):
`{id, published, actor: {id, displayName, name, objectType: "user"}, verb, rfi: {snapshot},
  differences: [{propertyName, oldValue, newValue} | {customAttributeId, ...}]}`.
People objects appear as the actor and inside the snapshot (e.g.
`answeredBy: {oxygenId, id, name, companyName, type: "user"}`).
"""
from __future__ import annotations

from datetime import datetime

from backend.rfi_columns import parse_ts

_PERSON_TYPES = {"user"}
_NOT_PERSON_TYPES = {"role", "company", "group", "location"}
_MAX_DEPTH = 8


def _text(value) -> str:
    return str(value or "").strip() if isinstance(value, (str, int)) else ""


def _is_person(d: dict) -> bool:
    kind = str(d.get("objectType") or d.get("type") or "").strip().lower()
    if kind in _NOT_PERSON_TYPES:
        return False
    if kind in _PERSON_TYPES:
        return True
    # untyped: only objects that look like people (an Autodesk id or a display name)
    return bool(d.get("oxygenId") or d.get("displayName") or d.get("companyName"))


def _person(d: dict) -> tuple[list[str], str, str]:
    """(ids, name, company) of a person object; ids empty when it is not one."""
    if not _is_person(d):
        return [], "", ""
    name = _text(d.get("displayName")) or _text(d.get("name"))
    ids = [i for i in (_text(d.get("oxygenId")), _text(d.get("id")), _text(d.get("autodeskId")))
           if i]
    ids = list(dict.fromkeys(i for i in ids if i != name))
    if not name or not ids:
        return [], "", ""
    return ids, name, _text(d.get("companyName")) or _text(d.get("company"))


def harvest_people(activities) -> tuple[dict[str, str], dict[str, str]]:
    """(id -> name, id -> company) from every person object in the activity entries (actor and
    any nested dict). Later entries win on conflicts (they are newer)."""
    names: dict[str, str] = {}
    companies: dict[str, str] = {}

    def walk(value, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        if isinstance(value, dict):
            ids, name, company = _person(value)
            for i in ids:
                names[i] = name
                if company:
                    companies[i] = company
            for v in value.values():
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)
        elif isinstance(value, list):
            for v in value:
                walk(v, depth + 1)

    for entry in sorted((a for a in activities or [] if isinstance(a, dict)),
                        key=lambda a: str(a.get("published") or "")):
        walk(entry, 0)
    return names, companies


def _mentions(value, user_id: str, depth: int = 0) -> bool:
    """Does an assignedTo-like value (list of {id} dicts / ids / text) contain `user_id`?"""
    if depth > _MAX_DEPTH or value is None:
        return False
    if isinstance(value, str):
        return user_id in value
    if isinstance(value, dict):
        if user_id in (value.get("id"), value.get("oxygenId"), value.get("autodeskId")):
            return True
        return any(_mentions(v, user_id, depth + 1) for v in value.values()
                   if isinstance(v, (dict, list)))
    if isinstance(value, list):
        return any(_mentions(v, user_id, depth + 1) for v in value)
    return False


def _assigns(entry: dict, user_id: str) -> bool:
    for diff in entry.get("differences") or []:
        if isinstance(diff, dict) and "assignedto" in str(diff.get("propertyName") or "").lower():
            if _mentions(diff.get("newValue"), user_id):
                return True
    snapshot = entry.get("rfi")
    return isinstance(snapshot, dict) and _mentions(snapshot.get("assignedTo"), user_id)


def received_at(activities, user_id: str | None) -> datetime | None:
    """Earliest `published` of an entry that assigns the RFI to `user_id` (an assignedTo
    difference whose newValue names it, or a snapshot whose assignedTo contains it)."""
    if not user_id:
        return None
    best: datetime | None = None
    for entry in activities or []:
        if not isinstance(entry, dict) or not _assigns(entry, user_id):
            continue
        try:
            at = parse_ts(entry.get("published"))
        except (TypeError, ValueError):
            continue
        if at is not None and (best is None or at < best):
            best = at
    return best


def activity_signature(row: dict) -> str | None:
    """An RFI's activity log is re-read only when its `updatedAt` changes."""
    value = row.get("updatedAt") if isinstance(row, dict) else None
    return str(value) if value else None


def received_fallback(data: dict, derived: datetime | None) -> datetime | None:
    """The stored activity time, else `openedAt`, else `createdAt`."""
    if derived is not None:
        return derived
    for key in ("openedAt", "createdAt"):
        try:
            at = parse_ts(data.get(key))
        except (TypeError, ValueError):
            at = None
        if at is not None:
            return at
    return None
