"""Test doubles: InMemoryStore (full Store protocol), FakeHttp, FakeAcc, JWT helpers, FakeClock."""
from __future__ import annotations

import copy
import hashlib
import dataclasses
import functools
import hmac
import json as jsonlib
import math
import re
import secrets
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import replace as dc_replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from backend import cell_locks as cl
from backend import db, rfi_rounds
from backend import firm_rules as fr
from backend import people_directory as pd
from backend import internal_columns as ic
from backend import person_convert as pconv
from backend.errors import (AccAuthExpired, AccError, CellLocked, Conflict, Forbidden,
                            RulesChanged,
                            StaleCatalog, StaleInternalColumn, StaleRule, StaleSettings,
                            StaleView, TooManyLocks, ViewHasInternalColumns)
from backend.initials import check_initials, unique_initials
from backend.history import last_open_round_at, log_is_current
from backend.rfi_columns import extract_columns, parse_ts
from backend.secrets_box import SecretBox, TokenCryptoError, generate_key
from backend.store import (
    FIRM_LEASE_SECONDS,
    FIRM_REFRESH_OUTCOMES,
    FIRM_REFRESH_SOURCES,
    FirmStatusRefused,
    InitialsTaken,
    PersonConflict,
    StalePerson,
    SUBMITTAL_HEALTH_KEYS,
    SUBMITTAL_SHARED_CONFIG_KEYS,
    SubmittalRow,
    check_view_kind,
    kind_config_key,
    submittal_file_names,
    submittal_view_data,
    AuditQuery,
    audit_limit,
    check_audit_ref_keys,
    GENERATION_SEP,
    VIEW_GENERATION_SKIP_CONFIG,
    DECISION_AUDIT_ACTION,
    DECISIONS,
    IGNORED_STATUSES,
    is_ignored,
    FIND_LIMIT,
    OAUTH_STATE_TTL_SECONDS,
    OPEN_STATUSES,
    STALE_SIGNATURE,
    RUNNING_HEARTBEAT_SECONDS,
    STALE_FULL_SECONDS,
    SYNC_RUN_DETAIL_KEYS,
    SYNC_RUN_KEEP_DAYS,
    SYNC_RUN_LIST_KEYS,
    clip_sync_run,
    sync_run_limit,
    incremental_stale,
    SYNC_KINDS,
    CONNECTION_CHANGED,
    LEGACY_CONNECTION_ID,
    PLATFORM_PROJECT_LOCKED,
    PROJECT_DATA_TABLES,
    SUBMITTAL_DATA_TABLES,
    SETTINGS_AUDIT_ACTIONS,
    UNSET,
    Credentials,
    StoredRfi,
    ViewDecision,
    check_view_decisions,
    decision_audit_detail,
    plan_new_view,
    plan_new_views,
    plan_reorder,
    plan_view_update,
    sort_views,
    view_audit_detail,
    view_audited,
    check_conditions_mode,
    check_settings_key,
    clean_people,
    is_candidate,
    rank_number_matches,
    fallback_in_scope,
    fallback_involved,
    is_terminal,
    view_group,
    round_start,
    answered_as_reviewer,
    reopen_stamp,
    GROUP_CLOSED,
    VIEW_GROUPS,
    detail_stale_after,
    enters_with_nya,
    is_platform_config_key,
    catalog_audit_detail,
    check_email,
    check_item_kind,
    check_new_project,
    check_platform_project,
    normalize_platform_project_id,
    check_project_changes,
    check_project_name,
    check_member_name,
    check_role,
    default_scope,
    normalize_emails,
    people_source_rank,
    plan_discovered,
    plan_field_update,
    plan_names,
    plan_option_update,
    check_highlight_source,
    check_rule_changes,
    plan_new_rule,
    plan_replace_rules,
    plan_rule_update,
    plan_rules_reorder,
    rule_audit,
    rule_audit_detail,
    sort_rules,
    KIND_STATE_COLS,
    SUBMITTAL_CRAWL_COLS,
    SUBMITTAL_DERIVED_COLS,
    SUBMITTAL_SCOPE_KEY,
    SUBMITTAL_SYNC_EXTRA_COLS,
    AUDIT_PER_KEY,
    SETTINGS_REQUIRED,
    StoredSubmittal,
    check_kind_state_fields,
    check_lookup_lists,
    check_party_names,
    keep_history_names,
    plan_party_names,
    check_state_kind,
    check_sync_item_kind,
    KindsChanged,
    checked_item_kinds,
    stored_kinds,
    files_sig_current,
    plan_submittal_derivation,
    rank_submittal_matches,
    submittal_content,
    submittal_stored_data,
    union_seen_by,
)
from backend import submittal_revisions, submittal_rules

UTC = timezone.utc


def _ms(delta: timedelta) -> int:
    """A duration in whole milliseconds (Postgres: `(extract(epoch ...) * 1000)::int`)."""
    return int(round(delta.total_seconds() * 1000))


def _holds_lock(lock: dict, lease_id, session_id, by) -> bool:
    """The caller holds this lock: its lease or its session, with the same holder key."""
    return lock["holder_key"] == by and (
        (lease_id is not None and lock["lease_id"] == lease_id)
        or (session_id is not None and lock["session_id"] == session_id))


# ====================================================================== clock

