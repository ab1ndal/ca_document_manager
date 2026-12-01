"""Storage contract (Store protocol), value types and the ACC client protocol.

Implementations: `backend.pg_store.PostgresStore` (Postgres) and `tests.fakes.InMemoryStore`.
Every implementation takes an injectable clock `now: Callable[[], datetime]` in its constructor.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, ContextManager, Iterable, Protocol, runtime_checkable

OPEN_STATUSES = ("open", "openRev1", "openRev2")
SYNC_KINDS = ("incremental", "full")
DECISIONS = ("accepted", "rejected", None)
OAUTH_STATE_TTL_SECONDS = 600
RUNNING_HEARTBEAT_SECONDS = 120
STALE_INCREMENTAL_SECONDS = 30 * 60
STALE_FULL_SECONDS = 36 * 3600

PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
PROJECT_ROLES = ("pm", "staff")
PROJECT_STATUSES = ("setup", "active", "archived")
PROJECT_CONNECTORS = ("acc",)
PROJECT_UPDATE_KEYS = ("name", "status", "scope")
# Tables holding a project's data rows (column `project_id`). `register_existing` only counts
# them: registering an existing project never rewrites one of these rows.
PROJECT_DATA_TABLES = ("app_config", "review_decisions", "rfis", "sync_state", "user_visits",
                       "people", "attachment_crawl", "rfi_derived", "attribute_labels")
# The connection row (`acc_credentials`/`acc_identity`) of the single pre-projects install,
# until `register_existing` relabels it to the project's id.
LEGACY_CONNECTION_ID = "global"


def default_scope() -> dict:
    return {"kind": "assigned_to_connection", "statuses": list(OPEN_STATUSES)}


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


def is_candidate(columns: dict, deleted: bool, user_id: str | None) -> bool:
    """Open, non-deleted, and assigned to the connected ACC identity."""
    return (
        user_id is not None
        and not deleted
        and columns.get("status") in OPEN_STATUSES
        and user_id in (columns.get("assigned_ids") or [])
    )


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
class Decision:
    rfi_id: str
    increment: int
    decision: str | None  # None = cleared (tombstone)
    signature: str
    version: int
    decided_at: datetime
    decided_by: str  # "<oid>|<upn>"


@dataclass(frozen=True)
class StoredRfi:
    data: dict
    first_seen_at: datetime
    became_candidate_at: datetime | None
    acc_updated_at: datetime | None
    has_detail: bool
    deleted_at: datetime | None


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

    # decisions
    def get_decisions(self, project_id: str, increment: int) -> dict[str, Decision]: ...
    def decide_atomic(self, project_id: str, increment: int, rfi_id: str,
                      decision: str | None, expected_version: int | None,
                      expected_signature: str,
                      evaluate: Callable[[StoredRfi | None], tuple[str | None, bool]],
                      decided_by: str) -> Decision: ...

    # rfis
    def upsert_search_rows(self, project_id: str, rows: Iterable[dict]) -> int: ...
    def upsert_detail_rows(self, project_id: str, rows: Iterable[dict]) -> int: ...
    def open_without_detail(self, project_id: str) -> list[str]: ...
    def candidate_ids(self, project_id: str, user_id: str) -> set[str]: ...
    def open_candidates(self, project_id: str, user_id: str) -> list[StoredRfi]: ...
    def get_rfi(self, project_id: str, rfi_id: str) -> StoredRfi | None: ...
    def all_ids(self, project_id: str) -> set[str]: ...
    def mark_deleted(self, project_id: str, ids: set[str]) -> int: ...

    # sync state
    def get_sync_state(self, project_id: str, kind: str) -> dict | None: ...
    def start_sync(self, project_id: str, kind: str) -> None: ...
    def heartbeat(self, project_id: str, kind: str) -> None: ...
    def finish_sync(self, project_id: str, kind: str, status: str, counts: dict,
                    warnings: list[str], error: str | None,
                    watermark: datetime | None) -> None: ...
    def sync_health(self, project_id: str) -> dict: ...

    # visits
    def get_last_seen(self, project_id: str, user_oid: str, view: str) -> datetime | None: ...
    def set_last_seen(self, project_id: str, user_oid: str, view: str,
                      cutoff: datetime) -> None: ...

    # lookups (ACC user id -> name, location id -> path, attachment-crawl signatures)
    def merge_people(self, project_id: str, people: dict[str, str], source: str,
                     companies: dict[str, str] | None = None) -> int:
        """Upsert names from `source` ("export" > "attachment" = "activity" > "seed"). A name is
        written when the stored one comes from the same or a lower rank. Blank ids/names are
        ignored. `companies` (id -> company name, ids of `people` only) is stored with the name
        when the name may be written, and always fills a missing company. Returns how many
        names were added or changed. Unknown source -> ValueError."""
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
        `set_activity_results`, and the RFI's stored activity entries are replaced."""
        ...

    def set_rfi_comments(self, project_id: str,
                         results: dict[str, tuple[str, list[dict]]]) -> None:
        """Merge rfi_id -> (comments signature, comments): replaces that RFI's comments."""
        ...

    def get_history_signatures(self, project_id: str, ids: Iterable[str]
                               ) -> dict[str, tuple[str | None, str | None]]:
        """rfi_id -> (activity signature when entries are stored, comments signature when
        comments are stored), for `ids` with either."""
        ...

    def get_rfi_history(self, project_id: str, rfi_id: str) -> dict:
        """{"activity": [entry] | None, "comments": [comment] | None} of one RFI
        (None = never read)."""
        ...

    def set_attachment_names(self, project_id: str, names: dict[str, list[str]]) -> None:
        """Merge rfi_id -> attachment display names (replaces that RFI's list)."""
        ...

    def get_rfi_derived(self, project_id: str, ids: Iterable[str]) -> dict[str, dict]:
        """rfi_id -> {"receivedAt": datetime|None, "attachmentNames": [str]} for `ids` that
        have derived data."""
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

    def list_rfis(self, project_id: str) -> list[dict]:
        """Data of every non-deleted RFI (importer joins; not for request paths)."""
        ...

    def rfi_folder_urns(self, project_id: str) -> set[str]:
        """`virtualFolderUrn` of every non-deleted RFI of the project (download allow-list)."""
        ...

    # locks
    def try_sync_lock(self, project_id: str, *, timeout: float | None = None
                      ) -> ContextManager[SyncLock | None]:
        """The project's sync lock, or None when another session holds it. `timeout` bounds
        the wait for the lock's own connection (None: the pool default); giving up -> None."""
        ...

    # projects, members, audit (`by` = the acting user's upn; unknown project -> KeyError)
    def create_project(self, project_id: str, name: str, connector: str, by: str) -> dict:
        """New project in status `setup`. Bad id/connector or duplicate id -> ValueError."""
        ...

    def get_project(self, project_id: str) -> dict | None: ...
    def list_projects(self) -> list[dict]:
        """Every project, by name."""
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
        `people`, `attachment_crawl`, `rfi_derived`, `attribute_labels`). The same id only
        updates the hub/name/region. Audit `platform_project_set` (no raw ids). A changed id
        also clears the identified platform user in the same transaction (as
        `clear_connection_user`; its `connection_user_cleared` audit follows
        `platform_project_set`, only when someone was identified), so a pick is never syncable
        until identified against it; the same id leaves the identity untouched. Returns the
        project; unknown project -> KeyError."""
        ...

    def list_members(self, project_id: str) -> list[dict]:
        """`{email, name, initials, role, status ("Active"|"Invited"), addedAt, addedBy}`
        (no ids; "" for a missing name or initials)."""
        ...

    # Initials (see backend/initials.py) are unique per project, case-insensitively. They are
    # derived automatically only while a member has none, when their name first becomes known
    # (added with a name, named later, or named by sign-in); existing initials are never
    # changed automatically. Every derivation/check runs under a per-project lock.
    def upsert_member(self, project_id: str, email: str, role: str, by: str,
                      name: str = "") -> dict:
        """Add a member (audit `member_added`, with `initials` when derived from `name`) or
        change their role (audit `role_changed`). A `name` for an existing member is
        `fill_member_name` (never overwrites)."""
        ...

    def set_member_initials(self, project_id: str, email: str, initials: str,
                            by: str) -> dict:
        """Set initials by hand (1-4 letters A-Z, else ValueError). Held by another member ->
        ValueError(INITIALS_TAKEN). Audit `member_initials_set {email, from, to}` when
        changed. Unknown project or member -> KeyError. Returns the member.
        Automatic values may contain a digit (ES2, ME10) and so cannot be typed back here;
        the UI never resubmits an unchanged value (it short-circuits), so keeping a numbered
        default needs no call, and replacing it takes letters only."""
        ...

    def fill_member_name(self, project_id: str, email: str, name: str, by: str) -> dict:
        """Set the display name only when empty, then initials (from the stored name) only
        when empty. `{email, nameSet: bool, initials: newly set or ""}`; audit
        `member_name_filled` with that detail when anything changed. Unknown member ->
        KeyError; a too-long name -> ValueError."""
        ...

    def remove_member(self, project_id: str, email: str, by: str) -> bool: ...
    def member_role(self, project_id: str, oid: str, emails: Iterable[str],
                    display_name: str = "") -> str | None:
        """Role of the member whose `entra_oid == oid`, else whose email is in `emails`
        (an email match fills `entra_oid`/`display_name`, and initials when it fills the name
        and they are empty; not audited)."""
        ...

    def memberships(self, oid: str, emails: Iterable[str]) -> dict[str, str]:
        """project id -> role for every project the user is a member of."""
        ...

    def add_audit(self, project_id: str | None, by: str, action: str, detail: dict) -> None: ...
    def list_audit(self, project_id: str, limit: int = 100) -> list[dict]:
        """`{at, by, action, detail}`, newest first."""
        ...

    # registering the existing (pre-projects) project in place
    def project_row_counts(self, project_id: str) -> dict[str, int]:
        """Rows under `project_id` in each of PROJECT_DATA_TABLES (read only)."""
        ...

    def register_existing(self, project_id: str, name: str, by: str,
                          seed_people: dict[str, str]) -> dict:
        """One transaction: create the project (status `active`, `connector_settings =
        {"project_id": project_id}`), relabel the 'global' connection rows to `project_id`
        (tokens and counters untouched), `merge_people(project_id, seed_people, "seed")`, audit
        `project_registered`. Already registered, a bad id/name, or nothing to register (no
        'global' connection and no data rows under the id) -> ValueError. Returns
        `{"connectionRelabeled": bool, "seedPeople": n, "rowsUnderProject": {table: count}}`
        (counts taken before seeding); no data row is rewritten."""
        ...

    def unregister_existing(self, project_id: str, by: str) -> None:
        """Reverse `register_existing`: relabel the connection back to 'global' and delete the
        project row. Unknown project -> KeyError; members or another project -> ValueError."""
        ...
