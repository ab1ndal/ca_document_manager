"""Pure rules of the NYA firm list (migration 25) shared by both stores (no I/O).

docs/superpowers/plans/2026-12-05-people-directory.md, Task 2. The stores keep the rows; this
module turns a stored row into the API shape, the refresh plan's input, the review checks and
the audit details. Audit details name people by id only (`{person: <firm id>}`), never by name,
UPN, email or object id (R2.7 S4): the admin portal resolves the current label when it reads.
"""
from __future__ import annotations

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
    "firm_directory_refreshed")
