"""Pure helpers of the firm admin portal (`?page=admin`): the settings allow-list, the per-project
sync health badge, audit-log words (labels, groups, id-free summaries) and the audit CSV rows.

No I/O and no route imports: the routes (`backend/app_admin.py`) read the store, the scheduler and
the registry and pass plain values in. Times are UTC ISO text plus Pacific text (`... PT`)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Iterator, Mapping
from zoneinfo import ZoneInfo

from backend import item_kinds
from backend.settings import Settings, is_local_host

PT = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc

# ------------------------------------------------------------------ time words


def _as_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def utc_iso(value) -> str | None:
    """A datetime or ISO text as UTC ISO text (None when missing or unreadable)."""
    dt = _as_dt(value)
    return dt.astimezone(UTC).isoformat() if dt else None


def pt_text(value) -> str:
    """`2026-12-05 10:00 PT` ("" when missing or unreadable)."""
    dt = _as_dt(value)
    return dt.astimezone(PT).strftime("%Y-%m-%d %H:%M PT") if dt else ""


# ------------------------------------------------------------------ settings overview

# output keys, in display order: an allow-list (a new Settings field is never shown until it is
# added here). Never secrets: no APS client secret, database user/password or token keys.
SETTINGS_ALLOWED: tuple[str, ...] = (
    "appVersion", "appEnv", "authMode",
    "databaseKind", "databaseHost", "databasePort", "databaseName",
    "frontendOrigins", "apsClientId", "apsRedirectUri",
    "firmAdmins", "firmPrincipals",
    "tokenEncryptionKeys", "tokenPlaintextAllowed",
    "schedulerEnabled", "syncEverySeconds", "fullSyncEverySeconds",
    "incrementalSyncHoursPt", "fullSyncHoursPt", "maxConcurrentSyncs",
    "viewPrewarm", "prewarmPoolSize", "groupBuildWaitSeconds",
    "fieldCatalogSourceIgnored",
    "firmDirectorySource", "firmDirectoryRefreshHourPt", "firmEmailDomains",
    "rfiRounds",
)


def _hours(value) -> list[int] | None:
    return [int(h) for h in value] if value else None


def settings_overview(settings: Settings, *, app_version: str, scheduler: dict | None,
                      prewarm_enabled: bool, prewarm_pool_size: int,
                      group_build_wait: float, catalog_source_env_set: bool) -> dict:
    """The effective settings for the Settings tab, exactly the `SETTINGS_ALLOWED` keys.
    `scheduler` is the running scheduler's snapshot (None = scheduler off,
    `SYNC_EVERY_SECONDS=0`); `catalog_source_env_set` = the retired `FIELD_CATALOG_SOURCE` is
    in the environment (ignored by the app; shown as a yes/no only)."""
    sched = scheduler or {}
    on = scheduler is not None and bool(sched.get("enabled", True))
    out = {
        "appVersion": app_version,
        "appEnv": settings.app_env,
        "authMode": settings.auth_mode,
        "databaseKind": "local" if is_local_host(settings.pg_host) else "azure",
        "databaseHost": settings.pg_host,
        "databasePort": settings.pg_port,
        "databaseName": settings.pg_db,
        "frontendOrigins": list(settings.frontend_origins),
        "apsClientId": settings.aps_client_id,
        "apsRedirectUri": settings.aps_redirect_uri,
        "firmAdmins": sorted(settings.firm_admins),
        "firmPrincipals": sorted(settings.firm_principals),
        "tokenEncryptionKeys": len(settings.token_enc_keys),
        "tokenPlaintextAllowed": bool(settings.token_plaintext_allowed),
        "schedulerEnabled": on,
        "syncEverySeconds": sched.get("every") if on else None,
        "fullSyncEverySeconds": sched.get("fullEvery") if on else None,
        "incrementalSyncHoursPt": _hours(sched.get("incrementalHours")) if on else None,
        "fullSyncHoursPt": _hours(sched.get("fullHours")) if on else None,
        "maxConcurrentSyncs": sched.get("maxConcurrent") if on else None,
        "viewPrewarm": bool(prewarm_enabled),
        "prewarmPoolSize": int(prewarm_pool_size),
        "groupBuildWaitSeconds": float(group_build_wait),
        "fieldCatalogSourceIgnored": bool(catalog_source_env_set),
        "firmDirectorySource": getattr(settings, "firm_directory_source", "off"),
        "firmDirectoryRefreshHourPt": int(getattr(settings, "firm_directory_refresh_hour", 5)),
        "firmEmailDomains": sorted(getattr(settings, "firm_email_domains", ()) or ()),
        "rfiRounds": bool(getattr(settings, "rfi_rounds", True)),
    }
    return {k: out[k] for k in SETTINGS_ALLOWED}


# ------------------------------------------------------------------ sync health

# row sort order (problems first); `NEEDS_ATTENTION` feeds "2 need attention · 5 up to date"
HEALTH_ORDER: tuple[str, ...] = ("error", "backoff", "disconnected", "stale", "not_syncable",
                                 "running", "off_hours", "ok")
NEEDS_ATTENTION = frozenset({"error", "backoff", "disconnected", "stale"})
_SYNCABLE_STATUSES = ("setup", "active")


def _unsyncable_reason(project: dict, identity: dict | None) -> str | None:
    """Why the project cannot sync (None = it can): archived | no_platform_project |
    not_connected | not_identified (tokens but no confirmed account)."""
    if (project or {}).get("status") not in _SYNCABLE_STATUSES:
        return "archived"
    if not ((project.get("connector_settings") or {}).get("project_id")):
        return "no_platform_project"
    if not identity or not identity.get("connected"):
        return "not_connected"
    if not identity.get("user_id"):
        return "not_identified"
    return None


def _last_success(health: dict) -> str | None:
    times = [d for d in (_as_dt(health.get("lastIncrementalSuccessAt")),
                         _as_dt(health.get("lastFullSuccessAt"))) if d]
    return max(times).astimezone(UTC).isoformat() if times else None


def _in_backoff(sched: dict | None) -> bool:
    if not sched or sched.get("clearRequested"):
        return False
    failures = int(sched.get("failures") or 0)
    return failures > 0 and (sched.get("result") == "backoff"
                             or int(sched.get("skipTicks") or 0) > 0)


def classify_health(project: dict, identity: dict | None, health: dict, sched: dict | None,
                    running: bool, *, now: datetime, incremental_hours: tuple[int, int]) -> dict:
    """The project's Health badge: `{"state", "reason", "frozenSince"}`.

    `health` is `store.sync_health(pid)` (its `stale` is used as is, never recomputed), `sched`
    the scheduler snapshot's entry for the project (`{"result", "failures", "skipTicks",
    "clearRequested"}`, None when the scheduler is off or never saw it), `running` the
    coordinator's job state. First match wins:
    running; not_syncable "archived"; not_syncable <reason> for a project that never synced;
    disconnected (connection gone or account not confirmed after at least one success:
    `frozenSince` = the latest success; checked before error / back-off, whose cause it is);
    error (`lastError` set: the last run of a kind failed; the route words it, raw text to
    Admins only); backoff; not_syncable (no platform project after a sync); stale; off_hours
    (Pacific hour outside `incremental_hours`, otherwise ok); ok.
    `reason` is a code only for not_syncable, else None."""
    def out(state, reason=None, frozen=None):
        return {"state": state, "reason": reason, "frozenSince": frozen}

    health = health or {}
    if running or health.get("running"):
        return out("running")
    reason = _unsyncable_reason(project, identity)
    last_ok = _last_success(health)
    if reason == "archived" or (reason is not None and last_ok is None):
        return out("not_syncable", reason)
    if reason in ("not_connected", "not_identified"):
        return out("disconnected", frozen=last_ok)
    if health.get("lastError"):
        return out("error")
    if _in_backoff(sched):
        return out("backoff")
    if reason is not None:
        return out("not_syncable", reason)
    if health.get("stale"):
        return out("stale")
    if incremental_hours is not None:
        start, end = incremental_hours
        if not start <= _as_dt(now).astimezone(PT).hour < end:
            return out("off_hours")
    return out("ok")


def health_sort_key(state: str, name: str) -> tuple:
    """Rows: problems first (`HEALTH_ORDER`), then by name (case-folded)."""
    rank = HEALTH_ORDER.index(state) if state in HEALTH_ORDER else len(HEALTH_ORDER)
    return rank, (name or "").casefold(), name or ""


def attention_summary(states: Iterable[str]) -> dict:
    """`{"needAttention": error + backoff + disconnected + stale, "upToDate": ok}`."""
    states = list(states)
    return {"needAttention": sum(1 for s in states if s in NEEDS_ATTENTION),
            "upToDate": sum(1 for s in states if s == "ok")}


# ------------------------------------------------------------------ audit words

AUDIT_LABELS: dict[str, str] = {
    # Decisions
    "decision_set": "Decision",
    # Views and rules
    "view_created": "View created",
    "view_updated": "View changed",
    "view_deleted": "View deleted",
    "views_reordered": "Views reordered",
    "views_created_from_starter": "Views created from a starter",
    "scope_updated": "Scope changed",
    "received_updated": "Received-by-NYA rule changed",
    "tag_sets_updated": "Increment tags changed",
    "tag_set_moves_confirmed": "Tag change confirmed (RFIs moved)",
    "submittal_scope_updated": "Submittal scope changed",
    "nya_parties_updated": "NYA submittal parties changed",
    "nya_member_found": "NYA person found",
    "increment_rules_rebuilt": "Increment rules rebuilt",
    "view_rules_to_presets": "View rules stored as presets",
    "view_rules_expanded": "View presets written as conditions",
    "conditions_mode_set": "Increment rules mode changed",
    "highlight_rule_created": "Highlight rule created",
    "highlight_rule_updated": "Highlight rule changed",
    "highlight_rule_enabled": "Highlight rule turned on",
    "highlight_rule_disabled": "Highlight rule turned off",
    "highlight_rule_deleted": "Highlight rule deleted",
    "highlight_rule_reordered": "Highlight rules reordered",
    "highlight_rules_migrated": "Highlight rules migrated",
    "highlight_source_set": "Highlight source changed",
    "log_layouts_set": "Log layouts changed",
    "log_review_days_set": "Log review days changed",
    "review_business_days_set": "NYA review time changed",
    "review_time_set": "NYA review time changed",
    "overdue_by_set": "Overdue date changed",
    # Fields
    "field_updated": "Field changed",
    "fields_imported": "ACC export imported",
    "option_updated": "Field option changed",
    "internal_column_created": "NYA column created",
    "internal_column_updated": "NYA column changed",
    "internal_column_archived": "NYA column archived",
    "internal_column_restored": "NYA column restored",
    "internal_column_converted": "NYA Text columns converted to Person",
    "internal_value_set": "NYA value set",
    "engr_backfill": "NYA Person column filled from the Excel log",
    "rfi_rounds_backfilled": "Reopened RFIs split into review rounds",
    "internal_values_bulk_set": "NYA values filled in bulk",
    "internal_values_autofill_updated": "NYA values updated by Auto-fill",
    "log_text_import": "NYA columns filled from the Excel log",
    "inactive_person_assigned": "Inactive person assigned",
    "cell_lock_taken_over": "NYA cell edit taken over",
    # Members and access
    "member_added": "Member added",
    "member_removed": "Member removed",
    "role_changed": "Role changed",
    "member_initials_set": "Initials set",
    "member_name_filled": "Member name filled in",
    # the project directory (Task 3)
    "person_added": "Person added to the project",
    "person_updated": "Person changed",
    "person_initials_set": "Project initials changed",
    "person_initials_override": "Project-only initials set",
    "person_inactivated": "Person marked inactive",
    "person_reactivated": "Person active again",
    "member_key_retired": "Former holder's sign-in email released",
    "project_created": "Project created",
    "project_updated": "Project changed",
    "project_registered": "Project registered",
    "project_unregistered": "Project unregistered",
    "project_deleted": "Project deleted",
    "item_kinds_set": "Document types changed",
    "item_kind_checked": "Document type read check",
    # the NYA list (migration 25)
    "firm_person_imported": "Added to the NYA list from Microsoft Entra",
    "firm_person_added": "Added to the NYA list",
    "firm_person_linked": "NYA list entry linked to Microsoft Entra",
    "firm_person_relinked": "NYA list entry re-linked to Microsoft Entra",
    "firm_person_link_refused": "Kept apart from a new Microsoft Entra account",
    "firm_person_entra_updated": "Details updated from Microsoft Entra",
    "firm_person_entra_disabled": "Entra account disabled",
    "firm_person_entra_enabled": "Entra account enabled again",
    "firm_person_missing_in_entra": "Not in Microsoft Entra any more",
    "firm_person_back_in_entra": "Back in Microsoft Entra",
    "firm_person_kept": "Confirmed as NYA staff",
    "firm_person_left_out": "Marked not NYA staff",
    "firm_person_back_to_review": "Back to review",
    "firm_person_status_set": "NYA status changed",
    "firm_person_renamed": "Name changed on the NYA list",
    "firm_person_initials_set": "NYA initials changed",
    "firm_directory_refreshed": "NYA list refreshed",
    "firm_person_assigned_unreviewed": "Assigned before review on the NYA list",
    # Connection and sync
    "connected": "ACC connected",
    "disconnected": "ACC disconnected",
    "connect_failed": "ACC connection failed",
    "connection_user_set": "ACC account confirmed",
    "connection_user_cleared": "ACC account cleared",
    "platform_project_set": "Platform project picked",
    "sync_requested": "Full sync started",
    "sync_backoff_cleared": "Sync pause cleared",
    # Exports and downloads
    "rfis_exported": "RFIs exported",
    "attachments_downloaded": "Attachments downloaded",
    "internal_values_read": "NYA values read",
    "audit_exported": "Activity log exported",
}

# People audit rows carry ids only (`person`: a directory id on project rows, a firm person id
# on firm-wide rows; R2.7 S4): the summary names the person's *current* label, resolved when
# the log is read (`AuditNames.people`), so a name override also changes what the log shows.
# An id that no longer resolves reads "a person no longer listed"; never the id.
_PERSON_SUMMARY = {
    "person_added": "Added {who}",
    "person_updated": "Changed the details of {who}",
    "person_initials_set": "Changed the initials of {who}",
    "person_initials_override": "Set project-only initials for {who}",
    "person_inactivated": "Marked {who} inactive",
    "person_reactivated": "Made {who} active again",
}
_FIRM_SUMMARY = {
    "firm_person_imported": "Added {who} to the NYA list from Microsoft Entra",
    "firm_person_linked": "Linked {who} to their Microsoft Entra account",
    "firm_person_relinked": "Re-linked {who} to their Microsoft Entra account",
    "firm_person_link_refused": "Kept {who} apart from a new Microsoft Entra account",
    "firm_person_entra_disabled": "The Entra account of {who} was disabled",
    "firm_person_entra_enabled": "The Entra account of {who} was enabled again",
    "firm_person_missing_in_entra": "{who} is not in Microsoft Entra any more",
    "firm_person_back_in_entra": "{who} is back in Microsoft Entra",
    "firm_person_kept": "Confirmed {who} as NYA staff",
    "firm_person_left_out": "Marked {who} as not NYA staff",
    "firm_person_back_to_review": "Moved {who} back to review",
    "firm_person_renamed": "Changed the name shown for {who}",
}
NO_LONGER_LISTED = "a person no longer listed"
_FIRM_STATUS_WORDS = {"active": "Active", "inactive": "Inactive at NYA", "left": "Left NYA"}
_ENTRA_FIELD_WORDS = {"display_name": "name", "given_name": "first name", "surname": "last name",
                      "upn": "sign-in name", "mail": "email", "email": "email",
                      "job_title": "job title", "department": "department"}
_REFRESH_COUNT_WORDS = (("adds", "new"), ("updates", "updated"), ("disabled", "now disabled"),
                        ("enabled", "enabled again"), ("missing", "not in Entra any more"),
                        ("back", "back in Entra"), ("links", "linked"),
                        ("linkCandidates", "to check"))

AUDIT_GROUPS: dict[str, tuple[str, ...]] = {
    "Decisions": ("decision_set",),
    "Views and rules": (
        "view_created", "view_updated", "view_deleted", "views_reordered",
        "views_created_from_starter", "scope_updated", "received_updated", "tag_sets_updated",
        "tag_set_moves_confirmed",
        "increment_rules_rebuilt", "view_rules_to_presets", "view_rules_expanded",
        "conditions_mode_set", "highlight_rule_created",
        "highlight_rule_updated", "highlight_rule_enabled", "highlight_rule_disabled",
        "highlight_rule_deleted", "highlight_rule_reordered", "highlight_rules_migrated",
        "highlight_source_set", "log_layouts_set", "submittal_scope_updated",
        "nya_parties_updated", "nya_member_found", "log_review_days_set",
        "review_business_days_set", "review_time_set",
        "overdue_by_set"),
    "Fields": (
        "field_updated", "option_updated", "fields_imported", "internal_column_created",
        "internal_column_updated",
        "internal_column_archived", "internal_column_restored", "internal_column_converted",
        "internal_value_set", "internal_values_bulk_set", "internal_values_autofill_updated",
        "engr_backfill", "log_text_import", "rfi_rounds_backfilled",
        "inactive_person_assigned",
        "cell_lock_taken_over"),
    "Members and access": (
        "member_added", "member_removed", "role_changed", "member_initials_set",
        "member_name_filled", "firm_person_imported", "firm_person_added",
        "firm_person_linked", "firm_person_relinked", "firm_person_link_refused",
        "firm_person_entra_updated", "firm_person_entra_disabled", "firm_person_entra_enabled",
        "firm_person_missing_in_entra", "firm_person_back_in_entra", "firm_person_kept",
        "firm_person_left_out", "firm_person_back_to_review", "firm_person_status_set",
        "firm_person_renamed", "firm_person_initials_set", "firm_directory_refreshed",
        "firm_person_assigned_unreviewed", "person_added", "person_updated",
        "person_initials_set", "person_initials_override", "person_inactivated",
        "person_reactivated", "member_key_retired"),
    "Connection and sync": (
        "connected", "disconnected", "connect_failed", "connection_user_set",
        "connection_user_cleared", "platform_project_set", "sync_requested",
        "sync_backoff_cleared", "item_kind_checked"),
    "Exports and downloads": (
        "rfis_exported", "attachments_downloaded", "internal_values_read", "audit_exported"),
    "Other": ("project_created", "project_updated", "project_registered",
              "project_unregistered", "project_deleted", "item_kinds_set"),
}

# every detail key whose value audit_summary resolves to a name (and nothing else is looked up):
# rfi / rfiId / itemId -> RFI number (a submittal number when `itemKind` is "submittal":
# itemKind only says which), view -> view name + visibility, key -> field name (field_updated /
# option_updated only), option -> option name
# person -> the person's current label (directory id on project rows, firm id on firm-wide
# rows), project -> project name (`firm_person_assigned_unreviewed`)
AUDIT_REF_KEYS: tuple[str, ...] = ("rfi", "rfiId", "view", "key", "option", "itemKind",
                                   "itemId", "person", "project")
_FIELD_KEY_ACTIONS = frozenset({"field_updated", "option_updated"})
GENERIC_SUMMARY = "Details are in the export"
FIRM_WIDE = "Firm-wide"


def audit_label(action: str) -> str:
    """The worded label; an unknown action is humanized ("brand_new" -> "Brand new")."""
    label = AUDIT_LABELS.get(action)
    if label:
        return label
    text = str(action or "").replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Unknown action"


@dataclass(frozen=True)
class AuditNames:
    """id -> name maps the route resolves once per page/export (`audit_ids` says which ids).
    `rfis`: RFI id -> number (`custom_identifier`); `views`: view id -> (name, visibility);
    `fields`: field key -> name; `options`: option id -> name; `projects`: id -> name;
    `field_options`: (field key, option id) -> name (preferred over `options`);
    `submittal_numbers`: submittal id -> number (decisions with `itemKind` "submittal");
    `people`: person id -> current label (directory ids per project, firm ids firm-wide).
    Ids are project-scoped: `per_project` (project id -> its own AuditNames) is used, when
    set, for each entry's project (`for_project`)."""
    projects: Mapping[str, str] = field(default_factory=dict)
    rfis: Mapping[str, str] = field(default_factory=dict)
    views: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    fields: Mapping[str, str] = field(default_factory=dict)
    options: Mapping[str, str] = field(default_factory=dict)
    field_options: Mapping[tuple[str, str], str] = field(default_factory=dict)
    submittal_numbers: Mapping[str, str] = field(default_factory=dict)
    people: Mapping[str, str] = field(default_factory=dict)
    per_project: Mapping[str | None, "AuditNames"] = field(default_factory=dict)

    def for_project(self, pid) -> "AuditNames":
        """The names of project `pid`'s ids (self when nothing is per project)."""
        if not self.per_project:
            return self
        return self.per_project.get(pid) or AuditNames(
            projects=self.projects, people=self.people if pid is None else {})


def _detail(entry: dict) -> dict:
    d = entry.get("detail")
    if d is None:
        d = entry.get("refs")
    return d if isinstance(d, dict) else {}


def audit_ids(entries: Iterable[dict]) -> dict[str | None, dict[str, set[str]]]:
    """Per project id (None = firm-wide rows; only projects with something to resolve appear):
    `{"rfis", "views", "fields", "options"}` id sets to resolve (plus `"submittals"` when an
    entry's `itemKind` is "submittal": its `rfi` id is a submittal id, and `"people"` when it
    names a `person`: firm ids under None, directory ids under their project), read only from
    `AUDIT_REF_KEYS`. Works on full entries (`detail`) and export refs (`refs`) alike."""
    out: dict = {}
    for entry in entries:
        d = _detail(entry)
        found = {"rfis": set(), "views": set(), "fields": set(), "options": set()}
        items = "submittals" if d.get("itemKind") == "submittal" else "rfis"
        if items != "rfis":
            found[items] = set()
        for k in ("rfi", "rfiId", "itemId"):
            if isinstance(d.get(k), str) and d[k]:
                found[items].add(d[k])
        if isinstance(d.get("view"), str) and d["view"]:
            found["views"].add(d["view"])
        if entry.get("action") in _FIELD_KEY_ACTIONS or ("key" in d and "option" in d):
            if isinstance(d.get("key"), str) and d["key"]:
                found["fields"].add(d["key"])
        if isinstance(d.get("option"), str) and d["option"]:
            found["options"].add(d["option"])
        if isinstance(d.get("person"), str) and d["person"]:
            found["people"] = {d["person"]}
        if not any(found.values()):
            continue
        pid = entry.get("projectId", entry.get("project_id"))
        slot = out.setdefault(pid, {"rfis": set(), "views": set(), "fields": set(),
                                    "options": set()})
        for k, v in found.items():
            slot[k] = slot.get(k, set()) | v
    return out


def _s(value) -> str:
    return value if isinstance(value, str) else ""


def _quoted(name) -> str:
    return f'"{name}"' if _s(name) else "an unnamed item"


def _rfi(d: dict, names: AuditNames, key: str = "rfi", fallback: str | None = None) -> str:
    rid = d.get(key)
    num = names.rfis.get(rid) if isinstance(rid, str) and rid else None
    num = num or (fallback if _s(fallback) else None)
    return f"RFI {num}" if num else "an RFI no longer stored"


def _submittal(d: dict, names: AuditNames, key: str = "rfi",
               fallback: str | None = None) -> str:
    sid = d.get(key)
    num = names.submittal_numbers.get(sid) if isinstance(sid, str) and sid else None
    if num and isinstance(sid, str):
        # a table row key (one revision row): "Submittal 03 30 00-12 rev 2", never the key
        from backend.submittal_revisions import parse_row_key, submittal_revision_label
        try:
            _, rev = parse_row_key(sid)
        except ValueError:
            rev = None
        if rev is not None:
            num = submittal_revision_label(num, rev)
    num = num or (fallback if _s(fallback) else None)
    return f"Submittal {num}" if num else "a submittal no longer stored"


def _item(d: dict, names: AuditNames, key: str = "rfi", fallback: str | None = None) -> str:
    """The RFI or (`itemKind` "submittal") the submittal an entry names."""
    if d.get("itemKind") == "submittal":
        return _submittal(d, names, key, fallback)
    return _rfi(d, names, key, fallback)


def _kinds(value) -> set[str]:
    return {k for k in value if isinstance(k, str)} if isinstance(value, list) else set()


def _names(value) -> list[str]:
    return [n for n in value if _s(n)] if isinstance(value, list) else []


def _party_keys(value) -> set:
    """Comparable keys of a stored party list (ids, never printed)."""
    if not isinstance(value, list):
        return set()
    return {tuple(map(str, p)) if isinstance(p, (list, tuple)) else str(p) for p in value
            if not isinstance(p, dict)} | {
        (str(p.get("kind")), str(p.get("id"))) for p in value if isinstance(p, dict)}


def _nya_parties_summary(d: dict) -> str:
    added, removed = _names(d.get("addedNames")), _names(d.get("removedNames"))
    if "addedNames" in d or "removedNames" in d:
        parts = ([f"added {', '.join(added)}"] if added else []) + (
            [f"removed {', '.join(removed)}"] if removed else [])
        text = "Changed NYA's submittal parties" + (": " + ", ".join(parts) if parts else "")
    else:
        before, after = _party_keys(d.get("before")), _party_keys(d.get("after"))
        text = (f"Changed NYA's submittal parties: {len(after - before)} parties added, "
                f"{len(before - after)} removed")
    marked, unmarked = d.get("marked"), d.get("unmarked")
    if isinstance(marked, int) and isinstance(unmarked, int):
        text += f"; {marked} marked, {unmarked} unmarked"
    return text


def _view(d: dict, names: AuditNames) -> str:
    vid = d.get("view")
    hit = names.views.get(vid) if isinstance(vid, str) and vid else None
    if not hit:
        return "a deleted view"
    name, visibility = (tuple(hit) + (None, None))[:2]
    if visibility != "shared":
        return "a private view"
    return _s(name) or "an unnamed view"


def _side_view(d: dict) -> str:
    """A view_* entry names the view from its own before/after copy, only when shared."""
    sides = [v for v in (d.get("after"), d.get("before")) if isinstance(v, dict)]
    shared = [v for v in sides if v.get("visibility") == "shared"]
    if not shared:
        return "a private view"
    return _quoted(shared[0].get("name"))


# NYA column types in the words the app shows (frontend `TYPE_WORDS`)
_COLUMN_TYPE_WORDS = {"text": "Text", "notes": "Notes", "date": "Date", "choice": "Choice",
                      "yesno": "Yes/No", "number": "Number", "person": "Person"}


def _named_change(thing: str, before, after, fallback: str | None = None) -> str:
    """Renamed / Hid / Showed / Changed <thing> from the {name, hidden} before/after copies."""
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}
    old, new = _s(b.get("name")), _s(a.get("name"))
    if old and new and old != new:
        return f'Renamed {thing} "{old}" to "{new}"'
    shown = f'"{new or old}"' if (new or old) else (fallback or f"a {thing}")
    if "hidden" in a and bool(a.get("hidden")) != bool(b.get("hidden")):
        return f"{'Hid' if a.get('hidden') else 'Showed'} {thing} {shown}"
    return f"Changed {thing} {shown}"


def _field_name(d: dict, names: AuditNames) -> str:
    key = d.get("key")
    name = names.fields.get(key) if isinstance(key, str) and key else None
    return f'"{name}"' if name else "a field"


_ROLES = {"pm": "PM", "staff": "Staff"}


def _role(value) -> str:
    return _ROLES.get(value, _s(value) or "no role")


def _summary(action: str, d: dict, names: AuditNames) -> str | None:  # noqa: C901 - a table
    if action == "decision_set":
        where = _view(d, names) if "view" in d else "an increment"
        verb = {"accepted": "Accepted", "rejected": "Rejected"}.get(d.get("to"))
        rfi = _submittal(d, names) if d.get("itemKind") == "submittal" else _rfi(d, names)
        return f"{verb} {rfi} in {where}" if verb else f"Cleared the decision on {rfi} in {where}"
    if action in ("view_created", "view_updated", "view_deleted"):
        verb = {"view_created": "Created", "view_updated": "Changed",
                "view_deleted": "Deleted"}[action]
        name = _side_view(d)
        return f"{verb} {name}" if name == "a private view" else f"{verb} view {name}"
    if action == "views_reordered":
        return "Reordered the shared views"
    if action == "views_created_from_starter":
        return "Created the starter views"
    if action in ("scope_updated", "received_updated", "tag_sets_updated",
                  "conditions_mode_set", "log_layouts_set", "highlight_source_set"):
        return {"scope_updated": "Changed which RFIs the views list",
                "received_updated": "Changed when an RFI counts as received by NYA",
                "tag_sets_updated": "Changed the increment tags",
                "conditions_mode_set": "Changed how increment rules are served",
                "log_layouts_set": "Changed the log layouts",
                "highlight_source_set": "Changed where highlights come from"}[action]
    if action == "log_review_days_set":
        return "Changed the log review days"
    if action == "review_business_days_set":
        return (f"NYA review time changed: {d.get('from')} -> {d.get('to')} business days"
                if d.get("from") is not None and d.get("to") is not None
                else "Changed the NYA review time")
    if action == "submittal_scope_updated":
        return "Changed the submittal scope"
    if action == "nya_parties_updated":
        return _nya_parties_summary(d)
    if action == "item_kinds_set":
        before, after = _kinds(d.get("before")), _kinds(d.get("after"))
        if "submittal" in after - before:
            return "Turned on Submittals"
        if "submittal" in before - after:
            return "Turned off Submittals"
        return "Changed the document types"
    if action in ("view_rules_to_presets", "view_rules_expanded"):
        n = d.get("count")
        what = "as presets" if action == "view_rules_to_presets" else "as conditions"
        return f"Stored the rules of {n} views {what}" if isinstance(n, int)             else f"Stored view rules {what}"
    if action == "tag_set_moves_confirmed":
        n, m = d.get("rfis"), d.get("views")
        return f"Changed the tags: {n} RFIs moved in {m} views"             if isinstance(n, int) and isinstance(m, int) else "Changed the tags (RFIs moved)"
    if action == "increment_rules_rebuilt":
        n = d.get("count")
        return f"Rebuilt the increment rules of {n} views" if isinstance(n, int) \
            else "Rebuilt the increment rules"
    if action.startswith("highlight_rule") or action == "highlight_rules_migrated":
        if action == "highlight_rule_reordered":
            return "Reordered the highlight rules"
        if action == "highlight_rules_migrated":
            n = len(d["after"]) if isinstance(d.get("after"), list) else None
            return f"Migrated {n} highlight rules" if n is not None \
                else "Migrated the highlight rules"
        verb = {"highlight_rule_created": "Created", "highlight_rule_updated": "Changed",
                "highlight_rule_enabled": "Turned on", "highlight_rule_disabled": "Turned off",
                "highlight_rule_deleted": "Deleted"}.get(action, "Changed")
        return f"{verb} highlight rule {_quoted(d.get('name'))}"
    if action == "field_updated":
        return _named_change("field", d.get("before"), d.get("after"),
                             _field_name(d, names))
    if action == "option_updated":
        oid = d.get("option")
        key = d.get("key")
        name = None
        if isinstance(oid, str) and oid:
            if names.field_options and isinstance(key, str) and key:
                name = names.field_options.get((key, oid))
            name = name or names.options.get(oid)
        text = _named_change("option", d.get("before"), d.get("after"),
                             f'"{name}"' if name else "an option")
        return f"{text} of field {_field_name(d, names)}"
    if action == "internal_column_converted":
        n = len(d.get("from") or [])
        sources = f"{n} Text columns" if n != 1 else "a Text column"
        teams = d.get("matched")
        count = f" ({teams} teams)" if isinstance(teams, int) else ""
        return f"Converted {sources} {_quoted(d.get('name'))} into a Person column{count}"
    if action.startswith("internal_column"):
        if action == "internal_column_updated":
            old, new = d.get("before"), d.get("after")
            if isinstance(old, dict) and isinstance(new, dict) \
                    and old.get("type") != new.get("type") and new.get("type") in _COLUMN_TYPE_WORDS:
                renamed = _s(old.get("name")) and _s(new.get("name")) \
                    and _s(old.get("name")) != _s(new.get("name"))
                return (f"Changed NYA column {_quoted(new.get('name') or old.get('name'))} from "
                        f"{_COLUMN_TYPE_WORDS.get(old.get('type'), 'its type')} to "
                        f"{_COLUMN_TYPE_WORDS[new['type']]}"
                        + (f", renamed from {_quoted(old.get('name'))}" if renamed else ""))
            return _named_change("NYA column", old, new)
        verb = {"internal_column_created": "Created", "internal_column_archived": "Archived",
                "internal_column_restored": "Restored"}.get(action, "Changed")
        return f"{verb} NYA column {_quoted(d.get('name'))}"
    if action == "internal_value_set":
        where = f" in {_view(d, names)}" if d.get("view") else ""
        number = d.get("itemNumber") if d.get("itemKind") else d.get("rfiNumber")
        return (f"Set NYA column {_quoted(d.get('columnName'))} on "
                f"{_item(d, names, fallback=number)}{where}")
    if action == "internal_values_bulk_set":
        n = d.get("count")
        count = f" ({n} cells)" if isinstance(n, int) else ""
        return f"Filled empty cells of NYA column {_quoted(d.get('columnName'))}{count}"
    if action == "internal_values_autofill_updated":
        n = d.get("count")
        count = f" ({n} cells)" if isinstance(n, int) else ""
        return f"Auto-fill updated NYA column {_quoted(d.get('columnName'))}{count}"
    if action == "log_text_import" and isinstance(d.get("columns"), list):
        cols = [c for c in d["columns"] if isinstance(c, dict)]
        n = sum(c.get("written") for c in cols if isinstance(c.get("written"), int))
        names_ = ", ".join(_quoted(c.get("columnName")) for c in cols)
        return f"Filled NYA columns {names_} from the Excel log ({n} cells)"
    if action in ("engr_backfill", "log_text_import"):
        n = d.get("written")
        count = f" ({n} cells)" if isinstance(n, int) else ""
        return f"Filled NYA column {_quoted(d.get('columnName'))} from the Excel log{count}"
    if action == "inactive_person_assigned":
        where = f" in {_view(d, names)}" if d.get("view") else ""
        number = d.get("itemNumber") if d.get("itemKind") else d.get("rfiNumber")
        label = _person(d, names, "")
        if d.get("status") == "former":
            who = f"{label}, who left NYA," if label else "someone who left NYA"
        else:
            who = f"{label}, marked inactive," if label else "someone marked inactive"
        return (f"Assigned {who} in NYA column {_quoted(d.get('columnName'))} on "
                f"{_item(d, names, fallback=number)}{where}")
    if action == "cell_lock_taken_over":
        where = f" in {_view(d, names)}" if d.get("view") else ""
        number = d.get("itemNumber") if d.get("itemKind") else d.get("rfiNumber")
        taker = f" from {_s(d.get('from'))}" if _s(d.get("from")) else ""
        return (f"Took over editing NYA column {_quoted(d.get('columnName'))} on "
                f"{_item(d, names, fallback=number)}{where}{taker}")
    if action == "internal_values_read":
        n = d.get("count")
        count = f"{n} values" if isinstance(n, int) else "the values"
        return f"Read {count} of NYA column {_quoted(d.get('columnName'))}"
    if action in ("member_added", "member_removed", "role_changed", "member_initials_set",
                  "member_name_filled"):
        # older rows carry the email; newer ones a person id only (Task 3)
        who = _s(d.get("email")) or _person(d, names, "a member")
        if action == "member_added":
            return f"Added {who} as {_role(d.get('role'))}"
        if action == "member_removed":
            return f"Removed {who} ({_role(d.get('role'))})"
        if action == "role_changed":
            return f"Changed {who} from {_role(d.get('from'))} to {_role(d.get('to'))}"
        if action == "member_initials_set":
            return f"Set the initials of {who} to {_s(d.get('to')) or 'none'}"
        return f"Filled in the name of {who}"
    if action in _PERSON_SUMMARY:
        label = _person(d, names, "")
        if label and label != NO_LONGER_LISTED:
            return _PERSON_SUMMARY[action].format(who=label)
        noun = {"company": "a company", "outside_person": "an outside person"}.get(
            d.get("kind"), "a member")
        initials = _s(d.get("initials"))
        text = _PERSON_SUMMARY[action].format(who=noun)
        return f"{text} ({initials})" if initials and action != "person_updated" else text
    if action == "member_key_retired":
        return "Released the sign-in email of a former member"
    firm = _firm_summary(action, d, names)
    if firm:
        return firm
    if action == "connected":
        return f"Connected ACC as {_s(d.get('name')) or 'an unnamed account'}"
    if action == "disconnected":
        return ("ACC disconnected: the sign-in expired" if d.get("reason") == "refresh_failed"
                else "Disconnected ACC")
    if action == "connect_failed":
        return "Connecting ACC failed"
    if action == "connection_user_set":
        return f"Confirmed the ACC account {_s(d.get('name')) or 'with no name'}"
    if action == "connection_user_cleared":
        return "Cleared the ACC account"
    if action == "platform_project_set":
        return f"Picked platform project {_quoted(d.get('name'))}"
    if action in ("project_created", "project_registered"):
        verb = "Created" if action == "project_created" else "Registered"
        return f"{verb} project {_quoted(d.get('name'))}"
    if action == "project_updated":
        changes = d.get("changes")
        if isinstance(changes, dict) and changes:
            return "Changed the project's " + ", ".join(sorted(map(str, changes)))
        return "Changed the project"
    if action == "project_unregistered":
        return "Unregistered the project"
    if action == "project_deleted":
        return f"Deleted project {_quoted(d.get('name'))}"
    if action == "sync_requested":
        return f"Started a {_s(d.get('mode')) or 'full'} sync"
    if action == "sync_backoff_cleared":
        n = d.get("failures")
        return (f"Cleared the sync pause after {n} failed syncs" if isinstance(n, int)
                else "Cleared the sync pause")
    if action == "rfis_exported":
        kind = {"excel": "Excel", "inc3_log": "the INC 3 log",
                "submittal_log": "the Submittals log"}.get(d.get("kind"), "a file")
        n = d.get("rows")
        noun = "submittals" if d.get("itemKind") == "submittal" else "RFIs"
        return f"Exported {n} {noun} to {kind}" if isinstance(n, int) else f"Exported to {kind}"
    if action == "attachments_downloaded":
        n = d.get("files")
        what = f"{n} attachments" if isinstance(n, int) else "attachments"
        key = "itemId" if d.get("itemKind") else "rfiId"
        return f"Downloaded {what} of {_item(d, names, key=key)}"
    if action == "audit_exported":
        n = d.get("rows")
        return f"Exported {n} activity log entries" if isinstance(n, int) \
            else "Exported the activity log"
    return None


def _person(d: dict, names: AuditNames, missing: str = NO_LONGER_LISTED) -> str:
    """The current label of the row's `person`; NO_LONGER_LISTED for an id that does not
    resolve; `missing` when the row names nobody."""
    pid = d.get("person")
    if not isinstance(pid, str) or not pid:
        return missing
    return _s(names.people.get(pid)) or NO_LONGER_LISTED


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _refresh_summary(d: dict) -> str:
    head = ("Imported the Entra users file into the NYA list" if d.get("source") == "csv"
            else "Refreshed the NYA list from Microsoft Entra")
    counts = d.get("counts") if isinstance(d.get("counts"), dict) else {}
    parts = [f"{_count(counts.get(k))} {w}" for k, w in _REFRESH_COUNT_WORDS
             if _count(counts.get(k)) > 0]
    return f"{head}: {', '.join(parts)}" if parts else f"{head}: no changes"


def _firm_summary(action: str, d: dict, names: AuditNames) -> str | None:
    """The NYA list's firm-wide rows (`{person: <firm id>, ...}`)."""
    if action == "firm_directory_refreshed":
        return _refresh_summary(d)
    if not action.startswith("firm_person_"):
        return None
    who = _person(d, names)
    if action in _FIRM_SUMMARY:
        return _cap(_FIRM_SUMMARY[action].format(who=who))
    if action == "firm_person_added":
        via = {"member": " from a project's members", "sign_in": " at sign-in"}.get(
            d.get("via"), "")
        return f"Added {who} to the NYA list{via}"
    if action == "firm_person_entra_updated":
        fields = d.get("fields") if isinstance(d.get("fields"), list) else []
        words = sorted({_ENTRA_FIELD_WORDS[f] for f in fields
                        if isinstance(f, str) and f in _ENTRA_FIELD_WORDS})
        detail = f" ({', '.join(words)})" if words else ""
        return f"Updated {who} from Microsoft Entra{detail}"
    if action == "firm_person_status_set":
        frm = _FIRM_STATUS_WORDS.get(d.get("from"), "another status")
        to = _FIRM_STATUS_WORDS.get(d.get("to"), "another status")
        n = _count(d.get("projects"))
        on = f" (on {n} project{'' if n == 1 else 's'})" if n > 0 else ""
        return f"Changed {who} from {frm} to {to}{on}"
    if action == "firm_person_initials_set":
        return (f"Changed the NYA initials of {who} from {_s(d.get('from')) or 'none'} to "
                f"{_s(d.get('to')) or 'none'}")
    if action == "firm_person_assigned_unreviewed":
        pid = d.get("project")
        project = _s(names.projects.get(pid)) if isinstance(pid, str) and pid else ""
        where = f" to {project}" if project else " to a project"
        return f"Assigned {who}{where} before review on the NYA list"
    return None


def audit_summary(entry: dict, names: AuditNames) -> str:
    """One line with names, never ids (RFI numbers, view names, field / option names, member
    emails); unknown actions or unusable details -> "Details are in the export". Never raises."""
    action = str(entry.get("action") or "")
    try:
        names = names.for_project(entry.get("projectId", entry.get("project_id")))
        text = _summary(action, _detail(entry), names)
    except Exception:  # noqa: BLE001 - a drifted detail shape never breaks the log page
        text = None
    return text or GENERIC_SUMMARY


# ------------------------------------------------------------------ CSV export

CSV_HEADER: tuple[str, ...] = ("at_utc", "at_pt", "by", "project", "action", "label",
                               "summary", "detail_json")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value) -> str:
    """A CSV cell safe from formula injection: text starting with = + - @ TAB CR gets a `'`."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def audit_csv_rows(entries: Iterable[dict], names: AuditNames) -> Iterator[list[str]]:
    """One row per entry in `CSV_HEADER` order; the raw `detail` JSON keeps the ids (the file an
    Admin asked for is the only place ids appear)."""
    for entry in entries:
        pid = entry.get("projectId", entry.get("project_id"))
        project = (names.projects.get(pid) or "a deleted project") if pid else FIRM_WIDE
        action = str(entry.get("action") or "")
        yield [csv_cell(v) for v in (
            utc_iso(entry.get("at")) or "", pt_text(entry.get("at")), entry.get("by"), project,
            action, audit_label(action), audit_summary(entry, names),
            json.dumps(entry.get("detail"), ensure_ascii=False, sort_keys=True, default=str))]