class FakeClock:
    """Callable clock: `clock()` / `clock.now()` return the current fake time."""

    def __init__(self, start: datetime | None = None):
        self._t = start or datetime(2026, 11, 25, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._t

    __call__ = now

    def advance(self, **kwargs) -> datetime:
        self._t += timedelta(**kwargs)
        return self._t

    def set(self, t: datetime) -> None:
        self._t = t


# ====================================================================== store

# derived columns `set_received_v2` writes (a change of any moves the generation)
_RECEIVED_V2_KEYS = ("received_v2", "received_def_hash", "nya_first_seen_at",
                     "nya_last_seen_at", "nya_seen_source", "nya_seen_account")

@dataclass
class _Row:
    data: dict
    columns: dict
    first_seen_at: datetime
    became_candidate_at: datetime | None
    has_detail: bool
    deleted_at: datetime | None
    in_scope: bool = False
    row_updated_at: datetime | None = None  # stamped on every real write, as in Postgres

    def frozen(self, derived: dict | None = None) -> StoredRfi:
        """`derived`: the RFI's entry of the store's derived map (involvement fields)."""
        derived = derived or {}
        return StoredRfi(
            data=copy.deepcopy(self.data),
            first_seen_at=self.first_seen_at,
            became_candidate_at=self.became_candidate_at,
            acc_updated_at=self.columns["acc_updated_at"],
            has_detail=self.has_detail,
            deleted_at=self.deleted_at,
            view_group=derived.get("view_group"),
            nya_first_seen_at=derived.get("nya_first_seen_at"),
            nya_seen_source=derived.get("nya_seen_source"),
            history_inaccessible_at=derived.get("inaccessible_at"),
            nya_observed_at=derived.get("nya_observed_at"),
            rounds=_read_rounds(derived),
        )


def _read_rounds(e: dict) -> tuple:
    """A derived row's stored rounds as the stores read them (`RfiRound.log_read`: the
    current-format log stored at/after the round was first seen; Postgres alike)."""
    return rfi_rounds.with_log_read(e.get("rounds") or (),
                                    e.get("crawled_at") if e.get("log_current") else None)


class InMemoryLock:
    def __init__(self):
        self.lost = False  # tests may flip this to simulate a dropped lock connection
        self.owner = threading.get_ident()  # the thread that took it

    def alive(self) -> bool:
        return not self.lost


# the document kinds with a sync lock (`try_sync_lock(kind=)`, as PostgresStore)
SYNC_LOCK_KINDS = ("rfi", "submittal")
# app_config keys of a kind that name platform ids: cleared on a platform project change (as
# PostgresStore._PLATFORM_KIND_CONFIG_KEYS)
PLATFORM_KIND_CONFIG_KEYS = ("nya_parties:submittal", "nya_parties", "nya_parties_known")

class InMemoryStore:
    """Full Store protocol in memory. One `threading.Lock` stands in for DB transactions."""

    def __init__(self, now: Callable[[], datetime] | None = None, box: SecretBox | None = None):
        self.now = now or (lambda: datetime.now(UTC))
        # tokens are kept sealed, as PostgresStore keeps them (default: a fresh random key)
        self._box = box if box is not None else SecretBox([generate_key()])
        self._lock = threading.RLock()
        # connection id (project id; 'global' before registration) -> {"creds", "identity",
        # "cred_version" (bumps on every credential write), "generation" (replace/clear/user)}
        self._conns: dict[str, dict] = {}
        # state -> (nonce, project_id, oid, upn, expires, emails)
        self._oauth: dict[str, tuple] = {}
        self._config: dict[tuple[str, str], Any] = {}
        self._decisions: dict[tuple[str, int, str], Any] = {}
        self._rfis: dict[tuple[str, str], _Row] = {}
        self._sync: dict[tuple[str, str], dict] = {}
        self._sync_runs: dict[int, dict] = {}  # sync_runs (migration 19), by id
        self._sync_run_seq = 0
        self._visits: dict[tuple[str, str, str], datetime] = {}
        self._sync_locks: dict[tuple[str, str], threading.Lock] = {}  # (pid, kind) -> mutex
        self._people: dict[str, dict[str, tuple[str, int]]] = {}  # pid -> id -> (name, rank)
        self._locations: dict[str, dict[str, str]] = {}
        self._crawl: dict[str, dict[str, str]] = {}
        self._companies: dict[str, dict[str, str]] = {}
        self._derived: dict[str, dict[str, dict]] = {}  # pid -> rfi -> {sig, received, names}
        self._attempts: dict[str, dict[str, Any]] = {}  # pid -> rfi -> history attempted at
        self._attr_names: dict[str, dict[str, str]] = {}
        self._attr_options: dict[str, dict[str, dict[str, str]]] = {}
        # held sync locks by (pid, kind); the RFI lock is also under `pid` (the alias existing
        # tests read)
        self.sync_locks_held: dict[Any, InMemoryLock] = {}
        self._projects: dict[str, dict] = {}
        # soft-deleted projects (migration 28's deleted_at / deleted_by): row and data kept
        self._deleted_projects: dict[str, dict] = {}
        self._members: dict[tuple[str, str], dict] = {}  # (pid, user_key) -> row
        self._audit: list[dict] = []
        self._audit_seq = 0  # audit_log.id (bigserial)
        # (pid, kind) -> {"version": int, "fields": {key: row},
        #                 "options": {(key, option id): row}}
        self._catalogs: dict[tuple[str, str], dict] = {}
        self._views: dict[str, dict[str, dict]] = {}  # pid -> view id -> row (VIEW_COLS)
        self._view_decisions: dict[tuple[str, str, str], ViewDecision] = {}
        self._rules: dict[tuple[str, str], dict[str, dict]] = {}  # (pid, kind) -> id -> rule
        # NYA internal columns: pid -> id -> column row (API keys); (pid, column, item) -> cell
        self._internal_cols: dict[str, dict[str, dict]] = {}
        self._internal_vals: dict[tuple[str, str, str], dict] = {}
        # (pid, kind) -> bumped by every changing write of that kind's columns / values
        self._internal_stamp: dict[tuple[str, str], int] = {}
        # (pid, kind) -> bumped by every changing write of that kind's columns only
        self._icol_stamp: dict[tuple[str, str], int] = {}
        # NYA cell edit locks (migration 24): (pid, column, item) -> lock row; live event
        # listeners (`add_live_listener`), called after a write is applied (= at commit)
        self._cell_locks: dict[tuple[str, str, str], dict] = {}
        self._live_listeners: list[Callable[[str], None]] = []
        self._generation = 0  # view_generation's context part: moved by write methods
        # submittals (migration 22): (pid, id) -> record / derived (view inputs) / crawl
        # (bookkeeping); (pid, list) -> (data, read_at); (pid, mode) -> sync state;
        # (pid, kind) -> item_kind_state
        self._subs: dict[tuple[str, str], dict] = {}
        self._sub_derived: dict[tuple[str, str], dict] = {}
        self._sub_crawl: dict[tuple[str, str], dict] = {}
        # migration 26: (project_id, id, revision) -> revision row
        self._sub_revs: dict[tuple[str, str, int], dict] = {}
        self._sub_lookups: dict[tuple[str, str], tuple] = {}
        self._sub_sync: dict[tuple[str, str], dict] = {}
        self._kind_state: dict[tuple[str, str], dict] = {}
        self._row_generation = 0  # its rows part (RFI rows, derived rows, view decisions)
        # NYA firm list + project directory (migration 25): firm person id -> row (column
        # names); firm initials -> reservation; the refresh lease row (None = no row, as after
        # TRUNCATE); (pid, directory id) -> row; (pid, initials) -> reservation
        self._firm: dict[str, dict] = {}
        self._firm_initials: dict[str, dict] = {}
        self._firm_sync: dict | None = None
        self._directory: dict[tuple[str, str], dict] = {}
        self._dir_initials: dict[tuple[str, str], dict] = {}

    # ------------------------------------------------------------ credentials

    def _conn(self, project_id) -> dict:
        return self._conns.setdefault(project_id, {"creds": None, "identity": None,
                                                   "cred_version": 0, "generation": 0})

    def _drop_states(self, project_id) -> None:
        for state in [k for k, v in self._oauth.items() if v[1] == project_id]:
            del self._oauth[state]

    def get_credentials(self, project_id) -> Credentials | None:
        with self._lock:
            c = self._conns.get(project_id)
            return self._open(c["creds"]) if c else None

    def _open(self, sealed: Credentials | None) -> Credentials | None:
        if sealed is None:
            return None
        return Credentials(self._box.open(sealed.access_token),
                           self._box.open(sealed.refresh_token), sealed.expires_at,
                           sealed.version)

    def _sealed(self, access_token, refresh_token, expires_at, version) -> Credentials:
        return Credentials(self._box.seal(access_token), self._box.seal(refresh_token),
                           expires_at, version)

    def raw_tokens(self, project_id) -> tuple[str, str] | None:
        """Test helper: the stored (access, refresh) values as kept at rest."""
        with self._lock:
            c = self._conns.get(project_id)
            creds = c["creds"] if c else None
            return (creds.access_token, creds.refresh_token) if creds else None

    def set_raw_tokens(self, project_id, access: str, refresh: str) -> None:
        """Test helper: overwrite the stored values as-is (e.g. a legacy plaintext row)."""
        with self._lock:
            c = self._conns[project_id]
            c["creds"] = dataclasses.replace(c["creds"], access_token=access,
                                             refresh_token=refresh)

    def reseal_tokens(self, *, dry_run: bool = False) -> dict:
        box = self._box
        if not dry_run:
            box.require_sealable()
        counts = {"rows": 0, "resealed": 0, "unreadable": 0}
        with self._lock:
            for c in self._conns.values():
                creds = c["creds"]
                if creds is None:
                    continue
                counts["rows"] += 1
                try:
                    stale = [box.needs_reseal(v)
                             for v in (creds.access_token, creds.refresh_token)]
                except TokenCryptoError:
                    counts["unreadable"] += 1
                    continue
                if not any(stale):
                    continue
                counts["resealed"] += 1
                if not dry_run:
                    c["creds"] = dataclasses.replace(
                        creds, access_token=box.reseal(creds.access_token),
                        refresh_token=box.reseal(creds.refresh_token))
        return counts

    def _check_expected(self, project_id, expect_platform, expect_generation):
        """Caller holds _lock. The compare-and-set of replace_connection/set_connection_user."""
        if expect_platform is not None:
            p = self._projects.get(project_id)
            stored = normalize_platform_project_id(
                ((p or {}).get("connector_settings") or {}).get("project_id"))
            if p is None or stored != normalize_platform_project_id(expect_platform):
                raise ValueError(CONNECTION_CHANGED)
        if expect_generation is not None:
            c = self._conns.get(project_id)
            if (c["generation"] if c else 0) != int(expect_generation):
                raise ValueError(CONNECTION_CHANGED)

    def connection_generation(self, project_id) -> int:
        with self._lock:
            c = self._conns.get(project_id)
            return c["generation"] if c else 0

    def replace_connection(self, project_id, access_token, refresh_token, expires_in, user_id,
                           name, *, email="", by="system", expect_platform=None,
                           expect_generation=None) -> int:
        sealed = (self._box.seal(access_token), self._box.seal(refresh_token))
        with self._lock:
            self._check_expected(project_id, expect_platform, expect_generation)
            c = self._conn(project_id)
            c["generation"] += 1
            c["cred_version"] += 1
            c["creds"] = Credentials(*sealed,
                                     self.now() + timedelta(seconds=int(expires_in)),
                                     c["cred_version"])
            c["identity"] = {"user_id": user_id, "name": name, "email": email or "",
                             "connected_at": self.now(), "connected_by": by}
            self._drop_states(project_id)
            self._audit_add(project_id, by, "connected", {"name": name, "email": email or ""})
            return c["generation"]

    def clear_connection(self, project_id, *, by="system") -> int:
        with self._lock:
            c = self._conn(project_id)
            c["generation"] += 1
            c["creds"] = None
            self._drop_states(project_id)
            self._audit_add(project_id, by, "disconnected", {})
            return c["generation"]

    def refresh_locked(self, project_id, stale_version: int,
                       do_refresh: Callable[[str], dict]) -> Credentials:
        with self._lock:
            c = self._conns.get(project_id)
            creds = self._open(c["creds"] if c else None)
            if creds is None:
                raise AccAuthExpired()
            if creds.version != stale_version:
                return creds  # someone else refreshed (or reconnected) already
            self._box.require_sealable()  # never refresh what could not be stored
            try:
                tok = do_refresh(creds.refresh_token)
            except AccAuthExpired:
                c["creds"] = None  # refresh token is dead: disconnect, keep identity
                self._audit_add(project_id, "system", "disconnected",
                                {"reason": "refresh_failed"})
                self._moved()  # "connected" is a view input (a plain refresh is not)
                raise
            c["cred_version"] += 1  # credential version only; the generation is unchanged
            c["creds"] = self._sealed(tok["access_token"],
                                      tok.get("refresh_token") or creds.refresh_token,
                                      self.now() + timedelta(seconds=int(tok["expires_in"])),
                                      c["cred_version"])
            return self._open(c["creds"])

    def get_acc_identity(self, project_id) -> dict | None:
        with self._lock:
            c = self._conns.get(project_id)
            ident = c["identity"] if c else None
            if ident is None or ident["user_id"] is None:
                return None
            at = ident["connected_at"]
            return {"user_id": ident["user_id"], "name": ident["name"],
                    "email": ident["email"], "connected": c["creds"] is not None,
                    "version": c["generation"],
                    "connected_at": at.isoformat() if at else None,
                    "connected_by": ident["connected_by"]}

    def set_connection_user(self, project_id, user_id, name, email, by, *,
                            expect_platform=None, expect_generation=None) -> int:
        with self._lock:
            c = self._conns.get(project_id)
            if c is None or c["identity"] is None:
                raise KeyError(project_id)
            self._check_expected(project_id, expect_platform, expect_generation)
            c["identity"].update(user_id=user_id, name=name, email=email or "")
            c["generation"] += 1
            self._audit_add(project_id, by, "connection_user_set",
                            {"name": name, "email": email or ""})
            return c["generation"]

    def clear_connection_user(self, project_id, by) -> bool:
        with self._lock:
            return self._clear_connection_user(project_id, by)

    def _clear_connection_user(self, project_id, by) -> bool:  # caller holds _lock
        c = self._conns.get(project_id)
        ident = c["identity"] if c else None
        if ident is None or ident["user_id"] is None:
            return False
        ident.update(user_id=None, name="", email="")
        c["generation"] += 1
        self._audit_add(project_id, by, "connection_user_cleared", {})
        return True

    def _identity_user(self, connection_id) -> str | None:
        c = self._conns.get(connection_id)
        ident = c["identity"] if c else None
        return ident["user_id"] if ident else None

    def _answer_set(self, project_id):
        """D5: as Postgres, read once before the batch (`nya_parties.answers_set`; None unless
        `answersByPeople` is on; errors propagate)."""
        from backend import nya_parties

        return nya_parties.answers_set(self, project_id)

    def _candidate_user(self, project_id) -> str | None:
        """The connected user of the row's own project."""
        return self._identity_user(project_id)

    # ------------------------------------------------------------ oauth state

    def create_oauth_state(self, project_id, admin_oid, admin_upn,
                           admin_emails=()) -> tuple[str, str]:
        with self._lock:
            state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._oauth[state] = (nonce, project_id, admin_oid, admin_upn,
                                  self.now() + timedelta(seconds=OAUTH_STATE_TTL_SECONDS),
                                  tuple(normalize_emails(admin_emails)))
            return state, nonce

    def consume_oauth_state(self, state, browser_nonce):
        with self._lock:
            entry = self._oauth.pop(state, None)  # single use, even on mismatch
            if entry is None:
                return None
            nonce, project_id, oid, upn, expires, emails = entry
            if (project_id is None or self.now() > expires
                    or not hmac.compare_digest(nonce, browser_nonce or "")):
                return None
            return project_id, oid, upn, emails

    # ------------------------------------------------------------ register existing

    def project_row_counts(self, project_id) -> dict[str, int]:
        with self._lock:
            config = sum(1 for (p, _) in self._config if p == project_id)
            config += 1 if project_id in self._locations else 0  # pg keeps it in app_config
            derived = self._derived.get(project_id, {})
            labels = sum(len(v) for v in self._attr_options.get(project_id, {}).values())
            cat = self._catalogs.get((project_id, "rfi"))
            counts = {
                "app_config": config,
                "review_decisions": sum(1 for k in self._decisions if k[0] == project_id),
                "rfis": sum(1 for k in self._rfis if k[0] == project_id),
                "sync_state": sum(1 for k in self._sync if k[0] == project_id),
                "user_visits": sum(1 for k in self._visits if k[0] == project_id),
                "people": len(self._people.get(project_id, {})),
                "attachment_crawl": len(self._crawl.get(project_id, {})),
                "rfi_derived": len(derived),
                "attribute_labels": len(self._attr_names.get(project_id, {})) + labels,
                "catalog_fields": len(cat["fields"]) if cat else 0,
                "catalog_options": len(cat["options"]) if cat else 0,
                "catalog_versions": 1 if cat else 0,
                "views": len(self._views.get(project_id, {})),
                "view_decisions": sum(1 for k in self._view_decisions if k[0] == project_id),
                "highlight_rules": sum(len(v) for k, v in self._rules.items()
                                       if k[0] == project_id),
                "internal_columns": len(self._internal_cols.get(project_id, {})),
                "internal_values": sum(1 for k in self._internal_vals if k[0] == project_id),
                "directory_initials": sum(1 for k in self._dir_initials if k[0] == project_id),
                "directory_people": sum(1 for k in self._directory if k[0] == project_id),
            }
            assert tuple(counts) == PROJECT_DATA_TABLES
            sub = {
                "submittals": self._subs, "submittal_derived": self._sub_derived,
                "submittal_crawl": self._sub_crawl, "submittal_lookups": self._sub_lookups,
                "submittal_sync_state": self._sub_sync, "item_kind_state": self._kind_state,
                "submittal_revisions": self._sub_revs}
            counts.update({t: sum(1 for k in sub[t] if k[0] == project_id) for t in sub})
            assert tuple(counts) == PROJECT_DATA_TABLES + SUBMITTAL_DATA_TABLES
            return counts

    def register_existing(self, project_id, name, by, seed_people) -> dict:
        check_new_project(project_id, "acc")
        name = check_project_name(name)
        with self._lock:
            if project_id in self._projects:
                raise ValueError(f"project {project_id!r} already exists")
            legacy = self._conns.get(LEGACY_CONNECTION_ID)
            counts = {t: n for t, n in self.project_row_counts(project_id).items()
                      if t in PROJECT_DATA_TABLES}  # today's table set, as Postgres reports
            if legacy is None and not any(counts.values()):
                raise ValueError(f"nothing to register under {project_id!r}")
            if legacy is not None and project_id in self._conns:
                raise ValueError(f"project {project_id!r} already has a connection")
            self.create_project(project_id, name, "acc", by)
            p = self._projects[project_id]
            p["status"], p["connector_settings"] = "active", {"project_id": project_id}
            self._audit.pop()  # registered, not created: one audit entry
            if legacy is not None:
                self._conns[project_id] = self._conns.pop(LEGACY_CONNECTION_ID)
            seeded = self.merge_people(project_id, seed_people or {}, "seed")
            result = {"connectionRelabeled": legacy is not None, "seedPeople": seeded,
                      "rowsUnderProject": counts}
            self._audit_add(project_id, by, "project_registered",
                            {"name": name, "connectionRelabeled": legacy is not None,
                             "seedPeople": seeded})
            return result

    def unregister_existing(self, project_id, by) -> None:
        with self._lock:
            self._need_project(project_id)
            if any(pid == project_id for (pid, _) in self._members):
                raise ValueError(f"project {project_id!r} has members")
            if any(pid == project_id for (pid, _) in self._directory):
                raise ValueError(f"project {project_id!r} has people")
            if set(self._projects) != {project_id}:
                raise ValueError("another project exists")
            if any(c["archivedAt"] is None for c in self._icol_list(project_id)):
                raise ValueError(f"project {project_id!r} has NYA columns; archive them first")
            if project_id in self._conns:
                if LEGACY_CONNECTION_ID in self._conns:
                    raise ValueError("a legacy connection already exists")
                self._conns[LEGACY_CONNECTION_ID] = self._conns.pop(project_id)
            self._drop_states(project_id)
            for k in [k for k in self._catalogs if k[0] == project_id]:
                del self._catalogs[k]
            self._views.pop(project_id, None)  # rows referencing the project; decisions stay
            for k in [k for k in self._rules if k[0] == project_id]:
                del self._rules[k]
            del self._projects[project_id]
            self._deleted_projects.pop(project_id, None)
            self._audit_add(project_id, by, "project_unregistered", {})

    # ------------------------------------------------------------ config

    def get_config(self, project_id, key):
        with self._lock:
            return copy.deepcopy(self._config.get((project_id, key)))

    def set_config(self, project_id, key, value) -> None:
        with self._lock:
            k = (project_id, key)
            if k in self._config and self._config[k] == value:
                return  # unchanged: nothing written (Postgres: IS DISTINCT FROM)
            self._config[k] = copy.deepcopy(value)
            if key not in VIEW_GENERATION_SKIP_CONFIG and kind_config_key(key) is None:
                self._moved()

    def _moved(self, rows: bool = False) -> None:
        """A write that changed a view input (self-managed methods, `_GENERATION_SELF`):
        `rows` = RFI rows / derived rows / view decisions only (the rows part); any other
        write moves both parts (conservative: e.g. a re-scope also rewrites RFI rows)."""
        with self._lock:
            self._row_generation += 1
            if not rows:
                self._generation += 1

    # ------------------------------------------------------------ projects, members, audit

    def _need_project(self, project_id):
        if project_id not in self._projects:
            raise KeyError(project_id)

    def _audit_add(self, project_id, by, action, detail):
        self._audit_seq += 1
        self._audit.append({"id": self._audit_seq, "at": self.now(), "by": by,
                            "project_id": project_id, "action": action,
                            "detail": copy.deepcopy(detail)})

    def create_project(self, project_id, name, connector, by, item_kinds=None) -> dict:
        check_new_project(project_id, connector)
        kinds = checked_item_kinds(["rfi"] if item_kinds is None else item_kinds)
        with self._lock:
            if project_id in self._projects:
                raise ValueError(f"project {project_id!r} already exists")
            now = self.now()
            self._projects[project_id] = {
                "id": project_id, "name": name, "connector": connector,
                "connector_settings": {}, "item_kinds": kinds, "scope": default_scope(),
                "status": "setup", "created_at": now, "created_by": by,
                "updated_at": now, "updated_by": by,
                "scope_version": 0, "scope_hash": None, "involvement_hash": None,
                "conditions_mode": "conditions",  # named in the INSERT; column default legacy
                "highlight_source": "rules"}
            self._audit_add(project_id, by, "project_created",
                            {"name": name, "connector": connector})
            return copy.deepcopy(self._projects[project_id])

    def get_project(self, project_id) -> dict | None:
        with self._lock:
            if project_id in self._deleted_projects:
                return None
            return copy.deepcopy(self._projects.get(project_id))

    def list_projects(self, *, include_deleted: bool = False) -> list[dict]:
        with self._lock:
            return sorted((copy.deepcopy(p) for pid, p in self._projects.items()
                           if include_deleted or pid not in self._deleted_projects),
                          key=lambda p: (p["name"], p["id"]))

    def delete_project(self, project_id, by) -> None:
        with self._lock:
            if project_id not in self._projects or project_id in self._deleted_projects:
                raise KeyError(project_id)
            self._deleted_projects[project_id] = {"deleted_at": self.now(), "deleted_by": by}
            p = self._projects[project_id]
            self._audit_add(project_id, by, "project_deleted",
                            {"name": p["name"], "status": p["status"]})

    def update_project(self, project_id, changes, by) -> dict:
        check_project_changes(changes)
        with self._lock:
            self._need_project(project_id)
            p = self._projects[project_id]
            p.update(copy.deepcopy(changes))
            p["updated_at"], p["updated_by"] = self.now(), by
            self._audit_add(project_id, by, "project_updated", {"changes": changes})
            return copy.deepcopy(p)

    def set_platform_project(self, project_id, hub_id, platform_project_id, name, region,
                             by) -> dict:
        settings = check_platform_project(hub_id, platform_project_id, name, region)
        with self._lock:
            self._need_project(project_id)
            p = self._projects[project_id]
            old = normalize_platform_project_id(
                (p.get("connector_settings") or {}).get("project_id"))
            changed = old != settings["project_id"]
            if changed:
                mutexes = [m for (pid, _), m in self._sync_locks.items() if pid == project_id]
                if (any(k[0] == project_id for k in self._rfis)
                        or any(k[0] == project_id for k in self._sync)
                        or any(k[0] == project_id for k in self._subs)
                        or any(k[0] == project_id for k in self._sub_sync)
                        or any(m.locked() for m in mutexes)):
                    raise ValueError(PLATFORM_PROJECT_LOCKED)
                for key in [k for k in self._config
                            if k[0] == project_id and (is_platform_config_key(k[1])
                                                       or k[1] in PLATFORM_KIND_CONFIG_KEYS)]:
                    del self._config[key]
                for table in (self._sub_lookups, self._kind_state):
                    for k in [k for k in table if k[0] == project_id]:
                        del table[k]
                for table in (self._locations, self._people, self._companies, self._crawl,
                              self._derived, self._attempts, self._attr_names,
                              self._attr_options):
                    table.pop(project_id, None)
                for k in [k for k in self._catalogs if k[0] == project_id]:
                    del self._catalogs[k]
            p["connector_settings"] = settings
            p["updated_at"], p["updated_by"] = self.now(), by
            self._audit_add(project_id, by, "platform_project_set",
                            {"name": settings["name"], "region": settings["region"],
                             "changed": changed})
            if changed:
                self._clear_connection_user(project_id, by)
            return copy.deepcopy(p)

    # ------------------------------------------------------------ members on the firm list
    # (Task 3.) Mirrors pg_store: a member = a project_members row linked to a firm person,
    # whose assignment is a staff directory row. `_people_tx` is the transaction: a raise
    # restores the people tables and the audit log, as a Postgres rollback would.

    @contextmanager
    def _people_tx(self):
        with self._lock:
            saved = copy.deepcopy((self._members, self._directory, self._dir_initials,
                                   self._firm, self._firm_initials))
            n_audit, seq = len(self._audit), self._audit_seq
            try:
                yield
            except BaseException:
                (self._members, self._directory, self._dir_initials, self._firm,
                 self._firm_initials) = saved
                del self._audit[n_audit:]
                self._audit_seq = seq
                raise

    @staticmethod
    def _member_rank(m) -> tuple:
        return (not fr.addressable(m["user_key"]), m["added_at"], m["user_key"])

    def _members_of(self, project_id, firm_person_id) -> list[dict]:
        return sorted((m for (pid, _), m in self._members.items()
                       if pid == project_id and m.get("firm_person_id") == firm_person_id),
                      key=self._member_rank)

    def _primary_member(self, project_id, firm_person_id) -> dict | None:
        ms = self._members_of(project_id, firm_person_id) if firm_person_id else []
        return ms[0] if ms else None

    def _staff_row(self, project_id, firm_person_id) -> dict | None:
        return next((d for (pid, _), d in self._directory.items()
                     if pid == project_id and d["kind"] == "staff"
                     and d["firm_person_id"] == firm_person_id), None)

    def _reserved_for(self, project_id, value, did) -> bool:
        return bool(value) and self._dir_initials.get((project_id, value), {}).get(
            "person_id") == did

    def _dir_out(self, d) -> dict:
        pid, did = d["project_id"], d["id"]
        f = self._firm.get(d["firm_person_id"]) if d["firm_person_id"] else None
        m = self._primary_member(pid, d["firm_person_id"]) if f else None
        reserved = bool(f and self._reserved_for(pid, f["initials"], did))
        phist = [k for (p, k), v in sorted(self._dir_initials.items(),
                                           key=lambda kv: (kv[1]["reserved_at"], kv[0][1]))
                 if p == pid and v["person_id"] == did]
        # firm aliases another person of the project holds there name that person here
        fhist = [k for k in (self._firm_history(f["id"]) if f else [])
                 if self._dir_initials.get((pid, k), {}).get("person_id", did) == did]
        shown = fr.effective_initials(d, f, reserved)
        holder = bool(shown) and any(o["conflict_initials"] == shown
                                     for (p, _), o in self._directory.items()
                                     if p == pid and o["id"] != did)
        member = ({"user_key": m["user_key"], "role": m["role"], "entra_oid": m["entra_oid"]}
                  if m is not None else None)
        return fr.directory_view(d, f, member, firm_reserved=reserved,
                                 history=[*phist, *fhist], holder_conflict=holder)

    def _dir_one(self, project_id, person_id) -> dict:
        d = self._directory.get((project_id, person_id))
        if d is None:
            raise KeyError(person_id)
        return self._dir_out(d)

    def _member_out(self, project_id, m) -> dict:
        fid = m.get("firm_person_id")
        f = self._firm.get(fid) if fid else None
        d = self._staff_row(project_id, fid) if fid else None
        return fr.member_view(m, f, d, self._dir_out(d)["initials"] if d else "")

    def list_members(self, project_id) -> list[dict]:
        with self._lock:
            rows = [m for (pid, _), m in self._members.items() if pid == project_id]
            return [self._member_out(project_id, m)
                    for m in sorted(rows, key=lambda m: m["user_key"])]

    def _member_by_email(self, project_id, key) -> dict | None:
        cands = []
        for (pid, k), m in self._members.items():
            if pid != project_id:
                continue
            f = self._firm.get(m.get("firm_person_id")) if m.get("firm_person_id") else None
            if k == key or (f is not None and key in (f["upn"], f["email"])):
                cands.append(m)
        cands.sort(key=lambda m: (m["user_key"] != key, *self._member_rank(m)))
        return cands[0] if cands else None

    # --- the directory heal

    def _settle_due(self, project_id) -> list[dict]:
        out = []
        for (pid, did), d in sorted(self._directory.items(),
                                    key=lambda kv: (kv[1]["created_at"], kv[0][1])):
            if pid != project_id or d["kind"] != "staff" or d["initials"]:
                continue
            f = self._firm[d["firm_person_id"]]
            stored = next((m["initials"].upper() for m in self._members_of(pid, f["id"])
                           if m["initials"]), None)
            if d["conflict_initials"]:
                if not stored and f["initials"]:
                    out.append({"d": d, "f": f, "stored": None})
                continue
            want = fr.wanted_initials(stored, f["initials"])
            if want is None:
                continue
            if want != f["initials"] or not self._reserved_for(pid, f["initials"], did):
                out.append({"d": d, "f": f, "stored": stored})
        return out

    def _heal_due(self, project_id) -> bool:
        ms = [m for (pid, _), m in self._members.items() if pid == project_id]
        if any(not m.get("firm_person_id") for m in ms):
            return True
        if any(self._staff_row(project_id, m["firm_person_id"]) is None for m in ms):
            return True
        return bool(self._settle_due(project_id))

    def _heal_if_due(self, project_id) -> bool:
        if not self._heal_due(project_id):
            return False
        self._ensure_member_rows(project_id, by=fr.HEAL_BY)
        return True

    def _find_firm_row(self, oid, keys) -> dict | None:
        rows = [self._firm[i] for i in sorted(self._firm)]
        if oid:
            hit = next((r for r in rows if r["entra_oid"] == oid), None)
            if hit is not None:
                return hit
            cands = [r for r in rows if keys & {r["upn"], r["email"]} and not r["entra_oid"]
                     and r["firm_status"] != "left" and r["review_state"] != "excluded"
                     and not r["link_blocked"]]
        else:
            cands = [r for r in rows if keys & {r["upn"], r["email"]} and not r["link_blocked"]]
        hit = fr.pick_match(cands, with_oid=bool(oid)) if keys else None
        return self._firm[hit] if hit else None

    def _ensure_member_rows(self, project_id, *, by, oid="", key=None) -> None:
        for m in sorted((m for (pid, _), m in self._members.items()
                         if pid == project_id and not m.get("firm_person_id")),
                        key=lambda m: (m["added_at"], m["user_key"])):
            moid = (m["entra_oid"] or "").strip().lower()
            use = moid or (oid if m["user_key"] == key else "")
            emails = {m["user_key"].lower()} if fr.addressable(m["user_key"]) else set()
            hit = self._find_firm_row(use, emails)
            if hit is not None:
                if moid and not hit["entra_oid"] and not any(
                        r["entra_oid"] == moid for r in self._firm.values()):
                    hit.update(entra_oid=moid, oid_source="member")
                    self._audit_add(None, by, "firm_person_linked",
                                    {"person": hit["id"], "via": "member"})
                m["firm_person_id"] = hit["id"]
            else:
                m["firm_person_id"] = self._create_member_firm(m, moid, by=by)
        for m in sorted((m for (pid, _), m in self._members.items()
                         if pid == project_id and m.get("firm_person_id")),
                        key=lambda m: (m["firm_person_id"], *self._member_rank(m))):
            if self._staff_row(project_id, m["firm_person_id"]) is None:
                self._insert_staff_row(project_id, m["firm_person_id"], by=by,
                                       preferred_id=db.member_person_id(project_id,
                                                                        m["user_key"]),
                                       created_at=m["added_at"], created_by=m["added_by"])
        self._settle(project_id, by=by)

    def _create_member_firm(self, m, moid, *, by) -> str:
        key = m["user_key"]
        email = key.lower() if "@" in key and fr.addressable(key) else None
        fid = db.firm_backfill_id(oid=moid) if moid else db.firm_backfill_id(key=key.lower())
        if moid:
            held = next((i for i, r in self._firm.items() if r["entra_oid"] == moid), None)
            if held:
                return held
        values = {"upn": email, "email": email, "display_name": m["display_name"] or None,
                  "source": "member", "created_at": m["added_at"], "created_by": m["added_by"]}
        if moid:
            values.update(entra_oid=moid, oid_source="member")
        new_id = self._new_firm(by, review_state="kept", person_id=fid, **values)
        self._audit_add(None, by, "firm_person_added", {"person": new_id, "via": "member"})
        return new_id

    def _insert_staff_row(self, project_id, firm_person_id, *, by, preferred_id=None,
                          created_at=None, created_by=None) -> str:
        have = self._staff_row(project_id, firm_person_id)
        if have is not None:
            return have["id"]
        did = preferred_id
        while not did or (project_id, did) in self._directory:
            did = secrets.token_hex(6)
        now = self.now()
        self._directory[(project_id, did)] = {
            "project_id": project_id, "id": did, "kind": "staff",
            "firm_person_id": firm_person_id, "name": None, "company": None, "email": None,
            "initials": None, "conflict_initials": None, "inactive_at": None,
            "inactive_by": None, "version": 1, "created_at": created_at or now,
            "created_by": created_by or by, "updated_at": now, "updated_by": by}
        return did

    def _reserve(self, project_id, value, did, by) -> bool:
        r = self._dir_initials.setdefault((project_id, value), {
            "person_id": did, "reserved_at": self.now(), "reserved_by": by})
        return r["person_id"] == did

    def _project_taken(self, project_id) -> set[str]:
        return {k for (pid, k) in self._dir_initials if pid == project_id}

    def _project_holder(self, project_id, value) -> InitialsTaken:
        did = self._dir_initials[(project_id, value)]["person_id"]
        d = dict(self._directory[(project_id, did)])
        d["initials"] = d["initials"] or value
        return InitialsTaken(self._dir_label(d), self._projects[project_id]["name"])

    def _mirror(self, project_id, firm_person_id, value) -> None:
        if not value:
            return
        m = self._primary_member(project_id, firm_person_id)
        if m is None or m["initials"] == value:
            return
        if any((o["initials"] or "").upper() == value for (pid, k), o in self._members.items()
               if pid == project_id and k != m["user_key"]):
            fr.LOG.warning("people: member initials mirror skipped (1 row)")
            return
        m["initials"] = value

    def _flag_conflict(self, d, want) -> None:
        if d["conflict_initials"] == want:
            return  # already flagged: one WARNING per value
        d["conflict_initials"] = want
        fr.LOG.warning("people: initials clash in a project (1 row); listed under"
                       " initials needed")

    def _settle(self, project_id, *, by) -> None:
        for item in self._settle_due(project_id):
            d, f, stored = item["d"], item["f"], item["stored"]
            did, finit = d["id"], f["initials"]
            want = fr.wanted_initials(stored, finit)
            if stored:
                if fr.fits_reservation(want) and self._reserve(project_id, want, did, by):
                    d.update(initials=want if want != finit else None, conflict_initials=None)
                    self._mirror(project_id, f["id"], want)
                else:
                    self._flag_conflict(d, want)
            elif self._reserve(project_id, finit, did, by):
                d["conflict_initials"] = None
                self._mirror(project_id, f["id"], finit)
            else:
                value = unique_initials(pd.firm_name(f), self._project_taken(project_id))
                if not value or not self._reserve(project_id, value, did, by):
                    self._flag_conflict(d, finit)
                    continue
                d.update(initials=value, conflict_initials=None)
                self._audit_add(project_id, by, "person_initials_override",
                                {"person": did, "kind": "staff", "initials": value})
                self._mirror(project_id, f["id"], value)

    # --- the project directory

    def list_directory(self, project_id) -> list[dict]:
        with self._people_tx():
            self._heal_if_due(project_id)
            return fr.directory_sorted([self._dir_out(d) for (pid, _), d in
                                        self._directory.items() if pid == project_id])

    def directory_person(self, project_id, person_id) -> dict | None:
        with self._lock:
            d = self._directory.get((project_id, person_id))
            return self._dir_out(d) if d else None

    def directory_labels(self, project_id, ids) -> dict[str, dict]:
        with self._lock:
            out = {}
            for i in sorted({str(i) for i in ids or () if i}):
                d = self._directory.get((project_id, i))
                if d is not None:
                    out[i] = fr.label_entry(self._dir_out(d))
            return out

    def people_stamp(self, project_id) -> str:
        with self._lock:
            return fr.content_stamp([
                sorted((k, sorted(v.items())) for k, v in self._directory.items()
                       if k[0] == project_id),
                sorted(k for k in self._dir_initials if k[0] == project_id),
                sorted((i, sorted((c, str(x)) for c, x in r.items()))
                       for i, r in self._firm.items())])

    def _check_dir_version(self, d, expected_version) -> None:
        if expected_version is not None and int(d["version"]) != int(expected_version):
            raise StalePerson(self._dir_out(d))

    def _bump_dir(self, d, by, **values) -> None:
        d.update(values)
        d.update(version=d["version"] + 1, updated_at=self.now(), updated_by=by)

    def _need_dir(self, project_id, person_id) -> dict:
        d = self._directory.get((project_id, person_id))
        if d is None:
            raise KeyError(person_id)
        return d

    def add_directory_person(self, project_id, kind, *, name, company=None, email=None,
                             initials=None, by, confirm_duplicate=False) -> dict:
        clean = pd.check_person_input(kind, name=name, company=company, email=email,
                                      initials=initials)
        with self._people_tx():
            self._need_project(project_id)
            rows = [d for (pid, _), d in self._directory.items() if pid == project_id]
            if len(rows) >= pd.MAX_PEOPLE_PER_PROJECT:
                raise PersonConflict("directory_full")
            if not confirm_duplicate:
                dup = pd.find_duplicate([self._dir_out(d) for d in rows], clean["name"],
                                        clean["company"])
                if dup is not None:
                    raise PersonConflict("person_exists", dup)
            taken = self._project_taken(project_id)
            if clean["initials"] and clean["initials"] in taken:
                raise self._project_holder(project_id, clean["initials"])
            value = pd.pick_initials(kind, clean["name"], taken, clean["initials"])
            did = secrets.token_hex(6)
            while (project_id, did) in self._directory:
                did = secrets.token_hex(6)
            now = self.now()
            self._directory[(project_id, did)] = {
                "project_id": project_id, "id": did, "kind": kind, "firm_person_id": None,
                "name": clean["name"], "company": clean["company"], "email": clean["email"],
                "initials": value, "conflict_initials": None, "inactive_at": None,
                "inactive_by": None, "version": 1, "created_at": now, "created_by": by,
                "updated_at": now, "updated_by": by}
            self._reserve(project_id, value, did, by)
            self._audit_add(project_id, by, "person_added",
                            {"person": did, "kind": kind, "initials": value})
            return self._dir_one(project_id, did)

    def update_directory_person(self, project_id, person_id, *, expected_version, by,
                                name=None, company=None, email=None) -> dict:
        with self._people_tx():
            d = self._need_dir(project_id, person_id)
            if d["kind"] == "staff":
                raise pd.PersonInputError("staff_fields_on_firm_list")
            self._check_dir_version(d, expected_version)
            clean = pd.check_person_input(
                d["kind"], name=d["name"] if name is None else name,
                company=d["company"] if company is None else company,
                email=d["email"] if email is None else email)
            changed = {k: clean[k] for k in ("name", "company", "email") if clean[k] != d[k]}
            if changed:
                self._bump_dir(d, by, **changed)
                self._audit_add(project_id, by, "person_updated",
                                {"person": person_id, "kind": d["kind"],
                                 "fields": sorted(changed)})
            return self._dir_out(d)

    def set_directory_initials(self, project_id, person_id, initials, *, expected_version,
                               by) -> dict:
        with self._people_tx():
            d = self._need_dir(project_id, person_id)
            self._check_dir_version(d, expected_version)
            if d["kind"] == "staff":
                typed = (initials or "").strip()
                self._set_staff_override(project_id, d,
                                         check_initials(typed) if typed else None, by)
                return self._dir_out(d)
            value = pd.check_typed_initials(d["kind"], initials)
            if value != d["initials"]:
                if not self._reserve(project_id, value, person_id, by):
                    raise self._project_holder(project_id, value)
                before = d["initials"]
                self._bump_dir(d, by, initials=value)
                self._audit_add(project_id, by, "person_initials_set",
                                {"person": person_id, "kind": d["kind"], "from": before,
                                 "to": value})
            return self._dir_out(d)

    def _set_staff_override(self, project_id, d, value, by) -> bool:
        f = self._firm[d["firm_person_id"]]
        finit, did = f["initials"], d["id"]
        if value is None or value == finit:
            target = None
            if finit and not self._reserve(project_id, finit, did, by):
                raise self._project_holder(project_id, finit)
        else:
            held = self._dir_initials.get((project_id, value))
            if held is not None and held["person_id"] != did:
                raise self._project_holder(project_id, value)
            firm = self._firm_initials.get(value)
            if firm is not None and firm["firm_person_id"] != f["id"]:
                raise InitialsTaken(fr.firm_label(self._firm[firm["firm_person_id"]]))
            self._reserve(project_id, value, did, by)
            target = value
        if d["initials"] == target and not d["conflict_initials"]:
            return False
        self._bump_dir(d, by, initials=target, conflict_initials=None)
        shown = target or finit or ""
        self._mirror(project_id, f["id"], shown)
        self._audit_add(project_id, by, "person_initials_override",
                        {"person": did, "kind": "staff", "initials": shown})
        return True

    def _set_active(self, project_id, person_id, active, expected_version, by) -> None:
        d = self._need_dir(project_id, person_id)
        self._check_dir_version(d, expected_version)
        if (d["inactive_at"] is None) == bool(active):
            return
        now = self.now()
        self._bump_dir(d, by, inactive_at=None if active else now,
                       inactive_by=None if active else by)
        self._audit_add(project_id, by, "person_reactivated" if active else "person_inactivated",
                        {"person": person_id, "kind": d["kind"],
                         "initials": self._dir_out(d)["initials"]})

    def set_directory_active(self, project_id, person_id, active, *, expected_version,
                             by) -> dict:
        with self._people_tx():
            self._set_active(project_id, person_id, active, expected_version, by)
            return self._dir_one(project_id, person_id)

    # --- assignment

    def _retire_key(self, project_id, user_key, firm_person_id, by) -> None:
        did = self._insert_staff_row(project_id, firm_person_id, by=by)
        m = self._members.pop((project_id, user_key))
        m["user_key"] = fr.former_key(did)
        self._members[(project_id, m["user_key"])] = m
        self._audit_add(project_id, by, "member_key_retired", {"person": did})

    def _retire_blocked_keys(self, firm_person_id, by) -> None:
        f = self._firm[firm_person_id]
        for (pid, key), m in sorted(self._members.items()):
            if m.get("firm_person_id") == firm_person_id and fr.addressable(key) \
                    and key.lower() in (f["upn"], f["email"]):
                self._retire_key(pid, key, firm_person_id, by)

    def _insert_member(self, project_id, r, role, by) -> str:
        key = r["upn"] or r["email"]
        if not key:
            raise PersonConflict("person_no_email", self._firm_out(r["id"]))
        held = self._members.get((project_id, key))
        if held is not None and held.get("firm_person_id") in (None, r["id"]):
            held.update(firm_person_id=r["id"], role=role)
            return key
        if held is not None:
            self._retire_key(project_id, key, held["firm_person_id"], by)
        self._members[(project_id, key)] = {
            "user_key": key, "entra_oid": None,
            "display_name": pd.firm_name(r) or None, "initials": None, "role": role,
            "added_at": self.now(), "added_by": by, "firm_person_id": r["id"]}
        return key

    def _derive_override(self, project_id, d, r, by) -> str:
        value = unique_initials(pd.firm_name(r),
                                self._project_taken(project_id) | set(self._firm_initials))
        if not value or not self._reserve(project_id, value, d["id"], by):
            return ""
        d.update(initials=value, conflict_initials=None)
        return value

    def _assign(self, project_id, firm_person_id, role, *, by, typed, reactivate,
                derive_on_clash, inactive=False) -> str:
        r = self._need_firm(firm_person_id)
        refusal = fr.firm_refusal(r, inactive=inactive)
        if refusal:
            raise PersonConflict(refusal, self._firm_out(firm_person_id))
        d = self._staff_row(project_id, firm_person_id)
        if d is not None and inactive:
            return d["id"]  # already listed: nothing changes
        if d is not None:
            did = d["id"]
            if d["inactive_at"] is not None:
                if not reactivate:
                    raise PersonConflict("person_inactive", self._dir_out(d))
                self._set_active(project_id, did, True, None, by)
            m = self._primary_member(project_id, firm_person_id)
            if m is None:
                self._insert_member(project_id, r, role, by)
            elif m["role"] != role:
                before = m["role"]
                m["role"] = role
                self._audit_add(project_id, by, "role_changed",
                                {"person": did, "from": before, "to": role})
            if typed is not None:
                self._set_staff_override(project_id, d, typed, by)
            return did
        if sum(1 for (pid, _) in self._directory if pid == project_id) \
                >= pd.MAX_PEOPLE_PER_PROJECT:
            raise PersonConflict("directory_full")
        if typed is not None:
            if (project_id, typed) in self._dir_initials:
                raise self._project_holder(project_id, typed)
            firm = self._firm_initials.get(typed)
            if firm is not None and firm["firm_person_id"] != firm_person_id:
                raise InitialsTaken(fr.firm_label(self._firm[firm["firm_person_id"]]))
        did = self._insert_staff_row(project_id, firm_person_id, by=by)
        d = self._directory[(project_id, did)]
        self._insert_member(project_id, r, role, by)
        override = ""
        if typed is not None:
            self._reserve(project_id, typed, did, by)
            d["initials"] = typed
            override = typed
        if r["review_state"] == "new":
            self._audit_add(None, by, "firm_person_assigned_unreviewed",
                            {"person": firm_person_id, "project": project_id})
            if not override and not r["initials"]:
                override = self._derive_override(project_id, d, r, by)
        elif not r["initials"]:
            staff = self._staff_of(firm_person_id)
            value = fr.derive_firm_initials(
                r, self._taken_for_firm(firm_person_id, staff),
                [] if typed else [x["initials"] for x in staff if x["initials"]])
            if value:
                self._set_firm_initials_row(firm_person_id, value, staff, by)
        if not override and r["initials"] \
                and not self._reserve(project_id, r["initials"], did, by):
            if not derive_on_clash:
                raise self._project_holder(project_id, r["initials"])
            override = self._derive_override(project_id, d, r, by)
            if not override:
                self._flag_conflict(d, r["initials"])
        shown = self._dir_out(d)["initials"]
        self._mirror(project_id, firm_person_id, shown)
        detail = {"person": did, "role": role}
        if shown:
            detail["initials"] = shown
        self._audit_add(project_id, by, "member_added", detail)
        if override:
            self._audit_add(project_id, by, "person_initials_override",
                            {"person": did, "kind": "staff", "initials": override})
        if inactive:
            self._set_active(project_id, did, False, None, by)
        return did

    def assign_firm_person(self, project_id, firm_person_id, role, *, by, initials=None,
                           reactivate=False, inactive=False) -> dict:
        check_role(role)
        if inactive and reactivate:
            raise ValueError("inactive and reactivate are exclusive")
        typed = check_initials(initials) if initials not in (None, "") else None
        with self._people_tx():
            self._need_project(project_id)
            self._heal_if_due(project_id)
            did = self._assign(project_id, firm_person_id, role, by=by, typed=typed,
                               reactivate=reactivate, derive_on_clash=False,
                               inactive=inactive)
            return self._dir_one(project_id, did)

    def upsert_member(self, project_id, email, role, by, name="", *,
                      create_firm_person=False) -> dict:
        check_role(role)
        key = check_email(email)
        name = check_member_name(name)
        with self._people_tx():
            self._need_project(project_id)
            self._heal_if_due(project_id)
            hit = self._member_by_email(project_id, key)
            if hit is not None:
                if not fr.addressable(hit["user_key"]):
                    raise PersonConflict("member_not_addressable")
                fid = hit["firm_person_id"]
            else:
                found = self._find_firm_row("", {key})
                if found is not None:
                    fid = found["id"]
                elif create_firm_person:
                    fid = self._new_firm(by, review_state="kept", email=key,
                                         display_name=name or None, source="manual")
                    self._audit_add(None, by, "firm_person_added", {"person": fid})
                else:
                    raise PersonConflict("not_in_firm_list")
            self._assign(project_id, fid, role, by=by, typed=None, reactivate=False,
                         derive_on_clash=True)
            m = self._primary_member(project_id, fid)
            if name:
                self._fill_name(project_id, m, name, by)
            return self._member_out(project_id, m)

    def _fill_name(self, project_id, m, name, by) -> dict:
        name_set = bool(name) and not m["display_name"]
        if name_set:
            m["display_name"] = name
        fid = m["firm_person_id"]
        r = self._firm[fid]
        if not pd.firm_name(r) and m["display_name"]:
            r["display_name"] = m["display_name"]
        did = self._insert_staff_row(project_id, fid, by=by)
        d = self._directory[(project_id, did)]
        before = self._dir_out(d)["initials"]
        if not r["initials"] and r["review_state"] == "kept":
            staff = self._staff_of(fid)
            value = fr.derive_firm_initials(r, self._taken_for_firm(fid, staff),
                                            [x["initials"] for x in staff if x["initials"]])
            if value:
                self._set_firm_initials_row(fid, value, staff, by)
        self._settle(project_id, by=by)
        if not r["initials"] and not self._dir_out(d)["initials"]:
            value = self._derive_override(project_id, d, r, by)
            if value:
                self._audit_add(project_id, by, "person_initials_override",
                                {"person": did, "kind": "staff", "initials": value})
        after = self._dir_out(d)["initials"]
        if after:
            self._mirror(project_id, fid, after)
        out = {"email": m["user_key"], "nameSet": name_set,
               "initials": after if after != before else ""}
        if name_set or out["initials"]:
            self._audit_add(project_id, by, "member_name_filled", out)
        return out

    def set_member_initials(self, project_id, email, initials, by) -> dict:
        value = check_initials(initials)
        key = (email or "").strip().lower()
        with self._people_tx():
            self._need_project(project_id)
            self._heal_if_due(project_id)
            m = self._member_by_email(project_id, key)
            if m is None:
                raise KeyError(key)
            if not fr.addressable(m["user_key"]):
                raise PersonConflict("member_not_addressable")
            did = self._insert_staff_row(project_id, m["firm_person_id"], by=by)
            self._set_staff_override(project_id, self._directory[(project_id, did)], value, by)
            return self._member_out(project_id, m)

    def fill_member_name(self, project_id, email, name, by) -> dict:
        name = check_member_name(name)
        key = (email or "").strip().lower()
        with self._people_tx():
            self._heal_if_due(project_id)
            m = self._member_by_email(project_id, key)
            if m is None:
                raise KeyError(key)
            return self._fill_name(project_id, m, name, by)

    def remove_member(self, project_id, email, by) -> bool:
        key = (email or "").strip().lower()
        with self._people_tx():
            self._heal_if_due(project_id)
            m = self._member_by_email(project_id, key)
            if m is None:
                return False
            if not fr.addressable(m["user_key"]):
                raise PersonConflict("member_not_addressable")
            did = self._insert_staff_row(project_id, m["firm_person_id"], by=by)
            self._set_active(project_id, did, False, None, by)
            return True

    # --- sign-in

    def _access_match(self, oid, keys):
        """(`me`, left, matches(member), rank(member)): pg_store's `_ACCESS_CTE` rules."""
        me = next((r for r in self._firm.values() if oid and r["entra_oid"] == oid), None)
        if me is not None:
            left, eml = me["firm_status"] == "left", []
        else:
            eml = [r for r in self._firm.values() if not r["link_blocked"] and (
                (not r["entra_oid"] and keys & {r["upn"], r["email"]})
                or (oid and r["oid_source"] == "csv" and r["upn"] in keys))]
            left = any(r["firm_status"] == "left" for r in eml)
        eml_ok = {r["id"] for r in eml
                  if r["firm_status"] != "left" and r["review_state"] != "excluded"}

        def m_oid(m):
            return (m["entra_oid"] or "").strip().lower()

        def no_oid(m):
            return not m_oid(m) or m_oid(m) == oid

        def matches(m):
            fid = m.get("firm_person_id")
            if oid and m_oid(m) == oid:
                return True
            if me is not None and fid == me["id"]:
                return True
            if fid is None and m["user_key"] in keys and no_oid(m):
                return True
            if me is None and no_oid(m) and fid is not None:
                if fid in eml_ok:
                    return True
                g = self._firm.get(fid)
                return bool(m["user_key"] in keys and g and not g["entra_oid"]
                            and not g["link_blocked"] and g["review_state"] != "excluded"
                            and g["firm_status"] != "left")
            return False

        def rank(m):
            return (not (oid and m_oid(m) == oid),
                    not (me is not None and m.get("firm_person_id") == me["id"]), m["user_key"])

        return me, left, matches, rank

    def _active_role(self, project_id, m, left) -> str | None:
        fid = m.get("firm_person_id")
        f = self._firm.get(fid) if fid else None
        d = self._staff_row(project_id, fid) if fid else None
        if left or (d is not None and d["inactive_at"] is not None) \
                or (f is not None and f["firm_status"] in ("inactive", "left")):
            return None
        return m["role"]

    def member_access(self, project_id, oid, emails, display_name="") -> tuple:
        oid = (oid or "").strip().lower()
        keys = set(normalize_emails(emails))
        with self._people_tx():
            me, left, matches, rank = self._access_match(oid, keys)
            rows = sorted((m for (pid, _), m in self._members.items()
                           if pid == project_id and matches(m)), key=rank)
            if not rows:
                return None, left
            m = rows[0]
            role = self._active_role(project_id, m, left)
            if not left:
                fid = m.get("firm_person_id")
                need_oid = bool(oid) and (m["entra_oid"] or "").strip().lower() != oid
                need_name = bool(display_name) and not m["display_name"]
                if need_oid or need_name or fid is None \
                        or self._staff_row(project_id, fid) is None:
                    self._sign_in_fill(project_id, m, oid, me["id"] if me else None,
                                       display_name if need_name else "", need_oid)
            return role, left

    def member_role(self, project_id, oid, emails, display_name="") -> str | None:
        return self.member_access(project_id, oid, emails, display_name)[0]

    def _sign_in_fill(self, project_id, m, oid, me_id, name, need_oid) -> None:
        if not m.get("firm_person_id") \
                or self._staff_row(project_id, m["firm_person_id"]) is None:
            self._ensure_member_rows(project_id, by=fr.HEAL_BY, oid=oid, key=m["user_key"])
        fid = m["firm_person_id"]
        if need_oid and oid:
            r = self._firm[fid]
            bound = r["entra_oid"] == oid
            taken = any(o["entra_oid"] == oid for o in self._firm.values())
            if not bound and me_id is None and not r["entra_oid"] \
                    and not fr.firm_refusal(r) and not r["link_blocked"] and not taken:
                r.update(entra_oid=oid, oid_source="token", link_candidate_oid=None)
                self._audit_add(None, m["user_key"], "firm_person_linked",
                                {"person": fid, "via": "sign_in"})
                bound = True
            elif not bound and me_id is None and r["oid_source"] == "csv" \
                    and not r["link_blocked"] and not taken:
                r.update(entra_oid=oid, oid_source="token")
                fr.LOG.warning("people: sign-in re-linked a list entry imported from a"
                               " users file (1 row)")
                self._audit_add(None, m["user_key"], "firm_person_relinked",
                                {"person": fid, "via": "sign_in"})
                bound = True
            if bound and not m["entra_oid"]:
                m["entra_oid"] = oid
        if name:
            self._fill_name(project_id, m, name, m["user_key"])

    def memberships(self, oid, emails) -> dict[str, str]:
        oid = (oid or "").strip().lower()
        keys = set(normalize_emails(emails))
        with self._lock:
            me, left, matches, rank = self._access_match(oid, keys)
            best: dict[str, dict] = {}
            for (pid, _), m in self._members.items():
                if matches(m) and (pid not in best or rank(m) < rank(best[pid])):
                    best[pid] = m
            if left and best:
                return {}
            out = {}
            for pid, m in best.items():
                role = self._active_role(pid, m, False)
                if role is not None:
                    out[pid] = role
            return out

    def firm_left(self, oid, emails) -> bool:
        oid = (oid or "").strip().lower()
        with self._lock:
            return self._access_match(oid, set(normalize_emails(emails)))[1]

    # ------------------------------------------------------------ NYA firm list (migration 25)
    # Mirrors pg_store: the RLock is the transaction (checks run before any write, so a refusal
    # writes nothing); the lease is judged by the injected clock.

    def _firm_history(self, person_id) -> list[str]:
        held = [(v["reserved_at"], k) for k, v in self._firm_initials.items()
                if v["firm_person_id"] == person_id]
        return [k for _, k in sorted(held)]

    def _firm_projects_of(self, person_id) -> list[dict]:
        f = self._firm[person_id]
        out = []
        for (pid, _), d in self._directory.items():
            if d["kind"] != "staff" or d["firm_person_id"] != person_id:
                continue
            if pid in self._deleted_projects:
                continue
            members = sorted((m for (mp, _), m in self._members.items()
                              if mp == pid and m.get("firm_person_id") == person_id),
                             key=lambda m: m["added_at"])
            out.append(fr.project_entry(pid, self._projects[pid]["name"],
                                        members[0]["role"] if members else None,
                                        d["inactive_at"], f["firm_status"]))
        return sorted(out, key=lambda p: (p["name"].casefold(), p["projectId"]))

    def _firm_out(self, person_id, domains=frozenset()) -> dict:
        r = self._firm[person_id]
        return fr.firm_view(r, self._firm_history(person_id), self._firm_projects_of(person_id),
                            domains)

    def _need_firm(self, person_id) -> dict:
        if person_id not in self._firm:
            raise KeyError(person_id)
        return self._firm[person_id]

    def list_firm_people(self, *, domains=frozenset()) -> list[dict]:
        with self._lock:
            return fr.sort_people([self._firm_out(i, domains) for i in sorted(self._firm)])

    def firm_person(self, person_id, *, domains=frozenset()) -> dict | None:
        with self._lock:
            return self._firm_out(person_id, domains) if person_id in self._firm else None

    def firm_labels(self, ids) -> dict[str, str]:
        with self._lock:
            return {i: fr.firm_label(self._firm[i]) for i in {str(x) for x in ids or () if x}
                    if i in self._firm}

    def firm_candidates(self, project_id) -> list[dict]:
        with self._lock:
            out = []
            for r in self._firm.values():
                if r["firm_status"] != "active" or r["review_state"] == "excluded":
                    continue
                d = self._staff_row(project_id, r["id"])
                if d is not None and d["inactive_at"] is None:
                    continue
                out.append(fr.candidate_view(r, d is not None))
            return fr.candidates_sorted(out)

    def find_firm_person(self, *, oid="", emails=()) -> dict | None:
        oid = (oid or "").strip().lower()
        keys = set(normalize_emails(emails))
        with self._lock:
            hit = self._find_firm_row(oid, keys)
            return self._firm_out(hit["id"]) if hit else None

    def firm_refresh_rows(self) -> list:
        with self._lock:
            return [fr.firm_row(self._firm[i]) for i in sorted(self._firm)]

    def firm_initials_taken(self) -> set[str]:
        with self._lock:
            return set(self._firm_initials)

    def people_backfill_gaps(self) -> dict:
        with self._lock:
            members = list(self._members.items())
            staff = {(pid, d["firm_person_id"]) for (pid, _), d in self._directory.items()
                     if d["kind"] == "staff"}
            unlinked = sum(1 for _, m in members if not m.get("firm_person_id"))
            no_row = sum(1 for (pid, _), m in members if m.get("firm_person_id")
                         and (pid, m["firm_person_id"]) not in staff)
            not_reserved = 0
            for (pid, did), d in self._directory.items():
                if d["kind"] != "staff":
                    continue
                f = self._firm[d["firm_person_id"]]
                if d["conflict_initials"] or (
                        not d["initials"] and f["initials"]
                        and self._dir_initials.get((pid, f["initials"]), {}).get("person_id")
                        != did):
                    not_reserved += 1
            return {"unlinked": unlinked, "noDirectoryRow": no_row,
                    "initialsNotReserved": not_reserved}

    # --- refresh

    def _lease_live(self) -> bool:
        s = self._firm_sync
        return bool(s and s.get("lease_holder") and s.get("lease_until")
                    and s["lease_until"] > self.now())

    def apply_firm_refresh(self, plan, *, holder, source, by) -> dict:
        if source not in FIRM_REFRESH_SOURCES:
            raise ValueError(f"unknown refresh source {source!r}")
        with self._lock:
            if not self._lease_live() or self._firm_sync["lease_holder"] != holder:
                return {"status": "lease_lost"}
            counts = self._apply_plan(plan, source=source, by=by)
            return {"status": "applied", "counts": counts, "warnings": list(plan.warnings)}

    def _apply_plan(self, plan, *, source, by) -> dict:
        now = self.now()
        counts = dict.fromkeys(fr.WRITE_COUNTS, 0)
        oid_source = fr.OID_SOURCE[source]
        held = {r["entra_oid"] for r in self._firm.values() if r["entra_oid"]}

        def audit(action, person, **extra):
            self._audit_add(None, by, action, {"person": person, **extra})

        for rid, u in plan.links:
            r = self._firm.get(rid)
            if r and not r["entra_oid"] and not r["link_blocked"] and u.oid not in held:
                r.update(entra_oid=u.oid, oid_source=oid_source, link_candidate_oid=None)
                held.add(u.oid)
                counts["links"] += 1
                audit("firm_person_linked", rid)
        for rid, u in plan.relinks:
            r = self._firm.get(rid)
            if r and r["oid_source"] == "csv" and r["entra_oid"] != u.oid and u.oid not in held:
                r.update(entra_oid=u.oid, oid_source="graph")
                held.add(u.oid)
                counts["relinks"] += 1
                audit("firm_person_relinked", rid)
        for rid, changes in plan.updates:
            r = self._firm.get(rid)
            values = fr.entra_values(changes)
            if r and values and any(r[c] != v for c, v in values.items()):
                r.update(values, entra_changed_at=now)
                counts["updates"] += 1
                audit("firm_person_entra_updated", rid, fields=sorted(changes))
        changed = set()
        for rid, state in plan.states.items():
            r = self._firm.get(rid)
            if r and r["entra_state"] != state:
                r.update(entra_state=state, entra_changed_at=now)
                changed.add(rid)
        for event, action in fr.STATE_AUDIT:
            for rid in getattr(plan, event):
                if rid in changed:
                    counts[event] += 1
                    audit(action, rid)
        for rid, oid in plan.link_candidates:
            r = self._firm.get(rid)
            if r and not r["entra_oid"] and r["link_candidate_oid"] != oid:
                r["link_candidate_oid"] = oid
                counts["linkCandidates"] += 1
        for rid, _oid in plan.blocks:
            r = self._firm.get(rid)
            if r and not r["link_blocked"]:
                r.update(link_blocked=True, link_candidate_oid=None)
                counts["blocks"] += 1
                audit("firm_person_link_refused", rid)
                self._retire_blocked_keys(rid, by)
        for u in plan.adds:
            if u.oid in held:
                continue
            new_id = self._new_firm(by, review_state="new", **fr.new_person_values(u),
                                    oid_source=oid_source, source=source, entra_seen_at=now,
                                    entra_changed_at=now)
            held.add(u.oid)
            counts["adds"] += 1
            audit("firm_person_imported", new_id)
        cutoff = fr.seen_cutoff(now)
        seen = set(plan.seen_oids)
        for r in self._firm.values():
            if r["entra_oid"] in seen and (r["entra_seen_at"] is None
                                           or r["entra_seen_at"] < cutoff):
                r["entra_seen_at"] = now
        self._audit_add(None, by, "firm_directory_refreshed",
                        {"source": source, "counts": counts, "warnings": list(plan.warnings)})
        return counts

    def _new_firm(self, by, *, review_state, person_id=None, **values) -> str:
        now = self.now()
        row = dict.fromkeys(fr.FIRM_COLS)
        row.update(link_blocked=False, review_state=review_state, firm_status="active",
                   entra_state="unknown", version=1, created_at=now, created_by=by,
                   updated_at=now, updated_by=by)
        row.update(values)
        new_id = person_id or secrets.token_hex(6)
        while new_id in self._firm:
            new_id = secrets.token_hex(6)
        row["id"] = new_id
        self._firm[new_id] = row
        return new_id

    # --- lease

    def claim_firm_refresh(self, holder, *, lease_seconds=FIRM_LEASE_SECONDS, trigger) -> bool:
        with self._lock:
            s = self._firm_sync
            now = self.now()
            if s is not None and s.get("lease_until") is not None and s["lease_until"] >= now:
                return False
            s = self._firm_sync = {**self._firm_sync_blank(), **(s or {})}
            s.update(lease_holder=holder, lease_until=now + timedelta(seconds=int(lease_seconds)),
                     last_trigger=trigger, last_started_at=now)
            return True

    @staticmethod
    def _firm_sync_blank() -> dict:
        return {"lease_holder": None, "lease_until": None, "last_trigger": None,
                "last_started_at": None, "last_finished_at": None, "last_status": None,
                "last_error": None, "last_counts": {}, "last_success_at": None}

    def renew_firm_refresh(self, holder, lease_seconds=FIRM_LEASE_SECONDS) -> bool:
        with self._lock:
            if not self._lease_live() or self._firm_sync["lease_holder"] != holder:
                return False
            self._firm_sync["lease_until"] = self.now() + timedelta(seconds=int(lease_seconds))
            return True

    def finish_firm_refresh(self, holder, *, status, counts, error=None) -> bool:
        if status not in FIRM_REFRESH_OUTCOMES:
            raise ValueError(f"unknown refresh status {status!r}")
        with self._lock:
            s = self._firm_sync
            if s is None or s.get("lease_holder") != holder:
                return False
            now = self.now()
            s.update(lease_holder=None, lease_until=None, last_finished_at=now,
                     last_status=status, last_error=error,
                     last_counts=copy.deepcopy(counts or {}))
            if status in ("ok", "warning"):
                s["last_success_at"] = now
            return True

    def record_firm_refresh_outcome(self, status, error=None) -> None:
        if status not in FIRM_REFRESH_OUTCOMES:
            raise ValueError(f"unknown refresh status {status!r}")
        with self._lock:
            s = self._firm_sync = {**self._firm_sync_blank(), **(self._firm_sync or {})}
            s.update(last_finished_at=self.now(), last_status=status, last_error=error)

    def firm_refresh_state(self) -> dict:
        with self._lock:
            return fr.refresh_state_view(copy.deepcopy(self._firm_sync), self._lease_live())

    # --- Admin edits

    def _check_version(self, r, expected_version) -> None:
        if expected_version is not None and int(r["version"]) != int(expected_version):
            raise StalePerson(self._firm_out(r["id"]))

    def _bump_firm(self, r, by, **values) -> None:
        r.update(values)
        r.update(version=r["version"] + 1, updated_at=self.now(), updated_by=by)

    def _staff_of(self, person_id) -> list[dict]:
        rows = [d for d in self._directory.values()
                if d["kind"] == "staff" and d["firm_person_id"] == person_id]
        return sorted(rows, key=lambda d: (d["created_at"], d["project_id"]))

    def _live_staff_of(self, person_id) -> list[dict]:
        """`_staff_of` without deleted projects' rows (pg `_staff_rows(live_only=True)`)."""
        return [d for d in self._staff_of(person_id)
                if d["project_id"] not in self._deleted_projects]

    def _dir_label(self, d) -> str:
        firm = self._firm.get(d["firm_person_id"]) if d["firm_person_id"] else None
        return fr.directory_label(d, firm)

    def _initials_holder(self, value, person_id, staff) -> InitialsTaken | None:
        held = self._firm_initials.get(value)
        if held and held["firm_person_id"] != person_id:
            return InitialsTaken(fr.firm_label(self._firm[held["firm_person_id"]]))
        mine = {(d["project_id"], d["id"]) for d in staff if not d["initials"]}
        hits = []
        for pid, _ in sorted(mine):
            r = self._dir_initials.get((pid, value))
            if r and (pid, r["person_id"]) not in mine:
                hits.append((self._projects[pid]["name"], pid, r["person_id"]))
        if not hits:
            return None
        pname, pid, did = sorted(hits)[0]
        d = dict(self._directory[(pid, did)])
        d["initials"] = d["initials"] or value
        return InitialsTaken(self._dir_label(d), pname)

    def _taken_for_firm(self, person_id, staff) -> set[str]:
        taken = {k for k, v in self._firm_initials.items() if v["firm_person_id"] != person_id}
        mine = {(d["project_id"], d["id"]) for d in staff if not d["initials"]}
        pids = {p for p, _ in mine}
        taken.update(k for (pid, k), v in self._dir_initials.items()
                     if pid in pids and (pid, v["person_id"]) not in mine)
        return taken

    def _set_firm_initials_row(self, person_id, value, staff, by) -> None:
        now = self.now()
        held = self._firm_initials.setdefault(value, {"firm_person_id": person_id,
                                                      "reserved_at": now, "reserved_by": by})
        if held["firm_person_id"] != person_id:
            raise RuntimeError("firm initials not reserved")
        self._firm[person_id]["initials"] = value
        for d in staff:
            if d["initials"] and d["initials"] != value:
                continue
            pid = d["project_id"]
            r = self._dir_initials.setdefault((pid, value), {"person_id": d["id"],
                                                             "reserved_at": now,
                                                             "reserved_by": by})
            if r["person_id"] != d["id"]:
                raise RuntimeError("project initials not reserved")
            d["initials"] = None
            d["conflict_initials"] = None
            self._mirror(pid, person_id, value)

    def set_firm_review(self, changes, *, by) -> list[dict]:
        items = fr.check_review_changes(changes)
        with self._lock:
            for c in items:
                self._need_firm(c["id"])
            stale = [c["id"] for c in items if self._firm[c["id"]]["version"] != c["version"]]
            if stale:
                raise StalePerson([self._firm_out(i) for i in stale])
            for c in items:
                r = self._firm[c["id"]]
                if c["state"] == "excluded" and r["review_state"] != "excluded" \
                        and self._live_staff_of(c["id"]):
                    raise PersonConflict("person_on_projects", self._firm_out(c["id"]))
            for c in items:
                r = self._firm[c["id"]]
                if c["state"] == r["review_state"]:
                    continue
                detail = {}
                self._bump_firm(r, by, review_state=c["state"])
                if c["state"] == "kept" and not r["initials"]:
                    staff = self._live_staff_of(c["id"])
                    value = fr.derive_firm_initials(
                        r, self._taken_for_firm(c["id"], staff),
                        [d["initials"] for d in staff if d["initials"]])
                    if value:
                        self._set_firm_initials_row(c["id"], value, staff, by)
                        detail["initials"] = value
                self._audit_add(None, by, fr.REVIEW_AUDIT[c["state"]],
                                {"person": c["id"], **detail})
            return [self._firm_out(c["id"]) for c in items]

    def set_firm_status(self, person_id, status, *, expected_version, by, guard=None) -> dict:
        status = fr.check_firm_status(status)
        with self._lock:
            r = self._need_firm(person_id)
            self._check_version(r, expected_version)
            refused = fr.status_refusal([dict(f) for f in self._firm.values()], person_id,
                                        status, guard)
            if refused:
                raise FirmStatusRefused(refused)
            if r["firm_status"] != status:
                before = r["firm_status"]
                self._bump_firm(r, by, firm_status=status, status_at=self.now(), status_by=by)
                self._audit_add(None, by, "firm_person_status_set",
                                {"person": person_id, "from": before, "to": status,
                                 "projects": len(self._staff_of(person_id))})
            return self._firm_out(person_id)

    def set_firm_person(self, person_id, *, expected_version, by, name_override=None,
                        initials=None) -> dict:
        name = fr.check_name_override(name_override) if name_override is not None else None
        value = check_initials(initials) if initials is not None else None
        with self._lock:
            r = self._need_firm(person_id)
            self._check_version(r, expected_version)
            staff = self._live_staff_of(person_id)
            if value is not None and value != r["initials"]:
                taken = self._initials_holder(value, person_id, staff)
                if taken is not None:
                    raise taken
            changed = False
            if name_override is not None and name != r["name_override"]:
                r["name_override"] = name
                self._audit_add(None, by, "firm_person_renamed", {"person": person_id})
                changed = True
            if value is not None and value != r["initials"]:
                before = r["initials"]
                self._set_firm_initials_row(person_id, value, staff, by)
                self._audit_add(None, by, "firm_person_initials_set",
                                {"person": person_id, "from": before or "", "to": value})
                changed = True
            if changed:
                self._bump_firm(r, by)
            return self._firm_out(person_id)

    def add_firm_person_manual(self, *, email, name, initials=None, by) -> dict:
        key = check_email(email)
        name = check_member_name(name)
        if not name:
            raise ValueError("name is required")
        typed = check_initials(initials) if initials not in (None, "") else None
        with self._lock:
            same = [i for i in sorted(self._firm) if key in (self._firm[i]["upn"],
                                                             self._firm[i]["email"])]
            if same:
                raise PersonConflict("person_exists", self._firm_out(same[0]))
            if typed is not None:
                held = self._initials_holder(typed, "", [])
                if held is not None:
                    raise held
                value = typed
            else:
                value = fr.derive_firm_initials({"display_name": name},
                                                self._taken_for_firm("", []))
            new_id = self._new_firm(by, review_state="kept", email=key, display_name=name,
                                    source="manual")
            if value:
                self._set_firm_initials_row(new_id, value, [], by)
            self._audit_add(None, by, "firm_person_added", {"person": new_id})
            return self._firm_out(new_id)

    def resolve_firm_link(self, person_id, decision, *, expected_version, by) -> dict:
        if decision not in ("same", "new"):
            raise ValueError(f"unknown link decision {decision!r}")
        with self._lock:
            r = self._need_firm(person_id)
            self._check_version(r, expected_version)
            cand = r["link_candidate_oid"]
            if not cand or r["entra_oid"]:
                raise PersonConflict("no_link_candidate", self._firm_out(person_id))
            if decision == "same":
                if r["firm_status"] == "left":
                    raise PersonConflict("person_left", self._firm_out(person_id))
                other = next((i for i, o in self._firm.items() if o["entra_oid"] == cand), None)
                if other:
                    raise PersonConflict("oid_in_use", self._firm_out(other))
                self._bump_firm(r, by, entra_oid=cand, oid_source="graph",
                                link_candidate_oid=None)
                self._audit_add(None, by, "firm_person_linked", {"person": person_id})
            else:
                self._bump_firm(r, by, link_blocked=True, link_candidate_oid=None)
                self._audit_add(None, by, "firm_person_link_refused", {"person": person_id})
                self._retire_blocked_keys(person_id, by)
            return self._firm_out(person_id)

    def _migrate_25(self) -> None:
        """Migration 25's data steps (`db._BACKFILL_FIRM_PEOPLE`, `_BACKFILL_DIRECTORY`), as
        the SQL does them (each statement sees the rows of the ones before it)."""
        with self._lock:
            now = self.now()
            members = sorted(self._members.items(),
                             key=lambda kv: (kv[1]["added_at"], kv[0][0], kv[0][1]))

            def firm_row(fid, m, **extra):
                row = dict.fromkeys(fr.FIRM_COLS)
                row.update(id=fid, link_blocked=False, upn=m["user_key"].lower(),
                           email=m["user_key"].lower(), display_name=m["display_name"] or None,
                           review_state="kept", firm_status="active", source="member",
                           entra_state="unknown", version=1, created_at=m["added_at"],
                           created_by=m["added_by"], updated_at=now,
                           updated_by="migration-25", **extra)
                return row

            # firm people by oid, then by never-signed-in email
            by_oid: dict[str, list[dict]] = {}
            for _, m in members:
                if m.get("entra_oid"):
                    by_oid.setdefault(m["entra_oid"].lower(), []).append(m)
            held_oids = {r["entra_oid"] for r in self._firm.values()}
            for oid in sorted(by_oid):
                m = min(by_oid[oid], key=lambda m: (not m["display_name"], m["added_at"]))
                fid = db.firm_backfill_id(oid=oid)
                if fid not in self._firm and oid not in held_oids:
                    self._firm[fid] = firm_row(fid, m, entra_oid=oid, oid_source="member")
            known = {r["upn"] for r in self._firm.values()} | {
                r["email"] for r in self._firm.values()}
            by_key: dict[str, list[dict]] = {}
            for _, m in members:
                if not m.get("entra_oid") and m["user_key"].lower() not in known:
                    by_key.setdefault(m["user_key"].lower(), []).append(m)
            for key in sorted(by_key):
                m = min(by_key[key], key=lambda m: (not m["display_name"], m["added_at"]))
                fid = db.firm_backfill_id(key=key)
                if fid not in self._firm:
                    self._firm[fid] = firm_row(fid, m)
            # link members: by oid, then oid-less by email (signed-in, newest, id)
            for _, m in members:
                if not m.get("firm_person_id") and m.get("entra_oid"):
                    hit = next((i for i, r in self._firm.items()
                                if r["entra_oid"] == m["entra_oid"].lower()), None)
                    if hit:
                        m["firm_person_id"] = hit
            for _, m in members:
                if m.get("firm_person_id") or m.get("entra_oid"):
                    continue
                key = m["user_key"].lower()
                cands = [r for r in self._firm.values() if key in (r["upn"], r["email"])]
                if cands:
                    cands.sort(key=lambda r: r["id"])
                    cands.sort(key=lambda r: r["created_at"], reverse=True)
                    cands.sort(key=lambda r: r["entra_oid"] is None)
                    m["firm_person_id"] = cands[0]["id"]
            # firm initials: earliest valid member value per person, first come per value
            earliest: dict[str, tuple] = {}
            for (_pid, _), m in sorted(self._members.items(),
                                      key=lambda kv: (kv[1]["added_at"], kv[0][0])):
                fid, ini = m.get("firm_person_id"), m["initials"]
                if fid and ini and len(ini) <= 4 and re.fullmatch(r"[A-Za-z0-9]+", ini) \
                        and fid not in earliest:
                    earliest[fid] = (ini.upper(), m["added_at"])
            has = {v["firm_person_id"] for v in self._firm_initials.values()}
            for fid, (ini, _at) in sorted(earliest.items(), key=lambda kv: (kv[1][0], kv[1][1],
                                                                           kv[0])):
                if fid not in has and ini not in self._firm_initials:
                    self._firm_initials[ini] = {"firm_person_id": fid, "reserved_at": now,
                                                "reserved_by": "migration-25"}
                    has.add(fid)
            for ini, v in sorted(self._firm_initials.items()):
                f = self._firm[v["firm_person_id"]]
                if f["initials"] is None:
                    f["initials"] = ini
            # (1) staff rows
            for (pid, key), m in sorted(self._members.items(),
                                        key=lambda kv: (kv[0][0], kv[1]["added_at"], kv[0][1])):
                fid = m.get("firm_person_id")
                if not fid:
                    continue
                did = db.member_person_id(pid, key)
                if (pid, did) in self._directory or any(
                        d["firm_person_id"] == fid for (p2, _), d in self._directory.items()
                        if p2 == pid):
                    continue
                self._directory[(pid, did)] = {
                    "project_id": pid, "id": did, "kind": "staff", "firm_person_id": fid,
                    "name": None, "company": None, "email": None, "initials": None,
                    "conflict_initials": None, "inactive_at": None, "inactive_by": None,
                    "version": 1, "created_at": m["added_at"], "created_by": m["added_by"],
                    "updated_at": now, "updated_by": "migration-25"}

            def staff_row(pid, fid):
                return next((d for (p2, _), d in self._directory.items()
                             if p2 == pid and d["firm_person_id"] == fid), None)

            # (2) members' own initials, earliest member first per value
            wanted: dict[tuple[str, str], str] = {}
            for (pid, _key), m in sorted(self._members.items(),
                                        key=lambda kv: (kv[0][0], kv[1]["added_at"], kv[0][1])):
                ini, d = m["initials"], staff_row(pid, m.get("firm_person_id"))
                if ini and len(ini) <= 8 and d is not None:
                    wanted.setdefault((pid, ini.upper()), d["id"])
            for (pid, ini), did in sorted(wanted.items()):
                if (pid, ini) in self._dir_initials:
                    continue
                self._dir_initials[(pid, ini)] = {"person_id": did, "reserved_at": now,
                                                  "reserved_by": "migration-25"}
                d = self._directory[(pid, did)]
                if d["initials"] is None and ini != self._firm[d["firm_person_id"]]["initials"]:
                    d["initials"] = ini
            # (3) firm initials for rows of members without stored initials
            for (pid, did), d in sorted(self._directory.items()):
                f = self._firm.get(d["firm_person_id"]) if d["kind"] == "staff" else None
                if f is None or d["initials"] or d["conflict_initials"] or not f["initials"]:
                    continue
                if any(p == pid and v["person_id"] == did
                       for (p, _), v in self._dir_initials.items()):
                    continue
                if any(m["initials"] for (mp, _), m in self._members.items()
                       if mp == pid and m.get("firm_person_id") == f["id"]):
                    continue
                self._dir_initials.setdefault((pid, f["initials"]), {
                    "person_id": did, "reserved_at": now, "reserved_by": "migration-25"})
            # (4) rows whose wanted value is not reserved for them
            for (pid, did), d in sorted(self._directory.items()):
                if d["kind"] != "staff" or d["initials"] or d["conflict_initials"]:
                    continue
                f = self._firm[d["firm_person_id"]]
                ms = sorted((m for (mp, _), m in self._members.items()
                             if mp == pid and m.get("firm_person_id") == f["id"]),
                            key=lambda m: (not m["initials"], m["added_at"]))
                if not ms:
                    continue
                want = ms[0]["initials"].upper() if ms[0]["initials"] else f["initials"]
                if want and self._dir_initials.get((pid, want), {}).get("person_id") != did:
                    d["conflict_initials"] = want

    def add_audit(self, project_id, by, action, detail) -> None:
        with self._lock:
            self._audit_add(project_id, by, action, detail)

    def list_audit(self, project_id, limit=100) -> list[dict]:
        with self._lock:
            rows = [a for a in self._audit if a["project_id"] == project_id]
            return [{"at": a["at"].isoformat(), "by": a["by"], "action": a["action"],
                     "detail": copy.deepcopy(a["detail"])} for a in reversed(rows)][:limit]

    # cross-project audit search (mirrors pg_store: same filters, at DESC, id DESC)

    @staticmethod
    def _audit_match(a: dict, q: AuditQuery) -> bool:
        if q.firm_only:
            if a["project_id"] is not None:
                return False
        elif q.project_id is not None and a["project_id"] != q.project_id:
            return False
        if q.actions and a["action"] not in q.actions:
            return False
        if q.by is not None and a["by"] != q.by:
            return False
        if q.person is not None and (not isinstance(a["detail"], dict)
                                     or a["detail"].get("person") != q.person):
            return False
        if q.since is not None and a["at"] < q.since:
            return False
        if q.until is not None and a["at"] >= q.until:
            return False
        if q.before is not None and (a["at"], a["id"]) >= (q.before[0], int(q.before[1])):
            return False
        return q.max_id is None or a["id"] <= int(q.max_id)

    def _audit_matching(self, q: AuditQuery) -> list[dict]:
        rows = [a for a in self._audit if self._audit_match(a, q)]
        rows.sort(key=lambda a: (a["at"], a["id"]), reverse=True)
        return rows

    def search_audit(self, q, limit) -> list[dict]:
        with self._lock:
            return [{"id": a["id"], "at": a["at"], "by": a["by"], "projectId": a["project_id"],
                     "action": a["action"], "detail": copy.deepcopy(a["detail"])}
                    for a in self._audit_matching(q)[:audit_limit(limit)]]

    def count_audit(self, q, cap) -> tuple[int, bool, int | None]:
        cap = max(0, int(cap))
        with self._lock:
            rows = self._audit_matching(q)
        return (min(len(rows), cap), len(rows) > cap,
                max((a["id"] for a in rows), default=None))

    def audit_detail_bytes(self, q) -> int:
        with self._lock:
            return sum(len(jsonlib.dumps(a["detail"]).encode()) for a in self._audit_matching(q))

    def audit_export_refs(self, q, limit, ref_keys) -> list[dict]:
        keys = check_audit_ref_keys(ref_keys)
        with self._lock:
            return [{"id": a["id"], "at": a["at"], "projectId": a["project_id"],
                     "action": a["action"],
                     "refs": {k: copy.deepcopy(v) for k, v in a["detail"].items() if k in keys}}
                    for a in self._audit_matching(q)[:audit_limit(limit)]]

    def audit_by_values(self) -> list[str]:
        with self._lock:
            return sorted({a["by"] for a in self._audit})

    def audit_actions_seen(self) -> list[str]:
        with self._lock:
            return sorted({a["action"] for a in self._audit})

    def rfi_numbers(self, project_id, ids) -> dict[str, str | None]:
        with self._lock:
            out = {}
            for i in ids:
                row = self._rfis.get((project_id, i))
                if row is not None:
                    out[i] = row.columns.get("custom_identifier") or None
            return out

    def view_names(self, project_id, ids) -> dict[str, tuple[str, str]]:
        with self._lock:
            views = self._views.get(project_id, {})
            return {i: (views[i]["name"], views[i]["visibility"]) for i in ids if i in views}

    # ------------------------------------------------------------ decisions

    def get_view_decisions(self, project_id, view_id) -> dict[str, ViewDecision]:
        with self._lock:
            return {rid: d for (p, v, rid), d in self._view_decisions.items()
                    if p == project_id and v == view_id}

    def decide_view_atomic(self, project_id, view_id, rfi_id, decision, expected_version,
                           expected_signature, evaluate, decided_by, *,
                           kind="rfi") -> ViewDecision:
        check_view_kind(kind)
        if decision not in DECISIONS:
            raise ValueError(f"invalid decision {decision!r}")
        key = (project_id, view_id, rfi_id)
        table = self._view_decisions
        with self._lock:  # == one transaction with the rows locked; written only at the end
            if kind == "rfi":
                row = self._rfis.get((project_id, rfi_id))
                stored = self._frozen(project_id, rfi_id, row) if row else None
            else:
                try:
                    sid, rev = submittal_revisions.parse_row_key(rfi_id)
                except ValueError:
                    raise Conflict() from None
                if rev is None:  # a bare id never decides
                    raise Conflict()
                sub_key = (project_id, sid)
                stored = (self._sub_rev_out(sub_key, rev)
                          if (project_id, sid, rev) in self._sub_revs and sub_key in self._subs
                          else None)
            sig, eligible = evaluate(stored)
            if not eligible or sig != expected_signature:
                raise Conflict()
            old = table.get(key)
            current = old.version if old else None
            if expected_version != current:
                raise Conflict()
            new = ViewDecision(rfi_id=rfi_id, view_id=view_id, decision=decision,
                               signature=expected_signature, version=(current or 0) + 1,
                               decided_at=self.now(), decided_by=decided_by)
            table[key] = new
            self._audit_add(project_id, decided_by, DECISION_AUDIT_ACTION, decision_audit_detail(
                "view_decisions", view_id, rfi_id, old.decision if old else None, decision,
                kind))
            return new

    def replace_view_decisions(self, project_id, view_id, rows) -> int:
        rows = list(rows)
        check_view_decisions(view_id, rows)
        with self._lock:
            for k in [k for k in self._view_decisions if k[:2] == (project_id, view_id)]:
                del self._view_decisions[k]
            for r in rows:
                self._view_decisions[(project_id, view_id, r.rfi_id)] = r
            return len(rows)

    # ------------------------------------------------------------ saved views

    def _project_views(self, project_id) -> list[dict]:
        return list(self._views.get(project_id, {}).values())

    def list_views(self, project_id, kind, owner_key) -> list[dict]:
        check_item_kind(kind)
        with self._lock:
            return copy.deepcopy(sort_views(self._project_views(project_id), kind, owner_key))

    def list_all_views(self, project_id, kind) -> list[dict]:
        check_item_kind(kind)
        with self._lock:
            return copy.deepcopy(sorted(
                (v for v in self._project_views(project_id) if v["item_kind"] == kind),
                key=lambda v: v["id"].encode("utf-8")))

    def get_view_def(self, project_id, view_id) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._views.get(project_id, {}).get(view_id))

    def _view_for_write(self, project_id, view_id, expected_version) -> dict:
        self._need_project(project_id)
        cur = self._views.get(project_id, {}).get(view_id)
        if cur is None:
            raise KeyError(view_id)
        if cur["version"] != expected_version:
            raise StaleView(copy.deepcopy(cur))
        return cur

    def _audit_view(self, project_id, by, action, view_id, before, after) -> None:
        if view_audited(before, after):
            self._audit_add(project_id, by, action, view_audit_detail(view_id, before, after))

    def create_view(self, project_id, kind, view, by, *, strip_foreign=False,
                    copy_internal=False) -> dict:
        with self._lock:
            self._need_project(project_id)
            now = self.now()
            row = plan_new_view(self._project_views(project_id), kind, copy.deepcopy(view),
                                by, now)
            row, dropped, copied, created = ic.plan_created_view(
                row, self._icol_list(project_id), strip_foreign=strip_foreign,
                copy_internal=copy_internal, by=by, now=now)
            self._views.setdefault(project_id, {})[row["id"]] = row
            self._audit_view(project_id, by, "view_created", row["id"], None, row)
            for col, origin in created:
                self._icols(project_id)[col["id"]] = col
                self._audit_add(project_id, by, "internal_column_created",
                                ic.created_audit(col, origin))
            events = [cl.view_notify(project_id, row["id"])]
            if created:
                self._ibump(project_id, *(c.get("itemKind") or "rfi" for c, _ in created))
                self._icbump(project_id, *(c.get("itemKind") or "rfi" for c, _ in created))
                events.append(cl.columns_notify(project_id, "view", row["id"]))
            out = copy.deepcopy(row)
            if strip_foreign or copy_internal:
                out["_dropped_internal"] = dropped
            if copy_internal:
                out["_copied_internal"] = copied
        self._emit(events)
        return out

    def create_views_atomic(self, project_id, kind, views, by, *, require_no_shared=True,
                            starter=None) -> list[dict]:
        with self._lock:
            self._need_project(project_id)
            used = {k[1] for k in self._view_decisions if k[0] == project_id} | {
                k[2] for k in self._visits if k[0] == project_id}
            rows = plan_new_views(self._project_views(project_id), kind,
                                  copy.deepcopy(views), by, self.now(),
                                  require_no_shared=require_no_shared, used_ids=used)
            for row in rows:
                ic.plan_view_columns(row, self._icol_list(project_id))
            for row in rows:
                self._views.setdefault(project_id, {})[row["id"]] = row
                self._audit_view(project_id, by, "view_created", row["id"], None, row)
            if starter is not None:
                self._audit_add(project_id, by, "views_created_from_starter", starter)
            out = copy.deepcopy(rows)
        self._emit([cl.view_notify(project_id, r["id"]) for r in rows])
        return out

    def update_view(self, project_id, view_id, changes, expected_version, by) -> dict:
        with self._lock:
            cur = self._view_for_write(project_id, view_id, expected_version)
            row = plan_view_update(self._project_views(project_id), cur,
                                   copy.deepcopy(changes), by, self.now())
            row, _ = ic.plan_view_columns(row, self._icol_list(project_id))
            self._views[project_id][view_id] = row
            self._audit_view(project_id, by, "view_updated", view_id, cur, row)
            out = copy.deepcopy(row)
        self._emit([cl.view_notify(project_id, view_id)])
        return out

    def update_views(self, project_id, updates, by) -> list[dict]:
        ids = [u[0] for u in updates]
        if len(set(ids)) != len(ids):
            raise ValueError("each view may be updated only once")
        with self._lock:
            curs = [self._view_for_write(project_id, vid, exp) for vid, _, exp in updates]
            work = {v["id"]: v for v in self._project_views(project_id)}
            now = self.now()
            rows = []
            for cur, (vid, changes, _) in zip(curs, updates):  # plan all before writing any
                row = plan_view_update(list(work.values()), cur, copy.deepcopy(changes),
                                       by, now)
                row, _ = ic.plan_view_columns(row, self._icol_list(project_id))
                work[vid] = row
                rows.append(row)
            for cur, row in zip(curs, rows):
                self._views[project_id][row["id"]] = row
                self._audit_view(project_id, by, "view_updated", row["id"], cur, row)
            out = copy.deepcopy(rows)
        self._emit([cl.view_notify(project_id, r["id"]) for r in rows])
        return out

    def delete_view(self, project_id, view_id, expected_version, by) -> None:
        with self._lock:
            cur = self._view_for_write(project_id, view_id, expected_version)
            names = ic.owned_live_names(self._icol_list(project_id), cur)
            if names:
                raise ViewHasInternalColumns(view_id, names)
            del self._views[project_id][view_id]
            self._audit_view(project_id, by, "view_deleted", view_id, cur, None)
        self._emit([cl.view_notify(project_id, view_id)])

    def reorder_views(self, project_id, kind, ids, by) -> None:
        with self._lock:
            self._need_project(project_id)
            before = plan_reorder(self._project_views(project_id), kind, ids)
            for position, view_id in enumerate(ids):
                self._views[project_id][view_id]["position"] = position
            self._audit_add(project_id, by, "views_reordered",
                            {"before": before, "after": list(ids)})

    # ------------------------------------------------------------ NYA internal columns

    def _icols(self, project_id) -> dict[str, dict]:
        return self._internal_cols.setdefault(project_id, {})

    def _icol_list(self, project_id) -> list[dict]:
        return list(self._internal_cols.get(project_id, {}).values())

    def _ibump(self, project_id, *kinds) -> None:
        for kind in set(kinds) or {"rfi"}:
            key = (project_id, kind)
            self._internal_stamp[key] = self._internal_stamp.get(key, 0) + 1

    def _icbump(self, project_id, *kinds) -> None:
        """A column write: `internal_columns_stamp` (with `_ibump` for `internal_stamp`)."""
        for kind in set(kinds) or {"rfi"}:
            key = (project_id, kind)
            self._icol_stamp[key] = self._icol_stamp.get(key, 0) + 1

    def _icol_out(self, project_id, col) -> dict:
        return ic.column_out(col, self._project_views(project_id))

    def list_internal_columns(self, project_id, *, include_archived=False,
                              kind=None) -> list[dict]:
        if kind is not None:
            check_view_kind(kind)
        with self._lock:
            cols = sorted(self._icol_list(project_id), key=lambda c: (c["createdAt"], c["id"]))
            return [self._icol_out(project_id, c) for c in cols
                    if (include_archived or c["archivedAt"] is None)
                    and (kind is None or c["itemKind"] == kind)]

    def internal_stamp(self, project_id, kind="rfi") -> str:
        check_view_kind(kind)
        with self._lock:
            return str(self._internal_stamp.get((project_id, kind), 0))

    def get_view_decision(self, project_id, view_id, rfi_id):
        with self._lock:
            return self._view_decisions.get((project_id, view_id, rfi_id))

    def get_internal_cell(self, project_id, column_ids, rfi_id) -> dict[str, dict]:
        with self._lock:
            out = {}
            for cid in column_ids:
                v = self._internal_vals.get((project_id, cid, rfi_id))
                if v is not None:
                    out[cid] = {"value": copy.deepcopy(v["value"]), "version": v["version"],
                                "updatedAt": v["updatedAt"], "updatedByName": v["updatedByName"]}
            return out

    def _ic_scope_view(self, project_id, definition):
        """The owning view's created_at of a view-scope definition (None for project)."""
        if definition["scope"] != "view":
            return None
        view = self._views.get(project_id, {}).get(definition["viewId"])
        if view is None:
            raise ValueError("view_missing")
        if view["visibility"] != "shared":
            raise ValueError("view_not_shared")
        return view["created_at"]

    def _ic_list_on_view(self, project_id, view_id, expected_version, draft, new_cols,
                         all_cols, by, now):
        cur = self._view_for_write(project_id, view_id, expected_version)
        base = draft if draft is not None else cur["columns"]
        cols = [*copy.deepcopy(base), *(ic.nya_entry(c) for c in new_cols)]
        row = plan_view_update(self._project_views(project_id), cur, {"columns": cols}, by, now)
        row, _ = ic.plan_view_columns(row, all_cols)
        return cur, row

    def _ic_write_view(self, project_id, by, cur, row, events: list) -> dict:
        self._views[project_id][row["id"]] = row
        self._audit_view(project_id, by, "view_updated", row["id"], cur, row)
        events.append(cl.view_notify(project_id, row["id"]))
        if row["item_kind"] == "rfi":  # other kinds: their own generation (content)
            self._moved()
        return copy.deepcopy(row)

    def create_internal_column(self, project_id, column, *, by, by_name=None,
                               add_to_view=None):
        definition = ic.check_new_column(column)
        with self._lock:
            self._need_project(project_id)
            created_at = self._ic_scope_view(project_id, definition)
            existing = self._icol_list(project_id)
            now = self.now()
            row = ic.plan_column(existing, definition, by=by, by_name=by_name, now=now,
                                 view_created_at=created_at)
            plan = None
            if add_to_view is not None:
                view_id, version, draft = add_to_view
                plan = self._ic_list_on_view(project_id, view_id, version, draft, [row],
                                             [*existing, row], by, now)
            self._icols(project_id)[row["id"]] = row
            self._audit_add(project_id, by, "internal_column_created", ic.created_audit(row))
            self._ibump(project_id, row.get("itemKind") or "rfi")
            self._icbump(project_id, row.get("itemKind") or "rfi")
            events = [cl.columns_notify(project_id, row["scope"], row.get("viewId"))]
            updated = self._ic_write_view(project_id, by, *plan, events) if plan else None
            out = self._icol_out(project_id, row), updated
        self._emit(events)
        return out

    def _icol_for_write(self, project_id, col_id, expected_version) -> dict:
        self._need_project(project_id)
        cur = self._internal_cols.get(project_id, {}).get(col_id)
        if cur is None:
            raise KeyError(col_id)
        if cur["version"] != expected_version:
            raise StaleInternalColumn(self._icol_out(project_id, cur))
        return cur

    def update_internal_column(self, project_id, col_id, *, expected_version, by,
                               by_name=None, name=None, options=None, type_=None,
                               autofill=ic.UNSET) -> dict:
        with self._lock:
            cur = self._icol_for_write(project_id, col_id, expected_version)
            changes = ic.plan_column_update(self._icol_list(project_id), cur, name=name,
                                            options=options, type_=type_, autofill=autofill)
            new = {**copy.deepcopy(cur), **changes, "version": cur["version"] + 1,
                   "updatedAt": self.now(), "updatedBy": by, "updatedByName": by_name}
            self._icols(project_id)[col_id] = new
            self._audit_add(project_id, by, "internal_column_updated",
                            ic.column_update_audit(col_id, cur, new))
            self._ibump(project_id, cur.get("itemKind") or "rfi")
            self._icbump(project_id, cur.get("itemKind") or "rfi")
            out = self._icol_out(project_id, new)
        self._emit([cl.columns_notify(project_id, cur["scope"], cur.get("viewId"))])
        return out

    def set_internal_column_archived(self, project_id, col_id, archived, *, expected_version,
                                     by, by_name=None) -> dict:
        with self._lock:
            cur = self._icol_for_write(project_id, col_id, expected_version)
            if (cur["archivedAt"] is not None) == bool(archived):
                return self._icol_out(project_id, cur)
            if not archived:
                ic.check_restore(self._icol_list(project_id), cur,
                                 self._project_views(project_id))
            now = self.now()
            new = {**copy.deepcopy(cur), "archivedAt": now if archived else None,
                   "archivedBy": by if archived else None,
                   "archivedByName": by_name if archived else None,
                   "version": cur["version"] + 1, "updatedAt": now, "updatedBy": by,
                   "updatedByName": by_name}
            self._icols(project_id)[col_id] = new
            self._audit_add(project_id, by, "internal_column_archived" if archived
                            else "internal_column_restored",
                            {"column": col_id, "name": cur["name"]})
            self._ibump(project_id, cur.get("itemKind") or "rfi")
            self._icbump(project_id, cur.get("itemKind") or "rfi")
            out = self._icol_out(project_id, new)
        self._emit([cl.columns_notify(project_id, cur["scope"], cur.get("viewId"))])
        return out

    def views_owning_internal_columns(self, project_id, view_ids) -> dict[str, list[str]]:
        with self._lock:
            views = self._views.get(project_id, {})
            cols = self._icol_list(project_id)
            out = {}
            for vid in view_ids:
                names = ic.owned_live_names(cols, views[vid]) if vid in views else []
                if names:
                    out[vid] = names
            return out

    def get_internal_values(self, project_id, column_ids, view_id, view_created_at,
                            rfi_ids=None, *, preview=None, kind="rfi"):
        with self._lock:
            view = {"id": view_id, "created_at": view_created_at, "item_kind": kind}
            cols = self._internal_cols.get(project_id, {})
            listable = {cid: cols[cid] for cid in column_ids
                        if cid in cols and cols[cid]["archivedAt"] is None
                        and cols[cid]["itemKind"] == kind and ic.may_list(cols[cid], view)}
            want = None if rfi_ids is None else set(rfi_ids)
            found: dict[str, tuple[dict, set]] = {}
            for (p, cid, item), v in self._internal_vals.items():
                if p != project_id or cid not in listable or (want is not None
                                                              and item not in want):
                    continue
                shown, cut = ic.preview_text(listable[cid]["type"], v["value"], preview)
                cells, truncated = found.setdefault(cid, ({}, set()))
                cells[item] = (jsonlib.dumps(shown, ensure_ascii=False), v["version"])
                if cut:
                    truncated.add(item)
            return {cid: ic.ColumnValues(listable[cid]["type"], cells, frozenset(truncated))
                    for cid, (cells, truncated) in found.items()}

    def _team_people(self, project_id, ids) -> dict[str, dict]:
        out = {}
        for pid in sorted(set(ids)):
            d = self._directory.get((project_id, pid))
            if d is not None:
                f = self._firm.get(d["firm_person_id"]) if d["firm_person_id"] else None
                out[pid] = ic.team_person(
                    d, f, firm_reserved=bool(f and self._reserved_for(project_id,
                                                                      f["initials"], pid)))
        return out

    def set_internal_value(self, project_id, *, column_id, rfi_id, value, expected_version,
                           by, by_name, audit, lease_id=None, session_id=None,
                           ignore_locks=False, allow_inactive=False,
                           strict=False) -> dict:
        events: list[str] = []
        with self._lock:
            col = self._internal_cols.get(project_id, {}).get(column_id)
            if col is None:
                raise KeyError(column_id)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            team = ic.team_ids(col, value)
            people = self._team_people(project_id, team) if team else {}
            key = (project_id, column_id, rfi_id)
            mine = None
            if not ignore_locks:
                lock = self._cell_locks.get(key)
                if lock is not None:
                    if _holds_lock(lock, lease_id, session_id, by):
                        mine = lock
                    elif lock["expires_at"] > self.now():
                        raise CellLocked(self._lock_out(lock))
            stored = self._internal_vals.get(key)
            action, normalized = ic.plan_value(col, stored, value, expected_version,
                                               strict=strict)
            if action == "noop":
                self._lock_saved(key, mine, stored["version"] if stored else None, events)
                out = copy.deepcopy(ic.cell_out(stored))
            else:
                added_inactive = ic.check_team(col, people, normalized, stored,
                                               allow_inactive=allow_inactive)
                new = {"value": normalized,
                       "version": (stored["version"] if stored else 0) + 1,
                       "updatedAt": self.now(), "updatedBy": by, "updatedByName": by_name}
                self._internal_vals[key] = new
                self._audit_add(project_id, by, "internal_value_set", {
                    **audit, "before": stored["value"] if stored else None,
                    "after": normalized, "version": new["version"]})
                for detail in ic.inactive_audits(audit, added_inactive):
                    self._audit_add(project_id, by, "inactive_person_assigned", detail)
                self._ibump(project_id, col.get("itemKind") or "rfi")
                events.append(cl.cell_notify(project_id, column_id, rfi_id, new["version"]))
                self._lock_saved(key, mine, new["version"], events)
                out = copy.deepcopy(ic.cell_out(new))
        self._emit(events)
        return out

    def set_internal_values_bulk(self, project_id, *, column_id, items, by, by_name,
                                 audit_run, allow_inactive=False,
                                 refill_cleared_by=None) -> dict:
        events: list[str] = []
        with self._lock:
            col = self._internal_cols.get(project_id, {}).get(column_id)
            if col is None:
                raise KeyError(column_id)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            normalized = ic.bulk_normalize(col, items)
            team = ic.bulk_team_ids(col, normalized)
            people = self._team_people(project_id, team) if team else {}
            now = self.now()
            stored = {i: self._internal_vals[(project_id, column_id, i)]
                      for i, _ in normalized if (project_id, column_id, i) in self._internal_vals}
            locked = {i for i, _ in normalized
                      if (lk := self._cell_locks.get((project_id, column_id, i))) is not None
                      and lk["expires_at"] > now}
            writes, skipped, held = ic.plan_bulk(
                col, normalized, stored, locked, people, allow_inactive=allow_inactive,
                refill_cleared_by=refill_cleared_by)
            for item_id, value, row, _ in writes:
                self._internal_vals[(project_id, column_id, item_id)] = {
                    "value": copy.deepcopy(value), "version": (row["version"] if row else 0) + 1,
                    "updatedAt": now, "updatedBy": by, "updatedByName": by_name}
            if writes:
                self._audit_add(project_id, by, "internal_values_bulk_set", ic.bulk_audit(
                    col, requested=len(normalized), written=len(writes), skipped=len(skipped),
                    locked=len(held), inactive=ic.bulk_inactive(writes, {w[0] for w in writes}),
                    audit_run=audit_run))
                self._ibump(project_id, col.get("itemKind") or "rfi")
                events.append(cl.columns_notify(project_id, col["scope"], col.get("viewId")))
        self._emit(events)
        return {"written": [w[0] for w in writes], "skipped_not_empty": skipped,
                "locked": held}

    def update_autofilled_values(self, project_id, *, column_id, items, by, by_name,
                                 audit_run) -> dict:
        events: list[str] = []
        with self._lock:
            col = self._internal_cols.get(project_id, {}).get(column_id)
            if col is None:
                raise KeyError(column_id)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            planned = ic.autofill_normalize(col, items)
            now = self.now()
            stored = {i: self._internal_vals[(project_id, column_id, i)]
                      for i, _, _ in planned if (project_id, column_id, i) in self._internal_vals}
            locked = {i for i, _, _ in planned
                      if (lk := self._cell_locks.get((project_id, column_id, i))) is not None
                      and lk["expires_at"] > now}
            writes, skipped, held = ic.plan_autofill_updates(planned, stored, locked, by=by)
            written = []
            for item_id, value, version in sorted(writes, key=lambda w: w[0]):
                self._internal_vals[(project_id, column_id, item_id)] = {
                    "value": copy.deepcopy(value), "version": version + 1, "updatedAt": now,
                    "updatedBy": by, "updatedByName": by_name}
                written.append((item_id, version + 1))
            if len(written) > ic.AUTOFILL_CELL_EVENTS_MAX:
                events.append(cl.columns_notify(project_id, col["scope"], col.get("viewId")))
            else:
                events.extend(cl.cell_notify(project_id, column_id, i, v) for i, v in written)
            written = [i for i, _ in written]
            if written:
                self._audit_add(project_id, by, "internal_values_autofill_updated",
                                ic.autofill_update_audit(col, written=written, skipped=skipped,
                                                         locked=held, audit_run=audit_run))
                self._ibump(project_id, col.get("itemKind") or "rfi")
        self._emit(events)
        return {"written": written, "skipped": skipped, "locked": held}

    def internal_cells_meta(self, project_id, column_id, item_ids=None) -> dict[str, dict]:
        items = None if item_ids is None else set(item_ids)
        with self._lock:
            return {i: {"value": copy.deepcopy(v["value"]), "version": v["version"],
                        "updatedBy": v["updatedBy"], "updatedAt": v["updatedAt"]}
                    for (p, c, i), v in self._internal_vals.items()
                    if p == project_id and c == column_id and (items is None or i in items)}

    def dismiss_autofill(self, project_id, *, column_id, item_id, values, by) -> int:
        values = ic.dismiss_values(values)
        with self._lock:
            got = self.__dict__.setdefault("_autofill_dismissed", {})
            n = 0
            for v in values:
                key = (project_id, column_id, item_id, v)
                if key not in got:
                    got[key] = (self.now(), by)
                    n += 1
            return n

    def autofill_dismissed(self, project_id, column_ids, item_ids=None):
        cols, items = set(column_ids), None if item_ids is None else set(item_ids)
        out: dict = {}
        with self._lock:
            for (p, c, i, v) in self.__dict__.get("_autofill_dismissed", {}):
                if p == project_id and c in cols and (items is None or i in items):
                    out.setdefault((c, i), set()).add(v)
        return out

    def rfi_ids_changed_since(self, project_id, since) -> list[str]:
        """In memory: rows written at/after `since` (their `row_updated_at`) or whose row /
        derived version moved since this method last saw them (stamped at that call; Postgres
        compares write times; the pass asks once per run, so the sets agree)."""
        with self._lock:
            seen = self.__dict__.setdefault("_changed_seen", {})
            out = []
            now = self.now()
            for (p, rid), r in self._rfis.items():
                if p != project_id:
                    continue
                version = self._row_version(project_id, rid, r)
                got = seen.get((p, rid))
                if got is None:  # first look: the row's own write time
                    seen[(p, rid)] = got = (version, r.row_updated_at
                                            or datetime.min.replace(tzinfo=UTC))
                elif got[0] != version:
                    seen[(p, rid)] = got = (version, now)
                if got[1] >= since:
                    out.append(rid)
            return sorted(out, key=lambda x: x.encode("utf-8"))

    # ------------------------------------------------------------ cell locks + live (24)

    def add_live_listener(self, cb: Callable[[str], None]) -> None:
        """Test hook (Postgres: LISTEN `cadocmgr_live`): `cb(payload text)` for every live
        event, called after the write that sent it was applied (= delivery at commit)."""
        with self._lock:
            self._live_listeners.append(cb)

    def _emit(self, events: list[str]) -> None:
        if not events:
            return
        with self._lock:
            listeners = list(self._live_listeners)
        for text in events:
            for cb in listeners:
                cb(text)

    def _lock_out(self, row: dict) -> dict:
        out = copy.deepcopy(row)
        out["ttl_ms"] = _ms(row["expires_at"] - self.now())
        return out

    def _live_lock_row(self, key) -> dict | None:
        """The live lock of (pid, column, item) as a row with ttl_ms, else None (a separate
        method so a test can make it race with a release)."""
        row = self._cell_locks.get(key)
        if row is None or row["expires_at"] <= self.now():
            return None
        return self._lock_out(row)

    def _lock_saved(self, key, mine, version, events) -> None:
        """A save by the lock's holder frees the cell (`unlock` saved after the `cell`)."""
        if mine is not None and self._cell_locks.get(key) is mine:
            del self._cell_locks[key]
            events.append(cl.unlock_notify(mine, "saved", version=version))

    def _session_others(self, project_id, session_id, holder_key, key) -> list:
        return [k for k, r in self._cell_locks.items()
                if r["session_id"] == session_id and r["holder_key"] == holder_key
                and k != key]

    def _live_count(self, project_id, holder_key, key, skip, now) -> int:
        return sum(1 for k, r in self._cell_locks.items()
                   if r["holder_key"] == holder_key  # every project (per holder_key)
                   and r["expires_at"] > now and k != key and k not in skip)

    def acquire_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                          holder_name, session_id, view_id, ttl_s, max_hold_s,
                          max_per_user) -> dict:
        key = (project_id, column_id, item_id)
        events: list[str] = []
        with self._lock:
            now = self.now()
            purge = [k for k, r in self._cell_locks.items() if k[0] == project_id
                     and r["expires_at"] < now - timedelta(seconds=cl.LOCK_PURGE_AFTER_SECONDS)]
            others = self._session_others(project_id, session_id, holder_key, key)
            if self._live_count(project_id, holder_key, key, set(others), now) >= max_per_user:
                raise TooManyLocks()
            for _ in range(2):  # a refusal whose holder went in between: one retry
                cur = self._cell_locks.get(key)
                same = (cur is not None and cur["session_id"] == session_id
                        and cur["holder_key"] == holder_key)
                if cur is None or cur["expires_at"] <= now or same:
                    break
                current = self._live_lock_row(key)
                if current is not None:
                    raise CellLocked(current)
            else:
                raise CellLocked(None)
            for k in purge:
                if k != key:
                    self._cell_locks.pop(k, None)
            for k in others:
                gone = self._cell_locks.pop(k, None)
                if gone is not None:
                    events.append(cl.unlock_notify(gone, "released"))
            # a live same-session lock keeps its lease, unless past the max hold (new lease)
            keep = (same and cur["expires_at"] > now
                    and cur["acquired_at"] > now - timedelta(seconds=max_hold_s))
            row = {"project_id": project_id, "column_id": column_id, "item_id": item_id,
                   "lease_id": cur["lease_id"] if keep else lease_id,
                   "holder_key": holder_key, "holder_name": holder_name,
                   "session_id": session_id, "view_id": view_id,
                   "acquired_at": cur["acquired_at"] if keep else now, "renewed_at": now,
                   "expires_at": now + timedelta(seconds=ttl_s)}
            self._cell_locks[key] = row
            out = self._lock_out(row)
            out["max_hold_ms"] = _ms(row["acquired_at"] + timedelta(seconds=max_hold_s) - now)
            events.append(cl.lock_notify(out))
        self._emit(events)
        return out

    def renew_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                        ttl_s, max_hold_s) -> int | None:
        key = (project_id, column_id, item_id)
        with self._lock:
            now = self.now()
            row = self._cell_locks.get(key)
            if (row is None or row["lease_id"] != lease_id or row["holder_key"] != holder_key
                    or row["expires_at"] <= now
                    or row["acquired_at"] <= now - timedelta(seconds=max_hold_s)):
                return None
            row["renewed_at"], row["expires_at"] = now, now + timedelta(seconds=ttl_s)
            out = self._lock_out(row)
        self._emit([cl.lock_notify(out)])
        return out["ttl_ms"]

    def release_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                          reason="released") -> bool:
        key = (project_id, column_id, item_id)
        with self._lock:
            row = self._cell_locks.get(key)
            if row is None or row["lease_id"] != lease_id or row["holder_key"] != holder_key:
                return False
            del self._cell_locks[key]
        self._emit([cl.unlock_notify(row, reason)])
        return True

    def take_over_cell_lock(self, project_id, *, column_id, item_id, by_key, by_name,
                            session_id, view_id, lease_id, ttl_s, max_per_user, audit,
                            may_take_others=True):
        key = (project_id, column_id, item_id)
        events: list[str] = []
        with self._lock:
            now = self.now()
            prev = self._live_lock_row(key)
            if prev is None:
                return None, None
            if prev["holder_key"] != by_key and not may_take_others:
                raise Forbidden()
            others = self._session_others(project_id, session_id, by_key, key)
            if self._live_count(project_id, by_key, key, set(others), now) >= max_per_user:
                raise TooManyLocks()
            for k in others:
                gone = self._cell_locks.pop(k, None)
                if gone is not None:
                    events.append(cl.unlock_notify(gone, "released"))
            del self._cell_locks[key]
            events.append(cl.unlock_notify(prev, "taken_over", by_name=by_name,
                                           by_you=prev["holder_key"] == by_key))
            row = {"project_id": project_id, "column_id": column_id, "item_id": item_id,
                   "lease_id": lease_id, "holder_key": by_key, "holder_name": by_name,
                   "session_id": session_id, "view_id": view_id, "acquired_at": now,
                   "renewed_at": now, "expires_at": now + timedelta(seconds=ttl_s)}
            self._cell_locks[key] = row
            new = self._lock_out(row)
            events.append(cl.lock_notify(new))
            if prev["holder_key"] != by_key:
                self._audit_add(project_id, by_key, "cell_lock_taken_over",
                                {**audit, "from": prev["holder_name"], "to": by_name})
        self._emit(events)
        return prev, new

    def release_session_locks(self, session_id, *, holder_key, grace_s) -> list[dict]:
        with self._lock:
            cutoff = self.now() - timedelta(seconds=grace_s)
            keys = sorted(k for k, r in self._cell_locks.items()
                          if r["session_id"] == session_id and r["holder_key"] == holder_key
                          and r["renewed_at"] < cutoff)
            gone = [self._lock_out(self._cell_locks.pop(k)) for k in keys]
        self._emit([cl.unlock_notify(r, "session_closed") for r in gone])
        return gone

    def list_cell_locks(self, project_id, column_ids) -> list[dict]:
        with self._lock:
            want, now = set(column_ids), self.now()
            return [self._lock_out(r) for k, r in sorted(self._cell_locks.items())
                    if k[0] == project_id and k[1] in want and r["expires_at"] > now]

    def cell_lock_health(self) -> dict:
        with self._lock:
            now = self.now()
            n = sum(1 for r in self._cell_locks.values() if r["expires_at"] > now)
        return {"locksActive": n, "notifyQueueUsage": None}  # no NOTIFY queue here

    def internal_columns_stamp(self, project_id, kind="rfi") -> str:
        check_view_kind(kind)
        with self._lock:
            return str(self._icol_stamp.get((project_id, kind), 0))

    def internal_columns_changed_since(self, project_id, kind, since) -> bool:
        check_view_kind(kind)
        with self._lock:
            return any(c["itemKind"] == kind and c["updatedAt"] >= since
                       for c in self._icol_list(project_id))

    def _item_ignored(self, project_id, kind, item_id) -> bool:
        """`is_ignored` of a stored item of `kind` (an RFI the store lacks: not ignored; a
        submittal cell without its revision row: ignored, as `pg_store._LIVE_NOT_IGNORED`)."""
        if kind == "rfi":
            row = self._rfis.get((project_id, item_id))
            return row is not None and self._ignored(
                row, self._derived.get(project_id, {}).get(item_id, {}))
        if kind == "submittal":
            # a cell is keyed by its table row (row key): joined through the revision row; a
            # key with no revision row (a bare id written before migration 26) is never read
            try:
                sid, rev = submittal_revisions.parse_row_key(item_id)
            except ValueError:
                return True
            rv = self._sub_revs.get((project_id, sid, rev)) if rev is not None else None
            sub = self._subs.get((project_id, sid))
            if rv is None or sub is None:
                return True
            d = self._sub_derived.get((project_id, sid)) or {}
            return submittal_revisions.row_ignored(
                sub["state"], d.get("inaccessible_at") is not None, rv["is_current"])
        return False

    def _live_cell(self, project_id, col, item_id, v, preview) -> dict:
        value, cut = ic.preview_text(col["type"], copy.deepcopy(v["value"]), preview)
        return {"columnId": col["id"], "itemId": item_id, "value": value,
                "version": v["version"], "updatedAt": v["updatedAt"],
                "updatedByName": v["updatedByName"], "trunc": cut}

    def internal_cells(self, project_id, pairs, preview):
        with self._lock:
            cols = self._internal_cols.get(project_id, {})
            out = {}
            for cid, item in pairs:
                v, col = self._internal_vals.get((project_id, cid, item)), cols.get(cid)
                if v is None or col is None or self._item_ignored(project_id, col["itemKind"],
                                                                  item):
                    continue
                out[(cid, item)] = self._live_cell(project_id, col, item, v, preview)
            return out

    def internal_changes_since(self, project_id, column_ids, since, limit, preview):
        with self._lock:
            cols = self._internal_cols.get(project_id, {})
            want = set(column_ids)
            hits = sorted(((v["updatedAt"], cid, item), v)
                          for (p, cid, item), v in self._internal_vals.items()
                          if p == project_id and cid in want and cid in cols
                          and v["updatedAt"] >= since
                          and not self._item_ignored(project_id, cols[cid]["itemKind"], item))
            if len(hits) > limit:
                return None
            return [self._live_cell(project_id, cols[cid], item, v, preview)
                    for (_, cid, item), v in hits]

    def get_internal_value_times(self, project_id, column_ids, rfi_ids):
        with self._lock:
            out = {}
            for cid in column_ids:
                for rid in rfi_ids:
                    v = self._internal_vals.get((project_id, cid, rid))
                    if v is not None and v["value"] is not None:
                        out[(cid, rid)] = v["updatedAt"]
            return out

    def count_internal_values(self, project_id) -> dict[str, int]:
        with self._lock:
            out: dict[str, int] = {}
            for (p, cid, _), v in self._internal_vals.items():
                if p == project_id and v["value"] is not None:
                    out[cid] = out.get(cid, 0) + 1
            return out

    def internal_column_values(self, project_id, col_id) -> list[dict]:
        with self._lock:
            rows = [{"rfiId": rid, "value": copy.deepcopy(v["value"]),
                     "updatedAt": v["updatedAt"], "updatedBy": v["updatedBy"],
                     "updatedByName": v["updatedByName"], "version": v["version"]}
                    for (p, cid, rid), v in self._internal_vals.items()
                    if p == project_id and cid == col_id and v["value"] is not None]
            return sorted(rows, key=lambda r: r["rfiId"])

    # ------------------------------------------------------------ Text -> Person (Task 5b)

    def convert_internal_columns_to_person(self, project_id, col_ids, *, expected_versions,
                                           expected_values_hash, by, by_name) -> dict:
        ids = sorted({str(c) for c in col_ids})
        events: list[str] = []
        with self._lock:
            self._need_project(project_id)
            cols = self._icols(project_id)
            views = self._project_views(project_id)
            views_by_id = {v["id"]: v for v in views}
            for cid in ids:
                if cid not in cols:
                    raise KeyError(cid)
                if cols[cid]["version"] != expected_versions.get(cid):
                    raise StaleInternalColumn(self._icol_out(project_id, cols[cid]))
            columns = sorted(cols.values(), key=lambda c: (c["createdAt"], c["id"]))
            sources = pconv.check_sources(columns, list(col_ids), views_by_id)
            values = [{"columnId": cid, "itemId": rid, "value": copy.deepcopy(v["value"]),
                       "version": v["version"]}
                      for (p, cid, rid), v in self._internal_vals.items()
                      if p == project_id and cid in ids and v["value"] is not None]
            if len(values) > pconv.MAX_VALUES:
                raise pconv.TooManyValues()
            if pconv.values_hash(values) != expected_values_hash:
                raise pconv.StalePreview()
            people = [self._dir_out(d) for (pid, _), d in self._directory.items()
                      if pid == project_id]
            plan = pconv.plan_person_conversion(sources, values, people, views_by_id)
            matched = {i: r["ids"] for i, r in plan["items"].items()
                       if r["result"] == "matched"}
            team = self._team_people(project_id, {p for t in matched.values() for p in t})
            numbers = {}
            for rid in plan["items"]:
                row = self._rfis.get((project_id, rid))
                if row is not None:
                    numbers[rid] = self._frozen(project_id, rid, row).data.get(
                        "customIdentifier")
            now = self.now()
            archived, column, origin = pconv.convert_rows(columns, sources, by=by,
                                                          by_name=by_name, now=now)
            for row in archived:
                cols[row["id"]] = row
                self._audit_add(project_id, by, "internal_column_archived",
                                {"column": row["id"], "name": row["name"], "source": "convert"})
                events.append(cl.columns_notify(project_id, row["scope"], row.get("viewId")))
            cols[column["id"]] = column
            self._audit_add(project_id, by, "internal_column_created",
                            pconv.created_detail(column, origin, sources, views_by_id))
            events.append(cl.columns_notify(project_id, "project", None))
            for item_id in sorted(matched):
                self._internal_vals[(project_id, column["id"], item_id)] = {
                    "value": list(matched[item_id]), "version": 1, "updatedAt": now,
                    "updatedBy": by, "updatedByName": by_name}
            for action, detail in pconv.value_audits(column, matched, numbers, team):
                self._audit_add(project_id, by, action, detail)
            all_cols = pconv.columns_after(columns, archived, column)
            updated = []
            for cur, new_cols in pconv.views_to_update(views, sources, column):
                row = plan_view_update(views, cur, {"columns": new_cols}, by, now)
                row, _ = ic.plan_view_columns(row, all_cols)
                self._views[project_id][row["id"]] = row
                self._audit_view(project_id, by, "view_updated", row["id"], cur, row)
                events.append(cl.view_notify(project_id, row["id"]))
                updated.append(row["id"])
            self._audit_add(project_id, by, "internal_column_converted",
                            pconv.summary_audit(plan, sources, views_by_id, column, numbers))
            self._ibump(project_id, "rfi")
            self._icbump(project_id, "rfi")
            if updated:
                self._moved()  # views are a view input (Postgres: their xmin)
            out = {"column": self._icol_out(project_id, column),
                   "sources": [self._icol_out(project_id, c) for c in archived],
                   "plan": copy.deepcopy(plan), "numbers": numbers, "views": updated}
        self._emit(events)
        return out

    def internal_columns_converted(self, project_id) -> dict[str, list[dict]]:
        with self._lock:
            return pconv.converted_map(a["detail"] for a in self._audit
                                       if a["project_id"] == project_id
                                       and a["action"] == "internal_column_converted")

    def add_internal_columns(self, project_id, definitions, *, view_id, expected_version,
                             draft_columns, by, by_name):
        with self._lock:
            self._need_project(project_id)
            view = self._views.get(project_id, {}).get(view_id)
            if view is None:
                raise ValueError("view_missing")
            if view["visibility"] != "shared":
                raise ValueError("view_not_shared")
            if view["version"] != expected_version:
                raise StaleView(copy.deepcopy(view))
            existing = self._icol_list(project_id)
            now = self.now()
            planned, skipped = ic.plan_added_columns(definitions, view, existing, by=by,
                                                     by_name=by_name, now=now)
            if not planned:
                return [], skipped, copy.deepcopy(view)
            new_cols = [c for c, _ in planned]
            cur, row = self._ic_list_on_view(project_id, view_id, expected_version,
                                             draft_columns, new_cols, [*existing, *new_cols],
                                             by, now)
            for col, origin in planned:
                self._icols(project_id)[col["id"]] = col
                self._audit_add(project_id, by, "internal_column_created",
                                ic.created_audit(col, origin))
            self._ibump(project_id, *(c.get("itemKind") or "rfi" for c in new_cols))
            self._icbump(project_id, *(c.get("itemKind") or "rfi" for c in new_cols))
            events = [cl.columns_notify(project_id, "view", view_id)]
            updated = self._ic_write_view(project_id, by, cur, row, events)
            out = [self._icol_out(project_id, c) for c in new_cols], skipped, updated
        self._emit(events)
        return out

    # ------------------------------------------------------------ highlight rules

    def _kind_rules(self, project_id, kind) -> dict[str, dict]:
        """Caller holds _lock. The rules of (project, kind), id -> row; checks both."""
        check_item_kind(kind)
        self._need_project(project_id)
        return self._rules.setdefault((project_id, kind), {})

    def _current_rule(self, rules, rule_id, expected_version) -> dict:
        cur = rules.get(rule_id)
        if cur is None:
            raise KeyError(rule_id)
        if cur["version"] != expected_version:
            raise StaleRule(copy.deepcopy(cur))
        return cur

    def list_highlight_rules(self, project_id, kind) -> list[dict]:
        with self._lock:
            return copy.deepcopy(sort_rules(list(self._kind_rules(project_id, kind).values())))

    def create_highlight_rule(self, project_id, kind, *, name, color, condition,
                              enabled=True, by, rule_id=None) -> dict:
        with self._lock:
            rules = self._kind_rules(project_id, kind)
            row = plan_new_rule(list(rules.values()), kind, name=name, color=color,
                                condition=copy.deepcopy(condition), enabled=enabled, by=by,
                                now=self.now(), rule_id=rule_id)
            rules[row["id"]] = row
            self._audit_add(project_id, by, "highlight_rule_created",
                            rule_audit_detail(kind, None, row))
            return copy.deepcopy(row)

    def update_highlight_rule(self, project_id, kind, rule_id, *, expected_version, by,
                              name=UNSET, color=UNSET, condition=UNSET,
                              enabled=UNSET) -> dict:
        changes = {k: v for k, v in (("name", name), ("color", color),
                                     ("condition", condition), ("enabled", enabled))
                   if v is not UNSET}
        with self._lock:
            rules = self._kind_rules(project_id, kind)
            check_rule_changes(changes)
            cur = self._current_rule(rules, rule_id, expected_version)
            row, action = plan_rule_update(list(rules.values()), cur,
                                           copy.deepcopy(changes), by, self.now())
            if action is None:  # nothing changed
                return copy.deepcopy(cur)
            rules[rule_id] = row
            self._audit_add(project_id, by, action, rule_audit_detail(kind, cur, row))
            return copy.deepcopy(row)

    def delete_highlight_rule(self, project_id, kind, rule_id, *, expected_version,
                              by) -> None:
        with self._lock:
            rules = self._kind_rules(project_id, kind)
            cur = self._current_rule(rules, rule_id, expected_version)
            del rules[rule_id]
            for position, r in enumerate(sort_rules(list(rules.values()))):
                r["position"] = position
            self._audit_add(project_id, by, "highlight_rule_deleted",
                            rule_audit_detail(kind, cur, None))

    def reorder_highlight_rules(self, project_id, kind, ids, *, by) -> list[dict]:
        with self._lock:
            rules = self._kind_rules(project_id, kind)
            before = plan_rules_reorder(copy.deepcopy(list(rules.values())), ids)
            if before == list(ids):  # same order: nothing written
                return copy.deepcopy(sort_rules(list(rules.values())))
            for position, rule_id in enumerate(ids):
                rules[rule_id]["position"] = position
            self._audit_add(project_id, by, "highlight_rule_reordered",
                            {"kind": kind, "before": before, "after": list(ids)})
            return copy.deepcopy(sort_rules(list(rules.values())))

    def replace_highlight_rules(self, project_id, kind, rules, *, by, expect_empty=False) -> int:
        with self._lock:
            stored = self._kind_rules(project_id, kind)
            rows = plan_replace_rules(kind, copy.deepcopy(rules), by, self.now())
            before = sort_rules(list(stored.values()))
            if expect_empty and before:
                raise RulesChanged(copy.deepcopy(before))
            self._rules[(project_id, kind)] = {r["id"]: r for r in rows}
            self._audit_add(project_id, by, "highlight_rules_migrated",
                            {"kind": kind, "before": [rule_audit(r) for r in before],
                             "after": [rule_audit(r) for r in rows]})
            return len(rows)

    def set_highlight_source(self, project_id, source, *, by) -> dict:
        check_highlight_source(source)
        with self._lock:
            self._need_project(project_id)
            p = self._projects[project_id]
            before = p["highlight_source"]
            p["highlight_source"], p["updated_at"], p["updated_by"] = source, self.now(), by
            if before != source:
                self._audit_add(project_id, by, "highlight_source_set",
                                {"from": before, "to": source})
            return copy.deepcopy(p)

    # ------------------------------------------------------------ rfis

    def _upsert(self, project_id, rows: Iterable[dict], detail: bool, scope, involved) -> int:
        from backend import nya_parties

        rows = list(rows)
        answer_set = self._answer_set(project_id) if rows else None
        user = self._candidate_user(project_id)
        now = self.now()
        derived = self._derived.setdefault(project_id, {})
        written = 0
        for rfi in rows:
            rid = rfi["id"]
            key = (project_id, rid)
            old = self._rfis.get(key)
            if detail:
                data = copy.deepcopy(rfi)
            else:
                data = {**(copy.deepcopy(old.data) if old else {}), **copy.deepcopy(rfi)}
            cols = extract_columns(data)
            sc = bool(scope(data)) if scope is not None else fallback_in_scope(data, user)
            inv = bool(involved(data)) if involved is not None else fallback_involved(data, user)
            stored = derived.get(rid) or {}
            orr = None if old is None else reopen_stamp(
                old.columns["status"], cols["status"], old.row_updated_at,
                stored.get("open_round_at"))
            # a current round only the sync saw (a reopen in this write, or a stored latest
            # round 'sync') counts as not answered until the log confirms it (as Postgres)
            unconfirmed = old is not None and (
                (old.row_updated_at is not None
                 and rfi_rounds.is_reopen(old.columns["status"], cols["status"]))
                or rfi_rounds.current_unconfirmed(_read_rounds(stored)))
            grp = view_group(cols["status"], inv, inv and answered_as_reviewer(
                data, nya_parties.answerers(answer_set, user),
                None if unconfirmed else round_start(
                    None if old is None else stored.get("received_v2"), orr)))
            if old is None:
                became = now if (sc if scope is None else enters_with_nya(
                    grp, is_new=True, prev_group=None, prev_deleted=False)) else None
                self._rfis[key] = _Row(data, cols, now, became, detail, None, sc, now)
                self._write_involvement(derived, rid, inv, grp, user, now, stale=False,
                                        open_round_at=None)
                written += 1
                continue
            was = old.deleted_at is None and old.in_scope
            changed = (old.data != data or old.deleted_at is not None
                       or (detail and not old.has_detail)
                       or (derived.get(rid) or {}).get("view_group") is None)
            if not changed:
                if detail and rid in derived and derived[rid].get("detail_stale"):
                    derived[rid]["detail_stale"] = False
                    self._moved(rows=True)
                continue
            prev = derived.get(rid) or {}
            was_deleted = old.deleted_at is not None
            prev_status, prev_written = old.columns["status"], old.row_updated_at
            stale = detail_stale_after(
                detail=detail, is_new=False, prev_status=old.columns["status"],
                new_status=cols["status"], prev_stale=bool(prev.get("detail_stale")))
            old.data, old.columns, old.deleted_at, old.in_scope = data, cols, None, sc
            old.has_detail = True if detail else old.has_detail
            old.row_updated_at = now
            if scope is None:
                if sc and not was:
                    old.became_candidate_at = now
            elif enters_with_nya(grp, is_new=False, prev_group=prev.get("view_group"),
                                 prev_deleted=was_deleted):
                old.became_candidate_at = now
            self._write_involvement(derived, rid, inv, grp, user, now, stale=stale,
                                    open_round_at=orr)
            if rfi_rounds.is_reopen(prev_status, cols["status"]) and prev_written is not None:
                # review rounds (migration 30): the reopen starts a round at the row's
                # previous write (`rfi_rounds.observe_reopen`), new rows only
                e = self._derived_row(derived, rid)
                have = list(e.get("rounds") or ())
                after = rfi_rounds.observe_reopen(have, prev_written, now)
                if len(after) > len(have):
                    e["rounds"] = tuple(after)
            written += 1
        if written:
            self._moved(rows=True)  # unchanged rows write nothing (Postgres: IS DISTINCT FROM)
        return written

    # ------------------------------------------------------------ review rounds (migration 30)

    def upsert_rfi_rounds(self, project_id, rounds) -> int:
        plans = {str(rid): list(v) for rid, v in (rounds or {}).items() if v}
        rfi_rounds.check_plans(plans)
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            now = self.now()
            written = 0
            for rid, planned in sorted(plans.items()):
                e = self._derived_row(d, rid)
                have = {r.round_no: r for r in e.get("rounds") or ()}
                mine = 0
                for r in planned:
                    old = have.get(r.round_no)
                    if old is None:
                        have[r.round_no] = dc_replace(r, first_seen_at=r.first_seen_at or now)
                    elif not old.same_values(r):
                        have[r.round_no] = dc_replace(r, first_seen_at=old.first_seen_at)
                    else:
                        continue
                    mine += 1
                if mine:
                    e["rounds"] = tuple(have[n] for n in sorted(have))
                    written += mine
            if written:
                self._moved(rows=True)
            return written

    def rfi_round_inputs(self, project_id, ids) -> dict[str, dict]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = {}
            for rid in sorted({str(i) for i in ids}):
                r = self._rfis.get((project_id, rid))
                if r is None:
                    continue
                e = d.get(rid) or {}
                log = copy.deepcopy(e.get("acts")) if e.get("acts") is not None else None
                out[rid] = {"data": copy.deepcopy(r.data), "log": log,
                            "logCurrent": log_is_current(log),
                            "receivedAt": e.get("received_v2"),
                            "nyaFirstSeenAt": e.get("nya_first_seen_at"),
                            "firstSeenAt": r.first_seen_at,
                            "rounds": _read_rounds(e)}
            return out

    def rfi_round_ids(self, project_id, since=None, *, pending=False) -> list[str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = [rid for rid, e in d.items() if e.get("rounds")
                   and (project_id, rid) in self._rfis
                   and (not pending
                        or any(x.start_source == "sync" for x in e["rounds"])
                        or all(x.nya_first_seen_at is None for x in e["rounds"]))
                   and (since is None or (self._rfis[(project_id, rid)].row_updated_at
                                          or datetime.min.replace(tzinfo=UTC)) >= since)]
            return sorted(out, key=lambda x: x.encode("utf-8"))

    def rfi_rounds_health(self, project_id) -> dict:
        with self._lock:
            d = self._derived.get(project_id, {})
            n = 0
            for (p, rid), r in self._rfis.items():
                e = d.get(rid) or {}
                if (p != project_id or r.deleted_at is not None
                        or e.get("nya_first_seen_at") is None or self._ignored(r, e)):
                    continue
                n += (e.get("view_group") == 1
                      and rfi_rounds.current_unconfirmed(_read_rounds(e)))
            return {"unsplit": n}

    def unconfirmed_round_ids(self, project_id) -> list[str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = [rid for (p, rid), r in self._rfis.items()
                   if p == project_id and r.deleted_at is None
                   and rfi_rounds.current_unconfirmed(_read_rounds(d.get(rid) or {}))]
            return sorted(out, key=lambda x: x.encode("utf-8"))

    def write_rounds_and_regroup(self, project_id, rounds, ids, *,
                                 involved=None) -> tuple[int, int]:
        plans = {str(rid): list(v) for rid, v in (rounds or {}).items() if v}
        rfi_rounds.check_plans(plans)
        with self._lock:  # one transaction: a failure leaves nothing written (Postgres alike)
            d = self._derived.setdefault(project_id, {})
            keys = set(plans) | {str(i) for i in ids or ()}
            saved = {k: copy.deepcopy(d[k]) for k in keys if k in d}
            became = {k: self._rfis[(project_id, k)].became_candidate_at for k in keys
                      if (project_id, k) in self._rfis}
            try:
                wrote = self.upsert_rfi_rounds(project_id, plans) if plans else 0
                regrouped = self.regroup_after_rounds(project_id, ids, involved=involved)
            except BaseException:
                for k in keys:
                    if k in saved:
                        d[k] = saved[k]
                    else:
                        d.pop(k, None)
                for k, at in became.items():
                    self._rfis[(project_id, k)].became_candidate_at = at
                raise
            return wrote, regrouped

    def regroup_after_rounds(self, project_id, ids, *, involved=None) -> int:
        from backend import nya_parties

        ids = sorted({str(i) for i in ids or () if i and rfi_rounds.SEP not in str(i)})
        if not ids:
            return 0
        answer_set = self._answer_set(project_id)  # as Postgres: before the transaction
        with self._lock:
            d = self._derived.get(project_id, {})
            user = self._identity_user(project_id)
            answerers = nya_parties.answerers(answer_set, user)
            written = 0
            for rid in ids:
                r = self._rfis.get((project_id, rid))
                e = d.get(rid)
                if r is None or r.deleted_at is not None or not e or e.get("view_group") is None:
                    continue
                got = rfi_rounds.regroup_plan(
                    _read_rounds(e), copy.deepcopy(r.data), r.columns["status"],
                    e.get("received_v2"), e.get("open_round_at"), involved=involved,
                    user_id=user, answerers=answerers)
                if got is None or got == (e.get("view_group"), e.get("open_round_at")):
                    continue
                if enters_with_nya(got[0], is_new=False, prev_group=e.get("view_group"),
                                   prev_deleted=False):
                    r.became_candidate_at = self.now()  # as the upsert (Postgres alike)
                e["view_group"], e["open_round_at"] = got
                written += 1
            if written:
                self._moved(rows=True)
            return written

    def _write_involvement(self, derived, rid, inv, grp, user, now, *, stale,
                           observed=True, open_round_at=...) -> None:
        """The current-data half of a written row (sticky mark, group, detail_stale,
        open_round_at; `stale` None = unchanged, `open_round_at` ... = unchanged)."""
        e = self._derived_row(derived, rid)
        if open_round_at is not ...:
            e["open_round_at"] = open_round_at
        if inv:
            if observed:
                e["nya_observed_at"] = e.get("nya_observed_at") or now
            e["nya_first_seen_at"] = e.get("nya_first_seen_at") or now
            e["nya_seen_source"] = e.get("nya_seen_source") or "current"
            e["nya_seen_account"] = e.get("nya_seen_account") or user
            e["nya_last_seen_at"] = now
        e["view_group"] = grp
        if stale is not None:
            e["detail_stale"] = stale
        else:
            e.setdefault("detail_stale", False)

    def upsert_search_rows(self, project_id, rows, *, scope=None, involved=None) -> int:
        with self._lock:
            return self._upsert(project_id, rows, detail=False, scope=scope, involved=involved)

    def upsert_detail_rows(self, project_id, rows, *, scope=None, involved=None) -> int:
        with self._lock:
            return self._upsert(project_id, rows, detail=True, scope=scope, involved=involved)

    def _backfill_in_scope(self) -> None:
        """Migration 9's backfill `UPDATE` (db._BACKFILL_IN_SCOPE): rows open and assigned to
        their project's identity user become in scope (nothing is set out of scope)."""
        with self._lock:
            for (pid, _), r in self._rfis.items():
                if fallback_in_scope(r.data, self._identity_user(pid)):
                    r.in_scope = True

    def _frozen(self, project_id, rfi_id, row: _Row) -> StoredRfi:
        return row.frozen(self._derived.get(project_id, {}).get(rfi_id))

    def _migrate_12(self) -> None:
        """Migration 12's data steps (db._PIN_LEGACY_RECEIVED, db._BACKFILL_CLOSED_RFIS):
        pin the old received rule where none is stored, then mark and group every stored RFI
        exactly under it (history half from `received_at_v2`, current half = assigned to the
        project's identity user, any status)."""
        from backend.conditions.history import LEGACY_RECEIVED

        with self._lock:
            for pid in sorted(self._projects):
                if (pid, "received:rfi") not in self._config:
                    self._config[(pid, "received:rfi")] = {
                        "version": 1, "value": copy.deepcopy(LEGACY_RECEIVED)}
                    self._audit_add(pid, "migration-12", SETTINGS_AUDIT_ACTIONS["received:rfi"],
                                    {"before": None, "after": LEGACY_RECEIVED})
            now = self.now()
            for (pid, rid), r in self._rfis.items():
                e = self._derived_row(self._derived.setdefault(pid, {}), rid)
                if e.get("received_v2") is not None and e.get("nya_first_seen_at") is None:
                    e["nya_first_seen_at"] = e["nya_last_seen_at"] = e["received_v2"]
                    e["nya_seen_source"] = "history"
                user = self._identity_user(pid)
                inv = fallback_involved(r.data, user)
                self._write_involvement(self._derived[pid], rid, inv,
                                        view_group(r.columns["status"], inv), user, now,
                                        stale=None, observed=False)
                if e.get("nya_first_seen_at") is not None and e.get("nya_seen_account") is None:
                    e["nya_seen_account"] = user

    def _live(self, project_id):
        return [(rid, r) for (p, rid), r in sorted(self._rfis.items())
                if p == project_id and r.deleted_at is None]

    def scope_ids(self, project_id) -> set[str]:
        with self._lock:
            return {rid for rid, r in self._live(project_id) if r.in_scope}

    def scope_rows(self, project_id) -> list[StoredRfi]:
        with self._lock:
            return [self._frozen(project_id, rid, r) for rid, r in self._live(project_id)
                    if r.in_scope]

    def _marked_live(self, project_id, groups=tuple(VIEW_GROUPS.values())):
        """(rid, row, derived entry) of live, in-scope, NYA-marked rows whose `view_group` is
        in `groups`, id order. Walks the derived entries (the group / mark test first), so a
        group read costs like the store's indexed query, not a scan of every row."""
        out = []
        for rid, e in self._derived.get(project_id, {}).items():
            if e.get("nya_first_seen_at") is None or e.get("view_group") not in groups:
                continue
            r = self._rfis.get((project_id, rid))
            if (r is not None and r.deleted_at is None and r.in_scope
                    and not self._ignored(r, e)):
                out.append((rid, r, e))
        out.sort(key=lambda t: t[0])
        return out

    @staticmethod
    def _ignored(row: _Row, e: dict) -> bool:
        return is_ignored(row.columns.get("status"), e.get("inaccessible_at"))

    def view_rows(self, project_id, group) -> list[StoredRfi]:
        with self._lock:
            groups = tuple(VIEW_GROUPS.values()) if group is None else (group,)
            return [self._frozen(project_id, rid, r)
                    for rid, r, _ in self._marked_live(project_id, groups)]

    def view_group_counts(self, project_id) -> dict[int, int]:
        with self._lock:
            out = dict.fromkeys(VIEW_GROUPS.values(), 0)
            for _, _, e in self._marked_live(project_id):
                if e.get("view_group") in out:
                    out[e["view_group"]] += 1
            return out

    def view_health(self, project_id) -> dict:
        with self._lock:
            d = self._derived.get(project_id, {})
            unread = inaccessible = waiting = gone = ungrouped = 0
            for (p, rid), r in self._rfis.items():
                if p != project_id:
                    continue
                e = d.get(rid, {})
                marked = e.get("nya_first_seen_at") is not None
                if r.deleted_at is None and e.get("inaccessible_at") is not None:
                    inaccessible += 1
                if self._ignored(r, e):
                    continue
                if r.deleted_at is not None:
                    gone += marked
                    continue
                unread += not e.get("log_current", False)
                waiting += (marked and e.get("view_group") == GROUP_CLOSED
                            and (bool(e.get("detail_stale")) or not r.has_detail))
                ungrouped += e.get("view_group") is None
            return {"history_unread": unread, "history_inaccessible": inaccessible,
                    "gone_from_acc": gone, "detail_waiting": waiting, "ungrouped": ungrouped}

    def history_unread_ids(self, project_id, inaccessible=False) -> list[str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = []
            for (p, rid), r in self._rfis.items():
                if (p != project_id or r.deleted_at is not None
                        or r.columns.get("status") in IGNORED_STATUSES):
                    continue
                e = d.get(rid, {})
                hidden = e.get("inaccessible_at") is not None
                unread = not e.get("log_current", False)
                if ((inaccessible is None and (hidden or unread))
                        or (inaccessible is True and hidden)
                        or (inaccessible is False and unread and not hidden)):
                    out.append(rid)
            tried = self._attempts.get(project_id, {})
            return sorted(out, key=lambda i: (i in tried, tried.get(i), i.encode()))

    def set_history_attempted(self, project_id, ids) -> None:
        with self._lock:
            tried = self._attempts.setdefault(project_id, {})
            for rid in {str(i) for i in ids}:
                tried[rid] = self.now()

    def history_attempted(self, project_id, ids) -> dict:
        with self._lock:
            tried = self._attempts.get(project_id, {})
            return {rid: tried[rid] for rid in {str(i) for i in ids} if rid in tried}

    def set_history_inaccessible(self, project_id, ids) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            for rid in {str(i) for i in ids}:
                e = self._derived_row(d, rid)
                if e.get("inaccessible_at") is None:
                    e["inaccessible_at"] = self.now()
                    self._row_generation += 1  # only a new mark is a view input change

    def rfi_marks(self, project_id) -> list[dict]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = []
            for (p, rid), r in sorted(self._rfis.items()):
                if p != project_id:
                    continue
                e = d.get(rid, {})
                out.append({"id": rid, "number": str(r.data.get("customIdentifier") or ""),
                            "deleted": r.deleted_at is not None,
                            "marked": e.get("nya_first_seen_at") is not None,
                            "inScope": bool(r.in_scope), "viewGroup": e.get("view_group"),
                            "ignored": self._ignored(r, e)})
            return out

    def detail_due(self, project_id, limit) -> list[str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            stale, unread = [], []
            for rid, r in self._live(project_id):
                e = d.get(rid, {})
                at = r.columns["acc_updated_at"]
                key = (at is not None, at or datetime.min.replace(tzinfo=UTC), rid)
                if e.get("detail_stale"):
                    stale.append(key)
                elif (e.get("nya_first_seen_at") is not None
                      and e.get("view_group") == GROUP_CLOSED and not r.has_detail):
                    unread.append(key)
            return [k[2] for k in sorted(stale) + sorted(unread)][:max(int(limit), 0)]

    def nonterminal_without_detail(self, project_id) -> list[str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            return [rid for rid, r in self._live(project_id)
                    if r.in_scope and not is_terminal(r.columns["status"])
                    and not r.has_detail
                    and d.get(rid, {}).get("nya_first_seen_at") is not None]

    def rescope(self, project_id, scope, scope_hash) -> int:
        with self._lock:
            self._need_project(project_id)
            changed = 0
            for (p, _), r in self._rfis.items():
                if p != project_id:
                    continue
                sc = bool(scope(copy.deepcopy(r.data)))
                if sc != r.in_scope:
                    r.in_scope = sc  # became_candidate_at kept: a scope edit is never "new"
                    changed += 1
            self._projects[project_id]["scope_hash"] = scope_hash
            return changed

    def refresh_involvement(self, project_id, involved, involvement_hash) -> dict:
        from backend import nya_parties

        answer_set = self._answer_set(project_id)  # as Postgres: before the transaction
        with self._lock:
            self._need_project(project_id)
            user = self._identity_user(project_id)
            now = self.now()
            derived = self._derived.setdefault(project_id, {})
            marked = regrouped = 0
            for (p, rid), r in sorted(self._rfis.items()):
                if p != project_id:
                    continue
                inv = bool(involved(copy.deepcopy(r.data)))
                e = self._derived_row(derived, rid)
                orr = e.get("open_round_at")
                if orr is None and r.columns["status"] in OPEN_STATUSES:
                    orr = last_open_round_at(e.get("acts"))  # #53: as Postgres
                # a current round only the sync saw: not answered until the log confirms it
                grp = view_group(r.columns["status"], inv, inv and answered_as_reviewer(
                    r.data, nya_parties.answerers(answer_set, user),
                    None if rfi_rounds.current_unconfirmed(_read_rounds(e))
                    else round_start(e.get("received_v2"), orr)))
                if inv and e.get("nya_first_seen_at") is None:
                    marked += 1
                if e.get("view_group") != grp:
                    regrouped += 1
                self._write_involvement(derived, rid, inv, grp, user, now, stale=None,
                                        observed=False, open_round_at=orr)
            self._projects[project_id]["involvement_hash"] = involvement_hash
            return {"marked": marked, "regrouped": regrouped}

    # ------------------------------------------------------------ condition-builder settings

    def set_conditions_mode(self, project_id, mode, by) -> dict:
        check_conditions_mode(mode)
        with self._lock:
            self._need_project(project_id)
            p = self._projects[project_id]
            before, p["conditions_mode"] = p["conditions_mode"], mode
            self._audit_add(project_id, by, "conditions_mode_set",
                            {"before": before, "after": mode})
            return copy.deepcopy(p)

    def _settings_doc(self, project_id, key) -> dict:
        if key == SUBMITTAL_SCOPE_KEY:  # item_kind_state, never the projects row
            row = self._kind_state.get((project_id, "submittal"))
            return ({"version": row["scope_version"], "value": copy.deepcopy(row["scope"])}
                    if row else {"version": 0, "value": None})
        if key == "scope":
            self._need_project(project_id)
            p = self._projects[project_id]
            return {"version": p["scope_version"], "value": copy.deepcopy(p["scope"])}
        stored = self._config.get((project_id, key))
        return copy.deepcopy(stored) if stored else {"version": 0, "value": None}

    def get_settings_doc(self, project_id, key) -> dict:
        check_settings_key(key)
        with self._lock:
            return self._settings_doc(project_id, key)

    def put_settings_doc(self, project_id, key, value, expected_version, by) -> int:
        return self._put_settings_docs(project_id, [(key, value, expected_version)], by)[0]

    def put_settings_docs(self, project_id, writes, by, *, audit=AUDIT_PER_KEY) -> list[int]:
        return self._put_settings_docs(project_id, writes, by, audit=audit)

    def _put_settings_docs(self, project_id, writes, by, *, audit=AUDIT_PER_KEY) -> list[int]:
        for key, value, _ in writes:
            check_settings_key(key)
            if key in SETTINGS_REQUIRED and value is None:
                raise ValueError("scope cannot be empty")
        with self._lock:
            self._need_project(project_id)
            for key, _, expected_version in writes:  # all checked before any write
                cur = self._settings_doc(project_id, key)
                if cur["version"] != expected_version:
                    raise StaleSettings(cur["version"], cur["value"])
            out = []
            for key, value, _ in writes:
                cur = self._settings_doc(project_id, key)
                version = cur["version"] + 1
                if key == "scope":
                    p = self._projects[project_id]
                    p["scope"], p["scope_version"] = copy.deepcopy(value), version
                elif key == SUBMITTAL_SCOPE_KEY:
                    self._put_kind_state(project_id, "submittal",
                                         {"scope": value, "scope_version": version}, by)
                else:
                    self._config[(project_id, key)] = {"version": version,
                                                       "value": copy.deepcopy(value)}
                if audit is AUDIT_PER_KEY:
                    self._audit_add(project_id, by, SETTINGS_AUDIT_ACTIONS[key],
                                    {"before": cur["value"], "after": value})
                out.append(version)
            if audit is not AUDIT_PER_KEY and audit is not None:
                self._audit_add(project_id, by, audit[0], copy.deepcopy(audit[1]))
            return out

    def open_without_detail(self, project_id) -> list[str]:
        with self._lock:
            return [rid for rid, r in self._live(project_id)
                    if r.columns["status"] in OPEN_STATUSES and not r.has_detail]

    def candidate_ids(self, project_id, user_id) -> set[str]:
        with self._lock:
            return {rid for rid, r in self._live(project_id)
                    if is_candidate(r.columns, False, user_id)}

    def open_candidates(self, project_id, user_id) -> list[StoredRfi]:
        with self._lock:
            return [self._frozen(project_id, rid, r) for rid, r in self._live(project_id)
                    if is_candidate(r.columns, False, user_id)]

    def get_rfi(self, project_id, rfi_id) -> StoredRfi | None:
        with self._lock:
            r = self._rfis.get((project_id, rfi_id))
            return self._frozen(project_id, rfi_id, r) if r else None

    def find_rfis_by_number(self, project_id, text, limit=FIND_LIMIT):
        with self._lock:
            rows = [(r.columns["custom_identifier"], self._frozen(project_id, rid, r))
                    for rid, r in self._live(project_id) if r.columns["custom_identifier"]]
        return rank_number_matches(rows, text, limit)

    def get_rfis(self, project_id, ids) -> dict[str, StoredRfi]:
        with self._lock:
            return {str(i): self._frozen(project_id, str(i), r) for i in set(ids)
                    if (r := self._rfis.get((project_id, str(i)))) is not None}

    def all_ids(self, project_id) -> set[str]:
        with self._lock:
            return {rid for rid, _ in self._live(project_id)}

    def list_live_statuses(self, project_id) -> set[str]:
        with self._lock:
            return {r.columns["status"] for _, r in self._live(project_id)}

    def mark_deleted(self, project_id, ids) -> int:
        with self._lock:
            n = 0
            for rid in ids:
                r = self._rfis.get((project_id, rid))
                if r and r.deleted_at is None:
                    r.deleted_at = r.row_updated_at = self.now()
                    n += 1
            return n

    # ------------------------------------------------------------ sync state

    @staticmethod
    def _check_kind(kind):
        if kind not in SYNC_KINDS:
            raise ValueError(f"invalid sync kind {kind!r}")

    def _sync_rows(self, item_kind) -> dict:
        """The kind's sync-state rows (`sync_state` / `submittal_sync_state`)."""
        check_sync_item_kind(item_kind)
        return self._sync if item_kind == "rfi" else self._sub_sync

    @staticmethod
    def _new_sync_row(item_kind) -> dict:
        row = {"last_started_at": None, "last_finished_at": None, "last_success_at": None,
               "heartbeat_at": None, "watermark": None, "status": None, "counts": {},
               "warnings": [], "error": None}
        if item_kind != "rfi":
            row.update({c: None for c in SUBMITTAL_SYNC_EXTRA_COLS})
        return row

    def get_sync_state(self, project_id, kind, *, item_kind="rfi") -> dict | None:
        self._check_kind(kind)
        rows = self._sync_rows(item_kind)
        with self._lock:
            st = rows.get((project_id, kind))
            return copy.deepcopy(st) if st else None

    def start_sync(self, project_id, kind, *, item_kind="rfi") -> None:
        self._check_kind(kind)
        rows = self._sync_rows(item_kind)
        with self._lock:
            now = self.now()
            st = rows.get((project_id, kind))
            if st is None:
                st = self._new_sync_row(item_kind)
                rows[(project_id, kind)] = st
            elif st["status"] == "running":
                # previous run never finished: record it, and keep the error visible
                st.update(status="error", error="interrupted", last_finished_at=now)
            st.update(last_started_at=now, heartbeat_at=now, status="running",
                      counts={}, warnings=[])

    def heartbeat(self, project_id, kind, *, item_kind="rfi") -> None:
        self._check_kind(kind)
        rows = self._sync_rows(item_kind)
        with self._lock:
            st = rows.get((project_id, kind))
            if st is not None:
                st["heartbeat_at"] = self.now()

    def finish_sync(self, project_id, kind, status, counts, warnings, error, watermark, *,
                    item_kind="rfi") -> None:
        self._check_kind(kind)
        rows = self._sync_rows(item_kind)
        with self._lock:
            now = self.now()
            if item_kind == "rfi":
                st = rows.setdefault((project_id, kind), {
                    "last_started_at": None, "last_success_at": None, "heartbeat_at": None,
                    "watermark": None})
            else:
                st = rows.setdefault((project_id, kind), self._new_sync_row(item_kind))
            st.update(last_finished_at=now, status=status, counts=copy.deepcopy(counts or {}),
                      warnings=list(warnings or []), error=error)
            if watermark is not None:
                st["watermark"] = watermark
            if status in ("ok", "warning"):
                st["last_success_at"] = now

    def set_submittal_detail_state(self, project_id, *, detail_complete_at=UNSET,
                                   uncapped_detail_on=UNSET) -> None:
        with self._lock:
            st = self._sub_sync.setdefault((project_id, "full"),
                                           self._new_sync_row("submittal"))
            if detail_complete_at is not UNSET:
                st["detail_complete_at"] = detail_complete_at
            if uncapped_detail_on is not UNSET:
                st["uncapped_detail_on"] = uncapped_detail_on

    def sync_health(self, project_id, *, item_kind="rfi") -> dict:
        rows = self._sync_rows(item_kind)
        with self._lock:
            now = self.now()
            inc = rows.get((project_id, "incremental")) or {}
            full = rows.get((project_id, "full")) or {}
            running = any(
                st.get("status") == "running" and st.get("heartbeat_at")
                and now - st["heartbeat_at"] <= timedelta(seconds=RUNNING_HEARTBEAT_SECONDS)
                for st in (inc, full))
            inc_ok, full_ok = inc.get("last_success_at"), full.get("last_success_at")
            stale = (incremental_stale(now, inc_ok)
                     or full_ok is None or now - full_ok > timedelta(seconds=STALE_FULL_SECONDS))
            errs = [st for st in (inc, full) if st.get("error")]
            errs.sort(key=lambda st: st.get("last_finished_at") or st.get("last_started_at")
                      or datetime.min.replace(tzinfo=UTC))
            out = {
                "running": bool(running),
                "lastIncrementalSuccessAt": inc_ok.isoformat() if inc_ok else None,
                "lastFullSuccessAt": full_ok.isoformat() if full_ok else None,
                "lastError": errs[-1]["error"] if errs else None,
                "stale": bool(stale),
            }
            if item_kind != "rfi":
                done = full.get("detail_complete_at")
                out["detailCompleteAt"] = done.isoformat() if done else None
            return out

    # ------------------------------------------------------------ sync run history

    def begin_sync_run(self, project_id, kind, trigger, app_version, *, item_kind="rfi") -> int:
        self._check_kind(kind)
        check_sync_item_kind(item_kind)
        with self._lock:
            now = self.now()
            for r in self._sync_runs.values():
                if (r["project_id"] == project_id and r["status"] == "running"
                        and r["kind"] in SYNC_KINDS and r["item_kind"] == item_kind):
                    r.update(status="interrupted", finished_at=now)
            self._sync_run_seq += 1
            p = self._projects.get(project_id) or {}
            self._sync_runs[self._sync_run_seq] = {
                "id": self._sync_run_seq, "project_id": project_id,
                "platform_project_id": (p.get("connector_settings") or {}).get("project_id"),
                "kind": kind, "trigger": trigger, "status": "running", "started_at": now,
                "finished_at": None, "changed": None, "counts": {}, "warnings": [],
                "error": None, "durations_ms": {}, "acc_calls": None, "acc": None,
                "app_version": app_version, "item_kind": item_kind}
            return self._sync_run_seq

    def finish_sync_run(self, run_id, status, changed, counts, warnings, error,
                        durations_ms) -> None:
        ws, err = clip_sync_run(warnings, error)
        with self._lock:
            r = self._sync_runs.get(run_id)
            if r is not None:
                r.update(status=status, finished_at=self.now(), changed=changed,
                         counts=copy.deepcopy(counts or {}), warnings=ws, error=err,
                         durations_ms=copy.deepcopy(durations_ms or {}))

    def set_sync_run_acc(self, run_id, total, by_template) -> None:
        with self._lock:
            r = self._sync_runs.get(run_id)
            if r is not None:
                r.update(acc_calls=int(total), acc=dict(by_template or {}))

    def _sync_run_stopped(self, r, now) -> bool:
        if r["status"] != "running":
            return False
        newest = max(i for i, x in self._sync_runs.items()
                     if x["project_id"] == r["project_id"] and x["kind"] == r["kind"]
                     and x["item_kind"] == r["item_kind"])
        st = self._sync_rows(r["item_kind"]).get((r["project_id"], r["kind"])) or {}
        beat = st.get("heartbeat_at")
        return (r["id"] != newest or st.get("status") != "running" or beat is None
                or now - beat > timedelta(seconds=RUNNING_HEARTBEAT_SECONDS))

    def _sync_run_out(self, r, now, detail, with_kind=False) -> dict:
        out = {k: copy.deepcopy(r.get(k)) for k in SYNC_RUN_LIST_KEYS
               if k not in ("warning_count", "stopped")}
        out["warning_count"] = len(r["warnings"])
        out["stopped"] = self._sync_run_stopped(r, now)
        if detail:
            out.update({k: copy.deepcopy(r[k]) for k in SYNC_RUN_DETAIL_KEYS})
        if with_kind:
            out["item_kind"] = r["item_kind"]
        return out

    @staticmethod
    def _run_kind_ok(r, item_kind) -> bool:
        if item_kind is None:
            return True
        check_sync_item_kind(item_kind)
        return r["item_kind"] == item_kind

    def list_sync_runs(self, project_ids, kind, limit, before_id, *,
                       item_kind="rfi") -> list[dict]:
        limit = sync_run_limit(limit)
        if item_kind is not None:
            check_sync_item_kind(item_kind)
        with self._lock:
            now = self.now()
            rows = [r for i, r in sorted(self._sync_runs.items(), reverse=True)
                    if (project_ids is None or r["project_id"] in project_ids)
                    and (kind is None or r["kind"] == kind)
                    and (before_id is None or i < before_id)
                    and self._run_kind_ok(r, item_kind)]
            return [self._sync_run_out(r, now, False, item_kind is None)
                    for r in rows[:limit]]

    def get_sync_run(self, run_id, *, item_kind="rfi") -> dict | None:
        with self._lock:
            r = self._sync_runs.get(run_id)
            if r is None or not self._run_kind_ok(r, item_kind):
                return None
            return self._sync_run_out(r, self.now(), True, item_kind is None)

    def sync_run_summary(self, project_ids, since, tz="America/Los_Angeles", *,
                         item_kind="rfi") -> list[dict]:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(tz)
        groups: dict[tuple, list[dict]] = {}
        with self._lock:
            for r in self._sync_runs.values():
                if r["started_at"] < since or not self._run_kind_ok(r, item_kind):
                    continue
                if project_ids is not None and r["project_id"] not in project_ids:
                    continue
                key = (r["project_id"], r["started_at"].astimezone(zone).date(), r["kind"],
                       r["item_kind"])
                groups.setdefault(key, []).append(dict(r))
        out = []
        for (pid, day, kind, ik), rows in sorted(groups.items()):
            durs = sorted((r["finished_at"] - r["started_at"]).total_seconds() * 1000
                          for r in rows if r["finished_at"] is not None)
            p95 = durs[max(0, math.ceil(0.95 * len(durs)) - 1)] if durs else None
            changed = ([r["changed"] for r in rows if r["changed"] is not None]
                       if kind == "full" else [])
            out.append({"project_id": pid, "day": day, "kind": kind, "item_kind": ik,
                        "runs": len(rows),
                        "errors": sum(1 for r in rows if r["status"] == "error"),
                        "changed": sum(changed) if changed else None,
                        "p95_ms": None if p95 is None else round(p95, 1)})
        return out

    def prune_sync_runs(self, project_id, now, *, item_kind="rfi") -> int:
        with self._lock:
            gone = [i for i, r in self._sync_runs.items()
                    if r["project_id"] == project_id and r["kind"] in SYNC_RUN_KEEP_DAYS
                    and self._run_kind_ok(r, item_kind)
                    and r["started_at"] < now - timedelta(days=SYNC_RUN_KEEP_DAYS[r["kind"]])]
            for i in gone:
                del self._sync_runs[i]
            return len(gone)

    # ------------------------------------------------------------ submittals (migration 22)
    # Same rules as PostgresStore: a row is written only when its compared content differs;
    # bookkeeping (`_sub_crawl`) is kept apart from the view inputs (`_subs`, `_sub_derived`).

    def _sub_frozen(self, key) -> StoredSubmittal:
        s, d = self._subs[key], self._sub_derived.get(key) or {}
        return StoredSubmittal(
            id=key[1], data=copy.deepcopy(s["data"]), number=s["number"], title=s["title"],
            state=s["state"], revision=s["revision"], first_seen_at=s["first_seen_at"],
            source_updated_at=s["source_updated_at"], deleted_at=s["deleted_at"],
            has_detail=s["has_detail"], in_scope=s["in_scope"],
            view_group=d.get("view_group"), nya_first_seen_at=d.get("nya_first_seen_at"),
            inaccessible_at=d.get("inaccessible_at"))

    def _sub_derived_row(self, key) -> dict:
        return self._sub_derived.setdefault(
            key, {**{c: None for c in SUBMITTAL_DERIVED_COLS}, "parties": []})

    def _sub_crawl_row(self, key) -> dict:
        return self._sub_crawl.setdefault(key, {c: None for c in SUBMITTAL_CRAWL_COLS})

    @staticmethod
    def _sub_content(s: dict) -> tuple:
        return (submittal_content(s["data"]), s["source"], s["number"], s["number_sort"],
                s["title"], s["state"], s["revision"], s["spec_section"], s["package"],
                s["due_date"], s["required_on_site_date"], s["source_updated_at"],
                s["in_scope"], s["deleted_at"] is None)

    def _sub_mark(self, d: dict, took_part: bool, source: str, user, now, seen_by) -> None:
        if took_part and d["nya_first_seen_at"] is None:
            d.update(nya_first_seen_at=now, nya_seen_source=source, nya_seen_account=user)
            if d["nya_observed_at"] is None:
                d["nya_observed_at"] = now
        d["nya_seen_by"] = union_seen_by(d["nya_seen_by"], seen_by)

    def _sub_last_seen(self, key, now) -> None:
        c = self._sub_crawl_row(key)
        last = c["nya_last_seen_at"]
        if last is None or last.astimezone(UTC).date() != now.astimezone(UTC).date():
            c["nya_last_seen_at"] = now

    def _sub_ignored(self, key) -> bool:
        return self._sub_frozen(key).ignored

    def _sub_rev_marked(self, key, *, earlier: bool) -> bool:
        """A revision row of the item NYA took part in (`earlier`: not the current one)."""
        return any(p == key[0] and i == key[1] and r["nya_first_seen_at"] is not None
                   and not (earlier and r["is_current"])
                   for (p, i, _), r in self._sub_revs.items())

    def _sub_hidden(self, key) -> bool:
        """As `pg_store._SUB_HIDDEN` (`submittal_revisions.item_hidden`)."""
        s, d = self._subs[key], self._sub_derived.get(key) or {}
        return submittal_revisions.item_hidden(
            s["state"], d.get("inaccessible_at") is not None,
            self._sub_rev_marked(key, earlier=True))

    def _sub_live(self, project_id):
        return [k for k in sorted(self._subs) if k[0] == project_id
                and self._subs[k]["deleted_at"] is None]

    def _sub_write_revisions(self, project_id, sid, revisions, now) -> bool:
        """Caller holds _lock. As `pg_store._write_revisions`: the mark COALESCEd, keys
        unioned; a planned undo clears / replaces only by compare-and-set on the stored keys;
        a plan that saw no mark on a marked row keeps the stored dates. True if a row changed."""
        changed = False
        for rv in sorted(revisions, key=lambda r: r.revision):
            key = (project_id, sid, int(rv.revision))
            old = self._sub_revs.get(key)
            new_keys = union_seen_by((), rv.seen_by)
            if old is None:
                self._sub_revs[key] = {
                    "is_current": bool(rv.is_current), "received_at": rv.received_at,
                    "responded_at": rv.responded_at, "nya_first_seen_at": rv.nya_first_seen_at,
                    "nya_seen_by": new_keys, "view_group": rv.view_group, "first_seen_at": now}
                changed = True
                continue
            row = dict(old)
            if (rv.unmark and row["nya_first_seen_at"] is not None
                    and row["nya_seen_by"] == union_seen_by((), rv.expected_seen_by)):
                row["nya_first_seen_at"], row["nya_seen_by"] = None, new_keys
            stale = rv.nya_first_seen_at is None and row["nya_first_seen_at"] is not None
            row.update(is_current=bool(rv.is_current), view_group=rv.view_group)
            if not stale:
                row.update(received_at=rv.received_at, responded_at=rv.responded_at)
            if row["nya_first_seen_at"] is None:
                row["nya_first_seen_at"] = rv.nya_first_seen_at
            row["nya_seen_by"] = union_seen_by(row["nya_seen_by"], rv.seen_by)
            if row != old:
                self._sub_revs[key] = row
                changed = True
        return changed

    def submittal_revision_marks(self, project_id, ids) -> dict[str, dict[int, dict]]:
        want = {str(i) for i in ids or ()}
        out: dict[str, dict[int, dict]] = {}
        with self._lock:
            for (p, sid, rev), row in sorted(self._sub_revs.items()):
                if p == project_id and sid in want:
                    out.setdefault(sid, {})[rev] = {
                        "nya_first_seen_at": row["nya_first_seen_at"],
                        "nya_seen_by": list(row["nya_seen_by"] or []),
                        "is_current": row["is_current"], "view_group": row["view_group"],
                        "received_at": row["received_at"], "responded_at": row["responded_at"]}
        return out

    def upsert_submittals(self, project_id, rows, *, now) -> dict[str, int]:
        folded = {str(r.id): r for r in rows}
        inserted = updated = 0
        with self._lock:
            user = self._identity_user(project_id)
            for sid in sorted(folded):
                r, key = folded[sid], (project_id, sid)
                data = submittal_stored_data(r.data)
                new = {"source": str((data.get("source") or {}).get("name") or "acc"),
                       "number": r.number, "number_sort": r.number_sort, "title": r.title,
                       "state": r.state, "revision": r.revision,
                       "spec_section": r.spec_section, "package": r.package,
                       "due_date": r.due_date, "required_on_site_date": r.required_on_site_date,
                       "source_updated_at": r.source_updated_at, "in_scope": bool(r.in_scope),
                       "data": data, "deleted_at": None}
                old = self._subs.get(key)
                wrote = False
                if old is None:
                    self._subs[key] = {**new, "first_seen_at": now, "last_synced_at": now,
                                       "has_detail": False}
                    inserted += 1
                elif self._sub_content(old) != self._sub_content({**old, **new}):
                    old.update(new, last_synced_at=now)
                    wrote = True
                d = self._sub_derived.get(key)
                before = None if d is None else (d["parties"], d["view_group"],
                                                 d["nya_first_seen_at"] is None,
                                                 d["nya_seen_by"])
                d = self._sub_derived_row(key)
                d.update(parties=copy.deepcopy(list(r.parties or [])), view_group=r.view_group)
                self._sub_mark(d, r.took_part, "list", user, now, r.seen_by)
                after = (d["parties"], d["view_group"], d["nya_first_seen_at"] is None,
                         d["nya_seen_by"])
                if r.took_part:
                    self._sub_last_seen(key, now)
                wrote |= self._sub_write_revisions(project_id, sid, r.revisions, now)
                if old is not None and (wrote or before != after):
                    updated += 1
        return {"inserted": inserted, "updated": updated,
                "unchanged": len(folded) - inserted - updated}

    def submittal_rederive_rows(self, project_id) -> list[tuple[StoredSubmittal, dict]]:
        with self._lock:
            return [(self._sub_frozen(k), self._sub_derived_out(k))
                    for k in self._sub_live(project_id)]

    def _sub_derived_out(self, key) -> dict:
        return copy.deepcopy({**{c: None for c in SUBMITTAL_DERIVED_COLS},
                              **(self._sub_derived.get(key) or {}),
                              **(self._sub_crawl.get(key) or {})})

    def apply_submittal_derivations(self, project_id, rows, *, now) -> dict[str, int]:
        out = {"marked": 0, "unmarked": 0, "regrouped": 0, "rescoped": 0, "unchanged": 0,
               "revisionsMarked": 0, "revisionsUnmarked": 0}
        with self._lock:
            user = self._identity_user(project_id)
            marks_before = {(k[1], k[2]): r["nya_first_seen_at"] is not None
                            for k, r in self._sub_revs.items() if k[0] == project_id}
            for r in rows:
                key = (project_id, str(r.id))
                if key not in self._subs:
                    continue
                s = self._subs[key]
                has_row = key in self._sub_derived
                d = self._sub_derived_row(key)
                new = plan_submittal_derivation(
                    r, now, user, d["nya_first_seen_at"], d["nya_seen_source"],
                    d["nya_seen_account"], d["nya_observed_at"], d["nya_seen_by"])
                before = (d["view_group"], d["nya_first_seen_at"], d["nya_seen_source"],
                          d["nya_seen_account"], d["nya_observed_at"], d["nya_seen_by"] or None,
                          d["received_at"], d["responded_at"])
                after = (r.view_group, *new, r.received_at, r.responded_at)
                written = not has_row or before != after
                if d["nya_first_seen_at"] is None and new[0] is not None:
                    out["marked"] += 1
                elif d["nya_first_seen_at"] is not None and new[0] is None:
                    out["unmarked"] += 1
                if d["view_group"] != r.view_group:
                    out["regrouped"] += 1
                d.update(view_group=r.view_group, nya_first_seen_at=new[0],
                         nya_seen_source=new[1], nya_seen_account=new[2],
                         nya_observed_at=new[3], nya_seen_by=new[4],
                         received_at=r.received_at, responded_at=r.responded_at)
                if bool(s["in_scope"]) != bool(r.in_scope):
                    s["in_scope"] = bool(r.in_scope)
                    out["rescoped"] += 1
                    written = True
                if not written:
                    out["unchanged"] += 1
                self._sub_write_revisions(project_id, str(r.id), r.revisions, now)
            after = {(k[1], k[2]): r["nya_first_seen_at"] is not None
                     for k, r in self._sub_revs.items() if k[0] == project_id}
            marked, unmarked = submittal_revisions.mark_changes(marks_before, after)
            out["revisionsMarked"], out["revisionsUnmarked"] = marked, unmarked
        return out

    def set_submittal_detail(self, project_id, sid, *, revisions, parties, received_at,
                             responded_at, took_part, view_group, sig, now,
                             seen_by=None, revision_rows=()) -> bool:
        key = (project_id, sid)
        with self._lock:
            if key not in self._subs:
                raise KeyError(sid)
            s = self._subs[key]
            changed = not s["has_detail"]
            s["has_detail"] = True
            d = self._sub_derived.get(key)
            before = None if d is None else copy.deepcopy(
                (d["parties"], d["revisions"], d["received_at"], d["responded_at"],
                 d["view_group"], d["inaccessible_at"], d["nya_first_seen_at"] is None,
                 d["nya_seen_by"]))
            d = self._sub_derived_row(key)
            d.update(parties=copy.deepcopy(list(parties or [])),
                     revisions=copy.deepcopy(list(revisions or [])), received_at=received_at,
                     responded_at=responded_at, view_group=view_group, inaccessible_at=None)
            self._sub_mark(d, took_part, "detail", self._identity_user(project_id), now,
                           seen_by)
            after = (d["parties"], d["revisions"], d["received_at"], d["responded_at"],
                     d["view_group"], d["inaccessible_at"], d["nya_first_seen_at"] is None,
                     d["nya_seen_by"])
            changed |= before != after
            changed |= self._sub_write_revisions(project_id, sid, revision_rows, now)
            self._sub_crawl_row(key).update(detail_sig=sig, detail_read_at=now,
                                            detail_attempted_at=now, detail_error=None)
            if took_part:
                self._sub_last_seen(key, now)
            return changed

    def set_submittal_detail_error(self, project_id, sid, error, *, inaccessible, now,
                                   revision_rows=()) -> None:
        key = (project_id, sid)
        with self._lock:
            if revision_rows and key in self._subs:
                self._sub_write_revisions(project_id, sid, revision_rows, now)
            self._sub_crawl_row(key).update(detail_attempted_at=now, detail_error=str(error))
            if inaccessible:
                d = self._sub_derived_row(key)
                if d["inaccessible_at"] is None:
                    d.update(inaccessible_at=now, view_group=None)

    def submittal_detail_unattempted(self, project_id, *, limit) -> list[str]:
        with self._lock:
            return [k[1] for k in self._sub_live(project_id) if not self._sub_hidden(k)
                    and (self._sub_crawl.get(k) or {}).get("detail_attempted_at") is None
                    ][:max(0, int(limit))]

    def _sub_sig(self, key) -> str:
        s = self._subs[key]
        return submittal_rules.detail_sig(s["revision"], s["source_updated_at"], s["state"])

    def submittal_detail_due(self, project_id, *, limit, open_slice, now) -> list[str]:
        far = datetime.min.replace(tzinfo=UTC)
        with self._lock:
            live = [k for k in self._sub_live(project_id) if not self._sub_hidden(k)]
            crawl = {k: self._sub_crawl.get(k) or {} for k in live}
            due = [k for k in live if crawl[k].get("detail_read_at") is None
                   or crawl[k].get("detail_sig") != self._sub_sig(k)]
            due.sort(key=lambda k: (crawl[k].get("detail_read_at") is not None,
                                    crawl[k].get("detail_attempted_at") is not None,
                                    crawl[k].get("detail_attempted_at") or far, k[1]))
            out = [k[1] for k in due[:max(0, int(limit))]]
            if open_slice and open_slice > 0:
                rest = [k for k in live if k[1] not in out
                        and self._subs[k]["state"] in submittal_rules.OPEN_STATES]
                rest.sort(key=lambda k: (crawl[k].get("detail_read_at") is not None,
                                         crawl[k].get("detail_read_at") or far, k[1]))
                out += [k[1] for k in rest[:int(open_slice)]]
            return out

    def submittal_current_sigs(self, project_id) -> dict[str, str]:
        with self._lock:
            return {k[1]: self._sub_sig(k) for k in self._sub_live(project_id)}

    def set_submittal_files(self, project_id, sid, files, sig, *, error=None, now) -> bool:
        key = (project_id, sid)
        with self._lock:
            if error is not None:
                self._sub_crawl_row(key).update(files_error=str(error), files_attempted_at=now)
                return False
            d = self._sub_derived_row(key)
            files = copy.deepcopy(list(files or []))
            changed = d["files"] != files
            d["files"] = files
            self._sub_crawl_row(key).update(files_sig=sig, files_read_at=now, files_error=None,
                                            files_attempted_at=now)
            return changed

    def submittal_files_due(self, project_id, *, limit) -> list[str]:
        far = datetime.min.replace(tzinfo=UTC)
        with self._lock:
            due = []
            for k in self._sub_live(project_id):
                if self._sub_hidden(k):
                    continue
                c, s = self._sub_crawl.get(k) or {}, self._subs[k]
                if (c.get("files_read_at") is None or c.get("files_error") is not None
                        or not files_sig_current(c.get("files_sig"), s["revision"],
                                                 s["source_updated_at"])):
                    # never tried first, then the oldest attempt (as Postgres)
                    tried = c.get("files_attempted_at")
                    due.append((tried is not None, tried or far,
                                c.get("files_read_at") is not None,
                                c.get("files_read_at") or far, k[1]))
            return [sid for *_, sid in sorted(due)][:max(0, int(limit))]

    def submittal_live_ids(self, project_id) -> set[str]:
        with self._lock:
            return {k[1] for k in self._sub_live(project_id)}

    def mark_submittals_deleted(self, project_id, ids, *, now) -> int:
        n = 0
        with self._lock:
            for sid in {str(i) for i in ids}:
                s = self._subs.get((project_id, sid))
                if s is not None and s["deleted_at"] is None:
                    s["deleted_at"] = now
                    n += 1
        return n

    def get_submittal(self, project_id, sid) -> StoredSubmittal | None:
        with self._lock:
            key = (project_id, sid)
            return self._sub_frozen(key) if key in self._subs else None

    def _sub_row_out(self, key) -> SubmittalRow:
        """Caller holds _lock. The item-level `SubmittalRow` (`SubmittalRow.item_level`)."""
        frozen = self._sub_frozen(key)
        d = self._sub_derived.get(key) or {}
        count, names = submittal_file_names(d.get("files"))
        return SubmittalRow.item_level(
            dataclasses.replace(frozen, data=submittal_view_data(frozen.data)),
            copy.deepcopy(list(d.get("parties") or [])), copy.deepcopy(d.get("revisions")),
            d.get("received_at"), d.get("responded_at"), count, names)

    def _sub_rev_out(self, key, rev: int) -> SubmittalRow:
        """Caller holds _lock. The one table-row builder (bulk, single, decision): the item
        with revision row `rev`."""
        base = self._sub_row_out(key)
        rv = self._sub_revs[(key[0], key[1], rev)]
        return dataclasses.replace(
            base, received_at=rv["received_at"], responded_at=rv["responded_at"],
            row_key=submittal_revisions.row_key(key[1], rev), revision_no=rev,
            is_current=bool(rv["is_current"]), rev_nya_first_seen_at=rv["nya_first_seen_at"],
            rev_view_group=rv["view_group"], rev_first_seen_at=rv["first_seen_at"])

    def _sub_rev_keys(self, key) -> list[int]:
        """Caller holds _lock. The revision numbers stored for item `key`, ascending."""
        return sorted(r for (p, i, r) in self._sub_revs if (p, i) == key)

    def _sub_version(self, key, rev: int) -> str:
        """Content of the item's record, derived and revision rows (Postgres: their xmin);
        the crawl bookkeeping is not part of it."""
        raw = _canon((self._subs[key], self._sub_derived.get(key),
                      self._sub_revs.get((key[0], key[1], rev))))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _sub_live_rows(self, project_id) -> list[tuple[tuple, int]]:
        """Caller holds _lock. (item key, revision) of every live item's revision rows."""
        return [(k, r) for k in self._sub_live(project_id) for r in self._sub_rev_keys(k)]

    def get_submittal_row(self, project_id, sid) -> SubmittalRow | None:
        item_id, rev = submittal_revisions.parse_row_key(sid)
        with self._lock:
            key = (project_id, item_id)
            if key not in self._subs:
                return None
            if rev is not None:
                return (self._sub_rev_out(key, rev)
                        if (project_id, item_id, rev) in self._sub_revs else None)
            cur = [r for r in self._sub_rev_keys(key)
                   if self._sub_revs[(project_id, item_id, r)]["is_current"]]
            return self._sub_rev_out(key, cur[-1]) if cur else self._sub_row_out(key)

    def item_rows_live(self, project_id, kind) -> list:
        check_view_kind(kind)
        if kind == "rfi":
            raise ValueError("item_rows_live is for non-RFI kinds")
        with self._lock:
            return [self._sub_row_out(k) for k in
                    sorted(self._sub_live(project_id), key=lambda k: k[1].encode("utf-8"))]

    def item_versions(self, project_id, kind) -> dict[str, str]:
        check_view_kind(kind)
        if kind == "rfi":
            return self.rfi_versions(project_id)
        with self._lock:
            return {submittal_revisions.row_key(k[1], r): self._sub_version(k, r)
                    for k, r in self._sub_live_rows(project_id)}

    def item_rows_versioned(self, project_id, kind, ids) -> dict:
        check_view_kind(kind)
        if kind == "rfi":
            return self.rfi_rows_versioned(project_id, ids)
        with self._lock:
            want = None if ids is None else {str(i) for i in ids}
            out = {}
            for k, r in self._sub_live_rows(project_id):
                rk = submittal_revisions.row_key(k[1], r)
                if want is None or rk in want:
                    out[rk] = (self._sub_version(k, r), self._sub_rev_out(k, r),
                               bool(self._subs[k]["in_scope"]))
            return out

    def _sub_listed(self, project_id) -> list[tuple[tuple, int]]:
        """Caller holds _lock. Revision rows of live, in-scope items, the row marked,
        grouped and not ignored, by row key."""
        out = []
        for k, r in self._sub_live_rows(project_id):
            rv = self._sub_revs[(k[0], k[1], r)]
            d = self._sub_derived.get(k) or {}
            if (self._subs[k]["in_scope"] and rv["nya_first_seen_at"] is not None
                    and rv["view_group"] is not None
                    and not submittal_revisions.row_ignored(
                        self._subs[k]["state"], d.get("inaccessible_at") is not None,
                        rv["is_current"])):
                out.append((k, r))
        return sorted(out, key=lambda kr: submittal_revisions.row_key(
            kr[0][1], kr[1]).encode("utf-8"))

    def item_view_rows(self, project_id, kind, group) -> list:
        check_view_kind(kind)
        if kind == "rfi":
            return self.view_rows(project_id, group)
        with self._lock:
            return [self._sub_rev_out(k, r) for k, r in self._sub_listed(project_id)
                    if group is None
                    or self._sub_revs[(k[0], k[1], r)]["view_group"] == group]

    def item_group_counts(self, project_id, kind) -> dict[int, int]:
        check_view_kind(kind)
        if kind == "rfi":
            return self.view_group_counts(project_id)
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        with self._lock:
            for k, r in self._sub_listed(project_id):
                g = self._sub_revs[(k[0], k[1], r)]["view_group"]
                if g in out:
                    out[g] += 1
        return out

    def item_scope_ids(self, project_id, kind) -> set[str]:
        check_view_kind(kind)
        if kind == "rfi":
            return self.scope_ids(project_id)
        with self._lock:
            return {k[1] for k in self._sub_live(project_id) if self._subs[k]["in_scope"]}

    def item_health(self, project_id, kind) -> dict:
        check_view_kind(kind)
        if kind == "rfi":
            return self.view_health(project_id)
        out = dict.fromkeys(SUBMITTAL_HEALTH_KEYS, 0)
        with self._lock:
            for k, s in self._subs.items():
                if k[0] != project_id:
                    continue
                d, c = self._sub_derived.get(k) or {}, self._sub_crawl.get(k) or {}
                live, ignored = s["deleted_at"] is None, self._sub_hidden(k)
                marked = (d.get("nya_first_seen_at") is not None
                          or self._sub_rev_marked(k, earlier=False))
                if live and d.get("inaccessible_at") is not None:
                    out["inaccessible"] += 1
                if ignored:
                    continue
                if not live:
                    out["gone"] += marked
                    continue
                if c.get("detail_read_at") is None or c.get("detail_sig") != self._sub_sig(k):
                    out["detail_unread"] += 1
                if marked and c.get("detail_error") is not None:
                    out["detail_failing"] += 1
                if marked and c.get("files_error") is not None:
                    out["files_failing"] += 1
                if not any(p == k[0] and i == k[1] for p, i, _ in self._sub_revs):
                    out["revision_rows_missing"] += 1
        return out

    def get_submittal_derived(self, project_id, sid) -> dict | None:
        key = (project_id, sid)
        with self._lock:
            if key not in self._sub_derived and key not in self._sub_crawl:
                return None
            return self._sub_derived_out(key)

    def find_submittals_by_number(self, project_id, text, *, limit=FIND_LIMIT):
        with self._lock:
            rows = [self._sub_frozen(k) for k in self._sub_live(project_id)]
            keep = {k[1] for k in self._sub_live(project_id)
                    if self._sub_rev_marked(k, earlier=True)}
        return rank_submittal_matches(rows, text, limit, keep=keep)

    def submittal_numbers(self, project_id, ids) -> dict[str, str | None]:
        return {k: n for k, (n, _) in self.submittal_heads(project_id, ids).items()}

    def submittal_heads(self, project_id, ids) -> dict[str, tuple[str | None, str | None]]:
        out = {}
        with self._lock:
            for key in dict.fromkeys(ids):
                try:
                    sid, _ = submittal_revisions.parse_row_key(key)
                except ValueError:
                    continue
                s = self._subs.get((project_id, sid))
                if s is not None:
                    out[key] = (s["number"] or None, s["title"] or None)
        return out

    def set_submittal_scope(self, project_id, in_scope_ids, *, scope_hash) -> int:
        want = {str(i) for i in in_scope_ids}
        n = 0
        with self._lock:
            for k, s in self._subs.items():
                if k[0] == project_id and s["in_scope"] != (k[1] in want):
                    s["in_scope"] = k[1] in want
                    n += 1
            self._put_kind_state(project_id, "submittal", {"scope_hash": scope_hash})
        return n

    def get_submittal_lookups(self, project_id) -> dict[str, dict]:
        with self._lock:
            return {name: copy.deepcopy(v[0]) for (p, name), v in sorted(self._sub_lookups.items())
                    if p == project_id}

    def set_party_names(self, project_id, kind, names, source) -> int:
        check_party_names(kind, source)
        name = f"{kind}_names"
        with self._lock:
            old = self._sub_lookups.get((project_id, name))
            data, n = plan_party_names(old[0] if old else {}, names, source)
            if n:
                self._sub_lookups[(project_id, name)] = (data, old[1] if old else self.now())
        return n

    def set_submittal_lookups(self, project_id, lists, *, now) -> bool:
        check_lookup_lists(lists)
        changed = False
        with self._lock:
            for name, data in lists.items():
                old = self._sub_lookups.get((project_id, name))
                if name in ("company_names", "role_names"):
                    data = keep_history_names(old[0] if old else None, data)
                if old is None or old[0] != (data or {}):
                    self._sub_lookups[(project_id, name)] = (copy.deepcopy(data or {}), now)
                    changed = True
        return changed

    def get_kind_state(self, project_id, kind) -> dict:
        check_state_kind(kind)
        with self._lock:
            row = self._kind_state.get((project_id, kind))
            if row is None:
                return {c: (0 if c == "scope_version" else None) for c in KIND_STATE_COLS}
            return copy.deepcopy(row)

    def _put_kind_state(self, project_id, kind, fields: dict, by: str = "system") -> bool:
        row = self._kind_state.setdefault(
            (project_id, kind), {c: (0 if c == "scope_version" else None)
                                 for c in KIND_STATE_COLS})
        if all(row.get(c) == v for c, v in fields.items()) and row["updated_at"] is not None:
            return False
        row.update(copy.deepcopy(fields), updated_at=self.now(), updated_by=by)
        return True

    def set_kind_state(self, project_id, kind, **fields) -> bool:
        check_state_kind(kind)
        fields = check_kind_state_fields(fields)
        if not fields:
            return False
        with self._lock:
            return self._put_kind_state(project_id, kind, fields)

    def set_item_kinds(self, project_id, kinds, by, *, expect=None) -> dict:
        after = checked_item_kinds(kinds)
        with self._lock:
            self._need_project(project_id)
            p = self._projects[project_id]
            if expect is not None and stored_kinds(p.get("item_kinds")) != list(expect):
                raise KindsChanged()
            before = list(p.get("item_kinds") or ["rfi"])
            if before != after:
                p["item_kinds"] = list(after)
                p["updated_at"], p["updated_by"] = self.now(), by
                self._audit_add(project_id, by, "item_kinds_set",
                                {"before": before, "after": after})
            return copy.deepcopy(p)

    # ------------------------------------------------------------ visits

    def get_last_seen(self, project_id, user_oid, view) -> datetime | None:
        with self._lock:
            return self._visits.get((project_id, user_oid, view))

    def set_last_seen(self, project_id, user_oid, view, cutoff):
        with self._lock:
            key = (project_id, user_oid, view)
            cur = self._visits.get(key)
            if cur is None or cutoff > cur:
                self._visits[key] = cutoff
            return cur, self._visits[key]

    def undo_last_seen(self, project_id, user_oid, view, *, cutoff, previous) -> bool:
        with self._lock:
            key = (project_id, user_oid, view)
            if self._visits.get(key) != cutoff:
                return False
            if previous is None:
                del self._visits[key]
            elif previous < cutoff:
                self._visits[key] = previous
            else:
                return False
            return True

    def copy_visits(self, project_id, mapping) -> int:
        with self._lock:
            n = 0
            for (pid, oid, view), seen in list(self._visits.items()):
                new = mapping.get(view) if pid == project_id else None
                if new is None or new == view:
                    continue
                cur = self._visits.get((pid, oid, new))
                if cur is None or seen > cur:
                    self._visits[(pid, oid, new)] = seen
                    n += 1
            return n

    # ------------------------------------------------------------ lookups

    def merge_people(self, project_id, people, source, companies=None) -> int:
        rank = people_source_rank(source)
        changed = 0
        people = clean_people(people)
        companies = {k: v for k, v in clean_people(companies).items() if k in people}
        with self._lock:
            stored = self._people.setdefault(project_id, {})
            comp = self._companies.setdefault(project_id, {})
            moved = False
            for uid, name in people.items():
                old = stored.get(uid)
                if old is not None and old[1] > rank:
                    if uid in companies and uid not in comp:
                        comp[uid] = companies[uid]
                        moved = True
                    continue
                if old is None or old[0] != name:
                    changed += 1
                if old != (name, rank) or (uid in companies
                                           and comp.get(uid) != companies[uid]):
                    moved = True
                stored[uid] = (name, rank)
                if uid in companies:
                    comp[uid] = companies[uid]
            if moved:
                self._moved()
        return changed

    def get_companies(self, project_id) -> dict[str, str]:
        with self._lock:
            return dict(self._companies.get(project_id, {}))

    def fill_people_companies(self, project_id, companies) -> int:
        companies = clean_people(companies)
        filled = 0
        with self._lock:
            stored = self._people.get(project_id, {})
            comp = self._companies.setdefault(project_id, {})
            for uid, company in companies.items():
                if uid in stored and uid not in comp:
                    comp[uid] = company
                    filled += 1
            if filled:
                self._moved()
        return filled

    def get_people(self, project_id) -> dict[str, str]:
        with self._lock:
            return {k: v[0] for k, v in self._people.get(project_id, {}).items()}

    def set_locations(self, project_id, locations) -> None:
        with self._lock:
            new = {str(k): str(v) for k, v in (locations or {}).items()}
            if self._locations.get(project_id) != new:
                self._locations[project_id] = new
                self._moved()

    def get_locations(self, project_id) -> dict[str, str]:
        with self._lock:
            return dict(self._locations.get(project_id, {}))

    def get_crawl_signatures(self, project_id, ids=None) -> dict[str, str]:
        with self._lock:
            sigs = self._crawl.get(project_id, {})
            if ids is None:
                return dict(sigs)
            return {i: sigs[i] for i in ids if i in sigs}

    def set_crawl_signatures(self, project_id, signatures) -> None:
        with self._lock:
            self._crawl.setdefault(project_id, {}).update(
                {str(k): str(v) for k, v in (signatures or {}).items()})

    # ------------------------------------------------------------ derived

    def get_activity_signatures(self, project_id, ids=None) -> dict[str, str]:
        with self._lock:
            d = self._derived.get(project_id, {})
            sigs = {k: v["sig"] for k, v in d.items() if v.get("sig") is not None}
            if ids is None:
                return sigs
            return {i: sigs[i] for i in ids if i in sigs}

    def set_activity_results(self, project_id, results) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            for rid, (sig, received) in (results or {}).items():
                e = d.setdefault(str(rid), {"sig": None, "received": None, "names": None})
                if (e["sig"], e["received"]) != (str(sig), received):
                    e["sig"], e["received"] = str(sig), received
                    self._moved(rows=True)

    def set_attachment_names(self, project_id, names, *, files=None) -> None:
        files = files or {}
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            for rid, lst in (names or {}).items():
                e = d.setdefault(str(rid), {"sig": None, "received": None, "names": None})
                f = files.get(rid)
                new = ([str(x) for x in lst or []],
                       jsonlib.loads(jsonlib.dumps(list(f))) if f is not None else None)
                if (e["names"], e.get("files")) != new:
                    e["names"], e["files"] = new
                    self._moved(rows=True)

    @staticmethod
    def _derived_row(d: dict, rid: str) -> dict:
        return d.setdefault(str(rid), {"sig": None, "received": None, "names": None})

    def set_activity_log(self, project_id, results) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            for rid, (sig, received, entries) in (results or {}).items():
                e = self._derived_row(d, rid)
                acts = jsonlib.loads(jsonlib.dumps(list(entries or [])))  # JSONB round trip
                if ((e["sig"], e["received"], e.get("acts")) == (str(sig), received, acts)
                        and e.get("inaccessible_at") is None):
                    continue  # the same log again: nothing written (Postgres too)
                self._moved(rows=True)
                e["sig"], e["received"] = str(sig), received
                e["acts"] = acts
                e["log_current"] = log_is_current(e["acts"])  # PG: history_unread (trigger)
                e["crawled_at"] = self.now()  # PG: activity_crawled_at
                e["received_def_hash"] = None  # re-derived from the new entries
                e["inaccessible_at"] = None  # read: the account can see it

    def set_rfi_comments(self, project_id, results) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            for rid, (sig, comments) in (results or {}).items():
                e = self._derived_row(d, rid)
                new = (str(sig), jsonlib.loads(jsonlib.dumps(list(comments or []))))
                if (e.get("csig"), e.get("comments")) != new:
                    e["csig"], e["comments"] = new
                    self._moved(rows=True)

    def get_history_signatures(self, project_id, ids) -> dict[str, tuple[str | None, str | None]]:
        with self._lock:
            d = self._derived.get(project_id, {})
            out = {}
            for i in ids:
                e = d.get(i)
                if e is None:
                    continue
                act = e["sig"] if log_is_current(e.get("acts")) else None
                com = e.get("csig") if e.get("comments") is not None else None
                if act is not None or com is not None:
                    out[i] = (act, com)
            return out

    def mark_history_stale(self, project_id, ids, attachments=True) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            crawl = self._crawl.get(project_id, {})
            for rid in {str(i) for i in ids}:
                e = self._derived_row(d, rid)
                if e["sig"] != STALE_SIGNATURE:
                    e["sig"] = STALE_SIGNATURE
                    self._moved(rows=True)
                if attachments and rid in crawl:
                    crawl[rid] = STALE_SIGNATURE

    def stale_history_ids(self, project_id) -> set[str]:
        with self._lock:
            live = {rid for rid, _ in self._live(project_id)}
            d = self._derived.get(project_id, {})
            crawl = self._crawl.get(project_id, {})
            return ({rid for rid, e in d.items() if e.get("sig") == STALE_SIGNATURE}
                    | {rid for rid, s in crawl.items() if s == STALE_SIGNATURE}) & live

    def get_rfi_history(self, project_id, rfi_id) -> dict:
        with self._lock:
            e = self._derived.get(project_id, {}).get(rfi_id) or {}
            return {"activity": copy.deepcopy(e.get("acts")),
                    "comments": copy.deepcopy(e.get("comments"))}

    def get_rfi_derived(self, project_id, ids) -> dict[str, dict]:
        with self._lock:
            d = self._derived.get(project_id, {})
            return {i: {"receivedAt": d[i]["received"],
                        "attachmentNames": list(d[i]["names"] or []),
                        "attachmentFiles": copy.deepcopy(d[i].get("files")),
                        "receivedAtV2": d[i].get("received_v2"),
                        "receivedDefHash": d[i].get("received_def_hash"),
                        "nyaFirstSeenAt": d[i].get("nya_first_seen_at"),
                        "nyaLastSeenAt": d[i].get("nya_last_seen_at"),
                        "nyaSeenSource": d[i].get("nya_seen_source"),
                        "nyaSeenAccount": d[i].get("nya_seen_account"),
                        "viewGroup": d[i].get("view_group"),
                        "detailStale": bool(d[i].get("detail_stale")),
                        "openRoundAt": d[i].get("open_round_at")}
                    for i in ids if i in d}

    def rfi_received(self, project_id, ids) -> dict[str, dict]:
        with self._lock:
            d = self._derived.get(project_id, {})
            return {i: {"receivedAt": d[i]["received"],
                        "receivedAtV2": d[i].get("received_v2"),
                        "receivedDefHash": d[i].get("received_def_hash")}
                    for i in ids if i in d}

    def nya_seen_accounts(self, project_id) -> frozenset[str]:
        with self._lock:
            return frozenset(e["nya_seen_account"]
                             for e in self._derived.get(project_id, {}).values()
                             if e.get("nya_seen_account") is not None)

    def conditions_since(self, project_id):
        with self._lock:
            ats = [a["at"] for a in self._audit
                   if a["project_id"] == project_id and a["action"] == "conditions_mode_set"
                   and (a["detail"] or {}).get("after") == "conditions"
                   and (a["detail"] or {}).get("before") != "conditions"]
            return max(ats) if ats else None

    def set_received_v2(self, project_id, values) -> None:
        with self._lock:
            d = self._derived.setdefault(project_id, {})
            user = self._identity_user(project_id)
            for rid, (received, def_hash) in (values or {}).items():
                e = self._derived_row(d, rid)
                before = [e.get(k) for k in _RECEIVED_V2_KEYS]
                e["received_v2"], e["received_def_hash"] = received, str(def_hash)
                if received is not None:  # a None date never clears a mark
                    first = e.get("nya_first_seen_at")
                    if first is None or received < first:  # first sighting wins
                        e["nya_first_seen_at"], e["nya_seen_source"] = received, "history"
                        e["nya_seen_account"] = user
                    last = e.get("nya_last_seen_at")
                    e["nya_last_seen_at"] = received if last is None else max(last, received)
                if [e.get(k) for k in _RECEIVED_V2_KEYS] != before:
                    self._moved(rows=True)  # the same values again write nothing (Postgres too)

    def received_backlog(self, project_id, def_hash, limit) -> dict[str, list[dict]]:
        with self._lock:
            def order(rid):
                r = self._rfis.get((project_id, rid))
                live_in = bool(r and r.deleted_at is None and r.in_scope)
                updated = r.columns["acc_updated_at"] if r else None
                # in scope first, newest update first (missing last), then id
                return (not live_in, updated is None,
                        -(updated.timestamp()) if updated else 0, rid)

            due = [rid for rid, e in self._derived.get(project_id, {}).items()
                   if e.get("acts") is not None and e.get("received_def_hash") != def_hash]
            return {rid: copy.deepcopy(self._derived[project_id][rid]["acts"])
                    for rid in sorted(due, key=order)[:limit]}

    def merge_attribute_labels(self, project_id, attributes, options) -> dict[str, int]:
        n_attr = n_opt = 0
        with self._lock:
            names = self._attr_names.setdefault(project_id, {})
            for aid, name in clean_people(attributes).items():
                if names.get(aid) != name:
                    names[aid] = name
                    n_attr += 1
            opts = self._attr_options.setdefault(project_id, {})
            for aid, labels in (options or {}).items():
                aid = str(aid or "").strip()
                if not aid:
                    continue
                for oid, label in clean_people(labels).items():
                    cur = opts.setdefault(aid, {})
                    if cur.get(oid) != label:
                        cur[oid] = label
                        n_opt += 1
        return {"attributes": n_attr, "options": n_opt}

    def get_attribute_labels(self, project_id) -> dict:
        with self._lock:
            return {"attributes": dict(self._attr_names.get(project_id, {})),
                    "options": {k: dict(v) for k, v in
                                self._attr_options.get(project_id, {}).items() if v}}

    # ------------------------------------------------------------ field catalog

    def get_catalog(self, project_id, kind) -> dict:
        check_item_kind(kind)
        with self._lock:
            cat = self._catalogs.get((project_id, kind))
            if cat is None:
                return {"version": 0, "fields": [], "options": []}
            return {"version": cat["version"],
                    "fields": [dict(cat["fields"][k]) for k in sorted(cat["fields"])],
                    "options": [dict(cat["options"][k]) for k in sorted(cat["options"])]}

    def _catalog(self, project_id, kind) -> dict:
        """The project's catalog for a write (caller holds _lock); a new one (version 0) is
        kept only once a write succeeds (`_catalog_write`), as the Postgres lock row is."""
        check_item_kind(kind)
        self._need_project(project_id)
        return self._catalogs.get((project_id, kind)) or {
            "project_id": project_id, "kind": kind, "version": 0, "fields": {},
            "options": {}}

    def _catalog_write(self, cat, fields=(), options=(), changed=False) -> None:
        self._catalogs[(cat["project_id"], cat["kind"])] = cat
        for row in fields:
            cat["fields"][row["field_key"]] = dict(row)
        for row in options:
            cat["options"][(row["field_key"], row["option_id"])] = dict(row)
        if changed:
            cat["version"] += 1

    def record_discovered(self, project_id, kind, discovered, seen_at) -> int:
        check_item_kind(kind)
        if not discovered:
            return 0
        with self._lock:
            cat = self._catalog(project_id, kind)
            fields, options, n = plan_discovered(cat["fields"], cat["options"], discovered,
                                                 seen_at, self.now())
            self._catalog_write(cat, fields, options, n > 0)
            if (fields or options or n > 0) and kind == "rfi":
                self._moved()
            return n

    def set_catalog_names(self, project_id, kind, source, fields, options, by, *,
                          clear=None) -> dict:
        check_item_kind(kind)
        with self._lock:
            cat = self._catalog(project_id, kind)
            new_fields, new_options, counts = plan_names(
                cat["fields"], cat["options"], source, fields, options, by, self.now(), clear)
            self._catalog_write(cat, new_fields, new_options, any(counts.values()))
            if (new_fields or new_options or any(counts.values())) and kind == "rfi":
                self._moved()
            return counts

    def update_catalog_field(self, project_id, kind, key, *, name=UNSET, hidden=UNSET,
                             expected_version, by) -> int:
        check_item_kind(kind)
        with self._lock:
            cat = self._catalog(project_id, kind)
            if cat["version"] != expected_version:
                raise StaleCatalog(cat["version"])
            row, before, after = plan_field_update(cat["fields"], key, name, hidden, by,
                                                   self.now(), item_kind=kind)
            if row is None:
                self._catalog_write(cat)
                return cat["version"]
            self._catalog_write(cat, [row], [], True)
            self._audit_add(project_id, by, "field_updated",
                            catalog_audit_detail(key, None, before, after))
            return cat["version"]

    def update_catalog_option(self, project_id, kind, key, option_id, *, name=UNSET,
                              hidden=UNSET, expected_version, by) -> int:
        check_item_kind(kind)
        with self._lock:
            cat = self._catalog(project_id, kind)
            if cat["version"] != expected_version:
                raise StaleCatalog(cat["version"])
            row, before, after = plan_option_update(cat["fields"], cat["options"], key,
                                                    option_id, name, hidden, by, self.now(),
                                                    item_kind=kind)
            if row is None:
                self._catalog_write(cat)
                return cat["version"]
            self._catalog_write(cat, [], [row], True)
            self._audit_add(project_id, by, "option_updated",
                            catalog_audit_detail(key, option_id, before, after))
            return cat["version"]

    def get_rfi_data_version(self, project_id) -> str:
        with self._lock:
            rows = [r for (p, _), r in self._rfis.items() if p == project_id]
            last = max((r.row_updated_at for r in rows if r.row_updated_at), default=None)
            return f"{len(rows)}:{last.isoformat() if last else ''}"

    def list_rfis(self, project_id) -> list[dict]:
        with self._lock:
            return [copy.deepcopy(r.data) for _, r in self._live(project_id)]

    def list_custom_attributes(self, project_id) -> list[tuple[str, list]]:
        with self._lock:
            out = []
            for _, r in self._live(project_id):
                attrs = r.data.get("customAttributes")
                out.append((str(r.data.get("customIdentifier") or ""),
                            copy.deepcopy(attrs) if isinstance(attrs, list) else []))
            return out

    # ------------------------------------------------------------ locks

    @contextmanager
    def try_sync_lock(self, project_id, *, timeout=None, kind="rfi", share=None):
        if kind not in SYNC_LOCK_KINDS:
            raise ValueError(f"unknown item kind: {kind!r}")
        with self._lock:
            mutex = self._sync_locks.setdefault((project_id, kind), threading.Lock())
        if not mutex.acquire(blocking=False):
            yield None
            return
        lock = InMemoryLock()
        keys = [(project_id, kind)] + ([project_id] if kind == "rfi" else [])
        for key in keys:
            self.sync_locks_held[key] = lock
        try:
            yield lock
        finally:
            for key in keys:
                self.sync_locks_held.pop(key, None)
            mutex.release()

    # ------------------------------------------------------------ view generation

    def view_generation(self, project_id, kind="rfi") -> str:
        # RFI: conservative, one counter for the whole store, moved after every write method
        # (`_bumps_generation`) except other kinds' writes, so a missed write can only cost a
        # cache miss. Other kinds (Task 3): a digest of that kind's view inputs of the
        # project (as Postgres: only a changed row moves it). A method a test patched on the
        # instance (monkeypatch) makes it another store: part of the key.
        check_view_kind(kind)
        patched = sorted((k, id(v)) for k, v in vars(self).items()
                         if callable(v) and hasattr(type(self), k))
        with self._lock:
            if kind == "rfi":
                gen = f"{self._row_generation}{GENERATION_SEP}{self._generation}"
            else:
                gen = self._kind_generation(project_id, kind)
            return f"{gen}:{patched}" if patched else gen

    def _kind_generation(self, project_id, kind) -> str:
        """Caller holds _lock. `<rows digest>#<context digest>` of a non-RFI kind."""
        views = {vid: v for vid, v in self._views.get(project_id, {}).items()
                 if v["item_kind"] == kind}
        rows = (
            [(k, self._subs[k], self._sub_derived.get(k))
             for k in sorted(set(self._subs) | set(self._sub_derived)) if k[0] == project_id],
            sorted((k, r) for k, r in self._sub_revs.items() if k[0] == project_id),
            sorted(((v, r), d) for (p, v, r), d in self._view_decisions.items()
                   if p == project_id and v in views))
        conn = self._conns.get(project_id) or {}
        cat = self._catalogs.get((project_id, kind))
        context = (
            views, self._rules.get((project_id, kind)),
            None if cat is None else (cat["version"], cat["fields"], cat["options"]),
            sorted((n, v[0]) for (p, n), v in self._sub_lookups.items() if p == project_id),
            self._kind_state.get((project_id, kind)),
            sorted((key, v) for (p, key), v in self._config.items()
                   if p == project_id and key not in VIEW_GENERATION_SKIP_CONFIG
                   and (kind_config_key(key) == kind
                        or key in SUBMITTAL_SHARED_CONFIG_KEYS)),
            self._people.get(project_id), self._projects.get(project_id),
            conn.get("identity"), conn.get("generation"), conn.get("creds") is not None)
        return (hashlib.sha1(_canon(rows).encode("utf-8")).hexdigest() + GENERATION_SEP
                + hashlib.sha1(_canon(context).encode("utf-8")).hexdigest())

    def _row_version(self, project_id, rid: str, row: _Row) -> str:
        """A content hash of the RFI's row and derived row (Postgres: their xmin): any change
        of either changes it."""
        e = self._derived.get(project_id, {}).get(rid) or {}
        raw = repr((self._digest(row.data), self._digest(row.columns), row.first_seen_at,
                    row.became_candidate_at, row.has_detail, row.deleted_at, row.in_scope,
                    sorted((k, self._digest(v)) for k, v in e.items())))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _digest(self, value) -> str:
        """A digest of `repr(value)`, remembered for a list / dict object: the store replaces
        such values on every write (never changes them in place), so an object's digest never
        changes (the cache holds the object, so its id is never reused meanwhile)."""
        if not isinstance(value, (list, dict)):
            return repr(value)
        cache = self.__dict__.setdefault("_digest_cache", {})
        hit = cache.get(id(value))
        if hit is not None and hit[0] is value:
            return hit[1]
        if len(cache) > 100_000:
            cache.clear()
        digest = hashlib.sha1(repr(value).encode("utf-8")).hexdigest()
        cache[id(value)] = (value, digest)
        return digest

    def rfi_versions(self, project_id) -> dict[str, str]:
        with self._lock:
            return {rid: self._row_version(project_id, rid, r)
                    for rid, r in self._live(project_id)}

    def rfi_rows_versioned(self, project_id, ids) -> dict:
        with self._lock:
            want = None if ids is None else {str(i) for i in ids}
            return {rid: (self._row_version(project_id, rid, r),
                          self._frozen(project_id, rid, r), r.in_scope)
                    for rid, r in self._live(project_id) if want is None or rid in want}


# Methods that never move `view_generation`: reads (also every get_* / list_*) and writes
# views never read. Every other public method moves it after it ran (raised too).
_GENERATION_NEUTRAL = frozenset({
    "raw_tokens", "connection_generation", "refresh_locked", "project_row_counts",
    "member_role", "memberships", "scope_ids", "scope_rows",
    # members on the NYA firm list and the project directory (Task 3): never a view input
    "member_access", "firm_left", "list_members", "upsert_member", "set_member_initials",
    "fill_member_name", "remove_member", "assign_firm_person", "list_directory",
    "directory_person", "directory_labels", "people_stamp", "add_directory_person",
    "update_directory_person", "set_directory_initials", "set_directory_active",
    "view_rows", "view_group_counts", "view_health", "history_unread_ids", "rfi_marks",
    "detail_due", "nonterminal_without_detail", "open_without_detail",
    "candidate_ids", "open_candidates", "find_rfis_by_number", "all_ids",
    "list_live_statuses", "sync_health", "received_backlog", "stale_history_ids",
    # sync run history (migration 19): ops only, never a view input
    "begin_sync_run", "finish_sync_run", "set_sync_run_acc", "sync_run_summary",
    "prune_sync_runs",
    "try_sync_lock", "view_generation", "rfi_versions",
    "rfi_rows_versioned",
    # review rounds (migration 30): reads
    "rfi_round_inputs", "rfi_round_ids", "rfi_rounds_health", "unconfirmed_round_ids",
    # response dashboard reads
    "rfi_received", "nya_seen_accounts", "conditions_since",
    # writes no view reads
    "set_raw_tokens", "reseal_tokens", "create_oauth_state", "consume_oauth_state",
    "add_audit", "start_sync", "heartbeat", "finish_sync", "set_last_seen", "undo_last_seen",
    "copy_visits",
    "set_crawl_signatures",
    # bookkeeping views never read (`history_attempts`); a mark moves it only when it changes
    "history_attempted", "set_history_attempted", "set_history_inaccessible",
    # NYA internal columns: no view input (`create_internal_column` / `add_internal_columns`
    # move it themselves when they also write a view)
    "internal_stamp", "count_internal_values", "internal_column_values",
    "update_internal_column", "set_internal_column_archived", "set_internal_value",
    "views_owning_internal_columns", "internal_columns_converted",
    # auto-filled NYA columns (migration 32): never a view input
    "set_internal_values_bulk", "update_autofilled_values", "internal_cells_meta",
    "dismiss_autofill", "autofill_dismissed", "rfi_ids_changed_since",
    # NYA cell edit locks + live reads (migration 24): never a view input
    "add_live_listener", "acquire_cell_lock", "renew_cell_lock", "release_cell_lock",
    "take_over_cell_lock", "release_session_locks", "internal_columns_stamp",
    "internal_columns_changed_since", "internal_cells", "internal_changes_since",
    "cell_lock_health",
    # submittals (migration 22): no RFI view input; the submittal generation is Task 3's
    "upsert_submittals", "submittal_rederive_rows", "apply_submittal_derivations",
    "submittal_revision_marks",
    "set_submittal_detail", "set_submittal_detail_error", "submittal_detail_unattempted",
    "submittal_detail_due", "submittal_current_sigs", "set_submittal_files",
    "submittal_files_due", "submittal_live_ids", "mark_submittals_deleted",
    "find_submittals_by_number", "submittal_numbers", "set_submittal_scope",
    "set_submittal_lookups", "set_party_names", "set_kind_state", "set_submittal_detail_state",
    # kind-addressed reads (Task 3)
    "item_versions", "item_rows_versioned", "item_view_rows", "item_group_counts",
    "item_scope_ids", "item_health", "item_rows_live",
    # NYA firm list (migration 25): never a view input
    "firm_person", "find_firm_person", "firm_refresh_rows", "firm_initials_taken",
    "people_backfill_gaps", "apply_firm_refresh", "claim_firm_refresh", "renew_firm_refresh",
    "finish_firm_refresh", "record_firm_refresh_outcome", "firm_refresh_state",
    "set_firm_review", "set_firm_status", "set_firm_person", "add_firm_person_manual",
    "resolve_firm_link",
})
# Writes that move it themselves (`_moved`), only when they changed something: a repeated
# identical write leaves it unchanged, as in Postgres (no new row version).
_GENERATION_SELF = frozenset({
    "set_config", "merge_people", "fill_people_companies", "set_locations",
    "set_activity_results", "set_attachment_names", "set_activity_log", "set_rfi_comments",
    "mark_history_stale",
    "set_received_v2", "record_discovered", "set_catalog_names", "upsert_search_rows",
    "upsert_detail_rows", "create_internal_column", "add_internal_columns",
    "upsert_rfi_rounds", "regroup_after_rounds", "write_rounds_and_regroup",
    # Text -> Person conversion (Task 5b): rewrites views only when one lists a source
    "convert_internal_columns_to_person",
})
# Writes of RFI rows / view decisions only: they move the rows part, not the context part.
_GENERATION_ROWS_ONLY = frozenset({"mark_deleted", "decide_view_atomic",
                                   "replace_view_decisions"})
# Writes that write nothing (and so never move it) when their data argument (index after
# `self`) is empty, as the Postgres store does.
_GENERATION_EMPTY_NOOP = {"set_activity_log": 1, "set_rfi_comments": 1, "record_discovered": 2}


def force_conditions_mode(store, project_id: str, mode: str) -> None:
    """Test-only: set a project's `conditions_mode` without the store API or an audit row
    (`set_conditions_mode` refuses the retired `legacy` / `shadow`; a row still on one is made
    this way). In memory: the row; Postgres: direct SQL through the test pool."""
    _force_project_column(store, project_id, "conditions_mode", mode)


def force_highlight_source(store, project_id: str, source: str) -> None:
    """Test-only: as `force_conditions_mode`, for `highlight_source`."""
    _force_project_column(store, project_id, "highlight_source", source)


def _force_project_column(store, project_id, column, value) -> None:
    assert column in ("conditions_mode", "highlight_source")
    while not isinstance(store, InMemoryStore) and "_store" in vars(store):
        store = store._store  # a forwarding test wrapper
    if isinstance(store, InMemoryStore):
        with store._lock:
            store._projects[project_id][column] = value
            store._moved()
        return
    with store._pool.connection() as conn:
        n = conn.execute(f"UPDATE projects SET {column} = %s WHERE id = %s",
                         (value, project_id)).rowcount
    assert n == 1, project_id


def _arg(args, kwargs, index, name):
    return args[index] if len(args) > index else kwargs.get(name)


def _view_kind(store, args, kwargs) -> str:
    view = store._views.get(_arg(args, kwargs, 0, "project_id"), {}).get(
        _arg(args, kwargs, 1, "view_id"))
    return view["item_kind"] if view else "rfi"  # a deleted view's decisions stay RFI


def _views_kind(store, args, kwargs) -> str:
    views = store._views.get(_arg(args, kwargs, 0, "project_id"), {})
    kinds = {views[u[0]]["item_kind"] if u[0] in views else "rfi"
             for u in (_arg(args, kwargs, 1, "updates") or ())}
    return kinds.pop() if len(kinds) == 1 else "rfi"


def _arg_kind(store, args, kwargs) -> str:
    kind = _arg(args, kwargs, 1, "kind")
    return kind if isinstance(kind, str) else "rfi"


def _settings_kind(store, args, kwargs) -> str:
    return kind_config_key(str(_arg(args, kwargs, 1, "key"))) or "rfi"


def _settings_docs_kind(store, args, kwargs) -> str:
    kinds = {kind_config_key(str(w[0])) or "rfi" for w in (_arg(args, kwargs, 1, "writes") or ())}
    return kinds.pop() if len(kinds) == 1 else "rfi"


# The item kind a write belongs to (read before it runs): a non-RFI kind's write never moves
# the RFI counters (Task 3; its own generation is a content digest). Other writes are RFI.
_WRITE_KIND = {
    **dict.fromkeys(("create_view", "create_views_atomic", "reorder_views",
                     "create_highlight_rule", "update_highlight_rule", "delete_highlight_rule",
                     "reorder_highlight_rules", "replace_highlight_rules",
                     "update_catalog_field", "update_catalog_option"), _arg_kind),
    **dict.fromkeys(("update_view", "delete_view", "decide_view_atomic",
                     "replace_view_decisions"), _view_kind),
    "update_views": _views_kind,
    "put_settings_doc": _settings_kind,
    "put_settings_docs": _settings_docs_kind,
}


def _canon(value) -> str:
    """A repr with dict keys sorted (recursively): equal content, equal text."""
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda kv: repr(kv[0]))
        return "{" + ", ".join(f"{_canon(k)}: {_canon(v)}" for k, v in items) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_canon(v) for v in value) + "]"
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _canon(dataclasses.asdict(value))
    return repr(value)


def _bumps_generation(fn):
    empty_at = _GENERATION_EMPTY_NOOP.get(fn.__name__)
    rows_only = fn.__name__ in _GENERATION_ROWS_ONLY
    write_kind = _WRITE_KIND.get(fn.__name__)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        if empty_at is not None and len(args) > empty_at and not args[empty_at]:
            return fn(self, *args, **kwargs)
        kind = write_kind(self, args, kwargs) if write_kind is not None else "rfi"
        try:
            return fn(self, *args, **kwargs)
        finally:
            if kind == "rfi":
                self._moved(rows=rows_only)
    return wrapper


for _name, _fn in list(vars(InMemoryStore).items()):
    if (callable(_fn) and not _name.startswith("_") and not _name.startswith(("get_", "list_"))
            and _name not in _GENERATION_NEUTRAL and _name not in _GENERATION_SELF):
        setattr(InMemoryStore, _name, _bumps_generation(_fn))


# ====================================================================== http

class FakeResponse:
    def __init__(self, status_code: int, body=None, headers: dict | None = None):
        self.status_code = status_code
        self.headers = dict(headers or {})
        if body is None:
            self.content = b""
        elif isinstance(body, (bytes, bytearray)):
            self.content = bytes(body)
        elif isinstance(body, str):
            self.content = body.encode()
        else:
            self.content = jsonlib.dumps(body).encode()
            self.headers.setdefault("Content-Type", "application/json")
        self.ok = 200 <= status_code < 400

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return jsonlib.loads(self.content or b"null")

    def iter_content(self, chunk_size: int = 8192):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]

    def close(self):
        pass


class FakeHttp:
    """Route-table HTTP session. Handler(method, url, headers, params, json, data) ->
    (status, body: dict | bytes | None, headers). Handlers may raise (e.g. ConnectionError)."""

    def __init__(self):
        self._routes: list[tuple[str, str, Callable]] = []
        self._lock = threading.Lock()
        self.calls: list[dict] = []

    def route(self, method: str, path_substr: str, handler: Callable) -> "FakeHttp":
        with self._lock:
            self._routes.append((method.upper(), path_substr, handler))
        return self

    def request(self, method, url, *, headers=None, params=None, json=None, data=None,
                timeout=None, stream=False) -> FakeResponse:
        method = method.upper()
        with self._lock:
            self.calls.append({"method": method, "url": url, "headers": dict(headers or {}),
                               "params": params, "json": copy.deepcopy(json), "data": data,
                               "timeout": timeout, "stream": stream})
            handler = next((h for m, sub, h in self._routes if m == method and sub in url), None)
        if handler is None:
            raise AssertionError(f"FakeHttp: no route for {method} {url}")
        result = handler(method, url, headers or {}, params, json, data)
        if isinstance(result, FakeResponse):
            return result
        status, body, *rest = result
        return FakeResponse(status, body, rest[0] if rest else None)


# ====================================================================== ACC

DETAIL_ONLY_KEYS = ("customAttributes", "draftResponses", "previousStatus", "openedAt")
MAX_LIMIT = 200
RANGE_FIELDS = ("updatedAt", "createdAt")
_WHOLE_SECOND_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _parse_range(value) -> tuple[datetime, datetime]:
    """ACC date filters must be closed ranges 'YYYY-MM-DDTHH:MM:SSZ..YYYY-MM-DDTHH:MM:SSZ'
    (whole seconds). Anything else is rejected like ACC does, with a 400."""
    parts = value.split("..") if isinstance(value, str) else []
    if len(parts) != 2 or not all(_WHOLE_SECOND_TS.match(p) for p in parts):
        raise AccError(400, "PATTERN")
    return parse_ts(parts[0]), parse_ts(parts[1])


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def enum_mismatch_body(codes) -> str:
    """ACC's 400 body for search filter status codes it does not accept (live shape:
    `ENUM_MISMATCH params ["answeredRev2"] path filter.status`)."""
    return jsonlib.dumps({"code": "BAD_INPUT", "message": "Request validation failed",
                       "details": [{"code": "ENUM_MISMATCH", "params": [c],
                                    "message": f"No enum match for: {c}",
                                    "path": "filter.status"} for c in codes]})


class FakeAcc:
    """In-memory ACC RFI service implementing AccLike, with hooks to simulate change."""

    def __init__(self, rfis: Iterable[dict] = (), types: dict[str, str] | None = None,
                 now: Callable[[], datetime] | None = None):
        self.rfis: dict[str, dict] = {}
        self.types = dict(types or {})
        self.now = now or (lambda: datetime.now(UTC))
        self.cred_version = 1  # connection generation (see AccLike.credentials_version)
        self.fail_with: Exception | None = None  # raise this on every call when set
        self.calls: list[tuple[str, Any]] = []
        self.shift_events: list[tuple[str, str]] = []  # (deleted_id, added_id)
        self._shift_pages: set[int] = set()
        # read-only lookup sources: folder urn -> items (or an exception to raise)
        self.folders: dict[str, Any] = {}
        # rfi id -> attachment records (or an exception to raise); missing = none
        self.attachment_records: dict[str, Any] = {}
        self.locations: list[dict] = []
        self.location_error: Exception | None = None
        # rfi id -> activity entries (or an exception to raise); missing = no activity
        self.activities: dict[str, Any] = {}
        # rfi id -> comments (or an exception to raise); missing = no comments
        self.comments: dict[str, Any] = {}
        # ids ACC's search never returns (e.g. void RFIs) while direct reads still work
        self.search_omits: set[str] = set()
        # rfi id -> exception rfi_detail raises (e.g. ACC's 403 for an RFI made private)
        self.detail_errors: dict[str, Exception] = {}
        # status codes ACC's search filter accepts (None: any); others -> 400 ENUM_MISMATCH
        self.status_enum: set[str] | None = None
        # rfi id -> keys the default search row shows differently from the detail (live: open
        # RFIs with draft responses, whose search row never equals the stored detail)
        self.search_shape: dict[str, dict] = {}
        self._lock = threading.Lock()
        for r in rfis:
            self.add(r)

    # ---- hooks
    def add(self, rfi: dict) -> dict:
        with self._lock:
            self.rfis[rfi["id"]] = copy.deepcopy(rfi)
        return rfi

    def edit(self, rfi_id: str, bump: bool = True, **changes) -> dict:
        with self._lock:
            r = self.rfis[rfi_id]
            r.update(copy.deepcopy(changes))
            if bump and "updatedAt" not in changes:
                prev = parse_ts(r.get("updatedAt"))
                t = self.now()
                if prev is not None and t <= prev:
                    t = prev + timedelta(milliseconds=1)
                r["updatedAt"] = _iso(t)
            return copy.deepcopy(r)

    def delete(self, rfi_id: str) -> None:
        with self._lock:
            self.rfis[rfi_id]["_deleted"] = True

    def shift_on_page(self, n: int) -> None:
        """When page index `n` (offset // limit) is next requested, first delete the first
        matching row and add a brand-new one, so totals match but offset paging skips a row."""
        self._shift_pages.add(n)

    # ---- AccLike
    def _enter(self, name: str, arg=None):
        self.calls.append((name, copy.deepcopy(arg)))
        if self.fail_with is not None:
            raise self.fail_with

    def credentials_version(self) -> int:
        self._enter("credentials_version")
        return self.cred_version

    def rfi_types(self) -> dict[str, str]:
        self._enter("rfi_types")
        return dict(self.types)

    def folder_contents(self, folder_urn: str) -> list[dict]:
        self._enter("folder_contents", folder_urn)
        with self._lock:
            items = self.folders.get(folder_urn, [])
        if isinstance(items, BaseException):
            raise items
        return copy.deepcopy(items)

    def rfi_activities(self, rfi_id: str) -> list[dict]:
        self._enter("rfi_activities", rfi_id)
        with self._lock:
            acts = self.activities.get(rfi_id, [])
        if isinstance(acts, BaseException):
            raise acts
        return copy.deepcopy(acts)

    def rfi_comments(self, rfi_id: str) -> list[dict]:
        self._enter("rfi_comments", rfi_id)
        with self._lock:
            items = self.comments.get(rfi_id, [])
        if isinstance(items, BaseException):
            raise items
        return copy.deepcopy(items)

    def rfi_attachments(self, rfi_id: str) -> list[dict]:
        self._enter("rfi_attachments", rfi_id)
        with self._lock:
            items = self.attachment_records.get(rfi_id, [])
        if isinstance(items, BaseException):
            raise items
        return copy.deepcopy(items)

    def location_nodes(self) -> list[dict]:
        self._enter("location_nodes")
        if self.location_error is not None:
            raise self.location_error
        return copy.deepcopy(self.locations)

    def rfi_detail(self, rfi_id: str) -> dict:
        self._enter("rfi_detail", rfi_id)
        with self._lock:
            err = self.detail_errors.get(rfi_id)
            r = self.rfis.get(rfi_id)
        if err is not None:
            raise err
        with self._lock:
            if r is None or r.get("_deleted"):
                raise AccError(404, "RFI not found")
            return self._public(r)

    @staticmethod
    def _public(r: dict) -> dict:
        return {k: copy.deepcopy(v) for k, v in r.items() if not k.startswith("_")}

    def _matches(self, r: dict, flt: dict, text: str | None) -> bool:
        if r.get("_deleted"):
            return False
        if r.get("id") in self.search_omits:
            return False
        if r.get("_hidden") and not flt.get("includeHidden"):
            return False
        if "status" in flt and r.get("status") not in flt["status"]:
            return False
        if "assignedTo" in flt:
            ids = {a.get("id") for a in r.get("assignedTo") or []}
            if not ids & set(flt["assignedTo"]):
                return False
        for fld in RANGE_FIELDS:
            if fld in flt:
                lo, hi = _parse_range(flt[fld])
                v = parse_ts(r.get(fld))
                if v is None or v < lo or v > hi:
                    return False
        if text:
            hay = " ".join(str(r.get(k) or "") for k in
                           ("customIdentifier", "title", "question")).lower()
            if not all(w in hay for w in text.lower().split()):
                return False
        return True

    def search_rfis(self, body: dict) -> dict:
        self._enter("search_rfis", body)
        flt = body.get("filter") or {}
        if self.status_enum is not None:
            bad = [c for c in (flt.get("status") or []) if c not in self.status_enum]
            if bad:
                raise AccError(400, enum_mismatch_body(bad))
        for fld in RANGE_FIELDS:
            if fld in flt:
                _parse_range(flt[fld])  # AccError(400) on open/sub-second ranges
        limit = int(body.get("limit", 10))
        offset = int(body.get("offset", 0))
        if limit > MAX_LIMIT or limit < 1:
            raise AccError(400, f"limit must be 1..{MAX_LIMIT}")
        sort = (body.get("sort") or [{"field": "createdAt", "order": "ASC"}])[0]
        key, desc = sort["field"], str(sort.get("order", "ASC")).upper() == "DESC"
        with self._lock:
            def ordered():
                rows = [r for r in self.rfis.values() if self._matches(r, flt, body.get("search"))]
                rows.sort(key=lambda r: (str(r.get(key) or ""), r["id"]), reverse=desc)
                return rows

            page = offset // limit
            if page in self._shift_pages:
                self._shift_pages.discard(page)
                rows = ordered()
                if rows:
                    victim = rows[0]
                    victim["_deleted"] = True
                    t = self.now()
                    newer = max([t] + [parse_ts(r.get("createdAt")) for r in self.rfis.values()
                                       if r.get("createdAt")]) + timedelta(seconds=1)
                    added = {**self._public(victim), "id": str(uuid.uuid4()),
                             "customIdentifier": f"S{len(self.shift_events) + 1:04d}",
                             "createdAt": _iso(newer), "updatedAt": _iso(newer)}
                    self.rfis[added["id"]] = added
                    self.shift_events.append((victim["id"], added["id"]))
            rows = ordered()
            out = []
            for r in rows[offset:offset + limit]:
                pub = self._public(r)
                if body.get("fields"):
                    pub = {k: v for k, v in pub.items() if k in set(body["fields"]) | {"id"}}
                else:
                    for k in DETAIL_ONLY_KEYS:
                        pub.pop(k, None)
                    pub.update(copy.deepcopy(self.search_shape.get(r["id"], {})))
                out.append(pub)
            return {"results": out,
                    "pagination": {"limit": limit, "offset": offset, "totalResults": len(rows)}}


# ====================================================================== JWT

TEST_KID = "test-kid-1"
_TEST_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KEYS: dict[str, Any] = {TEST_KID: _TEST_KEY}


def new_signing_key(kid: str):
    """Generate and register another key (it is included in jwks())."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _KEYS[kid] = key
    return key


def make_jwt(claims: dict, key=None, kid: str | None = None) -> str:
    """RS256 token. Defaults to the module test key/kid, which jwks() publishes."""
    kid = kid or TEST_KID
    key = key or _KEYS.get(kid) or _TEST_KEY
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def jwks(kids: Iterable[str] | None = None) -> dict:
    keys = []
    for kid, key in _KEYS.items():
        if kids is not None and kid not in kids:
            continue
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        jwk.update(kid=kid, use="sig", alg="RS256")
        keys.append(jwk)
    return {"keys": keys}
