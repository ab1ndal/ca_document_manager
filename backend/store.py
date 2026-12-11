"""Storage contract (Store protocol), value types and the ACC client protocol.

Implementations: `backend.pg_store.PostgresStore` (Postgres) and `tests.fakes.InMemoryStore`.
Every implementation takes an injectable clock `now: Callable[[], datetime]` in its constructor.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, ContextManager, Iterable, Protocol, runtime_checkable

from backend import item_kinds, submittal_revisions, submittal_rules
from backend.rfi_rounds import RfiRound
from backend.rfi_columns import extract_columns  # noqa: F401 - re-exported
from backend.rfi_rules import (  # noqa: F401 - re-exported: backend.store.X keeps working
    OPEN_STATUSES,
    TERMINAL_STATUSES,
    NON_TERMINAL_STATUSES,
    IGNORED_STATUSES,
    GROUP_WITH_NYA,
    GROUP_OPEN_OTHER,
    GROUP_CLOSED,
    VIEW_GROUPS,
    GROUP_KEYS,
    is_candidate,
    is_terminal,
    is_ignored,
    view_group,
    round_start,
    answered_as_reviewer,
    reopen_stamp,
    enters_with_nya,
    detail_stale_after,
    fallback_involved,
    fallback_in_scope,
    FIND_LIMIT,
    FIND_CANDIDATES,
    RFI_NUMBER_MAX,
    NUMBER_MATCH_KINDS,
    check_rfi_number,
    number_text,
    number_key,
    number_match,
    rank_number_matches,
)


# Activity / attachment-crawl signature of an RFI whose history must be re-read (it changed
# without a new updatedAt): never equal to a real signature, so the crawls pick it up.
STALE_SIGNATURE = "stale"
SYNC_KINDS = ("incremental", "full")
DECISIONS = ("accepted", "rejected", None)
OAUTH_STATE_TTL_SECONDS = 600
RUNNING_HEARTBEAT_SECONDS = 120
STALE_INCREMENTAL_SECONDS = 30 * 60
STALE_FULL_SECONDS = 36 * 3600
# sync run history (`sync_runs`, migration 19)
SYNC_RUN_STATUSES = ("running", "ok", "warning", "error", "interrupted")
SYNC_RUN_MAX_WARNINGS = 20
SYNC_RUN_WARNING_LEN = 300
SYNC_RUN_ERROR_LEN = 500  # = sync.MAX_ERROR_LEN
SYNC_RUN_KEEP_DAYS = {"incremental": 90, "full": 400}
SYNC_RUN_LIST_MAX = 200
SYNC_RUN_LIST_KEYS = ("id", "project_id", "platform_project_id", "kind", "trigger", "status",
                      "started_at", "finished_at", "changed", "error", "acc_calls",
                      "app_version", "warning_count", "stopped")
SYNC_RUN_DETAIL_KEYS = ("counts", "warnings", "durations_ms", "acc")


def clip_sync_run(warnings, error):
    """The stored form of a run's warnings and error (bounded row size)."""
    ws = [str(w)[:SYNC_RUN_WARNING_LEN] for w in list(warnings or [])[:SYNC_RUN_MAX_WARNINGS]]
    return ws, (None if error is None else str(error)[:SYNC_RUN_ERROR_LEN])


def sync_run_limit(limit) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = 50
    return max(1, min(SYNC_RUN_LIST_MAX, n))
# Scheduled incremental syncs run only in these Pacific hours ([start, end) local hour); outside
# them only a user's Sync now / on-open refresh syncs (the scheduler and health share this).
INCREMENTAL_SYNC_HOURS = (6, 20)
SYNC_TZ_NAME = "America/Los_Angeles"


def error_text(e: BaseException, limit: int | None = None) -> str:
    """An exception as short text for logs / run warnings / stored errors: its message, else its
    class name (an exception with no message still says what failed); cut to `limit` chars."""
    text = str(e) or type(e).__name__
    return text if limit is None else text[:limit]


def incremental_stale(now: datetime, last_ok: datetime | None,
                      hours: tuple[int, int] | None = INCREMENTAL_SYNC_HOURS) -> bool:
    """The last incremental success is too old. Inside the sync hours: older than
    STALE_INCREMENTAL_SECONDS. Outside them (and in the first STALE_INCREMENTAL_SECONDS after
    they open, before the first tick ran) nothing is scheduled, so the age is measured from the
    last close of the window: quiet nights never read as stale."""
    if last_ok is None:
        return True
    limit = timedelta(seconds=STALE_INCREMENTAL_SECONDS)
    if hours is None:
        return now - last_ok > limit
    from zoneinfo import ZoneInfo
    start, end = hours
    local = now.astimezone(ZoneInfo(SYNC_TZ_NAME))
    opened = local.replace(hour=start, minute=0, second=0, microsecond=0)
    if start <= local.hour < end and local - opened >= limit:
        return now - last_ok > limit
    close = local.replace(hour=end, minute=0, second=0, microsecond=0)
    if close > local:
        close -= timedelta(days=1)
    return close - last_ok > limit

PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
PROJECT_ROLES = ("pm", "staff")
PROJECT_STATUSES = ("setup", "active", "archived")
PROJECT_CONNECTORS = ("acc",)
PROJECT_UPDATE_KEYS = ("name", "status", "scope")
# Tables holding a project's data rows (column `project_id`). `register_existing` only counts
# them: registering an existing project never rewrites one of these rows.
PROJECT_DATA_TABLES = ("app_config", "review_decisions", "rfis", "sync_state", "user_visits",
                       "people", "attachment_crawl", "rfi_derived", "attribute_labels",
                       "catalog_fields", "catalog_options", "catalog_versions", "views",
                       "view_decisions", "highlight_rules", "internal_columns",
                       "internal_values", "directory_initials", "directory_people")
# The submittal tables (migration 22; `project_id` on every one). Not in PROJECT_DATA_TABLES:
# `register_existing` reports today's table set (submittals only exist after a project row
# does, so registering never finds any), and unregister keeps them like `rfis`.
# `project_row_counts` counts them too (after PROJECT_DATA_TABLES).
SUBMITTAL_DATA_TABLES = ("submittals", "submittal_derived", "submittal_crawl",
                         "submittal_lookups", "submittal_sync_state", "item_kind_state",
                         "submittal_revisions")
# The connection row (`acc_credentials`/`acc_identity`) of the single pre-projects install,
# until `register_existing` relabels it to the project's id.
LEGACY_CONNECTION_ID = "global"


# The scope of a new project: no extra condition (the view list is the NYA mark, R3); an
# empty `all` matches every row. Re-exported as
# `conditions.project.NYA_SCOPE`. Stored scopes are never rewritten.
NYA_SCOPE = {"v": 1, "kind": "rfi", "root": {"all": []}}


def default_scope() -> dict:
    return {"rfi": copy.deepcopy(NYA_SCOPE)}


# Condition builder: which path serves a project's views (`projects.conditions_mode`), and
# the versioned settings documents (`scope` lives on the project row, the others in
# app_config as {"version", "value"}) with the audit action of each.
# The legacy and shadow modes are retired: `conditions` is the only mode written; rows still
# on a retired value (the column default until the schema contract) are served as conditions.
CONDITIONS_MODES = ("legacy", "shadow", "conditions")
# Submittal settings never touch the `projects` row: `scope:submittal` lives in
# `item_kind_state` (its own version), the other two in app_config like the RFI documents.
SUBMITTAL_SCOPE_KEY = "scope:submittal"
SETTINGS_KEYS = ("scope", "received:rfi", "tag_sets:rfi", SUBMITTAL_SCOPE_KEY,
                 "tag_sets:submittal", "nya_parties:submittal", "nya_parties")
SETTINGS_AUDIT_ACTIONS = {"scope": "scope_updated", "received:rfi": "received_updated",
                          "tag_sets:rfi": "tag_sets_updated",
                          SUBMITTAL_SCOPE_KEY: "submittal_scope_updated",
                          "tag_sets:submittal": "tag_sets_updated",
                          "nya_parties:submittal": "nya_parties_updated",
                          "nya_parties": "nya_parties_updated"}
# `put_settings_docs(audit=...)` default: one row per document (SETTINGS_AUDIT_ACTIONS)
AUDIT_PER_KEY = object()
# settings documents that cannot be emptied (a scope always has a condition)
SETTINGS_REQUIRED = ("scope", SUBMITTAL_SCOPE_KEY)
ScopeFn = Callable[[dict], bool]


def check_conditions_mode(mode) -> None:
    """Only `conditions` may be written (ValueError "legacy mode is retired" otherwise)."""
    if mode != "conditions":
        raise ValueError("legacy mode is retired")


def check_settings_key(key) -> None:
    if key not in SETTINGS_KEYS:
        raise ValueError(f"invalid settings key {key!r}")


def check_new_project(project_id: str, connector: str) -> None:
    if not PROJECT_ID_RE.match(project_id or ""):
        raise ValueError(f"invalid project id {project_id!r}")
    if project_id == LEGACY_CONNECTION_ID:
        raise ValueError(f"project id {project_id!r} is reserved")
    if connector not in PROJECT_CONNECTORS:
        raise ValueError(f"unknown connector {connector!r}")


def check_project_name(name) -> str:
    name = str(name or "").strip()
    if not name:
        raise ValueError("project name is required")
    return name


def check_project_changes(changes: dict) -> None:
    if not changes or set(changes) - set(PROJECT_UPDATE_KEYS):
        raise ValueError(f"project changes must use only {PROJECT_UPDATE_KEYS}")
    if "status" in changes and changes["status"] not in PROJECT_STATUSES:
        raise ValueError(f"invalid project status {changes['status']!r}")
    if "name" in changes and not str(changes["name"] or "").strip():
        raise ValueError("project name is required")


PLATFORM_PROJECT_LOCKED = "platform_project_locked"
# compare-and-set refusal: the platform project or connection changed while identifying
CONNECTION_CHANGED = "connection_changed"
# app_config keys holding platform-project lookups (cleared when the platform project changes)
PLATFORM_CONFIG_PREFIXES = ("rfi_types", "locations")


def is_platform_config_key(key: str) -> bool:
    return any(key.startswith(p) for p in PLATFORM_CONFIG_PREFIXES)


SYNCABLE_STATUSES = ("setup", "active")


def is_syncable(project: dict | None, identity: dict | None) -> bool:
    """Status setup/active, a platform project set, and a connected, identified account."""
    return (bool(project) and project.get("status") in SYNCABLE_STATUSES
            and bool((project.get("connector_settings") or {}).get("project_id"))
            and bool(identity) and bool(identity.get("connected"))
            and bool(identity.get("user_id")))


def stored_kinds(value) -> list[str]:
    """A stored `projects.item_kinds` value as a list in `ALL_KINDS` order (none = RFIs), for
    `set_item_kinds`' compare-and-set."""
    value = value or [item_kinds.RFI]
    return [k for k in item_kinds.ALL_KINDS if k in value]


def kind_sync_health(store, project_id: str, kind: str) -> dict:
    """`store.sync_health` of one kind (RFI called without `item_kind`, as before kinds)."""
    if kind == item_kinds.RFI:
        return store.sync_health(project_id)
    return store.sync_health(project_id, item_kind=kind)


def enabled_sync_healths(store, project: dict) -> dict[str, dict]:
    """The sync health of every kind the project has switched on (`ALL_KINDS` order). A
    switched-off kind is left out: its sync state is kept but never goes stale or alerts."""
    return {k: kind_sync_health(store, project["id"], k)
            for k in item_kinds.enabled_kinds(project)}


def primary_sync_health(store, project: dict) -> dict:
    """The sync health shown for a project as a whole (admin health / overview / status, the
    connection's last sync): its landing kind's (RFIs while they are on, as before)."""
    return kind_sync_health(store, project["id"], item_kinds.landing_kind(project))


def normalize_platform_project_id(value) -> str:
    """The ACC project id without the Data Management "b." prefix."""
    pid = str(value or "").strip()
    return pid[2:] if pid.startswith("b.") else pid


def check_platform_project(hub_id, platform_project_id, name, region) -> dict:
    """The `connector_settings` to store, or ValueError naming the missing field."""
    settings = {"hub_id": str(hub_id or "").strip(),
                "project_id": normalize_platform_project_id(platform_project_id),
                "name": str(name or "").strip(), "region": str(region or "").strip()}
    labels = {"hub_id": "hub", "project_id": "platform project",
              "name": "platform project name", "region": "region"}
    for key, label in labels.items():
        if not settings[key]:
            raise ValueError(f"{label} is required")
    return settings


def normalize_emails(emails) -> list[str]:
    """Lowercased, trimmed, de-duplicated emails; None/blank entries skipped."""
    return sorted({e.strip().lower() for e in emails or () if e and e.strip()})


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")
MAX_EMAIL_LENGTH = 254


def check_email(email) -> str:
    """The member key: a trimmed, lowercased email address; anything else -> ValueError."""
    key = str(email or "").strip().lower()
    if not key:
        raise ValueError("email is required")
    if len(key) > MAX_EMAIL_LENGTH or not _EMAIL_RE.match(key):
        raise ValueError(f"invalid email address {key[:80]!r}")
    return key


def check_role(role: str) -> None:
    if role not in PROJECT_ROLES:
        raise ValueError(f"invalid project role {role!r}")


MAX_MEMBER_NAME_LENGTH = 200


def check_member_name(name) -> str:
    """A member's display name, trimmed ("" = not given); too long -> ValueError."""
    text = str(name or "").strip()
    if len(text) > MAX_MEMBER_NAME_LENGTH:
        raise ValueError(f"name is longer than {MAX_MEMBER_NAME_LENGTH} characters")
    return text


# ---------------------------------------------------------------- NYA firm list (migration 25)
# docs/superpowers/plans/2026-12-05-people-directory.md. Pure rules shared by both stores live
# in backend/firm_rules.py; the exceptions are here so the API layer maps them without
# importing a store.

FIRM_REVIEW_STATES = ("new", "kept", "excluded")
FIRM_STATUSES = ("active", "inactive", "left")
FIRM_REVIEW_BATCH_MAX = 2000
FIRM_LEASE_SECONDS = 120  # the refresh lease, renewed after every Graph page
FIRM_REFRESH_SOURCES = ("entra", "csv")
FIRM_REFRESH_OUTCOMES = ("ok", "warning", "error")


class PersonConflict(ValueError):
    """A people write refused for a reason the UI words: `code` (`person_on_projects`,
    `person_exists`, `no_link_candidate`, `oid_in_use`, ...) and the person concerned (`person`,
    the store's person dict or None). `str(e) == code`."""

    def __init__(self, code: str, person: dict | None = None):
        super().__init__(code)
        self.code = code
        self.person = person


class KindsChanged(Exception):
    """`set_item_kinds(..., expect=)`: the stored kinds are no longer the ones the caller read
    (another admin changed them meanwhile). Nothing was written."""

    def __init__(self):
        super().__init__("kinds_changed")


class StalePerson(Exception):
    """409: a person changed since the editor read it (`current` = the current row, or a list
    of them for a batch). Nothing was written."""

    def __init__(self, current):
        super().__init__("stale_person")
        self.current = current


@dataclass(frozen=True)
class FirmGuard:
    """Who asks for a firm status change (`firm_rules.status_refusal`): the caller's object id
    and emails, and the env Admins (`FIRM_ADMINS`)."""
    caller_oid: str
    caller_emails: frozenset[str]
    env_admins: frozenset[str]


class FirmStatusRefused(Exception):
    """A firm status change refused under the firm lock (`code`: `left_company`,
    `cannot_mark_self`, `last_admin`). Nothing was written."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InitialsTaken(ValueError):
    """Typed initials held by someone else: `str(e) == INITIALS_TAKEN` (callers matching the old
    ValueError keep working); `holder` = the holder's label (never an id or email), `project` =
    the project name where they hold it (None = NYA-wide firm initials)."""

    def __init__(self, holder: str, project: str | None = None):
        super().__init__("initials_taken")
        self.holder = holder
        self.project = project


class UnknownPerson(ValueError):
    """A Person value names an id that is not a person of the project (400 unknown_person);
    nothing was written."""

    def __init__(self):
        super().__init__("unknown_person")
        self.code = "unknown_person"


class PersonNotAssignable(ValueError):
    """A Person value adds someone who may not be added (`people_directory.assignable`):
    `code` person_inactive | person_former | person_unnamed, `person` = {label, status}
    (never an id or email). Nothing was written."""

    def __init__(self, code: str, person: dict):
        super().__init__(code)
        self.code = code
        self.person = person


class FirmRefreshBusy(Exception):
    """Another refresh holds the firm list lease."""


# Where a person's name came from, by trust. A source overwrites names from its own or a
# lower rank, never from a higher one ("export" = an ACC export imported by an admin;
# "activity" = RFI activity-log actors and people snapshots).
PEOPLE_SOURCES = {"seed": 0, "attachment": 1, "activity": 1, "export": 2}


def people_source_rank(source: str) -> int:
    try:
        return PEOPLE_SOURCES[source]
    except KeyError:
        raise ValueError(f"unknown people source {source!r}") from None


def clean_people(people: dict) -> dict[str, str]:
    """Drop blank ids/names; trim names."""
    out: dict[str, str] = {}
    for pid_, name in (people or {}).items():
        pid_ = str(pid_ or "").strip()
        name = str(name or "").strip()
        if pid_ and name:
            out[pid_] = name
    return out


@dataclass(frozen=True)
class Credentials:
    """Stored ACC OAuth tokens.

    `version` is the credential version: it increases on every credential write
    (`replace_connection` and each successful refresh in `refresh_locked`) and is used only
    for refresh staleness. It is NOT the connection generation
    (`get_acc_identity(project_id)["version"]`).
    """

    access_token: str = field(repr=False)  # never in a repr, log line or traceback
    refresh_token: str = field(repr=False)
    expires_at: datetime
    version: int


@dataclass(frozen=True)
class StoredRfi:
    data: dict
    first_seen_at: datetime
    became_candidate_at: datetime | None
    acc_updated_at: datetime | None
    has_detail: bool
    deleted_at: datetime | None
    # closed RFIs in the views (rfi_derived, migration 12); None = not written yet
    view_group: int | None = None  # noqa: F811 - a field (class scope), not the rule
    nya_first_seen_at: datetime | None = None
    nya_seen_source: str | None = None
    # when ACC refused the RFI as not visible (`set_history_inaccessible`); None = not marked
    history_inaccessible_at: datetime | None = None
    # First current involvement actually observed on an upsert, never a rule refresh.
    nya_observed_at: datetime | None = None
    # Review rounds (migration 30, `rfi_rounds`): the stored rounds of an RFI ACC reopened
    # (two or more, round order); () = one round (today's single row). Read with every row.
    rounds: tuple[RfiRound, ...] = ()
    # Set only on a table row of a multi-round RFI built by the view path
    # (`views.expand_rounds`): its `rfi_rounds.RoundView`; None = the RFI's own row.
    round_view: Any = None

    @property
    def ignored(self) -> bool:
        """Void/draft or not visible to NYA's account: in no view group (`is_ignored`)."""
        return is_ignored((self.data or {}).get("status"), self.history_inaccessible_at)


@dataclass
class DiscoveredField:
    """What sync saw of one custom field: inferred value kinds, option ids, the platform's name."""

    kinds: set[str]
    options: set[str]
    name: str | None = None

    def merge(self, other: "DiscoveredField") -> None:
        """Union kinds and options; the first non-None name is kept."""
        self.kinds |= other.kinds
        self.options |= other.options
        if self.name is None:
            self.name = other.name


# ---------------------------------------------------------------- submittals (migration 22)
# Parallel tables to the RFI ones: `submittals` (the neutral record), `submittal_derived` (view
# inputs only: parties, revisions, files, received / responded, the sticky NYA mark, group,
# 403 mark) and `submittal_crawl` (bookkeeping: signatures, read / attempt stamps, errors; never
# a view input, so a stamp never moves a cache). Every write is guarded by IS DISTINCT FROM.

@dataclass(frozen=True)
class StoredSubmittal:
    id: str
    data: dict
    number: str | None
    title: str | None
    state: str
    revision: int | None
    first_seen_at: datetime
    source_updated_at: datetime | None
    deleted_at: datetime | None
    has_detail: bool
    in_scope: bool
    view_group: int | None
    nya_first_seen_at: datetime | None
    inaccessible_at: datetime | None

    @property
    def ignored(self) -> bool:
        """Void / draft, or refused by the source (403): in no group, count or notice."""
        return submittal_rules.is_ignored(self.state, self.inaccessible_at is not None)