# ---------------------------------------------------------------- firm response numbers (§2.2a)

def _firm_warnings_allowed() -> frozenset[str]:
    # imported here: `backend.dashboard` imports this module lazily (no import cycle)
    from backend import views
    from backend.dashboard import WARN_EARLIER_ACCOUNT

    return frozenset({views.WARN_DISCONNECTED, views.WARN_NO_TYPES, views.WARN_STALE,
                      views.WARN_SCOPE_UPDATING, views.WARN_GROUPS_UPDATING,
                      WARN_EARLIER_ACCOUNT})


def firm_warnings_allowed() -> frozenset[str]:
    """Warnings a firm headline keeps (allow-list): never the admin-only scope / groups
    broken ones, never an unknown text."""
    return _firm_warnings_allowed()


def firm_headline(summary: dict) -> dict:
    """The small, viewer-independent part of a project-scope 26-week dashboard summary kept
    per project (no RFI numbers, no people numbers)."""
    now = summary.get("now") or {}
    window = summary.get("window") or {}
    rt = summary.get("responseTime") or {}
    waiting = now.get("answeredWaitingOnOthers")
    allowed = firm_warnings_allowed()
    return {
        "awaitingNya": now.get("awaitingNya"),
        "answeredWaitingOnOthers": (waiting.get("count") if isinstance(waiting, dict)
                                    else waiting),
        "withNyaNow": now.get("withNyaNow"),
        "overdue": now.get("overdue"),
        "dueToday": now.get("dueToday"),
        "oldestAgeDays": now.get("oldestAgeDays"),
        "onTime": window.get("onTime"),
        "medianDays": rt.get("medianDays"),
        "responses": rt.get("responses"),
        "received": window.get("received"),
        "warnings": [w for w in summary.get("warnings") or [] if w in allowed],
        "generatedAt": summary.get("generatedAt"),
        "today": summary.get("today"),
    }


