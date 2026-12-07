"""Pure rules of the NYA firm list (migration 25) shared by both stores (no I/O).

docs/superpowers/plans/2026-12-05-people-directory.md, Task 2. The stores keep the rows; this
module turns a stored row into the API shape, the refresh plan's input, the review checks and
the audit details. Audit details name people by id only (`{person: <firm id>}`), never by name,
UPN, email or object id (R2.7 S4): the admin portal resolves the current label when it reads.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

from backend import people_directory as pd
from backend.entra_people import EntraUser, FirmRow, suggest_review
from backend.store import (FIRM_REVIEW_BATCH_MAX, FIRM_REVIEW_STATES, FIRM_STATUSES,
                           SYNC_TZ_NAME, check_member_name)

LOG = logging.getLogger(__name__)

# firm_people columns, in the order both stores read them
FIRM_COLS = ("id", "entra_oid", "oid_source", "link_candidate_oid", "link_blocked", "upn",
             "email", "display_name", "given_name", "surname", "job_title", "department",
             "name_override", "initials", "review_state", "firm_status", "status_at",
             "status_by", "source", "entra_state", "entra_seen_at", "entra_changed_at",
             "entra_created_at", "version", "created_at", "created_by", "updated_at",
             "updated_by")
# RefreshPlan.updates keys (FirmRow names) -> firm_people columns (`mail` is `email`)
ENTRA_COLUMNS = {"display_name": "display_name", "given_name": "given_name",
                 "surname": "surname", "upn": "upn", "mail": "email",
                 "job_title": "job_title", "department": "department"}
REVIEW_AUDIT = {"kept": "firm_person_kept", "excluded": "firm_person_left_out",
                "new": "firm_person_back_to_review"}
# RefreshPlan event lists -> audit action (only written when the state change was written)
STATE_AUDIT = (("disabled", "firm_person_entra_disabled"),
               ("enabled", "firm_person_entra_enabled"),
               ("missing", "firm_person_missing_in_entra"),
               ("back", "firm_person_back_in_entra"))
WRITE_COUNTS = ("adds", "links", "relinks", "updates", "disabled", "enabled", "missing",
                "back", "linkCandidates", "blocks")
OID_SOURCE = {"entra": "graph", "csv": "csv"}  # refresh source -> firm_people.oid_source


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def seen_cutoff(now: datetime) -> datetime:
    """Start of the Pacific day of `now` (UTC): `entra_seen_at` moves at most once a day."""
    local = now.astimezone(ZoneInfo(SYNC_TZ_NAME))
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def entra_state_of(account_enabled: bool | None) -> str:
    if account_enabled is True:
        return "enabled"
    if account_enabled is False:
        return "disabled"
    return "unknown"


def _stored_user(r: Mapping) -> EntraUser:
    enabled = {"enabled": True, "disabled": False}.get(r.get("entra_state") or "")
    return EntraUser(oid=r.get("entra_oid") or "", upn=r.get("upn") or "",
                     mail=r.get("email") or "", display_name=r.get("display_name") or "",
                     given_name=r.get("given_name") or "", surname=r.get("surname") or "",
                     job_title=r.get("job_title") or "", department=r.get("department") or "",
                     account_enabled=enabled, user_type="Member",
                     created_at=r.get("entra_created_at"))


def suggestion(r: Mapping, domains: frozenset[str]) -> dict | None:
    """The review suggestion of a stored person (`{code}`), or None. A suggestion only."""
    s = suggest_review(_stored_user(r), domains=domains)
    return {"code": s[1]} if s else None


def firm_view(r: Mapping, history: Iterable[str], projects: Iterable[dict],
              domains: frozenset[str] = frozenset()) -> dict:
    """The API shape of one firm person (`r` = a firm_people row by column name). The object id
    is never returned; `linked` / `linkCheck` say whether there is one / a link to confirm."""
    return {
        "id": r["id"], "name": pd.firm_name(r), "displayName": r.get("display_name") or "",
        "nameOverride": r.get("name_override") or "", "givenName": r.get("given_name") or "",
        "surname": r.get("surname") or "", "upn": r.get("upn") or "",
        "email": r.get("email") or "", "jobTitle": r.get("job_title") or "",
        "department": r.get("department") or "", "initials": r.get("initials") or "",
        "initialsHistory": list(history), "reviewState": r["review_state"],
        "firmStatus": r["firm_status"], "statusAt": _iso(r.get("status_at")),
        "statusBy": r.get("status_by") or "", "source": r["source"],
        "entraState": r["entra_state"], "entraSeenAt": _iso(r.get("entra_seen_at")),
        "entraCreatedAt": _iso(r.get("entra_created_at")),
        "linked": bool(r.get("entra_oid")), "linkCheck": bool(r.get("link_candidate_oid")),
        "suggestion": suggestion(r, domains), "projects": list(projects),
        "version": int(r["version"]),
    }


def project_entry(project_id: str, name: str, role: str | None, inactive_at,
                  firm_status: str) -> dict:
    return {"projectId": project_id, "name": name, "role": role,
            "projectStatus": pd.status_of(inactive_at, firm_status)}


# `firm_candidates`: the firm_people columns read (both stores)
CANDIDATE_COLS = ("id", "upn", "email", "display_name", "given_name", "surname",
                  "name_override", "initials", "job_title", "review_state")


def candidate_view(r: Mapping, inactive_here: bool) -> dict:
    """One `firm_candidates` entry (`r` = firm_people columns by name; no object id)."""
    return {"firmPersonId": r["id"], "name": pd.firm_name(r), "initials": r.get("initials") or "",
            "upn": r.get("upn") or "", "email": r.get("email") or "",
            "jobTitle": r.get("job_title") or "", "reviewState": r["review_state"],
            "onProject": "inactive" if inactive_here else None}


def candidates_sorted(views: list[dict]) -> list[dict]:
    return sorted(views, key=lambda v: (v["name"].casefold(), v["name"] == "",
                                        v["firmPersonId"]))


def sort_people(views: list[dict]) -> list[dict]:
    return sorted(views, key=lambda v: (v["name"].casefold(), v["name"] == "", v["id"]))


def firm_row(r: Mapping) -> FirmRow:
    """What `entra_people.plan_refresh` needs of a stored person."""
    return FirmRow(id=r["id"], oid=r.get("entra_oid"), upn=r.get("upn") or "",
                   mail=r.get("email") or "", display_name=r.get("display_name") or "",
                   given_name=r.get("given_name") or "", surname=r.get("surname") or "",
                   job_title=r.get("job_title") or "", department=r.get("department") or "",
                   entra_state=r["entra_state"], source=r["source"],
                   firm_status=r["firm_status"], review_state=r["review_state"],
                   link_blocked=bool(r.get("link_blocked")), oid_source=r.get("oid_source"),
                   created_at=r.get("created_at"),
                   link_candidate_oid=r.get("link_candidate_oid"))


def entra_values(changes: Mapping[str, str]) -> dict[str, str | None]:
    """RefreshPlan update (FirmRow names) -> firm_people columns ("" stored as NULL)."""
    return {ENTRA_COLUMNS[k]: (v or None) for k, v in sorted(changes.items())
            if k in ENTRA_COLUMNS}


def new_person_values(u: EntraUser) -> dict:
    """firm_people columns of a person added by a refresh (no initials: given when kept)."""
    return {"entra_oid": u.oid, "upn": u.upn or None, "email": u.mail or None,
            "display_name": u.display_name or None, "given_name": u.given_name or None,
            "surname": u.surname or None, "job_title": u.job_title or None,
            "department": u.department or None, "entra_state": entra_state_of(u.account_enabled),
            "entra_created_at": u.created_at}


def check_review_changes(changes) -> list[dict]:
    """`[{id, state, version}]` -> the same, checked: at most FIRM_REVIEW_BATCH_MAX, each id
    once, a known state and an int version; else ValueError. Sorted by id (lock order)."""
    items = list(changes or ())
    if len(items) > FIRM_REVIEW_BATCH_MAX:
        raise ValueError(f"at most {FIRM_REVIEW_BATCH_MAX} people per review")
    out, seen = [], set()
    for c in items:
        if not isinstance(c, Mapping):
            raise ValueError("each review change is an object")
        pid, state, version = c.get("id"), c.get("state"), c.get("version")
        if not isinstance(pid, str) or not pid:
            raise ValueError("review change without an id")
        if pid in seen:
            raise ValueError("a person appears twice in one review")
        if state not in FIRM_REVIEW_STATES:
            raise ValueError(f"unknown review state {state!r}")
        if isinstance(version, bool) or not isinstance(version, int):
            raise ValueError("review change without a version")
        seen.add(pid)
        out.append({"id": pid, "state": state, "version": version})
    return sorted(out, key=lambda c: c["id"])


def check_firm_status(status) -> str:
    if status not in FIRM_STATUSES:
        raise ValueError(f"unknown firm status {status!r}")
    return status


def status_refusal(rows: Iterable[Mapping], target_id: str, status: str,
                   guard) -> str | None:
    """The firm status write's own checks, run by the stores under the firm lock on every firm
    row (`FIRM_COLS` dicts), so two Admins marking each other at once cannot both pass (S8):
    `left_company` (the caller is left now), then, for a change away from active,
    `cannot_mark_self` (the caller's own row, by `member_access`'s matcher: the row holding the
    caller's object id, else an unlinked row with one of their emails) and `last_admin` (no env
    Admin would stay not left). None = allowed; `guard` None (CLIs) = no checks."""
    if guard is None:
        return None
    rows = list(rows)
    oid = (guard.caller_oid or "").strip().lower()
    keys = {e.lower() for e in guard.caller_emails} - {""}

    def keys_of(r) -> set[str]:
        return {(r.get("upn") or "").lower(), (r.get("email") or "").lower()} - {""}

    me = next((r for r in rows if oid and (r.get("entra_oid") or "").lower() == oid), None)
    if me is not None:
        caller_rows = [me]
    else:
        caller_rows = [r for r in rows if not r.get("link_blocked") and (
            (not r.get("entra_oid") and keys_of(r) & keys)
            or (oid and r.get("oid_source") == "csv" and (r.get("upn") or "").lower() in keys))]
    if any(r.get("firm_status") == "left" for r in caller_rows):
        return "left_company"
    target = next((r for r in rows if r["id"] == target_id), None)
    if target is None or status == "active" or target.get("firm_status") == status:
        return None
    if me is not None:
        is_caller = target["id"] == me["id"]
    else:
        is_caller = not target.get("entra_oid") and bool(keys_of(target) & keys)
    if is_caller:
        return "cannot_mark_self"
    admins = {a.lower() for a in guard.env_admins} - {""}
    if keys_of(target) & admins:
        gone: set[str] = set()
        for r in rows:
            if r.get("firm_status") == "left" or r["id"] == target_id:
                gone |= keys_of(r)
        if not admins - gone:
            return "last_admin"
    return None


def check_name_override(name) -> str | None:
    """A typed name override: trimmed, at most 200 characters; "" clears it (None)."""
    text = check_member_name(name)
    return text or None


def derive_firm_initials(r: Mapping, taken: Iterable[str], preferred: Iterable[str] = ()) -> str:
    """Firm initials for a person being kept: the first `preferred` value (their project-only
    initials) that fits firm initials (1-4 letters / digits) and is free, else the derived value
    (`pick_firm_initials`); "" when nothing can be derived (listed under "Initials needed")."""
    used = {t.upper() for t in taken if t}
    for value in preferred:
        v = (value or "").upper()
        if 1 <= len(v) <= 4 and v.isalnum() and v.isascii() and v not in used:
            return v
    try:
        return pd.pick_firm_initials(r.get("given_name"), r.get("surname"), pd.firm_name(r),
                                     used, None)
    except pd.PersonInputError:
        return ""


def refresh_state_view(row: Mapping | None, running: bool) -> dict:
    """`firm_refresh_state()`: a missing row (never ran, or emptied) reads as never ran."""
    row = row or {}
    return {"running": bool(running), "lastTrigger": row.get("last_trigger"),
            "lastStartedAt": _iso(row.get("last_started_at")),
            "lastFinishedAt": _iso(row.get("last_finished_at")),
            "lastStatus": row.get("last_status"), "lastError": row.get("last_error"),
            "lastCounts": dict(row.get("last_counts") or {}),
            "lastSuccessAt": _iso(row.get("last_success_at"))}


def directory_label(d: Mapping, firm: Mapping | None) -> str:
    """The label of a directory row holding initials (staff: their firm name), never an id."""
    p = {"kind": d.get("kind"), "name": d.get("name"), "initials": d.get("initials") or ""}
    if d.get("kind") == "staff" and firm is not None:
        p.update({"name_override": firm.get("name_override"),
                  "display_name": firm.get("display_name"),
                  "given_name": firm.get("given_name"), "surname": firm.get("surname")})
        p["initials"] = d.get("initials") or firm.get("initials") or ""
    return pd.person_label(p)


def firm_label(r: Mapping) -> str:
    return pd.person_label({"kind": "staff", "name_override": r.get("name_override"),
                            "display_name": r.get("display_name"),
                            "given_name": r.get("given_name"), "surname": r.get("surname"),
                            "initials": r.get("initials") or ""})



def pick_match(rows: list[Mapping], *, with_oid: bool) -> str | None:
    """`find_firm_person`'s choice among email matches: with an oid (sign-in) exactly one;
    without (invites, CLIs) prefer not `left`, then not `missing` in Entra. Several -> None and a
    WARNING with counts only."""
    if not rows:
        return None
    cands = list(rows)
    if not with_oid:
        cands = [r for r in cands if r["firm_status"] != "left"] or cands
        cands = [r for r in cands if r["entra_state"] != "missing"] or cands
    if len(cands) == 1:
        return cands[0]["id"]
    LOG.warning("people: ambiguous_firm_match candidates=%d", len(cands))
    return None


# Every audit action this module's writers record (project_id NULL; details `{person, ...}`).
AUDIT_ACTIONS = (
    "firm_person_imported", "firm_person_added", "firm_person_linked", "firm_person_relinked",
    "firm_person_link_refused", "firm_person_entra_updated", "firm_person_entra_disabled",
    "firm_person_entra_enabled", "firm_person_missing_in_entra", "firm_person_back_in_entra",
    "firm_person_kept", "firm_person_left_out", "firm_person_back_to_review",
    "firm_person_status_set", "firm_person_renamed", "firm_person_initials_set",
    "firm_directory_refreshed", "firm_person_assigned_unreviewed")
# Project actions of the directory writers (details `{person: <directory id>, kind, ...}`, no
# name, email or object id: R2.7 S4).
PROJECT_AUDIT_ACTIONS = (
    "person_added", "person_updated", "person_initials_set", "person_initials_override",
    "person_inactivated", "person_reactivated", "member_key_retired")


# --- project directory (Task 3) ------------------------------------------------------------------

# directory_people columns, in the order both stores read them
DIR_COLS = ("project_id", "id", "kind", "firm_person_id", "name", "company", "email",
            "initials", "conflict_initials", "inactive_at", "inactive_by", "version",
            "created_at")
FORMER_PREFIX = "former:"  # a member key retired from a re-used UPN (R3.4): former:<dir id>
HEAL_BY = "people-heal"  # `by` of the directory heal's writes (no person did them)


def former_key(directory_id: str) -> str:
    return FORMER_PREFIX + directory_id


def addressable(user_key: str | None) -> bool:
    """False for a retired `former:` member key (its email now belongs to someone else)."""
    return not str(user_key or "").startswith(FORMER_PREFIX)


def member_email(user_key: str | None, firm: Mapping | None) -> str:
    """What `list_members` calls `email`: the firm person's UPN, else email, else (no firm
    person) the member key when it is an email; never a `former:` key (R3.4)."""
    if firm is not None and (firm.get("upn") or firm.get("email")):
        return firm.get("upn") or firm.get("email")
    key = str(user_key or "")
    return key if "@" in key and addressable(key) else ""


def wanted_initials(stored: str | None, firm_initials: str | None) -> str | None:
    """The value a staff row without an override should show (R3.2): its member row's own
    stored initials when it has some (old code may have written them), else the firm initials."""
    value = (stored or "").strip().upper()
    return value or (firm_initials or None)


def fits_reservation(value: str | None) -> bool:
    """Whether `value` can be a project reservation (1-8 letters / digits, uppercase)."""
    v = value or ""
    return 1 <= len(v) <= 8 and v.isascii() and v.isalnum() and v == v.upper()


def effective_initials(d: Mapping, firm: Mapping | None, firm_reserved: bool) -> str:
    """A row's shown initials (R3.2): its own (outside / company) or project-only override, else
    (staff) the firm initials when reserved for this row in its project, else ""."""
    if d.get("initials"):
        return d["initials"]
    if d.get("kind") == "staff" and firm is not None and firm.get("initials") and firm_reserved:
        return firm["initials"]
    return ""


def directory_status(d: Mapping, firm: Mapping | None, member_missing: bool) -> str:
    if member_missing:
        return "inactive"
    return pd.status_of(d.get("inactive_at"), (firm or {}).get("firm_status"))


def directory_view(d: Mapping, firm: Mapping | None, member: Mapping | None, *,
                   firm_reserved: bool, history: Iterable[str],
                   holder_conflict: bool) -> dict:
    """One `list_directory` entry. `d` = a directory_people row, `firm` its firm person (staff),
    `member` its project_members row (staff; None = the row is gone, old code's hard delete
    during a rollback window: listed inactive, never dropped), `history` = every value reserved
    for the person (project reservations, then firm ones; a firm value reserved by another
    person of the project is left out by the stores, so matching text never finds two people
    for a project's initials), `holder_conflict` = another row of
    the project wants this row's value (`conflict_initials`)."""
    staff = d["kind"] == "staff"
    missing = staff and member is None
    if missing:
        LOG.warning("people: staff row without a member row (1 row)")
    shown = effective_initials(d, firm, firm_reserved)
    seen, hist = {shown}, []
    for v in history:
        if v and v not in seen:
            seen.add(v)
            hist.append(v)
    name = pd.firm_name(firm) if staff and firm is not None else (d.get("name") or "")
    m = member or {}
    key = str(m.get("user_key") or "")
    return {
        "id": d["id"], "kind": d["kind"], "name": name, "initials": shown,
        "initialsOverride": bool(staff and d.get("initials")),
        "company": None if staff else d.get("company"),
        "email": member_email(None, firm) if staff else (d.get("email") or ""),
        "memberEmail": key if staff and "@" in key and addressable(key) else "",
        "role": m.get("role") if staff else None,
        "signIn": (("signed_in" if m.get("entra_oid") else "invited") if staff else None),
        "status": directory_status(d, firm, missing),
        "firmStatus": (firm or {}).get("firm_status") if staff else None,
        "reviewState": (firm or {}).get("review_state") if staff else None,
        "inactiveAt": _iso(d.get("inactive_at")), "inactiveBy": d.get("inactive_by") or "",
        "version": int(d["version"]), "initialsHistory": hist,
        "initialsConflict": bool(d.get("conflict_initials")) or bool(holder_conflict),
        "memberRowMissing": missing,
        "firmPersonId": d.get("firm_person_id") if staff else None,
    }


def directory_sorted(views: Iterable[dict]) -> list[dict]:
    return sorted(views, key=pd.sort_key)


def label_entry(view: Mapping) -> dict:
    """`directory_labels` entry: the label (name + initials, never an id), the initials and the
    status word."""
    return {"label": pd.person_label(view), "initials": view["initials"],
            "status": view["status"]}


def member_view(m: Mapping, firm: Mapping | None, d: Mapping | None, shown: str) -> dict:
    """`list_members` / `upsert_member` shape: the old keys (`status` "Active" / "Invited" for
    the old bundle) plus `personId`, `projectStatus`, `firmStatus`, `signIn`, `addressable`.
    `email` is an email or "" (R3.4); `name` the firm name, else the member's stored name."""
    signed = bool(m.get("entra_oid"))
    name = (pd.firm_name(firm) if firm is not None else "") or (m.get("display_name") or "")
    return {"email": member_email(m.get("user_key"), firm), "name": name,
            "initials": shown if d is not None else (m.get("initials") or ""),
            "role": m["role"], "status": "Active" if signed else "Invited",
            "addedAt": m["added_at"].isoformat(), "addedBy": m["added_by"],
            "personId": d["id"] if d is not None else None,
            "projectStatus": directory_status(d, firm, False) if d is not None else "active",
            "firmStatus": (firm or {}).get("firm_status"),
            "signIn": "signed_in" if signed else "invited",
            "addressable": addressable(m.get("user_key"))}


def firm_refusal(r: Mapping, *, inactive: bool = False) -> str | None:
    """Why firm person `r` cannot be assigned to a project, or None. An `inactive` assignment
    (no access: a record of someone who worked on it, `people_cli import`) is refused only for
    a person left out of the list."""
    if r["review_state"] == "excluded":
        return "person_left_out"
    if inactive:
        return None
    if r["firm_status"] == "left":
        return "person_former"
    if r["firm_status"] == "inactive":
        return "person_firm_inactive"
    return None


def content_stamp(rows: Iterable) -> str:
    """A stamp of `rows`' content (the in-memory store's `people_stamp`)."""
    h = hashlib.sha1()
    for r in rows:
        h.update(repr(r).encode())
    return h.hexdigest()[:16]