@dataclass(frozen=True)
class SubmittalUpsert:
    """One listed item as the sync writes it (`upsert_submittals`). `parties`: the list-level
    parties (stored shape); `took_part` / `view_group` / `in_scope` computed by the caller from
    `submittal_rules`; `seen_by`: the NYA party keys that matched (each tagged by the caller,
    e.g. "account:company:<id>"), unioned into `nya_seen_by`."""
    id: str
    data: dict
    number: str | None
    number_sort: str | None
    title: str | None
    state: str
    revision: int | None
    spec_section: str | None
    package: str | None
    due_date: Any
    required_on_site_date: Any
    source_updated_at: datetime | None
    parties: list[dict]
    in_scope: bool
    took_part: bool
    view_group: int | None
    seen_by: list[str] = field(default_factory=list)
    # the item's revision rows (`submittal_revisions.derive_revisions`); empty: none written
    revisions: tuple = ()


@dataclass(frozen=True)
class SubmittalDerivation:
    """A store-only re-derivation of one stored item (`apply_submittal_derivations`): sets the
    sticky mark when `took_part`, clears it only when `unmark` (the setup-party undo; never a
    sync), and writes the group, scope flag and Received / Responded dates."""
    id: str
    took_part: bool
    seen_by: list[str]
    view_group: int | None
    in_scope: bool
    received_at: datetime | None
    responded_at: datetime | None
    unmark: bool = False
    # the item's revision rows (`submittal_revisions.derive_revisions`); empty: none written
    revisions: tuple = ()


# `submittal_lookups` lists (no "parties" list: the NYA-parties picker reads stored parties)
SUBMITTAL_LOOKUP_LISTS = ("responses", "types", "specs", "packages", "states",
                          "company_names", "role_names")
# `item_kind_state` columns `set_kind_state` may write (`scope` / `scope_version` go through
# the `scope:submittal` settings document)
KIND_STATE_FIELDS = ("scope_hash", "involvement_hash", "account_parties", "company_role_known")
KIND_STATE_COLS = ("scope", "scope_version", "scope_hash", "involvement_hash",
                   "account_parties", "company_role_known", "updated_at", "updated_by")
# `get_submittal_derived` keys: the derived row, then the crawl bookkeeping row
SUBMITTAL_DERIVED_COLS = ("parties", "revisions", "files", "received_at", "responded_at",
                          "nya_first_seen_at", "nya_seen_source", "nya_seen_account",
                          "nya_observed_at", "nya_seen_by", "view_group", "inaccessible_at")
SUBMITTAL_CRAWL_COLS = ("detail_sig", "detail_read_at", "detail_attempted_at", "detail_error",
                        "files_sig", "files_read_at", "files_error", "nya_last_seen_at")
# the submittal-only columns of `submittal_sync_state` (one row carries them: kind = 'full')
SUBMITTAL_SYNC_EXTRA_COLS = ("detail_complete_at", "uncapped_detail_on")
SYNC_ITEM_KINDS = item_kinds.ALL_KINDS


def check_sync_item_kind(item_kind) -> None:
    if item_kind not in SYNC_ITEM_KINDS:
        raise ValueError(f"unknown item kind {item_kind!r}")


def check_state_kind(kind) -> None:
    """`item_kind_state` holds the non-RFI kinds only (RFIs keep the `projects` columns)."""
    if kind not in item_kinds.ALL_KINDS or kind == item_kinds.RFI:
        raise ValueError(f"no kind state for {kind!r}")


def check_kind_state_fields(fields: dict) -> dict:
    bad = sorted(set(fields) - set(KIND_STATE_FIELDS))
    if bad:
        raise ValueError(f"unknown kind state fields {bad}")
    out = dict(fields)
    if "account_parties" in out:
        out["account_parties"] = normalize_account_parties(out["account_parties"])
    if "company_role_known" in out and out["company_role_known"] is not None:
        out["company_role_known"] = bool(out["company_role_known"])
    return out


def normalize_account_parties(parties) -> list[dict] | None:
    """`[(kind, id)]` or `[{kind, id}]` -> `[{kind, id}]` sorted and de-duplicated (None stays
    None), so the same set always stores the same JSON."""
    if parties is None:
        return None
    keys = set()
    for p in parties:
        kind, pid = (p.get("kind"), p.get("id")) if isinstance(p, dict) else tuple(p)
        if not (isinstance(kind, str) and kind and isinstance(pid, str) and pid):
            raise ValueError("an account party needs a kind and an id")
        keys.add((kind, pid))
    return [{"kind": k, "id": i} for k, i in sorted(keys)]


def check_lookup_lists(lists: dict) -> None:
    bad = sorted(set(lists) - set(SUBMITTAL_LOOKUP_LISTS))
    if bad:
        raise ValueError(f"unknown submittal lookup lists {bad}")


# Company / role names in `submittal_lookups` (`company_names` / `role_names`, entries
# `{"name", "source"}`): a name is written by `set_party_names` only over one of the same or a
# lower rank. "history" = the RFI activity log (`history_names.party_names`).
PARTY_NAME_SOURCES = {"learned": 0, "history": 1, "export": 2, "admin": 3, "payload": 4}
PARTY_NAME_KINDS = ("company", "role")


def party_name_rank(source) -> int:
    return PARTY_NAME_SOURCES.get(source, -1) if isinstance(source, str) else -1


def check_party_names(kind, source) -> None:
    if kind not in PARTY_NAME_KINDS:
        raise ValueError(f"unknown party kind {kind!r}")
    if source not in PARTY_NAME_SOURCES:
        raise ValueError(f"unknown party name source {source!r}")


def plan_party_names(stored: dict, names: dict, source: str) -> tuple[dict, int]:
    """(the new name list, names added or changed): `stored` + `names` from `source`, each
    written over the same or a lower rank; blank ids / names ignored."""
    rank = PARTY_NAME_SOURCES[source]
    out = dict(stored or {})
    changed = 0
    for pid, name in (names or {}).items():
        pid = str(pid or "").strip()
        name = " ".join(str(name or "").split())
        if not pid or not name:
            continue
        have = out.get(pid)
        have_src = have.get("source") if isinstance(have, dict) else None
        if isinstance(have, dict) and party_name_rank(have_src) > rank:
            continue
        new = {"name": name, "source": source}
        if have != new:
            out[pid] = new
            changed += 1
    return out, changed


def keep_history_names(stored: dict | None, new: dict | None) -> dict:
    """A replaced `company_names` / `role_names` list (the submittal sync rebuilds it from
    payload > admin > export > learned) keeping the stored "history" names it would drop: an id
    the new list leaves out or names only as "learned" keeps its history name."""
    out = dict(new or {})
    for pid, v in (stored or {}).items():
        if not (isinstance(v, dict) and v.get("source") == "history"):
            continue
        have = out.get(pid)
        if have is None or (isinstance(have, dict) and party_name_rank(have.get("source"))
                            < PARTY_NAME_SOURCES["history"]):
            out[pid] = dict(v)
    return out


def submittal_stored_data(data: dict) -> dict:
    """The record JSON as stored: the raw payload's per-user keys removed (Task 5 strips them
    too; the store never keeps them whoever wrote the row)."""
    from backend.sources.submittals import strip_raw

    out = dict(data or {})
    source = out.get("source")
    if isinstance(source, dict) and isinstance(source.get("raw"), dict):
        out["source"] = {**source, "raw": strip_raw(source["raw"])}
    return out


def submittal_content(data: dict) -> dict:
    """What the upsert guard compares: the record without `source.raw` (a raw-only change,
    e.g. an audit date, writes nothing; the raw rides along with a real change)."""
    out = dict(data or {})
    source = out.get("source")
    if isinstance(source, dict):
        out["source"] = {k: v for k, v in source.items() if k != "raw"}
    return out


def union_seen_by(old, new) -> list[str] | None:
    """`nya_seen_by` after a write: the sorted union (None when both are empty)."""
    keys = set(old or ()) | set(new or ())
    return sorted(keys) or None


@dataclass(frozen=True)
class SubmittalRow:
    """One submittal as the view path reads it (`item_rows_versioned`, `item_view_rows`,
    `get_submittal_row`, the decision's `evaluate`): the record (its `data` without
    `source.raw`) plus the derived view inputs, from one joined read (no per-row derived
    read on the view path). `files_count` / `file_names`: the stored files list's length and
    its entries' names (string names only, in stored order)."""
    item: StoredSubmittal
    parties: list[dict]
    revisions: list[dict] | None
    received_at: datetime | None
    responded_at: datetime | None
    files_count: int
    file_names: tuple[str, ...]
    # One table row per revision (migration 26, `submittal_revisions`): the row key and the
    # revision row's own values; `received_at` / `responded_at` above are the revision row's.
    # No defaults: a table-row read always sets them. Item-level reads (`item_rows_live`)
    # build rows with `item_level` (empty `row_key`, `revision_no` None), which the table-row
    # path never receives (`views._SubmittalItem` refuses an empty key).
    row_key: str
    revision_no: int | None
    is_current: bool
    rev_nya_first_seen_at: datetime | None
    rev_view_group: int | None
    rev_first_seen_at: datetime | None

    @classmethod
    def item_level(cls, item: StoredSubmittal, parties: list[dict],
                   revisions: list[dict] | None, received_at: datetime | None,
                   responded_at: datetime | None, files_count: int,
                   file_names: tuple[str, ...]) -> "SubmittalRow":
        """One row per submittal (no revision row: the item's own derived values)."""
        return cls(item, parties, revisions, received_at, responded_at, files_count,
                   file_names, "", None, True, None, None, None)

    @property
    def rev_ignored(self) -> bool:
        """This table row is ignored (`submittal_revisions.row_ignored`): void or refused
        items blank every row, a draft item its current row only."""
        return submittal_revisions.row_ignored(
            self.item.state, self.item.inaccessible_at is not None, self.is_current)


def submittal_view_data(data: dict) -> dict:
    """The record JSON the view path sees: `source.raw` removed (SQL `data #- '{source,raw}'`;
    the detail route reads the raw payload through `get_submittal`)."""
    out = dict(data or {})
    source = out.get("source")
    if isinstance(source, dict) and "raw" in source:
        out["source"] = {k: v for k, v in source.items() if k != "raw"}
    return out


def submittal_file_names(files) -> tuple[int, tuple[str, ...]]:
    """`(files_count, file_names)` of a stored `submittal_derived.files` list (None = [])."""
    files = files if isinstance(files, list) else []
    return len(files), tuple(f["name"] for f in files
                             if isinstance(f, dict) and isinstance(f.get("name"), str))


# `item_health(project_id, "submittal")` keys (counts)
SUBMITTAL_HEALTH_KEYS = ("detail_unread", "detail_failing", "files_failing", "gone",
                         "inaccessible", "revision_rows_missing")
# app_config keys without a `:submittal` suffix that are submittal view inputs too (moved
# into the submittal context part of `view_generation`): "What counts as NYA" and its members
SUBMITTAL_SHARED_CONFIG_KEYS: tuple[str, ...] = ("nya_parties", "nya_parties_known")


def check_view_kind(kind) -> None:
    """A kind the kind-addressed reads (`item_*`, `view_generation`, `internal_stamp`,
    `decide_view_atomic`) know; else ValueError."""
    if kind not in item_kinds.ALL_KINDS:
        raise ValueError(f"unknown item kind {kind!r}")


def kind_config_key(key: str) -> str | None:
    """The non-RFI kind an `app_config` key belongs to (`<name>:<kind>`), else None (RFI)."""
    for kind in item_kinds.ALL_KINDS:
        if kind != item_kinds.RFI and key.endswith(":" + kind):
            return kind
    return None


NO_KIND_ON = "no_kind_on"


def checked_item_kinds(kinds) -> list[str]:
    """`set_item_kinds` / `create_project` input -> the stored list (`ALL_KINDS` order; `rfi`
    only when given: a list without it means RFIs off). An unknown kind or a non-list ->
    ValueError; an empty list -> ValueError("no_kind_on") (at least one kind stays on)."""
    if isinstance(kinds, (str, bytes)) or not isinstance(kinds, (list, tuple, set, frozenset)):
        raise ValueError("item kinds must be a list")
    bad = sorted(str(k) for k in kinds if k not in item_kinds.ALL_KINDS)
    if bad:
        raise ValueError(f"unknown item kinds {bad}")
    out = [k for k in item_kinds.ALL_KINDS if k in kinds]
    if not out:
        raise ValueError(NO_KIND_ON)
    return out


def plan_submittal_derivation(row: "SubmittalDerivation", now: datetime, user: str | None,
                              mark, source, account, observed, seen_by
                              ) -> tuple[Any, Any, Any, Any, list[str] | None]:
    """(mark, source, account, observed at, seen_by) after a re-derivation of one item from
    its stored values: `unmark` clears the mark (and its keys: the new `seen_by` replaces the
    stored one); a new `took_part` sets it (source "list": the stored parties); otherwise the
    mark stays and `seen_by` is unioned. Never sets `observed at` (not an observation)."""
    if row.unmark:
        return None, None, None, None, union_seen_by((), row.seen_by)
    keys = union_seen_by(seen_by, row.seen_by)
    if row.took_part and mark is None:
        return now, "list", user, observed, keys
    return mark, source, account, observed, keys


def files_sig_base(revision: int | None, source_updated_at: datetime | None) -> str:
    """The part of a files signature the store can compute (`submittal_rules.files_sig` with
    no extra times): a stored signature that is this or starts with it + "|" is current."""
    return submittal_rules.files_sig(revision, source_updated_at)


def files_sig_current(stored: str | None, revision, source_updated_at) -> bool:
    base = files_sig_base(revision, source_updated_at)
    return stored is not None and (stored == base or stored.startswith(base + "|"))


def rank_submittal_matches(rows: Iterable["StoredSubmittal"], text: str,
                           limit: int = FIND_LIMIT, *,
                           keep: Iterable[str] = ()) -> list["StoredSubmittal"]:
    """Live, not ignored, numbered items matching `text`: exact number first, then number
    prefix, then title contains (case-folded); within each by number, then id. Unnumbered
    items are never found (they have no number to link). `keep`: ids of items with a marked
    earlier revision row, found while draft (`submittal_revisions.item_hidden`)."""
    keep = frozenset(keep)
    q = (text or "").strip().lower()
    if not q:
        return []

    def rank(s: StoredSubmittal) -> int | None:
        num = (s.number or "").lower()
        if num == q:
            return 0
        if num.startswith(q):
            return 1
        if q in (s.title or "").lower():
            return 2
        return None

    hits = [(r, s) for s in rows if s.number and s.deleted_at is None
            and not submittal_revisions.item_hidden(s.state, s.inaccessible_at is not None,
                                                    s.id in keep)
            for r in [rank(s)] if r is not None]
    hits.sort(key=lambda h: (h[0], h[1].number, h[1].id))
    return [s for _, s in hits[:max(0, int(limit))]]


# ---------------------------------------------------------------- field catalog rules
# Shared by every Store implementation: each one locks the project's catalog (the
# `catalog_versions` row), reads the rows, plans with the pure functions below, then writes
# the planned rows and bumps the version, all in one transaction.

logger = logging.getLogger(__name__)


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()  # "leave unchanged" for update_catalog_field / update_catalog_option
CATALOG_ITEM_KINDS = item_kinds.ALL_KINDS
MAX_CATALOG_NAME_LENGTH = 120
# set_catalog_names source -> the column it writes (manual names: `update_catalog_field` /
# `update_catalog_option`, the editor)
CATALOG_NAME_COLUMNS = {"import": "name_import", "sync": "name_sync"}
CATALOG_FIELD_COLS = ("field_key", "origin", "name_sync", "name_import", "name_manual",
                      "value_kind", "hidden", "first_seen_at", "last_seen_at", "updated_at",
                      "updated_by")
CATALOG_OPTION_COLS = ("field_key", "option_id", "name_sync", "name_import", "name_manual",
                       "hidden", "first_seen_at", "last_seen_at", "updated_at", "updated_by")


def check_item_kind(kind) -> None:
    if kind not in CATALOG_ITEM_KINDS:
        raise ValueError(f"unknown item kind {kind!r}")


def check_catalog_name(name) -> str:
    """Trimmed; 1-120 characters; no control (or other `C*` category) characters."""
    if not isinstance(name, str):
        raise ValueError("invalid_name")
    name = name.strip()
    if not 1 <= len(name) <= MAX_CATALOG_NAME_LENGTH or any(
            unicodedata.category(c)[0] == "C" for c in name):
        raise ValueError("invalid_name")
    return name


def fold_name(s) -> str:
    """Folding for duplicate names and option-text matching (case and spacing only)."""
    return " ".join(str(s or "").split()).lower()


def widen_kind(stored: str, seen: Iterable[str]) -> str:
    """The value kind after seeing `seen`: unchanged when nothing was seen or everything seen
    equals it, the seen kind when only `unknown` was stored and one kind was seen, else
    `text` (the kind every value can be shown as). A stored `number` seen only as `date`
    becomes `date`: before epoch-millisecond values were read as dates such a field was
    recorded as a number, and a rescan of its (all-date) values corrects it. This is safe for
    real number fields because a number only infers as `date` when it is a 13-digit epoch at
    exactly midnight UTC (`fields.epoch_ms_date`), which ordinary numbers and codes are not; a
    `date` field later seen as `number` widens to `text` (never back to `number`: a true date
    field could then show its dates as plain numbers)."""
    seen = set(seen)
    if not seen or seen == {stored}:
        return stored
    if (stored == "unknown" and len(seen) == 1) or (stored == "number" and seen == {"date"}):
        return next(iter(seen))
    return "text"


def catalog_display_name(row: dict | None) -> str | None:
    """First non-empty of `name_manual` > `name_import` > `name_sync`, else None."""
    if not row:
        return None
    for col in ("name_manual", "name_import", "name_sync"):
        if row.get(col):
            return row[col]
    return None


def _valid_name(name) -> str | None:
    try:
        return check_catalog_name(name)
    except ValueError:
        return None


def _new_field(key: str, now: datetime, by: str, origin: str = "custom",
               value_kind: str = "unknown") -> dict:
    return {"field_key": key, "origin": origin, "name_sync": None, "name_import": None,
            "name_manual": None, "value_kind": value_kind, "hidden": False,
            "first_seen_at": None, "last_seen_at": None, "updated_at": now, "updated_by": by}


def _new_option(key: str, option_id: str, now: datetime, by: str) -> dict:
    return {"field_key": key, "option_id": option_id, "name_sync": None, "name_import": None,
            "name_manual": None, "hidden": False, "first_seen_at": None, "last_seen_at": None,
            "updated_at": now, "updated_by": by}


# A catalog row's `last_seen_at` moves forward only once it is this much older than the new
# sighting: every sync sees the same fields, and rewriting each row on each sync (only the
# seen time differing) moved `view_generation` and so dropped every built view.
CATALOG_SEEN_RESOLUTION = timedelta(days=1)


def _seen(row: dict, seen_at: datetime) -> tuple[dict, bool]:
    """`row` with its seen times moved to `seen_at`; True when that filled a never-seen row
    (counts as a change; a later `last_seen_at` alone does not). `last_seen_at` moves only
    when `seen_at` is at least `CATALOG_SEEN_RESOLUTION` later (else the row is unchanged)."""
    new = dict(row)
    filled = new["first_seen_at"] is None
    if filled:
        new["first_seen_at"] = seen_at
    last = new["last_seen_at"]
    if last is None or seen_at - last >= CATALOG_SEEN_RESOLUTION:
        new["last_seen_at"] = seen_at
    return new, filled


def plan_discovered(fields: dict[str, dict], options: dict[tuple[str, str], dict],
                    discovered: dict[str, "DiscoveredField"], seen_at: datetime,
                    now: datetime) -> tuple[list[dict], list[dict], int]:
    """Rows to upsert for `record_discovered` and how many were inserted or changed."""
    from backend.acc.fields import custom_key_allowed  # acc.fields imports this module

    out_fields: list[dict] = []
    out_options: list[dict] = []
    changed = 0
    for key, found in discovered.items():
        if not isinstance(key, str) or not custom_key_allowed(key):
            logger.info("catalog: skipped discovered field key %r (built-in or reserved)", key)
            continue
        row = fields.get(key)
        if row is not None and row["origin"] != "custom":
            continue
        base = row or _new_field(key, now, "sync")
        new = dict(base)
        new["value_kind"] = widen_kind(base["value_kind"], found.kinds)
        name = _valid_name(found.name)
        if name is not None:
            new["name_sync"] = name
        new, filled = _seen(new, seen_at)
        if row is None or filled or any(new[c] != row[c] for c in ("value_kind", "name_sync")):
            changed += 1
            new["updated_at"], new["updated_by"] = now, "sync"
        if new != row:
            out_fields.append(new)
        for oid in sorted(o for o in found.options if isinstance(o, str) and o.strip()):
            orow = options.get((key, oid))
            onew, filled = _seen(orow or _new_option(key, oid, now, "sync"), seen_at)
            if orow is None or filled:
                changed += 1
                onew["updated_at"], onew["updated_by"] = now, "sync"
            if onew != orow:
                out_options.append(onew)
    return out_fields, out_options, changed