def firm_headline_eligible(project: dict, identity: dict | None) -> str | None:
    """None = eligible (non-archived, platform project set, identity with a user id;
    `connected` not required: a disconnected project keeps its numbers); else the reason
    "archived" | "rfis_off" (RFIs switched off: no RFI numbers) | "no_platform_project" |
    "never_connected"."""
    if (project or {}).get("status") == "archived":
        return "archived"
    if item_kinds.RFI not in item_kinds.enabled_kinds(project or {}):
        return "rfis_off"
    if not ((project.get("connector_settings") or {}).get("project_id")):
        return "no_platform_project"
    if not identity or not identity.get("user_id"):
        return "never_connected"
    return None


def firm_response_row(project: dict, headline: dict | None, *, error: str | None = None,
                      fresh: bool = True, not_available: str | None = None,
                      pms: list[str] | None = None) -> dict:
    """One project's row: the headline + {"asOf", "updating"}, or {"notAvailable": reason},
    {"error": code} or {"pending": true}. Always `project` {id, name} (id for the link only)
    and `pms` (names)."""
    row: dict = {"project": {"id": project.get("id"), "name": project.get("name")},
                 "pms": list(pms or [])}
    if not_available is not None:
        row["notAvailable"] = not_available
    elif error is not None and headline is None:
        row["error"] = error
    elif headline is None:
        row["pending"] = True
    else:
        row.update(headline)
        row["asOf"] = headline.get("generatedAt")
        row["updating"] = not fresh
        if error is not None:
            row["error"] = error
    return row


def sort_firm_responses(rows: Iterable[dict]) -> list[dict]:
    """Overdue desc, awaiting NYA desc, oldest age desc (None last), then name; rows without
    numbers (pending / error / not available) after those with numbers."""
    def key(r: dict):
        has = r.get("overdue") is not None or r.get("awaitingNya") is not None
        age = r.get("oldestAgeDays")
        return (0 if has else 1, -(r.get("overdue") or 0), -(r.get("awaitingNya") or 0),
                age is None, -(age or 0), str((r.get("project") or {}).get("name") or ""))
    return sorted(rows, key=key)