def plan_names(fields: dict[str, dict], options: dict[tuple[str, str], dict], source: str,
               field_names: dict, option_names: dict, by: str, now: datetime,
               clear: dict | None = None
               ) -> tuple[list[dict], list[dict], dict[str, int]]:
    """Rows to upsert for `set_catalog_names` and the changed counts. Unknown source ->
    ValueError; built-in/reserved keys, blank ids and invalid names are skipped. `clear`
    (`{"fields": {key: expected name}, "options": {key: {option id: expected name}}}`)
    empties `name_<source>` of rows that still hold the expected name (`_plan_clear`)."""
    from backend.acc.fields import custom_key_allowed

    if source not in CATALOG_NAME_COLUMNS:
        raise ValueError(f"unknown name source {source!r}")
    col = CATALOG_NAME_COLUMNS[source]
    new_fields: dict[str, dict] = {}
    new_options: dict[tuple[str, str], dict] = {}
    counts = {"fields": 0, "options": 0}
    for key, name in (field_names or {}).items():
        key, name = str(key or "").strip(), _valid_name(name)
        if name is None or not custom_key_allowed(key):
            continue
        row = fields.get(key)
        if row is not None and row["origin"] != "custom":
            continue
        if row is None or row[col] != name:
            new = dict(row or _new_field(key, now, by))
            new[col], new["updated_at"], new["updated_by"] = name, now, by
            new_fields[key] = new
            counts["fields"] += 1
    for key, labels in (option_names or {}).items():
        key = str(key or "").strip()
        if (not custom_key_allowed(key) or not isinstance(labels, dict)
                or fields.get(key, {}).get("origin", "custom") != "custom"):
            continue
        for oid, name in labels.items():
            oid, name = str(oid or "").strip(), _valid_name(name)
            if not oid or name is None:
                continue
            if key not in fields and key not in new_fields:  # an option names it first
                new_fields[key] = _new_field(key, now, by)
            orow = options.get((key, oid))
            if orow is None or orow[col] != name:
                new = dict(orow or _new_option(key, oid, now, by))
                new[col], new["updated_at"], new["updated_by"] = name, now, by
                new_options[(key, oid)] = new
                counts["options"] += 1
    _plan_clear(fields, options, col, clear or {}, by, now, new_fields, new_options, counts)
    return list(new_fields.values()), list(new_options.values()), counts


def _plan_clear(fields, options, col, clear: dict, by, now, new_fields, new_options,
                counts) -> None:
    """Compare-and-clear: `col` of an existing custom row set to None only while it still
    holds the expected name (a name written since is kept). Rows named in this same call are
    left alone."""
    def cleared(row, expected):
        if row is None or not isinstance(expected, str) or row[col] != expected:
            return None
        new = dict(row)
        new[col], new["updated_at"], new["updated_by"] = None, now, by
        return new

    for key, expected in (clear.get("fields") or {}).items():
        row = fields.get(key)
        if key in new_fields or (row is not None and row["origin"] != "custom"):
            continue
        if (new := cleared(row, expected)) is not None:
            new_fields[key] = new
            counts["fields"] += 1
    for key, labels in (clear.get("options") or {}).items():
        if not isinstance(labels, dict):
            continue
        for oid, expected in labels.items():
            if (key, oid) in new_options:
                continue
            if (new := cleared(options.get((key, oid)), expected)) is not None:
                new_options[(key, oid)] = new
                counts["options"] += 1


def _visible_name(name: str | None, hidden: bool) -> str | None:
    return fold_name(name) if name and not hidden else None


def _kind_builtins(item_kind: str) -> tuple[tuple[dict, ...], Callable[[dict], str]]:
    """(the kind's built-in fields, built-in -> stored value kind): RFI today's
    `BUILTIN_RFI_FIELDS` / `builtin_value_kind`; submittal `submittal_fields.BUILTIN_FIELDS`
    with their written-out value kinds."""
    if item_kind == "submittal":
        from backend.submittal_fields import BUILTIN_FIELDS
        return BUILTIN_FIELDS, lambda spec: spec["value_kind"]
    from backend.acc.fields import BUILTIN_RFI_FIELDS, builtin_value_kind
    return BUILTIN_RFI_FIELDS, lambda spec: builtin_value_kind(spec["key"], spec["type"])


def plan_field_update(fields: dict[str, dict], key: str, name, hidden, by: str,
                      now: datetime, *, item_kind: str = "rfi"
                      ) -> tuple[dict | None, dict, dict]:
    """(row to upsert or None when nothing changes, before, after) for
    `update_catalog_field`; before/after are `{name, hidden}`. Unknown custom key ->
    KeyError; a name for a built-in or an invalid name -> ValueError; a duplicate visible
    name (folded; built-ins included) -> DuplicateName. Built-ins are the `item_kind`'s
    (a submittal built-in can be hidden, never renamed)."""
    from backend.errors import DuplicateName

    builtins, value_kind = _kind_builtins(item_kind)
    builtin_names = {f["key"]: f["name"] for f in builtins}
    row = fields.get(key)
    if key in builtin_names:
        if name is not UNSET:
            raise ValueError("builtin_name")
        spec = next(f for f in builtins if f["key"] == key)
        base = row or _new_field(key, now, by, "builtin", value_kind(spec))
        shown = lambda r: builtin_names[key]  # noqa: E731
    else:
        if row is None or row["origin"] != "custom":
            raise KeyError(key)
        base = row
        shown = catalog_display_name
    new = dict(base)
    if name is not UNSET:
        new["name_manual"] = None if name is None else check_catalog_name(name)
    if hidden is not UNSET:
        if not isinstance(hidden, bool):
            raise ValueError("hidden must be a boolean")
        new["hidden"] = hidden
    before = {"name": shown(base), "hidden": bool(base["hidden"])}
    after = {"name": shown(new), "hidden": bool(new["hidden"])}
    if all(new[c] == base[c] for c in ("name_manual", "hidden")):
        return None, before, after
    folded = _visible_name(after["name"], after["hidden"])
    if folded is not None and folded != _visible_name(before["name"], before["hidden"]):
        others = {k: _visible_name(n, bool((fields.get(k) or {}).get("hidden")))
                  for k, n in builtin_names.items()}
        others.update({k: _visible_name(catalog_display_name(r), bool(r["hidden"]))
                       for k, r in fields.items() if r["origin"] == "custom"})
        others.pop(key, None)
        if folded in others.values():
            raise DuplicateName(after["name"], "field")
    new["updated_at"], new["updated_by"] = now, by
    return new, before, after


def plan_option_update(fields: dict[str, dict], options: dict[tuple[str, str], dict],
                       key: str, option_id: str, name, hidden, by: str, now: datetime, *,
                       item_kind: str = "rfi") -> tuple[dict | None, dict, dict]:
    """As `plan_field_update` for one option of a custom field. Built-in field (of any kind:
    submittal built-in options come from the lookups and are not editable), unknown field or
    option -> KeyError; a duplicate visible name among the field's other options ->
    DuplicateName."""
    from backend.errors import DuplicateName

    field = fields.get(key)
    row = options.get((key, option_id))
    if field is None or field["origin"] != "custom" or row is None:
        raise KeyError(option_id if field is not None else key)
    new = dict(row)
    if name is not UNSET:
        new["name_manual"] = None if name is None else check_catalog_name(name)
    if hidden is not UNSET:
        if not isinstance(hidden, bool):
            raise ValueError("hidden must be a boolean")
        new["hidden"] = hidden
    before = {"name": catalog_display_name(row), "hidden": bool(row["hidden"])}
    after = {"name": catalog_display_name(new), "hidden": bool(new["hidden"])}
    if all(new[c] == row[c] for c in ("name_manual", "hidden")):
        return None, before, after
    folded = _visible_name(after["name"], after["hidden"])
    if folded is not None and folded != _visible_name(before["name"], before["hidden"]):
        if any(_visible_name(catalog_display_name(o), bool(o["hidden"])) == folded
               for (k, oid), o in options.items() if k == key and oid != option_id):
            raise DuplicateName(after["name"], "option")
    new["updated_at"], new["updated_by"] = now, by
    return new, before, after


def catalog_audit_detail(key: str, option_id: str | None, before: dict, after: dict) -> dict:
    detail: dict = {"key": key}
    if option_id is not None:
        detail["option"] = option_id
    detail.update({"before": before, "after": after})
    return detail


# ---------------------------------------------------------------- saved views
# Shared by every Store implementation: each one locks the project row, reads the project's
# views, plans with the pure functions below and writes the planned row(s), all in one
# transaction. Names are unique (`fold_name`) among a kind's shared views and among one
# owner's private views of that kind.

VIEW_VISIBILITIES = ("private", "shared")
VIEW_UPDATE_KEYS = ("name", "visibility", "filter", "base_filter", "query", "columns")
VIEW_COLS = ("id", "item_kind", "name", "visibility", "owner_key", "filter", "base_filter",
             "query", "columns", "position", "version", "created_at", "created_by",
             "updated_at", "updated_by")
VIEW_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MAX_PRIVATE_VIEWS = 50
TOO_MANY_PRIVATE_VIEWS = "too_many_private_views"


@dataclass(frozen=True)
class ViewDecision:
    rfi_id: str
    view_id: str
    decision: str | None  # None = cleared (tombstone)
    signature: str | None
    version: int
    decided_at: datetime
    decided_by: str  # "<oid>|<upn>"


def new_view_id(name) -> str:
    """Slug of `name` (`[a-z0-9-]`, at most 40 characters; "view" when nothing is left) plus
    6 random hex digits, so a generated id is never reused."""
    ascii_name = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.decode().lower()).strip("-")
    return f"{slug[:40].strip('-') or 'view'}-{secrets.token_hex(3)}"


MAX_VIEW_COLUMNS = 300
MAX_COLUMN_TEXT = 200
VIEW_COLUMN_PROPS = ("key", "label", "type", "order", "enabled", "category")


def _column_text(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_COLUMN_TEXT


def _column_order(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _column_ok(c: object) -> bool:
    if isinstance(c, str):
        return _column_text(c)
    return (isinstance(c, dict) and _column_text(c.get("key"))
            and all(c.get(k) is None or _column_text(c[k]) for k in ("label", "type", "category"))
            and (c.get("order") is None or _column_order(c["order"])))


def view_columns_ok(columns: object) -> bool:
    """View columns: ConfigTab's field objects (`{key, label, type, enabled, order}`, the
    shape the frontend reads and writes) or plain keys (older rows): at most
    MAX_VIEW_COLUMNS, text of at most MAX_COLUMN_TEXT, a finite number as the order."""
    return (isinstance(columns, list) and len(columns) <= MAX_VIEW_COLUMNS
            and all(_column_ok(c) for c in columns))


def normalize_view_columns(columns: object) -> list[dict]:
    """Columns as stored: field objects with only VIEW_COLUMN_PROPS, in `order` (stable; a
    missing or bad order, or a plain key - enabled - counts as its list position), renumbered
    1..n, one per key (the first wins); `enabled` is a bool (absent = off, as the legacy table
    shows it). Lenient: invalid entries and props are dropped, never an error."""
    entries: list[tuple[float, int, dict]] = []
    seen: set[str] = set()
    for i, c in enumerate(columns if isinstance(columns, list) else []):
        if isinstance(c, str):
            col = {"key": c, "enabled": True}
        elif isinstance(c, dict):
            col = {k: c[k] for k in ("key", "label", "type", "category") if _column_text(c.get(k))}
            col["enabled"] = bool(c.get("enabled"))
        else:
            continue
        key = col.get("key")
        if not _column_text(key) or key in seen:
            continue
        seen.add(key)
        order = c.get("order") if isinstance(c, dict) else None
        entries.append((float(order) if _column_order(order) else float(i + 1), i, col))
    entries.sort(key=lambda e: (e[0], e[1]))
    out = []
    for pos, (_, _, col) in enumerate(entries, start=1):
        row = {"key": col["key"]}
        row.update({k: col[k] for k in ("label", "type") if k in col})
        row.update(order=pos, enabled=col["enabled"])
        if "category" in col:
            row["category"] = col["category"]
        out.append(row)
    return out


def _check_view(row: dict) -> dict:
    """`row` with its name trimmed; any invalid part -> ValueError."""
    row = dict(row, name=check_catalog_name(row.get("name")))
    if row.get("visibility") not in VIEW_VISIBILITIES:
        raise ValueError(f"invalid view visibility {row.get('visibility')!r}")
    if row["visibility"] == "private" and (not row.get("owner_key")
                                           or row.get("base_filter") is not None):
        raise ValueError("a private view needs an owner and has no base filter")
    if not isinstance(row.get("filter"), dict) or not (
            row.get("base_filter") is None or isinstance(row["base_filter"], dict)):
        raise ValueError("view filters must be objects")
    if not isinstance(row.get("query"), str):
        raise ValueError("view query must be text")
    if not view_columns_ok(row.get("columns")):
        raise ValueError("view columns must be a list of fields with a key")
    row["columns"] = normalize_view_columns(row["columns"])
    if row.get("owner_key") is not None and not isinstance(row["owner_key"], str):
        raise ValueError("view owner must be text")
    return row


def _check_view_place(views: list[dict], row: dict) -> None:
    """DuplicateName within `row`'s group (same kind; shared, or the owner's private views);
    a private view beyond MAX_PRIVATE_VIEWS -> ValueError(TOO_MANY_PRIVATE_VIEWS)."""
    from backend.errors import DuplicateName

    group = [v for v in views
             if v["id"] != row["id"] and v["item_kind"] == row["item_kind"]
             and v["visibility"] == row["visibility"]
             and (row["visibility"] == "shared" or v["owner_key"] == row["owner_key"])]
    if any(fold_name(v["name"]) == fold_name(row["name"]) for v in group):
        raise DuplicateName(row["name"], "view")
    if row["visibility"] == "private" and len(group) >= MAX_PRIVATE_VIEWS:
        raise ValueError(TOO_MANY_PRIVATE_VIEWS)


def _next_shared_position(views: list[dict], kind: str) -> int:
    return max((v["position"] for v in views
                if v["item_kind"] == kind and v["visibility"] == "shared"), default=-1) + 1


def plan_new_view(views: list[dict], kind: str, view: dict, by: str, now: datetime) -> dict:
    """The full row for `create_view`, given the project's views (all kinds). A given `id` is
    used verbatim (an existing or malformed one -> ValueError), else `new_view_id`. Missing
    `query`/`columns`/`base_filter` default to ""/[]/None; `position` to after the last
    shared view (0 for a private one)."""
    check_item_kind(kind)
    view_id = view.get("id") or new_view_id(view.get("name"))
    if not isinstance(view_id, str) or not VIEW_ID_RE.match(view_id):
        raise ValueError(f"invalid view id {view_id!r}")
    if any(v["id"] == view_id for v in views):
        raise ValueError(f"view {view_id!r} already exists")
    position = view.get("position")
    if position is None:
        position = (_next_shared_position(views, kind)
                    if view.get("visibility") == "shared" else 0)
    if not isinstance(position, int) or isinstance(position, bool):
        raise ValueError("view position must be a number")
    row = _check_view({
        "id": view_id, "item_kind": kind, "name": view.get("name"),
        "visibility": view.get("visibility"), "owner_key": view.get("owner_key"),
        "filter": view.get("filter"), "base_filter": view.get("base_filter"),
        "query": view.get("query", ""), "columns": view.get("columns", []),
        "position": position, "version": 1, "created_at": now, "created_by": by,
        "updated_at": now, "updated_by": by})
    _check_view_place(views, row)
    return row


def plan_new_views(views: list[dict], kind: str, new_views: list[dict], by: str,
                   now: datetime, *, require_no_shared: bool, used_ids: set[str]) -> list[dict]:
    """The rows for `create_views_atomic`, each planned as `plan_new_view` against the views
    planned before it (a name clash among them -> DuplicateName). A shared view of `kind`
    already there (with `require_no_shared`) -> ViewsExist; a new id in `used_ids` (it has
    view decisions or visits) -> ViewIdUsed."""
    from backend.errors import ViewIdUsed, ViewsExist

    check_item_kind(kind)
    if not new_views:
        raise ValueError("no views to create")
    if require_no_shared and any(v["item_kind"] == kind and v["visibility"] == "shared"
                                 for v in views):
        raise ViewsExist()
    work, rows = list(views), []
    for view in new_views:
        row = plan_new_view(work, kind, view, by, now)
        if row["id"] in used_ids:
            raise ViewIdUsed()
        work.append(row)
        rows.append(row)
    return rows


def plan_view_update(views: list[dict], current: dict, changes: dict, by: str,
                     now: datetime) -> dict:
    """The new row for `update_view` (version + 1). Keys outside VIEW_UPDATE_KEYS (or none)
    -> ValueError. A view becoming shared moves after the last shared view."""
    if not changes or set(changes) - set(VIEW_UPDATE_KEYS):
        raise ValueError(f"view changes must use only {VIEW_UPDATE_KEYS}")
    row = {**current, **changes, "version": current["version"] + 1, "updated_at": now,
           "updated_by": by}
    if row["visibility"] == "shared" and current["visibility"] != "shared":
        row["position"] = _next_shared_position(views, current["item_kind"])
    row = _check_view(row)
    _check_view_place(views, row)
    return row


def sort_views(views: list[dict], kind: str, owner_key: str | None) -> list[dict]:
    """`kind`'s shared views by (position, name), then `owner_key`'s private views by name."""
    shared = sorted((v for v in views if v["item_kind"] == kind and v["visibility"] == "shared"),
                    key=lambda v: (v["position"], fold_name(v["name"]), v["id"]))
    own = sorted((v for v in views if v["item_kind"] == kind and v["visibility"] == "private"
                  and owner_key is not None and v["owner_key"] == owner_key),
                 key=lambda v: (fold_name(v["name"]), v["id"]))
    return shared + own


def plan_reorder(views: list[dict], kind: str, ids) -> list[str]:
    """The shared ids of `kind` in their current order; ValueError unless `ids` lists exactly
    those ids, each once."""
    check_item_kind(kind)
    before = [v["id"] for v in sort_views(views, kind, None)]
    if (not isinstance(ids, list) or len(set(ids)) != len(ids)
            or set(ids) != set(before)):
        raise ValueError("the new order must list every shared view exactly once")
    return before


def view_audited(before: dict | None, after: dict | None) -> bool:
    """Only changes that involve a shared view are audited."""
    return any(v is not None and v["visibility"] == "shared" for v in (before, after))


def view_audit_detail(view_id: str, before: dict | None, after: dict | None) -> dict:
    def part(v):
        return None if v is None else {k: v[k] for k in VIEW_UPDATE_KEYS}
    return {"id": view_id, "before": part(before), "after": part(after)}


DECISION_AUDIT_ACTION = "decision_set"


def decision_audit_detail(table: str, key, rfi_id: str, before: str | None,
                          after: str | None, kind: str = "rfi") -> dict:
    """The audit_log detail of one shared decision write (P3: the decision tables keep only
    the last decided_by/at; the audit row keeps every change, written in the same
    transaction). `table` view_decisions (key = view id; the retired review_decisions was
    keyed by increment); `before`/`after` accepted|rejected|None (None = no decision /
    cleared). `kind`: the document kind, written as `itemKind` only when it is not `rfi` (so
    RFI audit rows stay as they were; `kind` already means zip/file or excel/log in other
    details); the item id stays under `rfi`."""
    detail: dict = ({"increment": key} if table == "review_decisions" else {"view": key})
    detail.update({"rfi": rfi_id, "from": before, "to": after})
    if kind != "rfi":
        detail["itemKind"] = kind
    return detail


def check_view_decisions(view_id: str, rows: list["ViewDecision"]) -> None:
    """Rows for `replace_view_decisions`: all of `view_id`, valid decisions, one per RFI."""
    if any(r.view_id != view_id or r.decision not in DECISIONS for r in rows):
        raise ValueError("view decisions must belong to the view and be valid")
    if len({r.rfi_id for r in rows}) != len(rows):
        raise ValueError("one view decision per RFI")


# Highlight rules (docs/superpowers/specs/2026-12-01-highlight-rules-design.md). Shared by
# every Store implementation: each one locks the project row, reads the project's rules of
# the kind, plans with the pure functions below and writes the planned rows with their audit
# row, all in one transaction. Names are unique per project and kind (`fold_name`); position 0
# is the highest priority. The legacy `flags.json` source is retired: views always serve the
# rules; `projects.highlight_source` keeps its column values until the schema contract, and only
# `rules` may be written (a row still on `legacy` is served its rules).

HIGHLIGHT_SOURCES = ("legacy", "rules")  # the column's values
MAX_RULES = 30
MAX_RULE_NAME_LENGTH = 60
RULE_COLS = ("id", "kind", "name", "color", "condition", "position", "enabled", "version",
             "created_at", "created_by", "updated_at", "updated_by")
RULE_UPDATE_KEYS = ("name", "color", "condition", "enabled")
# generated ids are `hr_` + 6 hex digits; migrated rules keep their legacy flag keys
RULE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def check_highlight_source(source) -> None:
    """Only `rules` may be written (ValueError otherwise; `legacy` is retired)."""
    if source != "rules":
        if source == "legacy":
            raise ValueError("the legacy highlight source is retired")
        raise ValueError(f"invalid highlight source {source!r}")


def check_rule_name(name) -> str:
    """Trimmed; 1-60 characters; no control (or other `C*` category) characters."""
    if not isinstance(name, str):
        raise ValueError("invalid_name")
    name = name.strip()
    if not 1 <= len(name) <= MAX_RULE_NAME_LENGTH or any(
            unicodedata.category(c)[0] == "C" for c in name):
        raise ValueError("invalid_name")
    return name


def check_rule_color(color) -> str:
    """A palette id (backend/highlight_palette.py)."""
    from backend.highlight_palette import PALETTE_IDS

    if not isinstance(color, str) or color not in PALETTE_IDS:
        raise ValueError("invalid_color")
    return color


def new_rule_id() -> str:
    return f"hr_{secrets.token_hex(3)}"


def _check_rule_condition(condition) -> dict:
    """Only the shape: the condition's meaning is the engine's (validated by the API)."""
    if not isinstance(condition, dict):
        raise ValueError("invalid_condition")
    return condition


def _check_rule_enabled(enabled) -> bool:
    if not isinstance(enabled, bool):
        raise ValueError("rule enabled must be true or false")
    return enabled


def check_rule_changes(changes: dict) -> dict:
    """`changes` (keys of RULE_UPDATE_KEYS, at least one) with the name trimmed."""
    if not changes or set(changes) - set(RULE_UPDATE_KEYS):
        raise ValueError(f"rule changes must use only {RULE_UPDATE_KEYS}")
    out = dict(changes)
    if "name" in out:
        out["name"] = check_rule_name(out["name"])
    if "color" in out:
        check_rule_color(out["color"])
    if "condition" in out:
        _check_rule_condition(out["condition"])
    if "enabled" in out:
        _check_rule_enabled(out["enabled"])
    return out


def sort_rules(rules: list[dict]) -> list[dict]:
    """Priority order (position, then id)."""
    return sorted(rules, key=lambda r: (r["position"], r["id"]))


def _check_rule_name_free(rules: list[dict], name: str, rule_id: str | None) -> None:
    from backend.errors import DuplicateName

    if any(r["id"] != rule_id and fold_name(r["name"]) == fold_name(name) for r in rules):
        raise DuplicateName(name, "rule")


def _rule_id(rule_id, taken: set[str]) -> str:
    """A given id verbatim (malformed or taken -> ValueError), else a fresh generated one."""
    if rule_id is None:
        rule_id = new_rule_id()
        while rule_id in taken:
            rule_id = new_rule_id()
        return rule_id
    if not isinstance(rule_id, str) or not RULE_ID_RE.match(rule_id):
        raise ValueError(f"invalid rule id {rule_id!r}")
    if rule_id in taken:
        raise ValueError(f"rule {rule_id!r} already exists")
    return rule_id


def plan_new_rule(rules: list[dict], kind: str, *, name, color, condition, enabled, by: str,
                  now: datetime, rule_id=None) -> dict:
    """The full row for `create_highlight_rule`, given the project's rules of `kind`: at the
    bottom (`position` = max + 1), version 1. Invalid parts -> ValueError; the 31st rule ->
    RuleLimit; a folded duplicate name -> DuplicateName(name, "rule")."""
    from backend.errors import RuleLimit

    check_item_kind(kind)
    name = check_rule_name(name)
    check_rule_color(color)
    _check_rule_condition(condition)
    _check_rule_enabled(enabled)
    if len(rules) >= MAX_RULES:
        raise RuleLimit(MAX_RULES)
    _check_rule_name_free(rules, name, None)
    return {"id": _rule_id(rule_id, {r["id"] for r in rules}), "kind": kind, "name": name,
            "color": color, "condition": condition,
            "position": max((r["position"] for r in rules), default=-1) + 1,
            "enabled": enabled, "version": 1, "created_at": now, "created_by": by,
            "updated_at": now, "updated_by": by}


def _same_value(a, b) -> bool:
    """Type-strict equality (`1 == True` in Python, not in a condition); key order ignored."""
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True,
                                                                    default=str)


def plan_rule_update(rules: list[dict], current: dict, changes: dict, by: str,
                     now: datetime) -> tuple[dict, str | None]:
    """(the new row, its audit action) for `update_highlight_rule` (version + 1). Only
    `enabled` actually changed -> `highlight_rule_enabled`/`_disabled`, else
    `highlight_rule_updated`. Nothing actually changed -> (`current`, None): write nothing,
    no audit, no version bump."""
    changes = check_rule_changes(changes)
    changed = {k for k in changes if not _same_value(changes[k], current[k])}
    if not changed:
        return current, None
    if "name" in changes:
        _check_rule_name_free(rules, changes["name"], current["id"])
    row = {**current, **changes, "version": current["version"] + 1, "updated_at": now,
           "updated_by": by}
    if changed == {"enabled"}:
        action = "highlight_rule_enabled" if row["enabled"] else "highlight_rule_disabled"
    else:
        action = "highlight_rule_updated"
    return row, action


def plan_rules_reorder(rules: list[dict], ids) -> list[str]:
    """The stored ids in their current order; RulesChanged(current rules) unless `ids` lists
    exactly those ids, each once."""
    from backend.errors import RulesChanged

    current = sort_rules(rules)
    before = [r["id"] for r in current]
    if (not isinstance(ids, list) or len(set(ids)) != len(ids)
            or set(ids) != set(before)):
        raise RulesChanged(current)
    return before


def plan_replace_rules(kind: str, given, by: str, now: datetime) -> list[dict]:
    """The full rows for `replace_highlight_rules`: each `{id, name, color, condition,
    enabled}` (a missing id is generated, `enabled` defaults to true), positions in list
    order, version 1. Names and colors checked, ids unique, cap applied."""
    from backend.errors import RuleLimit

    check_item_kind(kind)
    if not isinstance(given, list) or not all(isinstance(r, dict) for r in given):
        raise ValueError("rules must be a list of objects")
    if len(given) > MAX_RULES:
        raise RuleLimit(MAX_RULES)
    rows: list[dict] = []
    for i, r in enumerate(given):
        row = plan_new_rule(rows, kind, name=r.get("name"), color=r.get("color"),
                            condition=r.get("condition"), enabled=r.get("enabled", True),
                            by=by, now=now, rule_id=r.get("id"))
        rows.append({**row, "position": i})
    return rows


def rule_audit(rule: dict | None) -> dict | None:
    """A JSON copy of a rule for an audit detail (timestamps as UTC ISO text, whatever the
    database session's time zone)."""
    if rule is None:
        return None
    return {k: (v.astimezone(timezone.utc).isoformat() if isinstance(v, datetime) else v)
            for k, v in rule.items()}


def rule_audit_detail(kind: str, before: dict | None, after: dict | None) -> dict:
    """`{kind, id, name, before, after}` (full rules; None for none); the name is after's,
    else before's."""
    rule = after or before
    return {"kind": kind, "id": rule["id"], "name": rule["name"],
            "before": rule_audit(before), "after": rule_audit(after)}


# app_config keys no view reads (sync bookkeeping, the retired shadow counters' row
# `shadow:conditions`, kept until the schema contract): never move
# `view_generation`, so a sync that changed nothing keeps the view caches warm
# `Store.view_generation` = rows part + GENERATION_SEP + context part
GENERATION_SEP = "#"


def split_generation(gen: str) -> tuple[str, str]:
    """`(rows part, context part)` of a `view_generation` value; a value without the
    separator is all context (any change of it then counts as a context change)."""
    rows, sep, context = str(gen).partition(GENERATION_SEP)
    return (rows, context) if sep else ("", rows)


# the view pre-warm's recently requested groups (`views.GroupPrewarmer`), kept across restarts;
# never a view input
PREWARM_RECENT_KEY = "view_prewarm_recent"
VIEW_GENERATION_SKIP_CONFIG = ("rfi_types_at", "locations_at", "open_detail_cursor",
                               "shadow:conditions", PREWARM_RECENT_KEY,
                               # the auto-fill pass state (`backend.autofill.STATE_KEY`)
                               "autofill_pass",
                               "log_layouts", "log_review_days",
                               # the document-type read checks (`app.item_kind_check_key`)
                               "item_kind_check:rfi", "item_kind_check:submittal")


# ---------------------------------------------------------------- cross-project audit search

AUDIT_PAGE_MAX = 1000
AUDIT_REF_KEY_RE = re.compile(r"^[A-Za-z_]+$")  # letters and _ only; bound as parameters


@dataclass(frozen=True)
class AuditQuery:
    """Filters of the Admin activity log (every field optional; all set ones must hold)."""
    project_id: str | None = None      # None = all projects
    firm_only: bool = False            # rows with project_id IS NULL (wins over project_id)
    actions: tuple[str, ...] = ()      # any of these; () = every action
    by: str | None = None              # exact match on the stored by_user
    since: datetime | None = None      # inclusive
    until: datetime | None = None      # exclusive
    before: tuple[datetime, int] | None = None   # keyset cursor (at, id): rows strictly older
    max_id: int | None = None          # export: only rows with id <= max_id
    person: str | None = None          # detail `person` equals this id (the NYA people tab)


def audit_limit(limit: int) -> int:
    """A page size clamped to 1..AUDIT_PAGE_MAX."""
    return max(1, min(AUDIT_PAGE_MAX, int(limit)))


def check_audit_ref_keys(ref_keys: Iterable[str]) -> list[str]:
    """The detail keys an export name pass may read: ValueError on anything but `^[A-Za-z_]+$`."""
    keys = list(dict.fromkeys(ref_keys))
    for k in keys:
        if not isinstance(k, str) or not AUDIT_REF_KEY_RE.match(k):
            raise ValueError(f"bad audit ref key {k!r}")
    return keys


class SyncLock(Protocol):
    def alive(self) -> bool: ...


@runtime_checkable
class AccLike(Protocol):
    def search_rfis(self, body: dict) -> dict: ...
    def rfi_detail(self, rfi_id: str) -> dict: ...  # AccError(404) when gone
    def rfi_types(self) -> dict[str, str]: ...
    def rfi_activities(self, rfi_id: str) -> list[dict]:
        """Every activity-log entry of one RFI (all pages; AccError(404) when it is gone)."""
        ...

    def rfi_comments(self, rfi_id: str) -> list[dict]:
        """Every comment of one RFI (all pages; AccError(404) when it is gone)."""
        ...

    def folder_contents(self, folder_urn: str) -> list[dict]:
        """Items of an RFI attachment folder (read-only; AccError(404) when it is gone)."""
        ...

    def rfi_attachments(self, rfi_id: str) -> list[dict]:
        """ACC's attachment records of one RFI (real file names; all pages; read-only)."""
        ...

    def location_nodes(self) -> list[dict]:
        """Every node of the project's default locations tree (id, parentId, type, name)."""
        ...

    def credentials_version(self) -> int:
        """The connection generation (== `Store.get_acc_identity(project_id)["version"]`), NOT
        `Credentials.version`. Unchanged by token refreshes; a change means an admin
        reconnected or disconnected ACC, which fences a running sync."""
        ...


@runtime_checkable
class Store(Protocol):
    # credentials and identity: one connection per project (rows keyed by the project id)
    #
    # Two independent counters per project:
    # - credential version (`Credentials.version`): bumps on every credential write, i.e.
    #   replace_connection and each successful refresh. Used only for refresh staleness.
    # - connection generation (`get_acc_identity(project_id)["version"]`): bumps ONLY in
    #   replace_connection, clear_connection and set_connection_user, never on refresh.
    #   Fences running syncs.
    # Every connection change writes `audit_log` (`by`; automatic disconnects use "system").
    def get_credentials(self, project_id: str) -> Credentials | None: ...

    def replace_connection(self, project_id: str, access_token: str, refresh_token: str,
                           expires_in: int, user_id: str, name: str, *, email: str = "",
                           by: str = "system", expect_platform: str | None = None,
                           expect_generation: int | None = None) -> int:
        """Atomically save the project's credentials, set its identity (connected_at = now,
        connected_by = `by`), delete that project's pending oauth states, bump both counters
        and audit `connected`. Returns the new connection generation.

        Compare-and-set (each check only when given, values captured before identifying):
        the project's stored platform project id (normalized) must equal `expect_platform`
        and the connection generation must equal `expect_generation` (0 = no connection
        yet); otherwise ValueError("connection_changed") and nothing is written (no audit,
        pending states kept)."""
        ...

    def clear_connection(self, project_id: str, *, by: str = "system") -> int:
        """Delete the project's credentials and pending oauth states, keep its identity
        (connected=false), bump the generation, audit `disconnected`. Returns the new
        connection generation."""
        ...

    def refresh_locked(self, project_id: str, stale_version: int,
                       do_refresh: Callable[[str], dict]) -> Credentials:
        """Serialized refresh. If `Credentials.version != stale_version`, return the current
        credentials untouched; otherwise call `do_refresh(refresh_token)` and save the result
        with a bumped credential version. Never changes the connection generation. A dead
        refresh token (AccAuthExpired) disconnects the project (audited, by "system")."""
        ...

    def reseal_tokens(self, *, dry_run: bool = False) -> dict:
        """Re-encrypt every stored token pair that is legacy plaintext or sealed under an older
        key with the current key (`backend/secrets_box.py`), each row under its row lock;
        tokens, expiry, both counters and the audit log are untouched. Idempotent. Returns
        `{rows, resealed, unreadable}` (`resealed` = would be, with `dry_run`; `unreadable` =
        sealed under none of the keys, left as is). Without a key to seal with (and not
        `dry_run`) raises TokenCryptoError before writing anything."""
        ...

    def get_acc_identity(self, project_id: str) -> dict | None:
        """`{user_id, name, email, connected, version, connected_at, connected_by}` (`version` =
        connection generation; `connected_at` ISO or None); None without a connected user."""
        ...

    def connection_generation(self, project_id: str) -> int:
        """The connection generation (`get_acc_identity()["version"]`), also while nobody is
        identified; 0 when the project never had a connection."""
        ...

    def set_connection_user(self, project_id: str, user_id: str, name: str, email: str,
                            by: str, *, expect_platform: str | None = None,
                            expect_generation: int | None = None) -> int:
        """Set the connected platform account of an existing connection (tokens untouched);
        bumps the generation, audits `connection_user_set`. No identity row -> KeyError.
        Compare-and-set as `replace_connection` (`expect_platform` / `expect_generation`):
        a mismatch -> ValueError("connection_changed"), nothing written, no audit."""
        ...

    # oauth state
    def clear_connection_user(self, project_id: str, by: str) -> bool:
        """Forget the identified platform user (tokens kept): `get_acc_identity` -> None, so
        the project is not syncable until identified again. Audit `connection_user_cleared`;
        False (no audit) when nobody was identified."""
        ...

    def create_oauth_state(self, project_id: str | None, admin_oid: str, admin_upn: str,
                           admin_emails: Iterable[str] = ()) -> tuple[str, str]:
        """`admin_emails`: the initiating admin's verified claims (preferred_username, upn),
        kept normalized (`normalize_emails`) for the callback's admin re-check."""
        ...

    def consume_oauth_state(self, state: str, browser_nonce: str
                            ) -> tuple[str, str, str, tuple[str, ...]] | None:
        """Single use. `(project_id, admin_oid, admin_upn, admin_emails)` (`admin_emails` a
        sorted tuple, () when none were stored); None when unknown, expired, the nonce differs
        or the state has no project."""
        ...

    # config
    def get_config(self, project_id: str, key: str) -> Any | None: ...
    def set_config(self, project_id: str, key: str, value: Any) -> None: ...

    # view decisions (`view_decisions`; no foreign key to `views`: a deleted view keeps them)
    def get_view_decisions(self, project_id: str, view_id: str) -> dict[str, ViewDecision]: ...
    def decide_view_atomic(self, project_id: str, view_id: str, rfi_id: str,
                           decision: str | None, expected_version: int | None,
                           expected_signature: str,
                           evaluate: Callable[[StoredRfi | SubmittalRow | None],
                                              tuple[str | None, bool]],
                           decided_by: str, *, kind: str = "rfi") -> ViewDecision:
        """One transaction with the item's row locked (`kind` "rfi": the RFI row, as
        `get_rfi` returns it; "submittal": the `submittals` row, `evaluate` gets the
        `SubmittalRow` of `get_submittal_row`; None when there is no such row):
        `evaluate(row)` must return (`expected_signature`, True) and the stored version must
        equal `expected_version` (None = no row ever), else Conflict and nothing is written.
        Writes `view_decisions` only (`rfi_id` holds the item id for either kind; the
        retired `review_decisions` is never written)."""
        ...

    def replace_view_decisions(self, project_id: str, view_id: str,
                               rows: list[ViewDecision]) -> int:
        """One transaction: the view's decisions become exactly `rows` (see
        `check_view_decisions`, else ValueError and nothing written). Returns len(rows)."""
        ...

    # saved views (store shape: VIEW_COLS; `kind` other than "rfi" -> ValueError; writes lock
    # the project row; unknown project -> KeyError; others' private views are the API's
    # concern: `get_view_def` returns any view)
    def list_views(self, project_id: str, kind: str, owner_key: str | None) -> list[dict]:
        """See `sort_views`: shared views, then `owner_key`'s private views."""
        ...

    def list_all_views(self, project_id: str, kind: str) -> list[dict]:
        """Every view of `kind`, any owner (private ones included), ordered by id: for checks
        that must see all of them (a tag set in use). Never for listing to a user."""
        ...

    def get_view_def(self, project_id: str, view_id: str) -> dict | None: ...
    def create_view(self, project_id: str, kind: str, view: dict, by: str, *,
                    strip_foreign: bool = False, copy_internal: bool = False) -> dict:
        """See `plan_new_view` (ValueError, DuplicateName, TOO_MANY_PRIVATE_VIEWS). Audit
        `view_created` `{id, before: None, after}` when shared. NYA column keys: see
        `internal_columns.plan_view_columns` (unknown -> ValueError("unknown_internal_column"),
        another view's -> "foreign_internal_column"). `strip_foreign` (Save as) drops another
        view's keys and returns their names in `row["_dropped_internal"]`; with
        `copy_internal` (a shared view only, else ValueError("view_not_shared")) each becomes a
        new, empty view-scope column of the new view at the same position (audited
        `internal_column_created` with `origin.copiedFrom`), named in
        `row["_copied_internal"]`; clashes / the limit go to `_dropped_internal`. The `_`
        keys are never stored."""
        ...

    def create_views_atomic(self, project_id: str, kind: str, views: list[dict], by: str, *,
                            require_no_shared: bool = True,
                            starter: dict | None = None) -> list[dict]:
        """`create_view` for each of `views` in ONE transaction with the project row locked,
        all or nothing (see `plan_new_views`: ViewsExist when `require_no_shared` and a shared
        view exists, ViewIdUsed when a new id already has view decisions or visits,
        DuplicateName, ValueError). Audits `view_created` per shared view, then, with
        `starter`, one `views_created_from_starter` with that detail. Returns the new rows."""
        ...

    def update_view(self, project_id: str, view_id: str, changes: dict,
                    expected_version: int, by: str) -> dict:
        """See `plan_view_update`. Unknown view -> KeyError; version != `expected_version` ->
        StaleView(current), nothing written. Audit `view_updated` `{id, before, after}` when
        shared before or after."""
        ...

    def update_views(self, project_id: str, updates: list[tuple[str, dict, int]],
                     by: str) -> list[dict]:
        """`update_view` for each `(view_id, changes, expected_version)` in ONE transaction,
        all or nothing: any unknown view (KeyError), stale version (StaleView(current)), bad
        change or repeated id (ValueError) -> nothing written, no audit. Returns the new rows
        in `updates` order; audits as `update_view`, one row per view, in that order."""
        ...

    def delete_view(self, project_id: str, view_id: str, expected_version: int,
                    by: str) -> None:
        """Unknown view -> KeyError; stale -> StaleView; the view owns non-archived NYA
        columns -> ViewHasInternalColumns (also `update_view(s)` making a view private).
        Its decisions are kept. Audit `view_deleted` `{id, before, after: None}` when
        shared."""
        ...

    # NYA internal columns (docs/superpowers/specs/2026-12-04-internal-columns-design.md).
    # Column dicts use the API keys (`internal_columns.COLUMN_API_KEYS` + `key`, `orphaned`);
    # the *By fields hold the raw "oid|upn" (routes show only the *ByName fields). No method
    # here moves `view_generation`, except a write that also writes a view (`add_to_view`,
    # `add_internal_columns`, `create_view(copy_internal=True)`). Writes lock the project row
    # (value writes only the column row, FOR SHARE) and audit in the same transaction.
    def list_internal_columns(self, project_id: str, *, include_archived: bool = False,
                              kind: str | None = None) -> list[dict]:
        """Ordered by created_at, id. `orphaned`: a live view-scope column whose view (id +
        created_at) is gone. `kind`: only the columns of that item kind (None = every
        kind)."""
        ...

    def internal_stamp(self, project_id: str, kind: str = "rfi") -> str:
        """Opaque fingerprint of the project's NYA columns of `kind` and their values (row
        count + sum of xmin, as `view_generation`): any committed change moves it, whatever
        its commit order; reads, no-op writes and the other kinds' columns / values do
        not."""
        ...

    def get_view_decision(self, project_id: str, view_id: str,
                          rfi_id: str) -> ViewDecision | None: ...

    def get_internal_cell(self, project_id: str, column_ids: list[str],
                          rfi_id: str) -> dict[str, dict]:
        """{column_id: {value, version, updatedAt, updatedByName}} of one RFI, tombstones
        (value None) included."""
        ...

    def create_internal_column(self, project_id: str, column: dict, *, by: str,
                               by_name: str | None = None,
                               add_to_view: tuple[str, int, list | None] | None = None
                               ) -> tuple[dict, dict | None]:
        """`column` as `internal_columns.check_new_column` returns it. View scope: the view
        must exist (ValueError("view_missing")) and be shared ("view_not_shared");
        too_many_columns; DuplicateName. `add_to_view` = (view id, expected version, draft
        columns or None = the stored ones): the view lists the new column in the same
        transaction (StaleView / KeyError / the view column checks), audited `view_updated`.
        -> (column, updated view or None)."""
        ...

    def update_internal_column(self, project_id: str, col_id: str, *, expected_version: int,
                               by: str, by_name: str | None = None, name: str | None = None,
                               options: list | None = None, type_: str | None = None,
                               autofill=UNSET) -> dict:
        """Unknown -> KeyError; stale -> StaleInternalColumn(current); InvalidColumn (incl.
        `type_change_not_allowed`: only Text -> Notes; the auto-fill rule codes of
        `internal_columns.check_autofill`); DuplicateName. `autofill`: the column's rule
        (None clears; not given: unchanged). Audit `internal_column_updated` {column, before,
        after} (`type` / `autofill` in both when they changed)."""
        ...

    def set_internal_column_archived(self, project_id: str, col_id: str, archived: bool, *,
                                     expected_version: int, by: str,
                                     by_name: str | None = None) -> dict:
        """Archive / restore (see `internal_columns.check_restore`: view_missing,
        view_not_shared, DuplicateName, too_many_columns). Already in that state: unchanged.
        Audit `internal_column_archived` / `internal_column_restored`."""
        ...

    def views_owning_internal_columns(self, project_id: str,
                                      view_ids: list[str]) -> dict[str, list[str]]:
        """{view id: names of the live columns it owns} for those of `view_ids` owning any."""
        ...

    def get_internal_values(self, project_id: str, column_ids: list[str], view_id: str,
                            view_created_at, rfi_ids: list[str] | None = None, *,
                            preview: int | None = None, kind: str = "rfi") -> dict[str, Any]:
        """{column_id: `internal_columns.ColumnValues`} of the live `kind` columns listable on
        the
        view (project scope, or owned by `view_id` created at `view_created_at`) holding a
        stored cell (of `rfi_ids` when given): tombstones ("null") included; `preview`: Notes
        values longer than that many characters come cut (`internal_columns.preview_text`)
        and named in `truncated`. One statement."""
        ...

    def set_internal_value(self, project_id: str, *, column_id: str, rfi_id: str, value,
                           expected_version: int | None, by: str, by_name: str | None,
                           audit: dict, lease_id: str | None = None,
                           session_id: str | None = None,
                           ignore_locks: bool = False,
                           allow_inactive: bool = False, strict: bool = False) -> dict:
        """One cell, compare-and-set (`internal_columns.plan_value`, re-validated against
        the column as locked): unknown column -> KeyError; archived ->
        ValueError("archived"); InvalidValue; InternalValueConflict(current). A value equal
        to the stored one is a success with no write, unless `strict` (carry-forward: only
        cells this call wrote are undone): then a version other than `expected_version` is
        a conflict even when the value already matches. Audit `internal_value_set`
        {**audit, before, after, version}. -> {value, version, updatedAt, updatedBy,
        updatedByName}.
        Cell locks (migration 24), unless `ignore_locks` (the kill switch): a live lock of
        someone else (neither `lease_id` + `by` nor `session_id` + `by` match its lease /
        session + holder key) -> CellLocked(lock row), nothing written. The caller's own lock
        is deleted with the write (also on the no-op path), sending `unlock` (r "saved",
        v = the cell's version) after the `cell` notify of a write (v = the new version).
        No live lock: written as before (the CAS is the guarantee).
        Person columns (people-directory Task 5): after the column, the people of the new
        team are locked (directory rows FOR SHARE in id order, then their firm rows; so a
        concurrent `set_directory_active` / `set_firm_status`, which take FOR UPDATE on the
        row they change, serialises with the write), then the cell. Lock order: column ->
        directory -> firm -> cell lock -> value; no cycle. A team id that is not a person of
        the project -> UnknownPerson; an id **added** relative to the stored team that
        `people_directory.assignable` refuses -> PersonNotAssignable (inactive / left NYA
        only with `allow_inactive`, which the route grants to `manage_members` callers who
        asked); kept and removed ids pass whatever their status. Each added inactive person
        is audited `inactive_person_assigned {column, ..., rfi, person, status}` in the same
        transaction as the `internal_value_set` row (a refused write leaves neither)."""
        ...

    def set_internal_values_bulk(self, project_id: str, *, column_id: str,
                                 items: list[tuple[str, object]], by: str,
                                 by_name: str | None, audit_run: dict | None,
                                 allow_inactive: bool = False,
                                 refill_cleared_by: str | None = None) -> dict:
        """Fill many EMPTY cells of one NYA column in one transaction (the Excel-log
        backfills; item-kind agnostic: RFI ids or submittal row keys). `items` = [(item id,
        value)], distinct ids (ValueError("duplicate_item")), at most
        `internal_columns.BULK_MAX` (ValueError("too_many_items")).
        Every value is validated as `set_internal_value` validates it, before anything is
        written: InvalidValue (also "empty": a fill never clears); Person teams under the same
        people locks and rules (UnknownPerson; an inactive / left person PersonNotAssignable
        unless `allow_inactive`). Any refusal fails the whole call (nothing written). Unknown
        column -> KeyError; archived -> ValueError("archived").
        Per cell: a live cell lock of anyone (no lease is held here) -> listed `locked`,
        untouched; a stored non-null value -> `skipped_not_empty` (never compared, never
        changed); else written: a new row at version 1, a cleared row (tombstone) at its
        version + 1. One `internal_values_bulk_set` audit row per call that wrote anything
        (`internal_columns.bulk_audit`: column, count, skipped, locked, the inactive people
        used, `run` = `audit_run`) and ONE `columns` live notify for the column's scope (open
        tables reload their columns and rows), in the same transaction; no per-cell
        `internal_value_set` / `cell` events. -> {"written": [ids], "skipped_not_empty":
        [ids], "locked": [ids]} (the call's item order).
        `refill_cleared_by` (the auto-fill pass): a cleared row is refilled only when its last
        writer (`updated_by`) is that identity; a row someone else cleared counts as
        `skipped_not_empty` (None: every cleared row is refilled, as above)."""
        ...

    def update_autofilled_values(self, project_id: str, *, column_id: str,
                                 items: list[tuple[str, object, int]], by: str,
                                 by_name: str | None, audit_run: dict | None) -> dict:
        """The auto-fill pass's second write path (autofill spec, decision 1): `items` =
        [(item id, new value or None (clears), expected version)]; each cell is written only
        while it is still at that version AND its last writer is `by` (the Auto-fill
        identity: no person wrote it since) and the value differs; a live cell lock of anyone
        -> `locked`, untouched; anything else -> `skipped`. Validated as single saves
        (InvalidValue), unknown column KeyError, archived ValueError("archived"). Per written
        cell one live `cell` notify, or one `columns` notify for the column's scope when more
        than `AUTOFILL_CELL_EVENTS_MAX` were written; one `internal_values_autofill_updated`
        audit per call that wrote anything. -> {"written": [ids], "skipped": [ids], "locked": [ids]}."""
        ...

    def internal_cells_meta(self, project_id: str, column_id: str,
                            item_ids: list[str] | None = None) -> dict[str, dict]:
        """{item id: {value (None = cleared), version, updatedBy, updatedAt}} of every stored
        cell of one column (only `item_ids` when given: the suggestions of a rows request),
        tombstones included."""
        ...

    def dismiss_autofill(self, project_id: str, *, column_id: str, item_id: str,
                         values: list[str], by: str) -> int:
        """Remember auto-fill suggestions a person dismissed on one cell (a reference text or
        a file ref; `internal_columns.dismiss_values`: ValueError("bad_dismiss")); already
        dismissed ones are kept. Not a view input, no live event. -> rows added."""
        ...

    def autofill_dismissed(self, project_id: str, column_ids: list[str],
                           item_ids: list[str] | None = None) -> dict[tuple[str, str], set]:
        """{(column id, item id): {dismissed values}} of those columns (and items)."""
        ...

    def rfi_ids_changed_since(self, project_id: str, since: datetime) -> list[str]:
        """Ids (byte order) of RFIs whose row, derived row or review rounds were written
        at/after `since` (deleted ones too): the auto-fill pass's incremental input."""
        ...

    def get_internal_value_times(self, project_id: str, column_ids: list[str],
                                 rfi_ids: list[str]) -> dict[tuple[str, str], datetime]:
        """updated_at of the non-null values of those columns and RFIs."""
        ...

    def count_internal_values(self, project_id: str) -> dict[str, int]:
        """Non-null values per column (columns with none are absent)."""
        ...

    def internal_column_values(self, project_id: str, col_id: str) -> list[dict]:
        """Every non-null value of one column: [{rfiId, value, version, updatedAt, updatedBy,
        updatedByName}] by rfi id."""
        ...

    def convert_internal_columns_to_person(self, project_id: str, col_ids: list[str], *,
                                           expected_versions: dict[str, int],
                                           expected_values_hash: str, by: str,
                                           by_name: str | None) -> dict:
        """Text -> Person (people-directory Task 5b), one transaction: the project row lock,
        then the source columns FOR UPDATE in sorted id order (lock order project -> columns
        -> directory rows -> value rows, as every column write); a version other than
        `expected_versions` -> StaleInternalColumn; the sources re-checked
        (`person_convert.check_sources`: ConversionRefused; unknown id -> KeyError); over
        `person_convert.MAX_VALUES` -> TooManyValues; `values_hash` other than
        `expected_values_hash` -> StalePreview; nothing written on any refusal. Then the
        matching re-run over the directory (matched people FOR SHARE), every source archived
        (`internal_column_archived`), the project-scope Person column created under the same
        name (`internal_column_created` with `origin.convertedFrom`), one value per matched
        RFI (`internal_value_set` source "convert", `inactive_person_assigned` per non-active
        person), every view listing a source key lists the new key right after it
        (`view_updated` for shared views) and one `internal_column_converted` summary.
        -> {column, sources, plan, numbers: {rfi id: number}, views: [updated view ids]}."""
        ...

    def internal_columns_converted(self, project_id: str) -> dict[str, list[dict]]:
        """{Person column id: [{column, view}]} of the project's conversions (read from the
        `internal_column_converted` audit rows; the column row has no origin field)."""
        ...

    def add_internal_columns(self, project_id: str, definitions: list[dict], *, view_id: str,
                             expected_version: int, draft_columns: list | None, by: str,
                             by_name: str | None) -> tuple[list[dict], list[str], dict]:
        """New view-scope columns of `view_id` ({name, type, options, origin}; options keep
        their ids) and ONE view write listing them (after `draft_columns`, or the stored
        columns): view_missing / view_not_shared, StaleView, an invalid definition
        (InvalidColumn, nothing written), a folded-name clash skipped and named,
        too_many_columns for the batch. -> (created, skipped names, updated view)."""
        ...

    def reorder_views(self, project_id: str, kind: str, ids: list[str], by: str) -> None:
        """Positions of the shared views = their index in `ids` (exactly the shared ids, else
        ValueError); versions unchanged. Audit `views_reordered` `{before, after}` (ids)."""
        ...

    # NYA cell edit locks + live updates (migration 24,
    # docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md). Lock rows are never a view
    # input and never in `internal_stamp`. Expiry is judged by the database's time (the
    # in-memory store: its clock). Every write below sends its live event (`cell_locks.encode`
    # payload on channel `cell_locks.CHANNEL`) in the same transaction, so it is delivered at
    # commit only. Also sent by the writes above: `cell` (a value written), `columns` (an NYA
    # column written: create, update, archive / restore, add, a view's copies; scope + view
    # id) and `view` (one per written view: create, update(s), delete, reorder). A lock row
    # dict: {project_id, column_id, item_id, lease_id, holder_key, holder_name, session_id,
    # view_id, acquired_at, renewed_at, expires_at, ttl_ms}.
    def acquire_cell_lock(self, project_id: str, *, column_id: str, item_id: str,
                          lease_id: str, holder_key: str, holder_name: str | None,
                          session_id: str, view_id: str | None, ttl_s: float,
                          max_hold_s: float, max_per_user: int) -> dict:
        """One transaction: purge the project's rows expired over 10 min ago (no event);
        release this session's other lock of this holder (one lock per session; `unlock`
        r "released"); `max_per_user` live locks of `holder_key` elsewhere -> TooManyLocks;
        insert, or take the row when it is expired or the same session + holder's (which
        keeps its lease and acquired_at, unless past `max_hold_s`). Refused ->
        CellLocked(current row, or None when it went in between: one retry first).
        Sends `lock`. -> the row + `ttl_ms` + `max_hold_ms` (hold left)."""
        ...

    def renew_cell_lock(self, project_id: str, *, column_id: str, item_id: str,
                        lease_id: str, holder_key: str, ttl_s: float,
                        max_hold_s: float) -> int | None:
        """Extend the live lock of this lease + holder (not past `max_hold_s` since it was
        acquired): its ttl in ms, sending `lock`; None when it is gone, expired, someone
        else's or past the max hold (nothing written)."""
        ...

    def release_cell_lock(self, project_id: str, *, column_id: str, item_id: str,
                          lease_id: str, holder_key: str, reason: str = "released") -> bool:
        """Delete the lock of this lease + holder; `unlock` only when a row went."""
        ...

    def take_over_cell_lock(self, project_id: str, *, column_id: str, item_id: str,
                            by_key: str, by_name: str | None, session_id: str,
                            view_id: str | None, lease_id: str, ttl_s: float,
                            max_per_user: int, audit: dict, may_take_others: bool = True
                            ) -> tuple[dict | None, dict | None]:
        """One transaction: no live lock -> (None, None). A live lock of another holder and
        not `may_take_others` -> Forbidden (judged on the row as locked, so a lock that
        changed hands after the caller looked is never taken without the right). Else release the taker session's
        other lock (`unlock` released), TooManyLocks at `max_per_user`, delete the old row
        (`unlock` r "taken_over", b = by_name, y = 1 when the taker has the old holder's
        key), insert the new lease (`lock`) and, between different people only, audit
        `cell_lock_taken_over` {**audit, from, to}. -> (previous row, new row)."""
        ...

    def release_session_locks(self, session_id: str, *, holder_key: str,
                              grace_s: float) -> list[dict]:
        """Delete this session + holder's locks not renewed in the last `grace_s` seconds
        (database time), each with `unlock` r "session_closed". -> the deleted rows."""
        ...

    def list_cell_locks(self, project_id: str, column_ids: list[str]) -> list[dict]:
        """The live locks of those columns (rows with `ttl_ms`)."""
        ...

    def cell_lock_health(self) -> dict:
        """Ops only (admin health): {locksActive: live locks of every project,
        notifyQueueUsage: `pg_notification_queue_usage()` (0..1) on Postgres, else None}."""
        ...

    def internal_columns_stamp(self, project_id: str, kind: str = "rfi") -> str:
        """The `internal_columns` half of `internal_stamp`: moved by any column write of
        `kind` (create, rename, options, archive, restore), never by a value write."""
        ...

    def internal_columns_changed_since(self, project_id: str, kind: str, since) -> bool:
        """Any NYA column of `kind` written (updated_at) at or after `since`."""
        ...

    def internal_cells(self, project_id: str, pairs: list[tuple[str, str]],
                       preview: int | None) -> dict[tuple[str, str], dict]:
        """{(column id, item id): {columnId, itemId, value, version, updatedAt,
        updatedByName, trunc}} of the stored cells among `pairs` (tombstones included; Notes
        cut to `preview` as `get_internal_values` does). Items the store ignores (RFIs:
        `is_ignored`; submittals: their rule) are left out. One statement."""
        ...

    def internal_changes_since(self, project_id: str, column_ids: list[str], since,
                               limit: int, preview: int | None) -> list[dict] | None:
        """The cells of those columns written at or after `since` (`internal_cells` dicts,
        ignored items left out), oldest first; None when more than `limit`."""
        ...

    # highlight rules (`kind` must be in CATALOG_ITEM_KINDS, else ValueError; unknown project
    # -> KeyError; every write audits in its own transaction, see `rule_audit_detail`)
    def list_highlight_rules(self, project_id: str, kind: str) -> list[dict]:
        """The project's rules of `kind` (RULE_COLS) in priority order (`sort_rules`)."""
        ...

    def create_highlight_rule(self, project_id: str, kind: str, *, name: str, color: str,
                              condition: dict, enabled: bool = True, by: str,
                              rule_id: str | None = None) -> dict:
        """See `plan_new_rule` (ValueError, RuleLimit, DuplicateName). Audit
        `highlight_rule_created` (`before: None`)."""
        ...

    def update_highlight_rule(self, project_id: str, kind: str, rule_id: str, *,
                              expected_version: int, by: str, name=UNSET, color=UNSET,
                              condition=UNSET, enabled=UNSET) -> dict:
        """See `plan_rule_update` (nothing given / invalid -> ValueError, DuplicateName).
        Unknown rule -> KeyError; version != `expected_version` -> StaleRule(current),
        nothing written. Audit `highlight_rule_enabled`/`_disabled` when only `enabled`
        changed, else `highlight_rule_updated`. Nothing actually changed -> the current rule,
        nothing written (no audit, no version bump)."""
        ...

    def delete_highlight_rule(self, project_id: str, kind: str, rule_id: str, *,
                              expected_version: int, by: str) -> None:
        """Hard delete; the rules below move up (positions compacted, versions unchanged).
        Unknown -> KeyError; stale -> StaleRule(current). Audit `highlight_rule_deleted`
        (`after: None`)."""
        ...

    def reorder_highlight_rules(self, project_id: str, kind: str, ids: list[str], *,
                                by: str) -> list[dict]:
        """Positions = index in `ids` (exactly the stored ids, each once, else
        RulesChanged(current)); versions unchanged. Audit `highlight_rule_reordered`
        `{kind, before, after}` (ids); the stored order again writes and audits nothing.
        Returns the rules in the new order."""
        ...

    def replace_highlight_rules(self, project_id: str, kind: str, rules: list[dict], *,
                                by: str, expect_empty: bool = False) -> int:
        """One transaction: delete the kind's rules, insert `plan_replace_rules(rules)`.
        Audit `highlight_rules_migrated` `{kind, before, after}` (full rules). Returns the
        number inserted. `expect_empty`: the kind has rules (checked under the same lock as the
        write) -> RulesChanged(current), nothing written. No app caller since the legacy
        `flags.json` import was removed (tests seed rules with it)."""
        ...

    def set_highlight_source(self, project_id: str, source: str, *, by: str) -> dict:
        """Set `highlight_source` (only `rules`, else ValueError, nothing written) and
        `updated_at`/`updated_by`; audit `highlight_source_set {from, to}` only when it
        changed. Returns the project."""
        ...

    # rfis
    # Upserts set `in_scope = scope(merged data)` (None: `fallback_in_scope` with the project's
    # identity user: the fallback when the scope can't be used). Rows whose data did not change are not written.
    # Per written row, same transaction (rfi_derived, closed RFIs in the views):
    #  - `inv = involved(merged)` (None: `fallback_involved` with the identity user). inv ->
    #    sticky mark: nya_first_seen_at / nya_seen_source ('current') / nya_seen_account
    #    (identity user) kept when set, else now; nya_last_seen_at = now. Not inv -> mark
    #    columns unchanged (nothing ever clears a mark).
    #  - involved upserts set `nya_observed_at` once, to now (sync evidence); rule refresh
    #    never sets it. Existing pre-migration marks are not observation evidence.
    #  - `view_group = view_group(status, inv)`.
    #  - `detail_stale` -> true when the stored and the new status differ in TERMINAL_STATUSES
    #    membership (search rows; else unchanged). `upsert_detail_rows` clears it for every
    #    id it gets, payload-identical (unwritten) rows included.
    #  - `became_candidate_at`: scope None (fallback) -> an insert: now when in scope; an
    #    update: now only when newly in scope (stored row deleted or out of scope). scope
    #    given (conditions) -> tracks group 1 entry, not `in_scope`: an insert: now when
    #    group 1; an update: now when the new group is 1 and the stored group was not 1 or
    #    the row was deleted. Else unchanged.
    def upsert_search_rows(self, project_id: str, rows: Iterable[dict], *,
                           scope: ScopeFn | None = None,
                           involved: ScopeFn | None = None) -> int: ...
    def upsert_detail_rows(self, project_id: str, rows: Iterable[dict], *,
                           scope: ScopeFn | None = None,
                           involved: ScopeFn | None = None) -> int: ...
    def scope_ids(self, project_id: str) -> set[str]:
        """Ids of the live in-scope rows."""
        ...

    def scope_rows(self, project_id: str) -> list[StoredRfi]:
        """Live in-scope rows, ordered by id (byte order)."""
        ...

    # view groups (conditions mode): the list = live AND in_scope AND marked
    def view_rows(self, project_id: str, group: int | None) -> list[StoredRfi]:
        """Live, in-scope, NYA-marked (`nya_first_seen_at` set), not ignored (`is_ignored`:
        draft/void or history-inaccessible) rows with `view_group = group` (None = all three
        groups), ordered by id (byte order)."""
        ...

    def view_group_counts(self, project_id: str) -> dict[int, int]:
        """`view_rows` sizes per group in one read: `{1: n, 2: n, 3: n}` (missing -> 0)."""
        ...

    def view_health(self, project_id: str) -> dict:
        """Coverage counters; ignored rows (`is_ignored`: draft/void or history-inaccessible) count
        in none but `history_inaccessible`. `history_unread` = live rows with no stored
        activity log or one failing `history.log_is_current` (comments ignored; a STALE
        signature over stored entries does not count); `history_inaccessible` = live rows
        marked by `set_history_inaccessible` (ACC: no view permission; ops only, never shown);
        `gone_from_acc` = marked rows deleted in ACC; `detail_waiting` = live marked group-3
        rows with `detail_stale` or never read in detail; `ungrouped` = live rows with no
        `view_group`, marked or not (written by code from before migration 12: missing from
        every group until the next upsert of the row, which rewrites it even when its data is
        unchanged)."""
        ...

    def history_unread_ids(self, project_id: str, inaccessible: bool | None = False) -> list[str]:
        """Live non-void/non-draft history retry ids, oldest attempt first (never attempted
        first), then id byte order. False selects unread accessible logs; True selects all
        inaccessible rows, even with a readable stored log; None combines both queues.
        The crawls read these by id when ACC's search omits them."""
        ...

    def set_history_attempted(self, project_id: str, ids: Iterable[str]) -> None:
        """Record the start of an activity attempt, including attempts that fail. Used to
        rotate capped by-id retries; does not change history signatures or visibility, and
        is no view input (never moves `view_generation`)."""
        ...

    def history_attempted(self, project_id: str, ids: Iterable[str]) -> dict[str, datetime]:
        """{id: last `set_history_attempted` time} of `ids` (never attempted: absent). The
        activity crawl orders due RFIs by it (oldest attempt first)."""
        ...

    def set_history_inaccessible(self, project_id: str, ids: Iterable[str]) -> None:
        """Mark `ids`' history as inaccessible (ACC refused the activity log with "no view
        permission on rfi"); keeps an earlier mark's time: an already marked RFI is not
        written at all, so only a new mark moves `view_generation`. `set_activity_log`
        clears it."""
        ...

    def rfi_marks(self, project_id: str) -> list[dict]:
        """Every row of the project (deleted ones too), id order (byte order): `{"id",
        "number": customIdentifier or "", "deleted": bool, "marked": bool (nya_first_seen_at
        set), "inScope": bool, "viewGroup": 1|2|3|None, "ignored": bool (`is_ignored`: void
        or history-inaccessible)}` (the Excel log reconcile; one read, not for request
        paths)."""
        ...

    def detail_due(self, project_id: str, limit: int) -> list[str]:
        """Ids whose detail should be (re-)read, at most `limit`: live rows with
        `detail_stale` (any group, marked or not) first, then live marked group-3 rows never
        read in detail; each part oldest `acc_updated_at` first (NULLs first), then id. A
        failed fetch leaves the flag, so the next run retries."""
        ...

    def nonterminal_without_detail(self, project_id: str) -> list[str]:
        """Ids of live in-scope NYA-marked (`nya_first_seen_at` set) rows whose status is not
        terminal (`is_terminal`; unknown codes and None count as non-terminal) and that were
        never read in detail, id order. Unmarked rows are never listed, so never read here."""
        ...

    def rescope(self, project_id: str, scope: ScopeFn, scope_hash: str) -> int:
        """One transaction with the project row locked: recompute `in_scope` of every row
        (deleted ones too); `became_candidate_at` is never touched (a scope edit never makes
        rows "new"); set `projects.scope_hash`. Returns the rows whose `in_scope` changed.
        Unknown project -> KeyError."""
        ...

    def refresh_involvement(self, project_id: str, involved: ScopeFn,
                            involvement_hash: str) -> dict:
        """The rule-change pass, DB only. One transaction with the project row locked: for
        every row (deleted ones too) `inv = involved(data)`; inv -> the sticky mark as in an
        upsert (first seen / source 'current' / account kept when set, else now / identity
        user; last seen = now); not inv -> mark unchanged (nothing clears a mark).
        `view_group` recomputed. Never touches `became_candidate_at`, `in_scope` or
        `detail_stale`. Sets `projects.involvement_hash`. Returns `{"marked": rows newly
        marked, "regrouped": rows whose group changed}`. Unknown project -> KeyError."""
        ...

    # condition-builder project settings
    def set_conditions_mode(self, project_id: str, mode: str, by: str) -> dict:
        """Set `conditions_mode` to `conditions` (anything else: ValueError "legacy mode is
        retired", nothing written); audit `conditions_mode_set {before, after}`. Returns the
        project; unknown -> KeyError."""
        ...

    def get_settings_doc(self, project_id: str, key: str) -> dict:
        """`{"version": int, "value": Any | None}` of a SETTINGS_KEYS document (else
        ValueError). `scope` is the project row's `scope`/`scope_version` (unknown project ->
        KeyError); `scope:submittal` the `item_kind_state` row's (never the project row); the
        others an app_config row (absent -> version 0, value None)."""
        ...

    def put_settings_doc(self, project_id: str, key: str, value: Any, expected_version: int,
                         by: str) -> int:
        """One transaction with the document's row locked: version != `expected_version` ->
        StaleSettings(current version, current value), nothing written; else write `value`
        with version + 1 and audit SETTINGS_AUDIT_ACTIONS[key] `{before, after}`. A
        SETTINGS_REQUIRED document (`scope`, `scope:submittal`) of None -> ValueError. Unknown project -> KeyError. Returns the new version."""
        ...

    def put_settings_docs(self, project_id: str, writes: list[tuple[str, Any, int]], by: str,
                          *, audit: Any = AUDIT_PER_KEY) -> list[int]:
        """`put_settings_doc` for several documents `(key, value, expected_version)` in ONE
        transaction: any stale version -> StaleSettings, nothing written. `audit`: the default
        writes each key's own row; `(action, detail)` writes that one row instead; None writes
        none (bookkeeping on a document already audited). A value of None (not for
        SETTINGS_REQUIRED keys) clears the document: read back as "never saved" (value None)
        with its version still moving on, so a stale writer stays stale (the NYA-parties
        rollback to no setting). Returns the new versions."""
        ...

    # received-by v2 (beside the legacy `receivedAt`, which it never touches)
    def set_received_v2(self, project_id: str,
                        values: dict[str, tuple[datetime | None, str]]) -> None:
        """Upsert rfi_id -> (received_at_v2, definition hash). The history half of the NYA
        mark, per non-None date `at`: `nya_first_seen_at = LEAST(old, at)`; when `at`
        replaces the first sighting (unmarked, or `at` earlier) the source becomes 'history'
        and the account the current identity user; `nya_last_seen_at = GREATEST(old, at)`.
        A None date never clears a mark."""
        ...

    def received_backlog(self, project_id: str, def_hash: str, limit: int
                         ) -> dict[str, list[dict]]:
        """rfi_id -> stored activity entries for at most `limit` RFIs with stored entries
        whose definition hash is not `def_hash`: live in-scope first, then newest ACC
        update, then id (byte order)."""
        ...

    def open_without_detail(self, project_id: str) -> list[str]: ...
    # stored rows matching the candidate rule (open + assigned to the identity user,
    # `is_candidate`, = `fallback_in_scope`): the sync's narrow reconcile (R4) and its pre-run
    # detail state; never the view scope
    def candidate_ids(self, project_id: str, user_id: str) -> set[str]: ...
    def open_candidates(self, project_id: str, user_id: str) -> list[StoredRfi]: ...
    def get_rfi(self, project_id: str, rfi_id: str) -> StoredRfi | None: ...
    def find_rfis_by_number(self, project_id: str, text: str,
                            limit: int = FIND_LIMIT) -> list[tuple[str, StoredRfi]]:
        """Live (non-deleted) rows of the project whose `customIdentifier` matches the typed
        number, as `rank_number_matches` orders and limits them: [(kind, row)]."""
        ...

    def get_rfis(self, project_id: str, ids: Iterable[str]) -> dict[str, StoredRfi]:
        """rfi_id -> stored row (deleted rows included) for the `ids` that exist, in one
        read (the sync's open refresh compares a search page with it)."""
        ...

    def all_ids(self, project_id: str) -> set[str]: ...
    def mark_deleted(self, project_id: str, ids: set[str]) -> int: ...

    def list_live_statuses(self, project_id: str) -> set[str]:
        """Distinct stored `status` of the project's non-deleted RFIs (None included when a
        row has no status)."""
        ...

    # sync state
    # sync state per document kind (`item_kind`: "rfi" -> sync_state, "submittal" ->
    # submittal_sync_state, same columns; an unknown kind -> ValueError)
    def get_sync_state(self, project_id: str, kind: str, *,
                       item_kind: str = "rfi") -> dict | None:
        """The (project, mode) row; a submittal row also has SUBMITTAL_SYNC_EXTRA_COLS."""
        ...

    def start_sync(self, project_id: str, kind: str, *, item_kind: str = "rfi") -> None: ...
    def heartbeat(self, project_id: str, kind: str, *, item_kind: str = "rfi") -> None: ...
    def finish_sync(self, project_id: str, kind: str, status: str, counts: dict,
                    warnings: list[str], error: str | None,
                    watermark: datetime | None, *, item_kind: str = "rfi") -> None: ...

    def sync_health(self, project_id: str, *, item_kind: str = "rfi") -> dict:
        """`running`, last successes, `lastError`, `stale` over the kind's state rows; the
        RFI result is today's; a submittal one adds `detailCompleteAt` (ISO or None)."""
        ...

    def set_submittal_detail_state(self, project_id: str, *, detail_complete_at=UNSET,
                                   uncapped_detail_on=UNSET) -> None:
        """Write the submittal-only columns of the `full` submittal_sync_state row (created
        when missing; UNSET leaves a column). Not a view input."""
        ...

    # sync run history (migration 19; ops only: never a view input, never pins a pick).
    # `item_kind` (migration 22): the document kind of the run; reads default to RFI runs
    # only, `item_kind=None` reads every kind and adds an `item_kind` key to each row.
    def begin_sync_run(self, project_id: str, kind: str, trigger: str,
                       app_version: str | None, *, item_kind: str = "rfi") -> int:
        """Insert a `running` row at now (platform project id from the project's
        connector_settings) and mark the project's other `running` incremental/full rows of
        the same `item_kind` `interrupted` (the caller holds that kind's sync lock, so they are
        dead; another kind's run is never touched)."""
        ...

    def finish_sync_run(self, run_id: int, status: str, changed: int | None, counts: dict,
                        warnings: list[str], error: str | None,
                        durations_ms: dict) -> None:
        """Warnings clipped to SYNC_RUN_MAX_WARNINGS x SYNC_RUN_WARNING_LEN, error to
        SYNC_RUN_ERROR_LEN."""
        ...

    def set_sync_run_acc(self, run_id: int, total: int, by_template: dict[str, int]) -> None: ...

    def list_sync_runs(self, project_ids: list[str] | None, kind: str | None, limit: int,
                       before_id: int | None, *, item_kind: str | None = "rfi") -> list[dict]:
        """Newest first (by id; `before_id`: keyset page), limit clamped 1..200. Display
        columns only (SYNC_RUN_LIST_KEYS) incl. `warning_count` and `stopped` (a `running` row
        that is not the newest of its (project, item kind, kind), or whose sync state row of
        its kind is not `running` or has no heartbeat within RUNNING_HEARTBEAT_SECONDS)."""
        ...

    def get_sync_run(self, run_id: int, *, item_kind: str | None = "rfi") -> dict | None:
        """One row: the list keys plus counts, warnings, durations_ms, acc (None when the run
        is of another kind)."""
        ...

    def sync_run_summary(self, project_ids: list[str] | None, since: datetime,
                         tz: str = SYNC_TZ_NAME, *,
                         item_kind: str | None = "rfi") -> list[dict]:
        """Per (project, local day of `tz`, item kind, kind) since `since`: `item_kind`,
        `runs`, `errors`, `changed` (sum over full runs, else None) and `p95_ms`
        (percentile_disc of finished runs)."""
        ...

    def prune_sync_runs(self, project_id: str, now: datetime, *,
                        item_kind: str | None = "rfi") -> int:
        """Delete incremental rows older than SYNC_RUN_KEEP_DAYS["incremental"] and full rows
        older than SYNC_RUN_KEEP_DAYS["full"] (of `item_kind`; None = every kind); returns
        the count."""
        ...

    # submittals (migration 22); no foreign keys: rows outlive an unregister, as rfis do
    def upsert_submittals(self, project_id: str, rows: list[SubmittalUpsert], *,
                          now: datetime) -> dict[str, int]:
        """`{"inserted", "updated", "unchanged"}`. The record row is written only when its
        content (`submittal_content`: everything but `source.raw`) or a neutral column
        changed, or it was deleted (cleared); the derived row (list parties, group, the
        sticky mark: `COALESCE(existing, now)` with `nya_seen_source` "list", the account and
        `nya_observed_at`; `nya_seen_by` unioned) only when those differ. Never clears the
        mark. `submittal_crawl.nya_last_seen_at` moves at most once per UTC day. An item
        counts `unchanged` only when neither row was written."""
        ...

    def submittal_rederive_rows(self, project_id: str
                                ) -> list[tuple[StoredSubmittal, dict]]:
        """Every stored, not-deleted item with its derived row (`get_submittal_derived`
        keys), by id: the input of a store-only re-derivation."""
        ...

    def apply_submittal_derivations(self, project_id: str, rows: list[SubmittalDerivation],
                                    *, now: datetime) -> dict[str, int]:
        """`{"marked", "unmarked", "regrouped", "rescoped", "unchanged"}`; each row written
        only when something differs (see SubmittalDerivation)."""
        ...

    def set_submittal_detail(self, project_id: str, sid: str, *, revisions: list[dict],
                             parties: list[dict], received_at: datetime | None,
                             responded_at: datetime | None, took_part: bool,
                             view_group: int | None, sig: str, now: datetime,  # noqa: F811
                             seen_by: list[str] | None = None,
                             revision_rows: tuple = ()) -> bool:
        """A detail read: view inputs (revisions, parties, dates, mark with source "detail",
        group, 403 mark cleared, `has_detail`) written only when they differ; True then. The
        bookkeeping (`detail_sig`, read + attempt stamps, error cleared) goes to
        `submittal_crawl`. `revision_rows` (`RevisionDerivation`s) are written in the same
        transaction (migration 26: the mark COALESCEd, keys unioned, a planned undo applied
        only by compare-and-set on the stored keys). Unknown item -> KeyError."""
        ...

    def set_submittal_detail_error(self, project_id: str, sid: str, error: str, *,
                                   inaccessible: bool, now: datetime,
                                   revision_rows: tuple = ()) -> None:
        """Stamp the attempt and the error (`submittal_crawl`); `inaccessible` (403) also
        marks the item ignored (`inaccessible_at`, group None), once. `revision_rows` are
        written in the same transaction (a stored item only)."""
        ...

    def submittal_revision_marks(self, project_id: str, ids
                                 ) -> dict[str, dict[int, dict]]:
        """`{id: {revision: {"nya_first_seen_at", "nya_seen_by", "is_current",
        "view_group", "received_at", "responded_at"}}}` of the stored revision rows of `ids`
        (one read; an item without rows is absent). Plans revision writes; never decides a
        clear."""
        ...

    def submittal_detail_unattempted(self, project_id: str, *, limit: int) -> list[str]:
        """Live, not ignored items never attempted (by id): "first read done" when empty."""
        ...

    def submittal_detail_due(self, project_id: str, *, limit: int, open_slice: int,
                             now: datetime) -> list[str]:
        """Up to `limit` live, not ignored items never read (never attempted first, then
        by oldest attempt) or changed (stored detail signature != the current one), then up to
        `open_slice` other open items by oldest read."""
        ...

    def submittal_current_sigs(self, project_id: str) -> dict[str, str]:
        """Each live item's current detail signature as the store computes it (equal to
        `submittal_rules.detail_sig` of its columns)."""
        ...

    def set_submittal_files(self, project_id: str, sid: str, files: list[dict], sig: str, *,
                            error: str | None = None, now: datetime) -> bool:
        """A files read: `submittal_derived.files` written only when it differs (True then);
        `files_sig` / `files_read_at` / error cleared in `submittal_crawl`. With `error`: the
        earlier files and signature are kept, only `files_error` is written."""
        ...

    def submittal_files_due(self, project_id: str, *, limit: int) -> list[str]:
        """Live, not ignored items whose files were never read, failed, or whose stored files
        signature is not current (`files_sig_current`): never read first (by id), then by
        oldest read."""
        ...

    def submittal_live_ids(self, project_id: str) -> set[str]: ...
    def mark_submittals_deleted(self, project_id: str, ids: Iterable[str], *,
                                now: datetime) -> int: ...
    def get_submittal(self, project_id: str, sid: str) -> StoredSubmittal | None: ...

    def get_submittal_row(self, project_id: str, sid: str) -> SubmittalRow | None:
        """One table row as `item_rows_versioned` returns it (same join, same `source.raw`
        stripping, same row builder), deleted or not. `sid`: a row key
        (`submittal_revisions.row_key`) -> that revision row; a bare submittal id -> the
        current revision row, else (no revision row) the item-level row
        (`SubmittalRow.item_level`). None when unknown or another project's; a malformed key
        -> ValueError. The decision and internal-column paths read through it."""
        ...

    def item_rows_live(self, project_id: str, kind: str) -> list:
        """One item-level row per live item of `kind` (submittal: `SubmittalRow.item_level`,
        the item's own derived values, items without a revision row included), id order.
        Try it's scope, party facts and live value lists read it; never a table row."""
        ...

    # kind-addressed view reads (Task 3). For kind "rfi" each returns today's method's result
    # unchanged (RFI callers keep calling today's names); unknown kind -> ValueError.
    def item_versions(self, project_id: str, kind: str) -> dict[str, str]:
        """`rfi_versions` per kind. Submittal: live row key (one per revision row) -> version
        of its `submittals`, `submittal_derived` and `submittal_revisions` rows (never
        `submittal_crawl`: stamps move no version)."""
        ...

    def item_rows_versioned(self, project_id: str, kind: str, ids
                            ) -> dict[str, tuple[str, StoredRfi | SubmittalRow, bool]]:
        """`rfi_rows_versioned` per kind. Submittal: one joined read per chunk returning
        `SubmittalRow`s (record without `source.raw` + derived values), one per revision
        row, keyed by row key (`ids` are row keys; a bare id matches nothing)."""
        ...

    def item_view_rows(self, project_id: str, kind: str, group: int | None
                       ) -> list[StoredRfi | SubmittalRow]:
        """`view_rows` per kind. Submittal: revision rows of live, in-scope items, the row
        NYA-marked, not ignored (`rev_ignored`), with its `view_group = group` (None = the
        three groups), ordered by row key (byte order)."""
        ...

    def item_group_counts(self, project_id: str, kind: str) -> dict[int, int]:
        """`view_group_counts` per kind (`item_view_rows` sizes)."""
        ...

    def item_scope_ids(self, project_id: str, kind: str) -> set[str]:
        """`scope_ids` per kind (live in-scope ids; submittal ids, never row keys)."""
        ...

    def item_health(self, project_id: str, kind: str) -> dict:
        """`view_health` per kind. Submittal: `detail_unread` = live, not ignored items
        without a current detail read (never read, or read under another signature),
        marked or not; `detail_failing` / `files_failing` = live, marked, not ignored items
        whose last detail / files read failed; `gone` = marked, not ignored items deleted
        at the source; `inaccessible` = live items the source refuses (ops only)."""
        ...

    def get_submittal_derived(self, project_id: str, sid: str) -> dict | None:
        """SUBMITTAL_DERIVED_COLS + SUBMITTAL_CRAWL_COLS of the item (None where a row is
        missing); None when the item has no row at all."""
        ...

    def find_submittals_by_number(self, project_id: str, text: str, *,
                                  limit: int = FIND_LIMIT) -> list[StoredSubmittal]:
        """`rank_submittal_matches` over the project's live items."""
        ...

    def submittal_numbers(self, project_id: str, ids: Iterable[str]) -> dict[str, str | None]:
        """Stored submittal id -> number (None when unnumbered); ids not stored are absent."""
        ...

    def submittal_heads(self, project_id: str, ids: Iterable[str]
                        ) -> dict[str, tuple[str | None, str | None]]:
        """Stored submittal id -> (number, title) in one read (None when empty); ids not
        stored are absent."""
        ...

    def set_submittal_scope(self, project_id: str, in_scope_ids: set[str], *,
                            scope_hash: str) -> int:
        """`submittals.in_scope` = id in `in_scope_ids` (changed rows only; returns their
        count) and the kind state's `scope_hash`."""
        ...

    def get_submittal_lookups(self, project_id: str) -> dict[str, dict]: ...

    def set_submittal_lookups(self, project_id: str, lists: dict[str, dict], *,
                              now: datetime) -> bool:
        """Replace the given SUBMITTAL_LOOKUP_LISTS (others ValueError); True when one
        changed (an unchanged list writes nothing). `company_names` / `role_names` keep the
        stored "history" names the new list leaves out or names only as "learned"
        (`keep_history_names`, read under the row lock)."""
        ...

    def set_party_names(self, project_id: str, kind: str, names: dict[str, str],
                        source: str) -> int:
        """Company / role names (`kind` in PARTY_NAME_KINDS, `source` in PARTY_NAME_SOURCES,
        else ValueError) into `submittal_lookups` `<kind>_names`, each written only over a
        name of the same or a lower rank (`plan_party_names`), under the row lock. Returns
        how many names were added or changed (0: nothing written)."""
        ...

    def get_kind_state(self, project_id: str, kind: str) -> dict:
        """KIND_STATE_COLS of the kind (defaults without a row); `rfi` -> ValueError."""
        ...

    def set_kind_state(self, project_id: str, kind: str, **fields) -> bool:
        """Upsert KIND_STATE_FIELDS (others ValueError; `account_parties` normalized by
        `normalize_account_parties`); True only when a value changed."""
        ...

    def set_item_kinds(self, project_id: str, kinds: list[str], by: str, *,
                       expect: list[str] | tuple[str, ...] | None = None) -> dict:
        """The project's enabled kinds (`checked_item_kinds`: `item_kinds.ALL_KINDS` order, `rfi`
        only when given; an unknown kind or an empty list (`no_kind_on`) -> ValueError, nothing
        written; unknown project -> KeyError) with `updated_at` /
        `updated_by` under the project row lock, audited `item_kinds_set` {before, after}
        when it changed. `expect` (compare-and-set): the kinds the caller read; when the stored
        kinds (`stored_kinds`) differ under the lock -> KindsChanged, nothing written. Returns
        the project row."""
        ...

    # visits
    def get_last_seen(self, project_id: str, user_oid: str, view: str) -> datetime | None: ...
    def set_last_seen(self, project_id: str, user_oid: str, view: str,
                      cutoff: datetime) -> tuple[datetime | None, datetime]:
        """Moves the user's mark forward to `cutoff` (never back). Returns (previous, stored):
        the mark before this call (None = none) and the mark stored after it
        (= max(previous, cutoff)). Race-free: concurrent calls never both see previous=None."""
        ...
    def undo_last_seen(self, project_id: str, user_oid: str, view: str, *,
                       cutoff: datetime, previous: datetime | None) -> bool:
        """Puts the mark back to `previous` only if it is still exactly `cutoff` (nothing moved
        it since) and `previous` is earlier than `cutoff`; `previous=None` removes the mark.
        True = restored."""
        ...
    def copy_visits(self, project_id: str, mapping: dict[str, str]) -> int:
        """Copy every user's visit of view key `old` to `new` for each `old -> new` (the old
        rows stay); an existing `new` row keeps the later time. Returns the rows inserted or
        advanced."""
        ...

    # lookups (ACC user id -> name, location id -> path, attachment-crawl signatures)
    def merge_people(self, project_id: str, people: dict[str, str], source: str,
                     companies: dict[str, str] | None = None) -> int:
        """Upsert names from `source` ("export" > "attachment" = "activity" > "seed"). A name is
        written when the stored one comes from the same or a lower rank. Blank ids/names are
        ignored. `companies` (id -> company name, ids of `people` only) is stored with the name
        when the name may be written, and always fills a missing company. Returns how many
        names were added or changed. Unknown source -> ValueError."""
        ...

    def fill_people_companies(self, project_id: str, companies: dict[str, str]) -> int:
        """Fills the missing company of stored people (user id -> company name); never a
        name, its source or a known company; unknown ids and blank values ignored. Returns how
        many companies were filled."""
        ...

    def get_people(self, project_id: str) -> dict[str, str]: ...
    def get_companies(self, project_id: str) -> dict[str, str]:
        """user id -> company name (only people whose company is known)."""
        ...
    def set_locations(self, project_id: str, locations: dict[str, str]) -> None:
        """Replace the whole location map."""
        ...

    def get_locations(self, project_id: str) -> dict[str, str]: ...
    def get_crawl_signatures(self, project_id: str,
                             ids: Iterable[str] | None = None) -> dict[str, str]:
        """rfi_id -> signature of the attachment folder state last crawled successfully
        (only `ids` when given)."""
        ...

    def set_crawl_signatures(self, project_id: str, signatures: dict[str, str]) -> None:
        """Merge (upsert) signatures."""
        ...

    # per-RFI derived data (activity crawl, attachment names)
    def get_activity_signatures(self, project_id: str,
                                ids: Iterable[str] | None = None) -> dict[str, str]:
        """rfi_id -> signature (the RFI `updatedAt`) of the activity log last read."""
        ...

    def set_activity_results(self, project_id: str,
                             results: dict[str, tuple[str, datetime | None]]) -> None:
        """Merge rfi_id -> (signature, received_at) from an activity crawl."""
        ...

    def set_activity_log(self, project_id: str,
                         results: dict[str, tuple[str, datetime | None, list[dict]]]) -> None:
        """Merge rfi_id -> (signature, received_at, entries) from an activity crawl: like
        `set_activity_results`, and the RFI's stored activity entries are replaced. Clears
        the history-inaccessible mark and `received_def_hash`, so `received_backlog` re-derives the date (and the history mark)
        from the new entries unless `set_received_v2` stores it first."""
        ...

    def set_rfi_comments(self, project_id: str,
                         results: dict[str, tuple[str, list[dict]]]) -> None:
        """Merge rfi_id -> (comments signature, comments): replaces that RFI's comments."""
        ...

    def get_history_signatures(self, project_id: str, ids: Iterable[str]
                               ) -> dict[str, tuple[str | None, str | None]]:
        """rfi_id -> (activity signature when entries are stored, comments signature when
        comments are stored), for `ids` with either. A stored log in the old format (an entry
        without `model`, see `history.log_is_current`) counts as not stored: its activity part
        is None, so the crawl/backfill re-reads it (the comments part is unaffected)."""
        ...

    def mark_history_stale(self, project_id: str, ids: Iterable[str],
                           attachments: bool = True) -> None:
        """Set the activity signature of `ids` (and, with `attachments`, the attachment-crawl
        signature of those already crawled) to STALE_SIGNATURE: the next crawls re-read them,
        and keep retrying until a read succeeds. Stored entries, comments and received dates
        are kept. `attachments=False` leaves the attachment crawl alone (a change that cannot
        touch the folder, e.g. only assignedTo)."""
        ...

    def stale_history_ids(self, project_id: str) -> set[str]:
        """Live RFIs whose activity or attachment-crawl signature is STALE_SIGNATURE."""
        ...

    def get_rfi_history(self, project_id: str, rfi_id: str) -> dict:
        """{"activity": [entry] | None, "comments": [comment] | None} of one RFI
        (None = never read)."""
        ...

    def set_attachment_names(self, project_id: str, names: dict[str, list[str]], *,
                             files: dict[str, list[dict]] | None = None) -> None:
        """Merge rfi_id -> attachment folder file names (replaces that RFI's list) and, per
        RFI, its attachment records from `files` (`backend.attachments.file_entries`, same
        order); an RFI not in `files` gets None (records unknown for this listing)."""
        ...

    def get_rfi_derived(self, project_id: str, ids: Iterable[str]) -> dict[str, dict]:
        """rfi_id -> {"receivedAt": datetime|None, "attachmentNames": [str],
        "attachmentFiles": [dict]|None, "receivedAtV2": datetime|None,
        "receivedDefHash": str|None, "nyaFirstSeenAt": datetime|None,
        "nyaLastSeenAt": datetime|None, "nyaSeenSource": "current"|"history"|None,
        "nyaSeenAccount": str|None, "viewGroup": 1|2|3|None, "detailStale": bool,
        "openRoundAt": datetime|None} for `ids` that have derived data."""
        ...

    def rfi_received(self, project_id: str, ids: Iterable[str]) -> dict[str, dict]:
        """rfi_id -> {"receivedAt", "receivedAtV2", "receivedDefHash"} (as `get_rfi_derived`,
        without the attachment lists) for `ids` that have derived data; {} for no ids.
        Read-only, not a generation write."""
        ...

    def nya_seen_accounts(self, project_id: str) -> frozenset[str]:
        """The distinct ACC accounts the project's NYA marks were made under
        (`rfi_derived.nya_seen_account`, None left out). Read-only."""
        ...

    def conditions_since(self, project_id: str) -> datetime | None:
        """When the project last switched into conditions mode: the latest `audit_log`
        `conditions_mode_set` row with `after` = conditions and `before` not conditions; None
        when there is none. Read-only."""
        ...

    # custom attribute labels learned from an ACC RFI export
    def merge_attribute_labels(self, project_id: str, attributes: dict[str, str],
                               options: dict[str, dict[str, str]]) -> dict[str, int]:
        """Upsert attr id -> name and attr id -> {option id -> label} (never deletes).
        Returns {"attributes": n, "options": n} added or changed."""
        ...

    def get_attribute_labels(self, project_id: str) -> dict:
        """{"attributes": {attr id: name}, "options": {attr id: {option id: label}}}."""
        ...

    # field catalog (per project and item kind; `kind` other than "rfi" -> ValueError).
    # Rows are never deleted (only a platform-project change clears a project's catalog).
    # Every write takes the project's catalog lock (its `catalog_versions` row, created at 0)
    # and bumps the version once, in the same transaction, when anything changed. Writes to an
    # unknown project -> KeyError.
    def get_catalog(self, project_id: str, kind: str) -> dict:
        """`{"version": int (0 when none), "fields": [row], "options": [row]}`; field rows have
        CATALOG_FIELD_COLS, option rows CATALOG_OPTION_COLS (ordered by key, option id)."""
        ...

    def record_discovered(self, project_id: str, kind: str,
                          discovered: dict[str, DiscoveredField], seen_at: datetime) -> int:
        """What a sync saw (see `plan_discovered`): inserts unseen custom fields/options
        (seen times = `seen_at`, `updated_by` "sync"), refreshes `last_seen_at`, widens
        `value_kind`, sets `name_sync` when given and valid. Returns the rows inserted or
        changed (a seen-time refresh alone does not count)."""
        ...

    def set_catalog_names(self, project_id: str, kind: str, source: str,
                          fields: dict[str, str], options: dict[str, dict[str, str]],
                          by: str, *, clear: dict | None = None) -> dict[str, int]:
        """Write only `name_<source>` (`import` | `sync`), creating missing custom
        field/option rows (unseen, `value_kind` unknown); `clear` empties that column of rows
        still holding an expected name (compare-and-clear); see `plan_names`. Returns
        `{"fields": n, "options": n}` changed (written or cleared)."""
        ...

    def update_catalog_field(self, project_id: str, kind: str, key: str, *, name=UNSET,
                             hidden=UNSET, expected_version: int, by: str) -> int:
        """An editor's change (see `plan_field_update`): version != `expected_version` ->
        StaleCatalog, nothing written. `name=None` clears `name_manual`. A built-in accepts
        only `hidden` (its row is created on first hide). Audit `field_updated`
        `{key, before, after}` in the same transaction. Returns the (new) version; an update
        that changes nothing writes nothing and returns the current version."""
        ...

    def update_catalog_option(self, project_id: str, kind: str, key: str, option_id: str, *,
                              name=UNSET, hidden=UNSET, expected_version: int,
                              by: str) -> int:
        """As `update_catalog_field` for one option of a custom field (see
        `plan_option_update`); audit `option_updated` `{key, option, before, after}`."""
        ...

    def list_rfis(self, project_id: str) -> list[dict]:
        """Data of every non-deleted RFI (importer joins; not for request paths)."""
        ...

    def list_custom_attributes(self, project_id: str) -> list[tuple[str, list]]:
        """`(customIdentifier or "", customAttributes list)` of every non-deleted RFI, in one
        query that reads only those two parts of the stored JSON (field usage counts on the
        setup page; a non-list `customAttributes` reads as [])."""
        ...

    def get_rfi_data_version(self, project_id: str) -> str:
        """An opaque version of the project's RFI rows (one cheap aggregate read): it changes
        when a row is inserted, its data changes, it is deleted or comes back (each such write
        stamps `row_updated_at`), and stays the same when a sync wrote nothing."""
        ...

    def view_generation(self, project_id: str, kind: str = "rfi") -> str:
        """An opaque version of everything a `kind` view result is built from (one cheap
        read). Per kind (Task 3): a write of one kind's items, views, decisions, highlight
        rules, catalog or `:<kind>` config never moves another kind's value; the shared
        people, project row and ACC identity move every kind's. Submittal: rows part =
        `submittals`, `submittal_derived` and the decisions of submittal views; context part
        = submittal views / highlight rules / catalog, `submittal_lookups`, its
        `item_kind_state` row, `:submittal` config keys (+ `SUBMITTAL_SHARED_CONFIG_KEYS`)
        and the shared inputs (`submittal_crawl` and internal columns never). RFI: it
        changes after any committed write to the project's RFIs, derived rows, decisions,
        views, settings / config (sync bookkeeping keys aside), catalog, labels, people,
        highlight rules, project row or ACC identity, and stays the same after reads and
        after writes views never read (sync state, visits, tokens, audit, crawl signatures),
        other kinds' writes and `:<kind>` config keys. A decision of a view that no longer
        exists stays in the RFI rows part. Process caches of view inputs and results key on
        it.
        Format: `<rows part>#<context part>` (`split_generation`): the rows part moves with
        writes to RFI rows, derived rows and view decisions only, the context part with
        every other view input."""
        ...

    def rfi_versions(self, project_id: str) -> dict[str, str]:
        """Live (non-deleted) RFI id -> an opaque version of its row and derived row (one
        cheap read, no payloads): it changes with any write to either row. Incremental view
        builds re-read only the rows whose version moved (`rfi_rows_versioned`)."""
        ...

    def rfi_rows_versioned(self, project_id: str, ids) -> dict[str, tuple[str, StoredRfi, bool]]:
        """Live rows of `ids` (None = every live row) -> `(version, row, in_scope)`, each
        version read with its row (as `rfi_versions` would list it)."""
        ...

    # review rounds (migration 30, `backend/rfi_rounds.py`): stored only for RFIs with two or
    # more rounds; never deleted or renumbered. A view input (rows part of `view_generation`;
    # an RFI's row version moves with its rounds). Every StoredRfi read carries its `rounds`.
    def upsert_rfi_rounds(self, project_id: str,
                          rounds: dict[str, list[RfiRound]]) -> int:
        """Write each RFI's planned rounds (`rfi_rounds.plan_rounds` / `derive_values`):
        insert new round numbers, update a stored round only when its start, source, received
        date or mark differ (IS DISTINCT FROM: a quiet pass writes nothing and keeps every
        cache). A stored round missing from the list is kept (never deleted). An RFI id with
        `~` or a round below 1 -> ValueError (nothing written). Returns rows written."""
        ...

    def rfi_round_inputs(self, project_id: str, ids: Iterable[str]) -> dict[str, dict]:
        """What the rounds pass reads per stored RFI of `ids` (deleted ones too), one read:
        `{"data", "log": stored activity entries or None, "logCurrent": bool
        (`history.log_is_current`), "receivedAt": received_at_v2, "nyaFirstSeenAt",
        "firstSeenAt", "rounds": tuple[RfiRound]}`."""
        ...

    def rfi_round_ids(self, project_id: str, since: datetime | None = None, *,
                      pending: bool = False) -> list[str]:
        """Ids (byte order) of RFIs with stored rounds; `since`: only those whose RFI row was
        written at/after it (the sync's end-of-run pass); `pending`: only those with a round
        still from the sync (source 'sync') or no round marked yet (never planned): the pass
        retries them every run until their log settles them."""
        ...

    def rfi_rounds_health(self, project_id: str) -> dict:
        """`{"unsplit": n}`: live, NYA-marked, not ignored RFIs whose **current** (latest
        stored) round is one the sync saw reopen (source 'sync', `rfi_rounds.
        current_unconfirmed`) and the activity log has not confirmed yet (the group payload's
        `roundsUnconfirmed`, for every viewer), counted only in "With NYA now" (group 1).
        Never once the RFI's current-format activity log was stored at/after the round was
        first seen (`RfiRound.log_read`)."""
        ...

    def unconfirmed_round_ids(self, project_id: str) -> list[str]:
        """Ids (byte order) of live RFIs whose current round is still only the sync's
        (`rfi_rounds.current_unconfirmed`): the activity crawl reads their logs first."""
        ...

    def write_rounds_and_regroup(self, project_id: str, rounds: dict[str, list[RfiRound]],
                                 ids: Iterable[str], *,
                                 involved: Callable[[dict], bool] | None = None
                                 ) -> tuple[int, int]:
        """`upsert_rfi_rounds(rounds)` then `regroup_after_rounds(ids)` in **one**
        transaction (the rfis rows of both locked first, as the upsert): a failure writes
        nothing, so the RFIs stay pending and the next pass retries. -> (rounds written,
        RFIs regrouped); both guarded."""
        ...

    def regroup_after_rounds(self, project_id: str, ids: Iterable[str], *,
                             involved: Callable[[dict], bool] | None = None) -> int:
        """After the rounds pass wrote rounds (`rounds_pass.plan_rfis`): for each live, grouped
        RFI of `ids` with two or more stored rounds, under its rfis row lock,
        `rfi_rounds.regroup_plan`: a current round the log confirmed ('log') sets
        `rfi_derived.open_round_at` to its start, and `view_group` is recomputed with the
        upsert's rule (a current round only the sync saw counts as not answered).
        `involved(data)`: the received rule on current data (None: the fallback, assigned to
        the connected account). Marks are never touched; an RFI moved into group 1 from
        another group gets `became_candidate_at` = now (as the upsert, `enters_with_nya`). Writes only what changed (IS DISTINCT
        FROM: a quiet pass keeps every cache); returns rows written. Ids with `~` are
        skipped."""
        ...

    # locks
    def try_sync_lock(self, project_id: str, *, timeout: float | None = None
                      ) -> ContextManager[SyncLock | None]:
        """The project's sync lock, or None when another session holds it. `timeout` bounds
        the wait for the lock's own connection (None: the pool default); giving up -> None.
        Stores taking `kind=` also take `share=<a held SyncLock>`: the lock is taken on that
        lock's own session (no second connection; the holder of both locks still has a
        working connection on a CLI's two-connection pool)."""
        ...

    # projects, members, audit (`by` = the acting user's upn; unknown project -> KeyError)
    def create_project(self, project_id: str, name: str, connector: str, by: str,
                       item_kinds: list[str] | None = None) -> dict:
        """New project in status `setup`, `conditions_mode` "conditions" (named in the
        INSERT; the column default is still 'legacy' until the schema contract),
        `highlight_source` "rules", `item_kinds` = `checked_item_kinds(item_kinds)` (None ->
        ["rfi"], today's default, so the CLIs keep their behaviour). Bad id/connector/kinds or
        duplicate id -> ValueError, nothing created."""
        ...

    def get_project(self, project_id: str) -> dict | None:
        """The project row, incl. `scope_version`, `scope_hash`, `involvement_hash`,
        `conditions_mode` and `highlight_source`. A deleted project -> None (as unknown)."""
        ...

    def list_projects(self, *, include_deleted: bool = False) -> list[dict]:
        """Every project, by name; deleted ones only with `include_deleted` (naming audit
        rows, never a listing)."""
        ...

    def delete_project(self, project_id: str, by: str) -> None:
        """Soft delete (migration 28): sets `deleted_at` / `deleted_by`, nothing else changes
        (data, members, tokens and views stay; the id stays taken). From then on the project
        reads as unknown (`get_project` None, left out of `list_projects` and a firm
        person's projects). Audited `project_deleted` {name, status}. Unknown or already
        deleted -> KeyError."""
        ...

    def update_project(self, project_id: str, changes: dict, by: str) -> dict:
        """Only `name`, `status`, `scope`; anything else -> ValueError."""
        ...

    def set_platform_project(self, project_id: str, hub_id: str, platform_project_id: str,
                             name: str, region: str, by: str) -> dict:
        """One transaction. Saves `connector_settings = {hub_id, project_id, name, region}`
        (ACC project id without "b."; any field blank -> ValueError naming it). When the
        platform project id changes: if the project has any `rfis` or `sync_state` row (or its
        sync lock is held) -> ValueError("platform_project_locked"), nothing changed; else the
        project's platform lookups are cleared (`app_config` keys `rfi_types*`/`locations*`,
        `people`, `attachment_crawl`, `rfi_derived`, `attribute_labels`, and the field catalog
        `catalog_options`, `catalog_fields`, `catalog_versions`); the project's own settings
        (`increments`, views, decisions, highlight rules) are kept. The same id only updates the
        hub/name/region. Audit `platform_project_set` (no raw ids). A changed id
        also clears the identified platform user in the same transaction (as
        `clear_connection_user`; its `connection_user_cleared` audit follows
        `platform_project_set`, only when someone was identified), so a pick is never syncable
        until identified against it; the same id leaves the identity untouched. Returns the
        project; unknown project -> KeyError."""
        ...

    # Members on the NYA firm list (Task 3, migration 25). A member = a `project_members` row
    # (the sign-in role) linked to a firm person, whose assignment to the project is a staff
    # directory row (active / inactive on the project). Members are never deleted. Initials:
    # a staff row shows its project-only override, else its firm initials when reserved for it
    # in the project (R3.2); every shown value is reserved for that person in the project
    # (`directory_initials`), forever. Every people path takes the firm initials lock, then the
    # project locks (sorted), then rows. Reads first heal a project whose members old code
    # wrote (no firm person, no staff row, unreserved initials). Nothing here is a view input.
    def list_members(self, project_id: str) -> list[dict]:
        """Every member row (inactive ones too), by key: `{email (an email or "", never a
        retired key), name, initials (shown), role, status ("Active"|"Invited"), addedAt,
        addedBy, personId (staff row id), projectStatus, firmStatus, signIn, addressable}`."""
        ...

    def upsert_member(self, project_id: str, email: str, role: str, by: str,
                      name: str = "", *, create_firm_person: bool = False) -> dict:
        """The old routes' add / role change, through the firm list: the member named by
        `email` (by key, else by their firm UPN / email) -> role change (audit `role_changed
        {person, from, to}`); else the firm person with that UPN / email -> assigned
        (`assign_firm_person`, a project-only override derived when their initials are held
        here); else with `create_firm_person` a manual firm person (Admin path, audited
        `firm_person_added`) then assigned; else PersonConflict("not_in_firm_list"). An
        inactive member -> PersonConflict("person_inactive"); a retired key ->
        PersonConflict("member_not_addressable"). A `name` fills empty names only
        (`fill_member_name`). Returns the member (`list_members` shape)."""
        ...

    def assign_firm_person(self, project_id: str, firm_person_id: str, role: str, *, by: str,
                           initials: str | None = None, reactivate: bool = False,
                           inactive: bool = False) -> dict:
        """Assign a firm person to the project (one transaction): refused when left out
        (`person_left_out`), inactive at NYA (`person_firm_inactive`) or left
        (`person_former`). A not-yet-reviewed person stays so (audit
        `firm_person_assigned_unreviewed`) with a project-only override, no firm initials; a
        kept person without firm initials gets them first. `initials` = a typed project-only
        override (free in the project and not another firm person's firm initials, else
        InitialsTaken). Firm initials held here by someone else and no override ->
        InitialsTaken (holder, project). An inactive assignment -> PersonConflict(
        "person_inactive") unless `reactivate`; an active one -> role change only. Writes the
        member row (key = UPN, else email; a re-used key held by another person's row is
        retired to `former:<id>`, audit `member_key_retired`), the staff row and the
        reservation; audit `member_added {person, role, initials?}` (+
        `person_initials_override`). `inactive` (people_cli import; not with `reactivate`,
        ValueError): the new assignment is written inactive in the same transaction (audit
        `person_inactivated` follows; never any access), allowed also for a person inactive at
        NYA or left (only left out is refused); a person already listed in the project is
        returned unchanged. Returns the `list_directory` entry."""
        ...

    def set_member_initials(self, project_id: str, email: str, initials: str,
                            by: str) -> dict:
        """The old PATCH: sets the member's project-only override (1-4 letters A-Z, else
        ValueError; equal to the firm initials clears it). Held in the project by someone else
        or another firm person's firm initials -> InitialsTaken (a ValueError
        `initials_taken`, with the holder's label). Audit `person_initials_override` when
        changed. Unknown project or member -> KeyError. Returns the member."""
        ...

    def fill_member_name(self, project_id: str, email: str, name: str, by: str) -> dict:
        """Set the member's name only when empty (and the firm person's when they have none),
        then initials when the person shows none (firm initials for a kept person). `{email,
        nameSet: bool, initials: newly shown or ""}`; audit `member_name_filled` with that
        detail when anything changed. Unknown member -> KeyError; a too-long name ->
        ValueError."""
        ...

    def remove_member(self, project_id: str, email: str, by: str) -> bool:
        """Marks the member's assignment inactive (`set_directory_active`), never deletes;
        True when the member exists (already inactive: True, nothing written)."""
        ...

    def member_access(self, project_id: str, oid: str, emails: Iterable[str],
                      display_name: str = "") -> tuple[str | None, bool]:
        """`(role, left)` in one statement (R3.1): `me` = the firm person holding the token's
        object id (lower-cased); "left" = `me` is left, else (no `me`) an email-matched firm
        row without an object id, not link-blocked, is left. The member row matches by object
        id, by `me`, by email while unlinked, or (no `me`) through an email-matched firm
        person without an object id that is not blocked, left out or left. `role` is None when
        there is no match, the assignment is inactive, the person is inactive at NYA or left,
        or `left`. A match that needs it fills (and audits): the link (heal), the object id
        (only on the member's own firm person, R3.1; a users-file one is re-linked, S9), an
        empty name and initials."""
        ...

    def member_role(self, project_id: str, oid: str, emails: Iterable[str],
                    display_name: str = "") -> str | None:
        """`member_access(...)[0]`."""
        ...

    def memberships(self, oid: str, emails: Iterable[str]) -> dict[str, str]:
        """project id -> role for every active assignment (same matching as `member_access`);
        {} for a left person."""
        ...

    def firm_left(self, oid: str, emails: Iterable[str]) -> bool:
        """The "left" answer of `member_access`, without a project."""
        ...

    # The project directory (Task 3): staff rows (firm people) plus outside people and
    # companies of the project. Ids are opaque 12-hex strings, never shown.
    def list_directory(self, project_id: str) -> list[dict]:
        """Every person of the project, every status, sorted by `people_directory.sort_key`, in
        the `firm_rules.directory_view` shape: `id, kind, name, initials, initialsOverride,
        company, email, memberEmail, role, signIn, status, firmStatus, reviewState,
        inactiveAt, inactiveBy, version, initialsHistory, initialsConflict, memberRowMissing,
        firmPersonId`. Heals first (lock only when there is work)."""
        ...

    def directory_person(self, project_id: str, person_id: str) -> dict | None: ...

    def directory_labels(self, project_id: str, ids: Iterable[str]) -> dict[str, dict]:
        """`{id: {label, initials, status}}` for the listed ids (unknown ones absent); one
        query."""
        ...

    def people_stamp(self, project_id: str) -> str:
        """Moves when a label could change (the project's directory rows and reservations, any
        firm person); open tabs reload the people when it does (R2.9)."""
        ...

    def add_directory_person(self, project_id: str, kind: str, *, name: str,
                             company: str | None = None, email: str | None = None,
                             initials: str | None = None, by: str,
                             confirm_duplicate: bool = False) -> dict:
        """An outside person or company (`people_directory.check_person_input`, PersonInputError
        on bad input): initials typed (held in the project -> InitialsTaken) or derived over
        the project's reservations (R2.6); the same folded name + company already listed ->
        PersonConflict("person_exists", them) unless `confirm_duplicate`; at most
        `MAX_PEOPLE_PER_PROJECT` -> PersonConflict("directory_full"). Audit `person_added
        {person, kind, initials}`."""
        ...

    def update_directory_person(self, project_id: str, person_id: str, *,
                                expected_version: int | None, by: str, name=None,
                                company=None, email=None) -> dict:
        """Outside person / company fields (None = unchanged); staff ->
        PersonInputError("staff_fields_on_firm_list"); StalePerson on a version mismatch; audit
        `person_updated {person, kind, fields}` when changed."""
        ...

    def set_directory_initials(self, project_id: str, person_id: str, initials: str, *,
                               expected_version: int | None, by: str) -> dict:
        """Outside person / company: new initials (held by someone else -> InitialsTaken; old
        values stay theirs), audit `person_initials_set`. Staff: the project-only override
        ("" or the firm initials clears it), audit `person_initials_override`."""
        ...

    def set_directory_active(self, project_id: str, person_id: str, active: bool, *,
                             expected_version: int | None, by: str) -> dict:
        """Mark inactive / active on the project (any kind); audit `person_inactivated` /
        `person_reactivated {person, kind, initials}`; no-op when unchanged. Initials stay
        reserved."""
        ...

    # NYA firm list (migration 25; backend/firm_rules.py). Firm rows are never deleted. Every
    # write is audited in the same transaction with `project_id` NULL and details holding the
    # firm person id only (`{person}`), never a name, UPN, email or object id. Admin edits
    # compare-and-set `version` (StalePerson); the Entra refresh never bumps it. Initials
    # decisions and writes run under the firm initials lock (then project locks, sorted).
    # None of these tables is a view input: no method here moves `view_generation`.
    def list_firm_people(self, *, domains: frozenset[str] = frozenset()) -> list[dict]:
        """Every firm person (all review states and statuses), sorted by name, in the
        `firm_rules.firm_view` shape: `id, name, displayName, nameOverride, givenName, surname,
        upn, email, jobTitle, department, initials, initialsHistory, reviewState, firmStatus,
        statusAt, statusBy, source, entraState, entraSeenAt, entraCreatedAt, linked,
        linkCheck, suggestion ({code} | None, from `domains`), projects ([{projectId, name,
        role, projectStatus}]), version`. Two queries."""
        ...

    def firm_person(self, person_id: str, *,
                    domains: frozenset[str] = frozenset()) -> dict | None: ...

    def firm_labels(self, ids: Iterable[str]) -> dict[str, str]:
        """`{firm person id: current label}` ("Name (INI)", the override first) for the listed
        ids (unknown ones absent); one query. The admin portal names people in audit rows by
        it at read time (R2.7 S4)."""
        ...

    def firm_candidates(self, project_id: str) -> list[dict]:
        """The firm people a PM may assign to the project, one statement (the picker reads
        2,000 people in well under 50 ms): active at NYA, not left out, without an active
        staff row in the project; sorted by name. Each `{firmPersonId, name, initials, upn,
        email, jobTitle, reviewState, onProject}` (`onProject` "inactive" for an inactive
        assignment, else None). Read only (no heal)."""
        ...

    def find_firm_person(self, *, oid: str = "", emails: Iterable[str] = ()) -> dict | None:
        """With `oid` (sign-in): the row with that object id; else an UPN / email match only
        among rows with no oid that are not left, excluded or link-blocked. Without (invites,
        CLIs): an UPN / email match among all rows not link-blocked, preferring not left, then
        not missing in Entra. Several -> None (WARNING `ambiguous_firm_match`, counts only)."""
        ...

    def firm_refresh_rows(self) -> list:
        """Every firm person as `entra_people.FirmRow` (the refresh plan's input)."""
        ...

    def firm_initials_taken(self) -> set[str]:
        """Every value in `firm_initials` (current and old). Read only."""
        ...

    def people_backfill_gaps(self) -> dict:
        """`{unlinked, noDirectoryRow, initialsNotReserved}`: members without a firm person,
        linked members without a staff directory row, staff rows whose effective initials are
        not reserved for them or that carry `conflict_initials`. Read only."""
        ...

    def apply_firm_refresh(self, plan, *, holder: str, source: str, by: str) -> dict:
        """Apply an `entra_people.RefreshPlan` in one transaction, fenced by the lease (`holder`
        must hold an unexpired lease, else nothing is written: `{"status": "lease_lost"}`).
        Adds new people ("new", no initials), links / re-links object ids, writes changed
        Entra fields and states, link candidates and blocks; `entra_seen_at` moves at most
        once per Pacific day. Never changes firm status, review state, initials or `version`.
        Idempotent: one audit row per written change plus the summary
        `firm_directory_refreshed {source, counts, warnings}`. Returns `{"status": "applied",
        "counts": {...written...}, "warnings": [...]}`. `source`: "entra" | "csv"."""
        ...

    def claim_firm_refresh(self, holder: str, *, lease_seconds: int = FIRM_LEASE_SECONDS,
                           trigger: str) -> bool:
        """Take the refresh lease when free or expired (database time). Works on an empty
        table (an upsert)."""
        ...

    def renew_firm_refresh(self, holder: str, lease_seconds: int = FIRM_LEASE_SECONDS) -> bool:
        """Extend a lease `holder` still holds unexpired; False = lost."""
        ...

    def finish_firm_refresh(self, holder: str, *, status: str, counts: dict,
                            error: str | None = None) -> bool:
        """Record the result and release the lease, only while `holder` holds it (False:
        nothing written). `lastSuccessAt` moves on `ok` / `warning`."""
        ...

    def record_firm_refresh_outcome(self, status: str, error: str | None = None) -> None:
        """Record a result without the holder check (a run that lost its lease); never touches
        the lease."""
        ...

    def firm_refresh_state(self) -> dict:
        """`{running, lastTrigger, lastStartedAt, lastFinishedAt, lastStatus, lastError,
        lastCounts, lastSuccessAt}`; never ran (or no row) -> running False, the rest empty."""
        ...

    def set_firm_review(self, changes, *, by: str) -> list[dict]:
        """`[{id, state: new|kept|excluded, version}]` (at most FIRM_REVIEW_BATCH_MAX), all or
        nothing: a version mismatch -> StalePerson([current...]); leaving out a person with a
        project assignment -> PersonConflict("person_on_projects"). Keeping a person without
        initials derives firm initials (their project-only initials first when free, else
        `pick_firm_initials`) and reserves them; none derivable -> kept without. Audits
        `firm_person_kept {person, initials?}` / `firm_person_left_out` /
        `firm_person_back_to_review`; unchanged rows: nothing. Returns the people."""
        ...

    def set_firm_status(self, person_id: str, status: str, *, expected_version: int | None,
                        by: str, guard: FirmGuard | None = None) -> dict:
        """active | inactive | left; unchanged: no-op, no audit. Audit `firm_person_status_set
        {person, from, to, projects: n}`. Never touches project rows. `guard` (the route): under
        the firm lock, `firm_rules.status_refusal` over every firm row -> FirmStatusRefused
        (nothing written)."""
        ...

    def set_firm_person(self, person_id: str, *, expected_version: int | None, by: str,
                        name_override: str | None = None,
                        initials: str | None = None) -> dict:
        """Name override (trimmed, max 200, "" clears; audit `firm_person_renamed {person}`)
        and / or typed firm initials (1-4 letters): held by another firm person (current or
        old), or by someone else in a project where this person shows their firm initials ->
        InitialsTaken(holder label, project name). Old values stay theirs; the new value is
        reserved there and mirrored into their member rows (audit `firm_person_initials_set
        {person, from, to}`)."""
        ...

    def add_firm_person_manual(self, *, email: str, name: str, initials: str | None = None,
                               by: str) -> dict:
        """A kept person not (yet) in Entra (`source 'manual'`). An email matching any firm
        person's UPN / email -> PersonConflict("person_exists", that person). Initials typed
        (free firm-wide) or derived. Audit `firm_person_added {person}`."""
        ...

    def resolve_firm_link(self, person_id: str, decision: str, *,
                          expected_version: int | None, by: str) -> dict:
        """A possible UPN re-use (`linkCheck`): "same" links the candidate object id (audit
        `firm_person_linked`); "new" blocks the row from email matches (audit
        `firm_person_link_refused`), so the next refresh adds the Entra user as a new person.
        No candidate -> PersonConflict("no_link_candidate"); "same" on a row marked left ->
        PersonConflict("person_left") (linking would make the signed-in user left: set the
        status to active first)."""
        ...

    def add_audit(self, project_id: str | None, by: str, action: str, detail: dict) -> None: ...
    def list_audit(self, project_id: str, limit: int = 100) -> list[dict]:
        """`{at, by, action, detail}`, newest first."""
        ...

    # cross-project audit search (Admin activity log; migration 20 indexes)
    def search_audit(self, q: AuditQuery, limit: int) -> list[dict]:
        """`[{"id", "at" (datetime), "by", "projectId", "action", "detail"}]` matching `q`,
        newest first (at DESC, id DESC); `limit` clamped 1..AUDIT_PAGE_MAX."""
        ...

    def count_audit(self, q: AuditQuery, cap: int) -> tuple[int, bool, int | None]:
        """(matching rows up to `cap`, more than `cap` match, max id of the counted rows or
        None when none match). Capped: never counts past cap + 1 rows."""
        ...

    def audit_detail_bytes(self, q: AuditQuery) -> int:
        """Sum of the decoded detail text size (`octet_length(detail::text)`) of the matching
        rows (`q.max_id` respected); 0 when none."""
        ...

    def audit_export_refs(self, q: AuditQuery, limit: int,
                          ref_keys: Iterable[str]) -> list[dict]:
        """As `search_audit` (same rows, same order) but `[{"id", "at", "projectId", "action",
        "refs"}]`: `refs` holds only the detail keys in `ref_keys` that the row has (ValueError
        on a key not matching `^[A-Za-z_]+$`), never the rest of the detail."""
        ...

    def audit_by_values(self) -> list[str]:
        """Distinct by_user, sorted by Python string order (both stores)."""
        ...

    def audit_actions_seen(self) -> list[str]:
        """Distinct action, sorted."""
        ...

    def rfi_numbers(self, project_id: str, ids: Iterable[str]) -> dict[str, str | None]:
        """Stored RFI id -> custom_identifier (None when blank); ids not stored are absent."""
        ...

    def view_names(self, project_id: str, ids: Iterable[str]) -> dict[str, tuple[str, str]]:
        """View id -> (name, visibility); ids with no view are absent."""
        ...

    # registering the existing (pre-projects) project in place
    def project_row_counts(self, project_id: str) -> dict[str, int]:
        """Rows under `project_id` in each of PROJECT_DATA_TABLES, then each of
        SUBMITTAL_DATA_TABLES, in that order (read only). Any row in `rfis` / `sync_state` /
        `submittals` / `submittal_sync_state` pins the platform project."""
        ...

    def register_existing(self, project_id: str, name: str, by: str,
                          seed_people: dict[str, str]) -> dict:
        """One transaction: create the project (status `active`, `connector_settings =
        {"project_id": project_id}`, `conditions_mode` "conditions", `highlight_source`
        "rules"), relabel the
        'global' connection rows to `project_id` (tokens and counters untouched), `merge_people(project_id, seed_people, "seed")`, audit
        `project_registered`. Already registered, a bad id/name, or nothing to register (no
        'global' connection and no data rows under the id) -> ValueError. Returns
        `{"connectionRelabeled": bool, "seedPeople": n, "rowsUnderProject": {table: count}}`
        (counts taken before seeding); no data row is rewritten."""
        ...

    def unregister_existing(self, project_id: str, by: str) -> None:
        """Reverse `register_existing`: relabel the connection back to 'global' and delete the
        project row with the rows that reference it: its field catalog (rebuilt by the next
        sync), its saved views (decisions, like `review_decisions`, stay under the id) and
        its highlight rules.
        Unknown project -> KeyError; members or another project -> ValueError."""
        ...
