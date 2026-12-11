"""Postgres connection pool (Entra-token auth on Azure, password auth on a local database) and
versioned schema migrations."""
from __future__ import annotations

import hashlib
import re
import threading
import time
import weakref

from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

from backend.settings import DEFAULT_PG_PORT, is_local_host, loopback_hostaddr

PG_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
MIGRATION_LOCK_KEY = 2
TOKEN_REFRESH_MARGIN_SECONDS = 300

# One process-wide credential (created lazily so importing this module never touches Azure).
_credential = None
_token = None
_token_lock = threading.Lock()


def _get_credential():
    global _credential
    if _credential is None:
        from azure.identity import DefaultAzureCredential

        _credential = DefaultAzureCredential()
    return _credential


def _access_token() -> str:
    """An Entra access token for Azure Database for PostgreSQL, cached until close to expiry."""
    global _token
    with _token_lock:
        if _token is None or _token.expires_on - TOKEN_REFRESH_MARGIN_SECONDS <= time.time():
            _token = _get_credential().get_token(PG_SCOPE)
        return _token.token


def _connect_kwargs() -> dict:
    # Called by the pool for every new connection (psycopg-pool >= 3.3 accepts a callable).
    return {"password": _access_token()}


# Connections that took (or tried) a session advisory lock: only these need the reset's unlock
# round trips. Marked BEFORE the lock call, so a lock the server granted is always covered.
_session_locked: weakref.WeakSet = weakref.WeakSet()
_session_locked_mu = threading.Lock()


def mark_session_lock(conn) -> None:
    """Call before taking a session advisory lock on a pooled connection: the pool reset then
    runs `pg_advisory_unlock_all` before the connection is handed out again."""
    with _session_locked_mu:
        _session_locked.add(conn)


def _reset(conn) -> None:
    """Pool reset hook: never hand out a connection that still holds a session advisory lock.
    Only marked connections (`mark_session_lock`) can hold one; the others skip the two round
    trips. A failed unlock raises, and the pool then discards the connection (closing the
    session releases its locks)."""
    with _session_locked_mu:
        if conn not in _session_locked:
            return
        _session_locked.discard(conn)
    conn.execute("SELECT pg_advisory_unlock_all()")
    conn.commit()


def sync_pool_size(max_concurrent: int) -> int:
    """Sync pool size: each running sync holds 2 connections (its session advisory lock and
    its work), plus one spare."""
    return 2 * max_concurrent + 1


def _conninfo_and_auth(settings, options: str, *,
                       application_name: str = "ca-document-manager"):
    """(conninfo, connect kwargs). A local host (`is_local_host`): password auth with
    `pg_password` (kept out of the conninfo), `sslmode=prefer`, never an Entra token. Any other
    host is Azure: the Entra token callable and `sslmode=require`, as always."""
    host = settings.pg_host
    port = getattr(settings, "pg_port", DEFAULT_PG_PORT)
    password = getattr(settings, "pg_password", None)
    if is_local_host(host):
        if not password:
            raise RuntimeError(f"PG_PASSWORD is required for the local database {host!r}")
        # every param named (hostaddr pinned to loopback): libpq fills only missing ones
        # from PGHOSTADDR / PGPORT / PGDATABASE / PGUSER / PGOPTIONS / a PGSERVICE entry
        conninfo = make_conninfo(
            host=host, hostaddr=loopback_hostaddr(host), port=port, dbname=settings.pg_db,
            user=settings.pg_user, sslmode="prefer", application_name=application_name,
            options=options)
        return conninfo, {"password": password}
    if password:
        raise RuntimeError(f"PG_PASSWORD is set but {host!r} is not local: the Azure database"
                           " takes Entra tokens only")
    params = {"host": host}
    if port != DEFAULT_PG_PORT:
        params["port"] = port
    conninfo = make_conninfo(
        **params,
        dbname=settings.pg_db,
        user=settings.pg_user,
        sslmode="require",
        application_name=application_name,
        options=options,
    )
    return conninfo, _connect_kwargs


def make_pool(settings, max_size: int = 5, min_size: int = 1,
              statement_timeout_ms: int | None = None,
              max_idle: float = 600.0) -> ConnectionPool:
    """`statement_timeout_ms`: the session default of every connection (set once at connect,
    not a `SET LOCAL` round trip per transaction); None = the server's (no timeout).
    `max_idle`: seconds an idle connection above `min_size` stays open."""
    options = "-c TimeZone=UTC"
    if statement_timeout_ms is not None:
        options += f" -c statement_timeout={int(statement_timeout_ms)}"
    conninfo, kwargs = _conninfo_and_auth(settings, options)
    return ConnectionPool(
        conninfo,
        open=False,
        min_size=min(min_size, max_size),
        max_size=max_size,
        timeout=10,
        max_lifetime=2700,
        max_idle=max_idle,
        kwargs=kwargs,
        reset=_reset,
        name=f"cadocmgr-{settings.pg_db}",
    )


PGBOUNCER_PORT = 6432


def listen_connection(settings):
    """One autocommit connection for LISTEN (the live-update listener, `backend.live`): the
    pools' auth (password on a local host; on Azure the Entra token, fetched here once: the
    `_connect_kwargs` callable is something only `psycopg_pool` takes as is), application
    name `ca-document-manager-live`, no statement timeout. Refused on the PgBouncer port:
    LISTEN does not work through transaction pooling."""
    import psycopg

    port = int(getattr(settings, "pg_port", DEFAULT_PG_PORT) or DEFAULT_PG_PORT)
    if port == PGBOUNCER_PORT:
        raise RuntimeError(f"PG_PORT {port} looks like PgBouncer: live updates need LISTEN,"
                           " which transaction pooling does not carry; use the server's port")
    conninfo, kwargs = _conninfo_and_auth(settings, "-c TimeZone=UTC",
                                          application_name="ca-document-manager-live")
    kw = kwargs() if callable(kwargs) else dict(kwargs)
    return psycopg.connect(conninfo, autocommit=True, **kw)


# ---------------------------------------------------------------------- migrations

_MIGRATION_1 = """
CREATE TABLE acc_credentials (
    id            text PRIMARY KEY DEFAULT 'global' CHECK (id = 'global'),
    access_token  text NOT NULL,
    refresh_token text NOT NULL,
    expires_at    timestamptz NOT NULL,
    version       bigint NOT NULL
);

-- version = connection generation (bumps on replace/clear only).
-- credentials_version = last credential version handed out; kept here (not on the
-- credentials row, which is deleted on disconnect) so a version is never reused.
CREATE TABLE acc_identity (
    id                  text PRIMARY KEY DEFAULT 'global' CHECK (id = 'global'),
    user_id             text,
    name                text,
    connected           boolean NOT NULL DEFAULT false,
    version             bigint NOT NULL,
    credentials_version bigint NOT NULL DEFAULT 0
);

CREATE TABLE oauth_states (
    state         text PRIMARY KEY,
    browser_nonce text NOT NULL,
    admin_oid     text NOT NULL,
    expires_at    timestamptz NOT NULL
);

CREATE TABLE app_config (
    project_id     text NOT NULL,
    key            text NOT NULL,
    value          jsonb NOT NULL,
    row_updated_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, key)
);

CREATE TABLE review_decisions (
    project_id text NOT NULL,
    increment  int NOT NULL CHECK (increment BETWEEN 1 AND 6),
    rfi_id     text NOT NULL,
    decision   text NULL CHECK (decision IN ('accepted', 'rejected')),
    signature  text,
    version    int NOT NULL,
    decided_at timestamptz NOT NULL,
    decided_by text NOT NULL,
    PRIMARY KEY (project_id, increment, rfi_id)
);

CREATE TABLE rfis (
    project_id          text NOT NULL,
    id                  text NOT NULL,
    custom_identifier   text,
    status              text,
    assigned_ids        text[] NOT NULL DEFAULT '{}',
    rfi_type_id         text,
    created_at          timestamptz,
    acc_updated_at      timestamptz,
    first_seen_at       timestamptz NOT NULL,
    became_candidate_at timestamptz,
    last_synced_at      timestamptz NOT NULL,
    row_updated_at      timestamptz NOT NULL,
    deleted_at          timestamptz,
    has_detail          boolean NOT NULL DEFAULT false,
    data                jsonb NOT NULL,
    PRIMARY KEY (project_id, id)
);
CREATE INDEX rfis_project_status_live ON rfis (project_id, status) WHERE deleted_at IS NULL;
CREATE INDEX rfis_assigned_ids_gin ON rfis USING gin (assigned_ids);

CREATE TABLE sync_state (
    project_id       text NOT NULL,
    kind             text NOT NULL CHECK (kind IN ('incremental', 'full')),
    last_started_at  timestamptz,
    last_finished_at timestamptz,
    last_success_at  timestamptz,
    heartbeat_at     timestamptz,
    watermark        timestamptz,
    status           text,
    counts           jsonb NOT NULL DEFAULT '{}',
    warnings         jsonb NOT NULL DEFAULT '[]',
    error            text,
    PRIMARY KEY (project_id, kind)
);

CREATE TABLE user_visits (
    project_id   text NOT NULL,
    user_oid     text NOT NULL,
    view         text NOT NULL,
    last_seen_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, user_oid, view)
);
"""

# Lookups. People are per-id rows (a ranked upsert per id; no read-modify-write of one big
# blob); the attachment-crawl signature is one small row per RFI. The location map is a single
# replace-only value and lives in app_config (key "locations").
_MIGRATION_2 = """
CREATE TABLE people (
    project_id     text NOT NULL,
    user_id        text NOT NULL,
    name           text NOT NULL,
    source         text NOT NULL,
    source_rank    int NOT NULL,
    row_updated_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE attachment_crawl (
    project_id text NOT NULL,
    rfi_id     text NOT NULL,
    signature  text NOT NULL,
    crawled_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, rfi_id)
);
"""

# Activity log, attachment names, people companies, learned custom-attribute labels.
# rfi_derived: one row per RFI (activity signature + "received by NYA" time, attachment display
# names; since migration 6 also the trimmed activity entries and the comments, so not small).
# attribute_labels: option_id '' is the attribute's own name.
_MIGRATION_3 = """
ALTER TABLE people ADD COLUMN company text;

CREATE TABLE rfi_derived (
    project_id          text NOT NULL,
    rfi_id              text NOT NULL,
    activity_signature  text,
    received_at         timestamptz,
    activity_crawled_at timestamptz,
    attachment_names    jsonb,
    row_updated_at      timestamptz NOT NULL,
    PRIMARY KEY (project_id, rfi_id)
);

CREATE TABLE attribute_labels (
    project_id     text NOT NULL,
    attr_id        text NOT NULL,
    option_id      text NOT NULL DEFAULT '',
    label          text NOT NULL,
    row_updated_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, attr_id, option_id)
);
"""

# Projects, members, audit log; the connection tables are ported in place (one row per project;
# the existing 'global' row is kept as-is until register-existing relabels it).
_MIGRATION_4 = """
CREATE TABLE projects (
    id text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9-]{1,39}$'),
    name text NOT NULL,
    connector text NOT NULL CHECK (connector IN ('acc')),
    connector_settings jsonb NOT NULL DEFAULT '{}',
    item_kinds jsonb NOT NULL DEFAULT '["rfi"]',
    scope jsonb NOT NULL DEFAULT '{"kind": "assigned_to_connection", "statuses": ["open", "openRev1", "openRev2"]}',
    status text NOT NULL CHECK (status IN ('setup', 'active', 'archived')),
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL
);
CREATE TABLE project_members (
    project_id text NOT NULL REFERENCES projects(id),
    user_key text NOT NULL, entra_oid text, display_name text,
    role text NOT NULL CHECK (role IN ('pm', 'staff')),
    added_at timestamptz NOT NULL, added_by text NOT NULL,
    PRIMARY KEY (project_id, user_key)
);
CREATE INDEX project_members_oid ON project_members (entra_oid);
CREATE TABLE audit_log (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL, by_user text NOT NULL,
    project_id text, action text NOT NULL, detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_log_project_at ON audit_log (project_id, at DESC);
ALTER TABLE acc_credentials DROP CONSTRAINT acc_credentials_id_check;
ALTER TABLE acc_credentials ALTER COLUMN id DROP DEFAULT;
ALTER TABLE acc_identity DROP CONSTRAINT acc_identity_id_check;
ALTER TABLE acc_identity ALTER COLUMN id DROP DEFAULT;
ALTER TABLE acc_identity ADD COLUMN email text, ADD COLUMN connected_at timestamptz,
    ADD COLUMN connected_by text, ADD COLUMN last_error text;
ALTER TABLE oauth_states ADD COLUMN project_id text, ADD COLUMN admin_upn text;
DELETE FROM oauth_states;
"""

# The initiating admin's verified identity claims (preferred_username and upn) kept with an
# OAuth state, so the callback re-checks admin by either. Additive: existing (short-lived) rows
# keep NULL and are re-checked by admin_upn alone.
_MIGRATION_5 = """
ALTER TABLE oauth_states ADD COLUMN admin_emails text[];
"""

# RFI activity log entries (trimmed: entry + condition-builder leaves of the snapshot, see
# backend.history.trim_activity) and RFI comments, kept with their signatures. Additive:
# existing rows keep NULL (= not read yet) and are back-filled by the capped sync crawl.
_MIGRATION_6 = """
ALTER TABLE rfi_derived ADD COLUMN activity_entries jsonb,
    ADD COLUMN comments_signature text,
    ADD COLUMN comments jsonb,
    ADD COLUMN comments_crawled_at timestamptz;
"""

# Project member initials (backend/initials.py). Additive: existing members keep NULL until
# named (or backfilled). Unique per project, case-insensitively; NULLs never conflict.
# Self-contained (no dependency on any other migration), so its number can move at merge time.
_MIGRATION_MEMBER_INITIALS = """
ALTER TABLE project_members ADD COLUMN initials text;
CREATE UNIQUE INDEX project_members_initials ON project_members (project_id, upper(initials))
    WHERE initials IS NOT NULL;
"""

# Per-project field catalog (backend/catalog.py): fields and dropdown options discovered by
# sync, named by an ACC export import (name_import), by sync (name_sync) or by hand
# (name_manual), hideable; never deleted. Built-in field rows exist only once hidden. One
# version per project and item kind, bumped with every change (cache key, edit conflicts).
# Additive and self-contained (depends only on `projects` from migration 4), so its number
# can move at merge time.
_MIGRATION_FIELD_CATALOG = """
CREATE TABLE catalog_fields (
    project_id  text NOT NULL REFERENCES projects(id),
    item_kind   text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),
    field_key   text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('builtin', 'custom')),
    name_sync text, name_import text, name_manual text,
    value_kind  text NOT NULL DEFAULT 'unknown',
    hidden      boolean NOT NULL DEFAULT false,
    first_seen_at timestamptz, last_seen_at timestamptz,
    updated_at  timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, item_kind, field_key)
);
CREATE TABLE catalog_options (
    project_id text NOT NULL, item_kind text NOT NULL, field_key text NOT NULL,
    option_id  text NOT NULL,
    name_sync text, name_import text, name_manual text,
    hidden     boolean NOT NULL DEFAULT false,
    first_seen_at timestamptz, last_seen_at timestamptz,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, item_kind, field_key, option_id),
    FOREIGN KEY (project_id, item_kind, field_key) REFERENCES catalog_fields
);
CREATE TABLE catalog_versions (
    project_id text NOT NULL REFERENCES projects(id), item_kind text NOT NULL,
    version bigint NOT NULL, PRIMARY KEY (project_id, item_kind)
);
"""

# Today's scope rule ("open and assigned to the project's connected ACC user", the old upsert
# SQL), so `rfis.in_scope` starts out as the legacy candidate set and the first upsert after
# the migration does not stamp every in-scope row as newly joined.
_BACKFILL_IN_SCOPE = """
UPDATE rfis r SET in_scope = true
WHERE r.status = ANY(ARRAY['open', 'openRev1', 'openRev2'])
  AND EXISTS (SELECT 1 FROM acc_identity i
              WHERE i.id = r.project_id AND i.user_id = ANY(r.assigned_ids));
"""

# Condition builder (docs/superpowers/plans/2026-12-01-condition-builder.md): materialised
# scope, settings document versions, the per-project mode switch, received-by v2, views and
# their decisions (a separate table, so `review_decisions` keeps its key while the old
# container still writes it). Additive only: every new column has a default or is nullable.
# Self-contained (depends only on tables of migrations 1-4), so its number can move at merge.
_MIGRATION_CONDITIONS = """
ALTER TABLE rfis ADD COLUMN in_scope boolean NOT NULL DEFAULT false;
""" + _BACKFILL_IN_SCOPE + """
CREATE INDEX rfis_in_scope ON rfis (project_id) WHERE in_scope AND deleted_at IS NULL;

ALTER TABLE projects ADD COLUMN scope_version int NOT NULL DEFAULT 0,
    ADD COLUMN scope_hash text,
    ADD COLUMN conditions_mode text NOT NULL DEFAULT 'legacy'
        CHECK (conditions_mode IN ('legacy', 'shadow', 'conditions'));

ALTER TABLE rfi_derived ADD COLUMN received_at_v2 timestamptz,
    ADD COLUMN received_def_hash text;

CREATE TABLE views (
    project_id  text NOT NULL REFERENCES projects(id),
    id          text NOT NULL CHECK (id ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    item_kind   text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),
    name        text NOT NULL,
    visibility  text NOT NULL CHECK (visibility IN ('private', 'shared')),
    owner_key   text,
    filter      jsonb NOT NULL,
    base_filter jsonb,
    query       text NOT NULL DEFAULT '',
    columns     jsonb NOT NULL DEFAULT '[]',
    position    int NOT NULL DEFAULT 0,
    version     int NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL, created_by text NOT NULL,
    updated_at  timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, id),
    CHECK (visibility = 'shared' OR (owner_key IS NOT NULL AND base_filter IS NULL))
);
CREATE UNIQUE INDEX views_shared_name ON views (project_id, item_kind, lower(name))
    WHERE visibility = 'shared';
CREATE UNIQUE INDEX views_private_name ON views (project_id, item_kind, owner_key, lower(name))
    WHERE visibility = 'private';

-- No foreign key to views: decisions outlive a deleted view.
CREATE TABLE view_decisions (
    project_id text NOT NULL,
    view_id    text NOT NULL,
    rfi_id     text NOT NULL,
    decision   text NULL CHECK (decision IN ('accepted', 'rejected')),
    signature  text,
    version    int NOT NULL,
    decided_at timestamptz NOT NULL,
    decided_by text NOT NULL,
    PRIMARY KEY (project_id, view_id, rfi_id)
);
"""

# Highlight rules (docs/superpowers/specs/2026-12-01-highlight-rules-design.md): one row per
# rule, per project and item kind, in priority order (position 0 = highest), plus the
# per-project switch between the legacy flags.json path and the rules. The column is added
# with default 'legacy' so every existing project keeps today's highlights, then the default
# becomes 'rules' for projects created afterwards. Additive and self-contained (depends only
# on `projects` from migration 4).
_MIGRATION_HIGHLIGHT_RULES = """
ALTER TABLE projects ADD COLUMN highlight_source text NOT NULL DEFAULT 'legacy'
    CHECK (highlight_source IN ('legacy', 'rules'));
ALTER TABLE projects ALTER COLUMN highlight_source SET DEFAULT 'rules';

CREATE TABLE highlight_rules (
    project_id text NOT NULL REFERENCES projects(id),
    item_kind  text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),
    id         text NOT NULL,
    name       text NOT NULL,
    color      text NOT NULL,
    condition  jsonb NOT NULL,
    position   int NOT NULL,
    enabled    boolean NOT NULL DEFAULT true,
    version    int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, item_kind, id)
);
CREATE UNIQUE INDEX highlight_rules_name ON highlight_rules (project_id, item_kind, lower(name));
"""

# Attachment records (ACC's per-file records: the real name of a file stored under an internal
# name, its kind and the response it belongs to), one list per RFI in folder order next to the
# folder names. Nullable and additive: NULL = only the folder names are known.
_MIGRATION_ATTACHMENT_FILES = """
ALTER TABLE rfi_derived ADD COLUMN attachment_files jsonb;
"""

# Closed RFIs in the views (docs/superpowers/plans/2026-12-02-closed-rfis-in-views.md): the
# sticky per-RFI "NYA took part" mark, the stored view group (1 with NYA now, 2 open with
# others, 3 closed) and the detail-stale flag on rfi_derived, plus the project's involvement
# rule hash. Additive: every new column is nullable or has a default.
# The data steps keep every existing project's list unchanged at deploy: the pin stores the
# old assignee-only received rule (LEGACY_RECEIVED, as a literal: a migration never changes)
# for projects without a stored one, and the backfill marks and groups rows exactly under it.
_LEGACY_RECEIVED_JSON = (
    '{"v": 1, "kind": "rfi", "when": "first_true_in_history",'
    ' "condition": {"all": [{"field": "assignedTo", "op": "in",'
    ' "values": [{"ref": "connection"}]}]}, "fallback": ["openedAt", "createdAt"]}')

_PIN_LEGACY_RECEIVED = """
WITH pinned AS (
    INSERT INTO app_config (project_id, key, value, row_updated_at)
    SELECT p.id, 'received:rfi', jsonb_build_object('version', 1, 'value', '"""     + _LEGACY_RECEIVED_JSON + """'::jsonb), now()
    FROM projects p
    WHERE NOT EXISTS (SELECT 1 FROM app_config c
                      WHERE c.project_id = p.id AND c.key = 'received:rfi')
    ON CONFLICT (project_id, key) DO NOTHING
    RETURNING project_id, value)
INSERT INTO audit_log (at, by_user, project_id, action, detail)
SELECT now(), 'migration-12', project_id, 'received_updated',
       jsonb_build_object('before', NULL, 'after', value -> 'value')
FROM pinned;
"""

_BACKFILL_CLOSED_RFIS = """
INSERT INTO rfi_derived (project_id, rfi_id, row_updated_at)
SELECT project_id, id, now() FROM rfis
ON CONFLICT (project_id, rfi_id) DO NOTHING;

UPDATE rfi_derived d SET nya_first_seen_at = d.received_at_v2,
    nya_last_seen_at = d.received_at_v2, nya_seen_source = 'history'
WHERE d.received_at_v2 IS NOT NULL AND d.nya_first_seen_at IS NULL;

UPDATE rfi_derived d SET nya_first_seen_at = COALESCE(d.nya_first_seen_at, now()),
    nya_seen_source = COALESCE(d.nya_seen_source, 'current'), nya_last_seen_at = now()
FROM rfis r JOIN acc_identity i ON i.id = r.project_id
WHERE d.project_id = r.project_id AND d.rfi_id = r.id AND i.user_id = ANY(r.assigned_ids);

UPDATE rfi_derived d SET nya_seen_account = i.user_id
FROM acc_identity i
WHERE i.id = d.project_id AND d.nya_first_seen_at IS NOT NULL AND d.nya_seen_account IS NULL;

UPDATE rfi_derived d SET view_group = CASE
    WHEN r.status = ANY(ARRAY['closed', 'void', 'rejected']) THEN 3
    WHEN r.status = ANY(ARRAY['open', 'openRev1', 'openRev2'])
         AND EXISTS (SELECT 1 FROM acc_identity i
                     WHERE i.id = r.project_id AND i.user_id = ANY(r.assigned_ids)) THEN 1
    ELSE 2 END
FROM rfis r
WHERE d.project_id = r.project_id AND d.rfi_id = r.id;
"""

_MIGRATION_CLOSED_RFIS = """
ALTER TABLE rfi_derived ADD COLUMN nya_first_seen_at timestamptz,
    ADD COLUMN nya_last_seen_at timestamptz,
    ADD COLUMN nya_seen_source text CHECK (nya_seen_source IN ('current', 'history')),
    ADD COLUMN nya_seen_account text,
    ADD COLUMN view_group smallint CHECK (view_group IN (1, 2, 3)),
    ADD COLUMN detail_stale boolean NOT NULL DEFAULT false;

ALTER TABLE projects ADD COLUMN involvement_hash text;

CREATE INDEX rfi_derived_view_group ON rfi_derived (project_id, view_group)
    WHERE nya_first_seen_at IS NOT NULL;
""" + _PIN_LEGACY_RECEIVED + _BACKFILL_CLOSED_RFIS

# `rfi_derived.history_unread`: the activity log is not current (never read, old format: an
# object entry without `model`, or not a JSON array; `history.log_is_current`), kept by a
# trigger whenever `activity_entries` is written (old code included), so the coverage count
# (`view_health`, on every manager view request) never detoasts the logs.
_MIGRATION_HISTORY_UNREAD = """
CREATE FUNCTION rfi_log_unread(entries jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE AS $fn$
    SELECT entries IS NULL OR (CASE WHEN jsonb_typeof(entries) = 'array'
        THEN EXISTS (SELECT 1 FROM jsonb_array_elements(entries) e
                     WHERE jsonb_typeof(e) = 'object' AND NOT e ? 'model')
        ELSE true END)
$fn$;

CREATE FUNCTION rfi_derived_history_unread() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.history_unread := rfi_log_unread(NEW.activity_entries);
    RETURN NEW;
END
$fn$;

ALTER TABLE rfi_derived ADD COLUMN history_unread boolean NOT NULL DEFAULT true;

UPDATE rfi_derived SET history_unread = rfi_log_unread(activity_entries);

CREATE TRIGGER rfi_derived_history_unread_ins BEFORE INSERT ON rfi_derived
    FOR EACH ROW EXECUTE FUNCTION rfi_derived_history_unread();
CREATE TRIGGER rfi_derived_history_unread_upd BEFORE UPDATE OF activity_entries ON rfi_derived
    FOR EACH ROW EXECUTE FUNCTION rfi_derived_history_unread();
"""

# `rfi_derived.history_inaccessible_at`: when ACC last refused the RFI's activity log with "no
# view permission on rfi" (the connected account can't see the RFI). Such a row is not counted
# as unread history (`view_health.history_inaccessible` instead); a later successful read
# clears it, including old writers (the activity_entries trigger). Attempt times rotate
# capped by-id retries; observation times distinguish actual sync arrivals from rule refresh.
_MIGRATION_HISTORY_INACCESSIBLE = """
ALTER TABLE rfi_derived ADD COLUMN history_inaccessible_at timestamptz;
"""

# Migration 15: capped by-id retries rotate by `history_attempted_at`; `nya_observed_at` = when a
# sync first observed NYA on the RFI (proven arrival, never a rule-refresh stamp); any write of an
# activity log clears `history_inaccessible_at` (also from older code: trigger).
_MIGRATION_HISTORY_RETRY = """
ALTER TABLE rfi_derived ADD COLUMN history_attempted_at timestamptz,
    ADD COLUMN nya_observed_at timestamptz;

CREATE FUNCTION rfi_derived_history_accessible() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.activity_entries IS NOT NULL THEN
        NEW.history_inaccessible_at := NULL;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER rfi_derived_history_accessible_ins BEFORE INSERT ON rfi_derived
    FOR EACH ROW EXECUTE FUNCTION rfi_derived_history_accessible();
CREATE TRIGGER rfi_derived_history_accessible_upd BEFORE UPDATE OF activity_entries ON rfi_derived
    FOR EACH ROW EXECUTE FUNCTION rfi_derived_history_accessible();
"""

# Migration 16: activity-log attempt times move to their own table, outside the view inputs
# (`view_generation` sums rfi_derived's xmin: stamping attempts there emptied every view cache
# on each scheduled sync). Existing stamps are copied; `rfi_derived.history_attempted_at` stays
# (unused from here on; older code still running during a deploy may keep writing it).
_MIGRATION_HISTORY_ATTEMPTS = """
CREATE TABLE history_attempts (
    project_id   text NOT NULL,
    rfi_id       text NOT NULL,
    attempted_at timestamptz NOT NULL,
    PRIMARY KEY (project_id, rfi_id)
);

INSERT INTO history_attempts (project_id, rfi_id, attempted_at)
SELECT project_id, rfi_id, history_attempted_at FROM rfi_derived
WHERE history_attempted_at IS NOT NULL;
"""

# Migration 17: audit_log is append-only. UPDATE and DELETE are refused per row; TRUNCATE (which
# fires no row triggers) per statement, unless the transaction set cadocmgr.allow_audit_truncate =
# 'on' AND the database is a test database (db.truncate_all; the pattern is TEST_DB_PATTERN). A
# guard against code mistakes: the table owner can still disable it. A feature that must purge
# audit rows needs its own migration and the user's OK, never a dropped trigger. Additive: no
# column, no data change. lock_timeout: CREATE TRIGGER takes SHARE ROW EXCLUSIVE on audit_log;
# behind an open transaction of the old instance it would queue every audited INSERT behind it
# with no limit (migrate runs with statement_timeout = 0). With 5 s the attempt fails cleanly
# (transaction rolled back, advisory lock released in migrate's finally) and DbState retries.
_MIGRATION_AUDIT_APPEND_ONLY = """SET LOCAL lock_timeout = '5s';

CREATE FUNCTION audit_log_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'TRUNCATE'
       AND current_setting('cadocmgr.allow_audit_truncate', true) = 'on'
       AND current_database() ~ '^[a-z0-9_]*_test(_[a-z0-9_]+)?$' THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'audit_log is append-only: % refused', TG_OP
        USING ERRCODE = 'P0001',
              HINT = 'Audit rows are never changed or removed.';
END;
$$;

CREATE TRIGGER audit_log_no_update_delete BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only();
"""

# Migration 18: NYA internal columns (docs/superpowers/specs/2026-12-04-internal-columns-design.md).
# New tables only (expand). No foreign keys (like view_decisions): values outlive a deleted view
# and unregister keeps them. A value is keyed by its column only: the column row says the item
# kind and, for a view-scope column, the owning view (id + created_at: view ids can come back).
# Neither table is a view_generation input; the primary keys serve every read.
_MIGRATION_INTERNAL_COLUMNS = """
CREATE TABLE internal_columns (
    project_id      text NOT NULL,
    id              text NOT NULL CHECK (id ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    item_kind       text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),
    name            text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    type            text NOT NULL
                    CHECK (type IN ('text','notes','date','choice','yesno','number','person')),
    scope           text NOT NULL CHECK (scope IN ('view','project')),
    view_id         text NULL,
    view_created_at timestamptz NULL,
    options         jsonb NOT NULL DEFAULT '[]',
    archived_at     timestamptz NULL,
    archived_by     text NULL,
    archived_by_name text NULL,
    version         int NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL,
    created_by      text NOT NULL,
    created_by_name text NULL,
    updated_at      timestamptz NOT NULL,
    updated_by      text NOT NULL,
    updated_by_name text NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((scope = 'view') = (view_id IS NOT NULL))
);
CREATE INDEX internal_columns_view ON internal_columns (project_id, view_id)
    WHERE view_id IS NOT NULL;
CREATE TABLE internal_values (
    project_id      text NOT NULL,
    column_id       text NOT NULL,
    item_id         text NOT NULL,
    value           jsonb NULL,
    version         int NOT NULL CHECK (version >= 1),
    updated_at      timestamptz NOT NULL,
    updated_by      text NOT NULL,
    updated_by_name text NULL,
    PRIMARY KEY (project_id, column_id, item_id)
);
"""

# Migration 19: sync run history (one row per incremental/full run that passed the pick check).
# New table only (expand). Ops history, never a view input, never pins the platform project,
# kept by unregister_existing like rfis / audit_log. Paged by id (monotonic per project: runs
# start under the project's sync lock); the partial index serves the interrupt sweep.
_MIGRATION_SYNC_RUNS = """
CREATE TABLE sync_runs (
    id                  bigserial PRIMARY KEY,
    project_id          text NOT NULL,
    platform_project_id text,
    kind                text NOT NULL,
    trigger             text NOT NULL DEFAULT 'unknown',
    status              text NOT NULL DEFAULT 'running',
    started_at          timestamptz NOT NULL,
    finished_at         timestamptz,
    changed             int,
    counts              jsonb NOT NULL DEFAULT '{}',
    warnings            jsonb NOT NULL DEFAULT '[]',
    error               text,
    durations_ms        jsonb NOT NULL DEFAULT '{}',
    acc_calls           int,
    acc                 jsonb,
    app_version         text
);
CREATE INDEX sync_runs_project_id ON sync_runs (project_id, id DESC);
CREATE INDEX sync_runs_project_kind_id ON sync_runs (project_id, kind, id DESC);
CREATE INDEX sync_runs_project_kind_started ON sync_runs (project_id, kind, started_at);
CREATE INDEX sync_runs_running ON sync_runs (project_id) WHERE status = 'running';
"""

# Migration 20: Admin activity log search (cross-project keyset pages, capped counts and the
# by/action facets as recursive skip scans). Expand only: four indexes (the older
# audit_log_project_at is kept) and a nullable detail_bytes column, the decoded size of `detail`
# written with each new row (pg_store._audit), so the CSV export's byte budget sums an int instead
# of detoasting every 10 kB note (measured 1.2 s over 20,000 such rows without it); older rows
# (and rows an older instance writes during a deploy) stay NULL and are measured on read.
# lock_timeout as migration 17: ADD COLUMN / CREATE INDEX lock audit_log, so behind an open
# audited write of the old instance the attempt fails cleanly after 5 s (rolled back, nothing
# left) and DbState retries.
_MIGRATION_AUDIT_SEARCH = """SET LOCAL lock_timeout = '5s';
ALTER TABLE audit_log ADD COLUMN detail_bytes integer;
CREATE INDEX audit_log_at ON audit_log (at DESC, id DESC);
CREATE INDEX audit_log_project_at_id ON audit_log (project_id, at DESC, id DESC);
CREATE INDEX audit_log_by_at ON audit_log (by_user, at DESC, id DESC);
CREATE INDEX audit_log_action_at ON audit_log (action, at DESC, id DESC);
"""

# Migration 22: submittals (docs/superpowers/plans/2026-12-06-submittals-view.md, Data model).
# Parallel tables to the RFI ones, no foreign keys (like rfis / rfi_derived / sync_state:
# unregister_existing keeps them). `submittal_derived` holds view inputs only; the crawl
# bookkeeping (signatures, read / attempt stamps, errors, the daily last-seen stamp) lives in
# `submittal_crawl`, outside every generation, so a stamp never moves a view cache.
# `submittal_sync_state` has the sync_state columns (every sync-state reader works per kind) plus
# two submittal-only ones on the `full` row. `item_kind_state` holds a non-RFI kind's scope (its
# own version: submittal settings never touch the projects row) and the account's parties.
# `sync_runs.item_kind` tells the kinds' runs apart. The four item_kind checks are widened (a value
# added: old code keeps writing 'rfi'); NOT VALID + VALIDATE: the ADD takes its lock without a
# scan, VALIDATE scans under SHARE UPDATE EXCLUSIVE. Number 21 stays an unused gap (the people
# directory took 25); migrate() applies a missing version in list order.
# lock_timeout as migration 17: it alters four existing tables.
_MIGRATION_SUBMITTALS = """SET LOCAL lock_timeout = '5s';
CREATE TABLE submittals (
    project_id            text NOT NULL,
    id                    text NOT NULL,
    source                text NOT NULL DEFAULT 'acc',
    number                text,
    number_sort           text,
    title                 text,
    state                 text NOT NULL DEFAULT 'unknown',
    revision              int,
    spec_section          text,
    package               text,
    due_date              date,
    required_on_site_date date,
    source_updated_at     timestamptz,
    first_seen_at         timestamptz NOT NULL DEFAULT now(),
    last_synced_at        timestamptz NOT NULL DEFAULT now(),
    deleted_at            timestamptz,
    has_detail            boolean NOT NULL DEFAULT false,
    in_scope              boolean NOT NULL DEFAULT true,
    data                  jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, id)
);
CREATE INDEX submittals_number ON submittals (project_id, number);
CREATE TABLE submittal_derived (
    project_id        text NOT NULL,
    id                text NOT NULL,
    parties           jsonb NOT NULL DEFAULT '[]',
    revisions         jsonb,
    files             jsonb,
    received_at       timestamptz,
    responded_at      timestamptz,
    nya_first_seen_at timestamptz,
    nya_seen_source   text,
    nya_seen_account  text,
    nya_observed_at   timestamptz,
    nya_seen_by       jsonb,
    view_group        smallint,
    inaccessible_at   timestamptz,
    PRIMARY KEY (project_id, id)
);
CREATE INDEX submittal_derived_group ON submittal_derived (project_id, view_group)
    WHERE nya_first_seen_at IS NOT NULL;
CREATE TABLE submittal_crawl (
    project_id          text NOT NULL,
    id                  text NOT NULL,
    detail_sig          text,
    detail_read_at      timestamptz,
    detail_attempted_at timestamptz,
    detail_error        text,
    files_sig           text,
    files_read_at       timestamptz,
    files_error         text,
    nya_last_seen_at    timestamptz,
    PRIMARY KEY (project_id, id)
);
CREATE TABLE submittal_lookups (
    project_id text NOT NULL,
    list       text NOT NULL,
    data       jsonb NOT NULL DEFAULT '{}',
    read_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, list)
);
CREATE TABLE submittal_sync_state (
    project_id         text NOT NULL,
    kind               text NOT NULL CHECK (kind IN ('incremental', 'full')),
    last_started_at    timestamptz,
    last_finished_at   timestamptz,
    last_success_at    timestamptz,
    heartbeat_at       timestamptz,
    watermark          timestamptz,
    status             text,
    counts             jsonb NOT NULL DEFAULT '{}',
    warnings           jsonb NOT NULL DEFAULT '[]',
    error              text,
    detail_complete_at timestamptz,
    uncapped_detail_on date,
    PRIMARY KEY (project_id, kind)
);
CREATE TABLE item_kind_state (
    project_id         text NOT NULL,
    item_kind          text NOT NULL,
    scope              jsonb,
    scope_version      int NOT NULL DEFAULT 0,
    scope_hash         text,
    involvement_hash   text,
    account_parties    jsonb,
    company_role_known boolean,
    updated_at         timestamptz,
    updated_by         text,
    PRIMARY KEY (project_id, item_kind)
);
ALTER TABLE sync_runs ADD COLUMN item_kind text NOT NULL DEFAULT 'rfi';
CREATE INDEX sync_runs_running_kind ON sync_runs (project_id, item_kind) WHERE status = 'running';
CREATE INDEX sync_runs_project_item_kind_id ON sync_runs (project_id, item_kind, kind, id DESC);
ALTER TABLE catalog_fields DROP CONSTRAINT catalog_fields_item_kind_check,
    ADD CONSTRAINT catalog_fields_item_kind_check
        CHECK (item_kind IN ('rfi', 'submittal')) NOT VALID;
ALTER TABLE views DROP CONSTRAINT views_item_kind_check,
    ADD CONSTRAINT views_item_kind_check CHECK (item_kind IN ('rfi', 'submittal')) NOT VALID;
ALTER TABLE highlight_rules DROP CONSTRAINT highlight_rules_item_kind_check,
    ADD CONSTRAINT highlight_rules_item_kind_check
        CHECK (item_kind IN ('rfi', 'submittal')) NOT VALID;
ALTER TABLE internal_columns DROP CONSTRAINT internal_columns_item_kind_check,
    ADD CONSTRAINT internal_columns_item_kind_check
        CHECK (item_kind IN ('rfi', 'submittal')) NOT VALID;
ALTER TABLE catalog_fields VALIDATE CONSTRAINT catalog_fields_item_kind_check;
ALTER TABLE views VALIDATE CONSTRAINT views_item_kind_check;
ALTER TABLE highlight_rules VALIDATE CONSTRAINT highlight_rules_item_kind_check;
ALTER TABLE internal_columns VALIDATE CONSTRAINT internal_columns_item_kind_check;
"""

# Migration 23: the submittal file-listing attempt stamp (review fix round of migration 22's
# release). `submittal_files_due` rotates on it like the detail crawl on `detail_attempted_at`,
# so items whose listing keeps failing go behind the ones never tried. Crawl bookkeeping only
# (`submittal_crawl` is outside every generation).
_MIGRATION_SUBMITTAL_FILES_ATTEMPTS = """SET LOCAL lock_timeout = '5s';
ALTER TABLE submittal_crawl ADD COLUMN files_attempted_at timestamptz;
"""

# Migration 24: NYA cell edit leases (docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md).
# New table only (expand). Short-lived: a live row lasts seconds to minutes; expired rows are
# purged on the next acquire in the project (older than 10 min) or by the session sweep. Never
# a view input, never in internal_stamp, never in PROJECT_DATA_TABLES. holder_key = "oid|upn"
# (server only). Expiry is judged by database time (now()), never an instance's clock.
_MIGRATION_CELL_LOCKS = """
CREATE TABLE cell_locks (
    project_id   text NOT NULL,
    column_id    text NOT NULL,
    item_id      text NOT NULL,
    lease_id     text NOT NULL,
    holder_key   text NOT NULL,
    holder_name  text NULL,
    session_id   text NOT NULL,
    view_id      text NULL,
    acquired_at  timestamptz NOT NULL,
    renewed_at   timestamptz NOT NULL,
    expires_at   timestamptz NOT NULL,
    PRIMARY KEY (project_id, column_id, item_id)
);
CREATE UNIQUE INDEX cell_locks_lease ON cell_locks (lease_id);
CREATE INDEX cell_locks_session ON cell_locks (session_id);
-- Catch-up reads (internal_changes_since): decided before the first run, never added later
-- by editing this migration (council C5). New index on an existing table = expand-only.
CREATE INDEX internal_values_project_updated ON internal_values (project_id, updated_at);
"""

# Migration 25: the NYA firm list and the per-project people directory
# (docs/superpowers/plans/2026-12-05-people-directory.md; 21 stays an unused gap: submittals and
# cell locks took 22-24 first). New tables plus one nullable column (+ foreign key) on
# project_members: expand only. lock_timeout as migrations 17 and 20: the foreign keys to
# `projects` and the new column + foreign key on `project_members` take locks that wait for the
# old instance's open transactions; with `statement_timeout = 0` during `migrate` they would
# queue every later write behind them with no limit. The attempt rolls back whole and DbState
# retries. Initials invariants live in the database (deferred foreign keys; NULL skips them):
# shown firm initials are reserved for that person in `firm_initials`, a staff row's project
# override is reserved for that row in `directory_initials`. None of these tables is a view
# input. The data steps build the firm list from today's members (so the app works before any
# Entra import); they never raise on a data anomaly (`_CHECK_PEOPLE_BACKFILL` only reports).
_PEOPLE_DIRECTORY_DDL = """SET LOCAL lock_timeout = '5s';
CREATE TABLE firm_people (
    id                 text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{12}$'),
    entra_oid          text CHECK (entra_oid = lower(entra_oid)),
    oid_source         text CHECK (oid_source IN ('graph', 'csv', 'token', 'member')),
    link_candidate_oid text CHECK (link_candidate_oid = lower(link_candidate_oid)),
    link_blocked       boolean NOT NULL DEFAULT false,
    upn                text CHECK (upn = lower(upn)),
    email              text CHECK (email = lower(email)),
    display_name       text,
    given_name         text,
    surname            text,
    job_title          text,
    department         text,
    name_override      text,
    initials           text CHECK (initials = upper(initials)),
    review_state       text NOT NULL DEFAULT 'new'
                       CHECK (review_state IN ('new', 'kept', 'excluded')),
    firm_status        text NOT NULL DEFAULT 'active'
                       CHECK (firm_status IN ('active', 'inactive', 'left')),
    status_at          timestamptz,
    status_by          text,
    source             text NOT NULL CHECK (source IN ('entra', 'csv', 'member', 'manual')),
    entra_state        text NOT NULL DEFAULT 'unknown'
                       CHECK (entra_state IN ('enabled', 'disabled', 'missing', 'unknown')),
    entra_seen_at      timestamptz,
    entra_changed_at   timestamptz,
    entra_created_at   timestamptz,
    version            int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    CHECK ((status_at IS NULL) = (status_by IS NULL)),
    CHECK ((entra_oid IS NULL) = (oid_source IS NULL))
);
CREATE UNIQUE INDEX firm_people_oid ON firm_people (entra_oid) WHERE entra_oid IS NOT NULL;
CREATE INDEX firm_people_upn ON firm_people (upn) WHERE upn IS NOT NULL;
CREATE INDEX firm_people_email ON firm_people (email) WHERE email IS NOT NULL;
CREATE TABLE firm_initials (
    initials       text PRIMARY KEY CHECK (initials = upper(initials) AND initials <> ''
                                           AND char_length(initials) <= 4),
    firm_person_id text NOT NULL REFERENCES firm_people (id),
    reserved_at    timestamptz NOT NULL,
    reserved_by    text NOT NULL
);
CREATE INDEX firm_initials_person ON firm_initials (firm_person_id);
CREATE UNIQUE INDEX firm_initials_holder ON firm_initials (firm_person_id, initials);
ALTER TABLE firm_people ADD FOREIGN KEY (id, initials)
    REFERENCES firm_initials (firm_person_id, initials) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE firm_directory_sync (
    id               int PRIMARY KEY CHECK (id = 1),
    lease_holder     text,
    lease_until      timestamptz,
    last_trigger     text,
    last_started_at  timestamptz,
    last_finished_at timestamptz,
    last_status      text CHECK (last_status IN ('ok', 'warning', 'error')),
    last_error       text,
    last_counts      jsonb NOT NULL DEFAULT '{}',
    last_success_at  timestamptz
);
INSERT INTO firm_directory_sync (id) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE directory_people (
    project_id        text NOT NULL REFERENCES projects (id),
    id                text NOT NULL CHECK (id ~ '^[0-9a-f]{12}$'),
    kind              text NOT NULL CHECK (kind IN ('staff', 'outside_person', 'company')),
    firm_person_id    text REFERENCES firm_people (id),
    name              text,
    company           text,
    email             text,
    initials          text CHECK (initials = upper(initials)),
    conflict_initials text CHECK (conflict_initials = upper(conflict_initials)),
    inactive_at       timestamptz,
    inactive_by       text,
    version           int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((kind = 'staff') = (firm_person_id IS NOT NULL)),
    CHECK (kind = 'staff' OR (name IS NOT NULL AND initials IS NOT NULL)),
    CHECK (kind <> 'staff' OR (name IS NULL AND company IS NULL AND email IS NULL)),
    CHECK (kind = 'staff' OR conflict_initials IS NULL),
    CHECK ((inactive_at IS NULL) = (inactive_by IS NULL))
);
CREATE UNIQUE INDEX directory_people_staff ON directory_people (project_id, firm_person_id)
    WHERE firm_person_id IS NOT NULL;
CREATE INDEX directory_people_firm ON directory_people (firm_person_id)
    WHERE firm_person_id IS NOT NULL;
CREATE TABLE directory_initials (
    project_id  text NOT NULL,
    initials    text NOT NULL CHECK (initials = upper(initials) AND initials <> ''
                                     AND char_length(initials) <= 8),
    person_id   text NOT NULL,
    reserved_at timestamptz NOT NULL,
    reserved_by text NOT NULL,
    PRIMARY KEY (project_id, initials),
    FOREIGN KEY (project_id, person_id) REFERENCES directory_people (project_id, id)
);
CREATE INDEX directory_initials_value ON directory_initials (initials);
CREATE UNIQUE INDEX directory_initials_holder
    ON directory_initials (project_id, person_id, initials);
ALTER TABLE directory_people ADD FOREIGN KEY (project_id, id, initials)
    REFERENCES directory_initials (project_id, person_id, initials) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE project_members ADD COLUMN firm_person_id text REFERENCES firm_people (id);
CREATE INDEX project_members_firm ON project_members (firm_person_id)
    WHERE firm_person_id IS NOT NULL;
"""

# One firm person per signed-in account (by object id), then one per never-signed-in email that
# is not already a firm UPN / email. Ids are deterministic (`firm_backfill_id`; a drift-guard
# test checks this SQL against it). Existing members are known staff: review 'kept', source
# 'member', Entra state 'unknown' until the first refresh links them. Member rows are linked by
# oid, then oid-less rows by email to any firm person with that UPN / email (a signed-in row
# first, newest, then id: deterministic; a plain UPDATE ... FROM would pick an arbitrary one).
# Firm initials: each person's initials from their earliest membership with 1-4 letters /
# digits; a value another person took first stays a project-only override. Rerunnable.
_BACKFILL_FIRM_PEOPLE = """
INSERT INTO firm_people (id, entra_oid, oid_source, upn, email, display_name, review_state,
                         firm_status, source, created_at, created_by, updated_at, updated_by)
SELECT DISTINCT ON (lower(m.entra_oid))
       substr(md5('firm/oid/' || lower(m.entra_oid)), 1, 12), lower(m.entra_oid), 'member',
       lower(m.user_key), lower(m.user_key), NULLIF(m.display_name, ''), 'kept', 'active',
       'member', m.added_at, m.added_by, now(), 'migration-25'
FROM project_members m WHERE m.entra_oid IS NOT NULL AND m.entra_oid <> ''
ORDER BY lower(m.entra_oid), (m.display_name IS NULL OR m.display_name = ''), m.added_at
ON CONFLICT DO NOTHING;
INSERT INTO firm_people (id, upn, email, display_name, review_state, firm_status, source,
                         created_at, created_by, updated_at, updated_by)
SELECT DISTINCT ON (lower(m.user_key))
       substr(md5('firm/key/' || lower(m.user_key)), 1, 12), lower(m.user_key),
       lower(m.user_key), NULLIF(m.display_name, ''), 'kept', 'active', 'member', m.added_at,
       m.added_by, now(), 'migration-25'
FROM project_members m
WHERE (m.entra_oid IS NULL OR m.entra_oid = '')
  AND NOT EXISTS (SELECT 1 FROM firm_people f
                  WHERE f.upn = lower(m.user_key) OR f.email = lower(m.user_key))
ORDER BY lower(m.user_key), (m.display_name IS NULL OR m.display_name = ''), m.added_at
ON CONFLICT DO NOTHING;
UPDATE project_members m SET firm_person_id = f.id
FROM firm_people f
WHERE m.firm_person_id IS NULL AND m.entra_oid IS NOT NULL AND m.entra_oid <> ''
  AND f.entra_oid = lower(m.entra_oid);
UPDATE project_members m SET firm_person_id = c.id
FROM project_members m2
CROSS JOIN LATERAL (
    SELECT f.id FROM firm_people f
    WHERE f.upn = lower(m2.user_key) OR f.email = lower(m2.user_key)
    ORDER BY (f.entra_oid IS NOT NULL) DESC, f.created_at DESC, f.id
    LIMIT 1) c
WHERE m2.project_id = m.project_id AND m2.user_key = m.user_key
  AND (m.entra_oid IS NULL OR m.entra_oid = '') AND m.firm_person_id IS NULL;
INSERT INTO firm_initials (initials, firm_person_id, reserved_at, reserved_by)
SELECT DISTINCT ON (upper(m.initials)) upper(m.initials), m.firm_person_id, now(), 'migration-25'
FROM (SELECT DISTINCT ON (firm_person_id) firm_person_id, initials, added_at FROM project_members
      WHERE firm_person_id IS NOT NULL AND initials IS NOT NULL AND initials <> ''
        AND char_length(initials) <= 4 AND initials ~ '^[A-Za-z0-9]+$'
      ORDER BY firm_person_id, added_at, project_id) m
WHERE NOT EXISTS (SELECT 1 FROM firm_initials h WHERE h.firm_person_id = m.firm_person_id)
ORDER BY upper(m.initials), m.added_at, m.firm_person_id
ON CONFLICT DO NOTHING;
UPDATE firm_people f SET initials = i.initials
FROM firm_initials i WHERE i.firm_person_id = f.id AND f.initials IS NULL;
"""

# Every membership gets its staff directory row (id = `member_person_id(pid, key)`). Order is
# binding: (1) rows without initials; (2) each member's own stored initials (<= 8) reserved for
# its row (earliest member first), an override set only from a returned reservation whose value
# differs from the firm initials; (3) rows of members without stored initials reserve the firm
# initials; (4) a row whose wanted value is not reserved for it (held by someone else, or longer
# than 8) shows no initials and carries `conflict_initials` ("Initials needed").
_BACKFILL_DIRECTORY = """
INSERT INTO directory_people (project_id, id, kind, firm_person_id,
                              created_at, created_by, updated_at, updated_by)
SELECT m.project_id, substr(md5(m.project_id || '/' || m.user_key), 1, 12), 'staff',
       m.firm_person_id, m.added_at, m.added_by, now(), 'migration-25'
FROM project_members m WHERE m.firm_person_id IS NOT NULL
ORDER BY m.project_id, m.added_at, m.user_key
ON CONFLICT DO NOTHING;
WITH wanted AS (
    SELECT DISTINCT ON (m.project_id, upper(m.initials))
           m.project_id, upper(m.initials) AS initials, d.id AS person_id
    FROM project_members m
    JOIN directory_people d ON d.project_id = m.project_id
                           AND d.firm_person_id = m.firm_person_id
    WHERE m.initials IS NOT NULL AND m.initials <> '' AND char_length(m.initials) <= 8
    ORDER BY m.project_id, upper(m.initials), m.added_at, m.user_key),
reserved AS (
    INSERT INTO directory_initials (project_id, initials, person_id, reserved_at, reserved_by)
    SELECT project_id, initials, person_id, now(), 'migration-25' FROM wanted
    ON CONFLICT DO NOTHING
    RETURNING project_id, initials, person_id)
UPDATE directory_people d SET initials = r.initials
FROM reserved r, firm_people f
WHERE d.project_id = r.project_id AND d.id = r.person_id AND f.id = d.firm_person_id
  AND d.initials IS NULL AND r.initials IS DISTINCT FROM f.initials;
INSERT INTO directory_initials (project_id, initials, person_id, reserved_at, reserved_by)
SELECT d.project_id, f.initials, d.id, now(), 'migration-25'
FROM directory_people d
JOIN firm_people f ON f.id = d.firm_person_id
WHERE d.kind = 'staff' AND d.initials IS NULL AND d.conflict_initials IS NULL
  AND f.initials IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM directory_initials i
                  WHERE i.project_id = d.project_id AND i.person_id = d.id)
  AND NOT EXISTS (SELECT 1 FROM project_members m
                  WHERE m.project_id = d.project_id AND m.firm_person_id = d.firm_person_id
                    AND m.initials IS NOT NULL AND m.initials <> '')
ORDER BY d.project_id, d.id
ON CONFLICT DO NOTHING;
UPDATE directory_people d SET conflict_initials = w.want
FROM (SELECT DISTINCT ON (d2.project_id, d2.id) d2.project_id, d2.id,
             CASE WHEN m.initials IS NOT NULL AND m.initials <> '' THEN upper(m.initials)
                  ELSE f.initials END AS want
      FROM directory_people d2
      JOIN project_members m ON m.project_id = d2.project_id
                            AND m.firm_person_id = d2.firm_person_id
      JOIN firm_people f ON f.id = d2.firm_person_id
      WHERE d2.kind = 'staff'
      ORDER BY d2.project_id, d2.id, (m.initials IS NULL OR m.initials = ''), m.added_at) w
WHERE d.project_id = w.project_id AND d.id = w.id AND w.want IS NOT NULL
  AND d.initials IS NULL AND d.conflict_initials IS NULL
  AND NOT EXISTS (SELECT 1 FROM directory_initials i
                  WHERE i.project_id = d.project_id AND i.person_id = d.id
                    AND i.initials = w.want);
"""

# Reports, never raises: a data anomaly must not become an outage (DbState would retry forever,
# every authed route answering 503). `Store.people_backfill_gaps` reads the same counts live; the
# directory heal (`list_directory`) fixes them on the next read.
_CHECK_PEOPLE_BACKFILL = """
DO $$
DECLARE unlinked int; no_row int; not_reserved int;
BEGIN
  SELECT count(*) INTO unlinked FROM project_members WHERE firm_person_id IS NULL;
  SELECT count(*) INTO no_row FROM project_members m
  WHERE m.firm_person_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM directory_people d
      WHERE d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id);
  SELECT count(*) INTO not_reserved FROM directory_people d
  JOIN firm_people f ON f.id = d.firm_person_id
  WHERE d.kind = 'staff' AND (d.conflict_initials IS NOT NULL
     OR (d.initials IS NULL AND f.initials IS NOT NULL AND NOT EXISTS (
         SELECT 1 FROM directory_initials i
         WHERE i.project_id = d.project_id AND i.person_id = d.id
           AND i.initials = f.initials)));
  RAISE NOTICE 'migration 25: % members not linked, % without directory row, % initials not reserved',
      unlinked, no_row, not_reserved;
END $$;
"""

_MIGRATION_PEOPLE_DIRECTORY = (_PEOPLE_DIRECTORY_DDL + _BACKFILL_FIRM_PEOPLE
                               + _BACKFILL_DIRECTORY + _CHECK_PEOPLE_BACKFILL)


def firm_backfill_id(oid: str = "", key: str = "") -> str:
    """Migration 25's deterministic firm person id: by object id when there is one, else by the
    member key (both lower-cased). Must match `_BACKFILL_FIRM_PEOPLE` (drift-guard test)."""
    text = f"firm/oid/{oid.lower()}" if oid else f"firm/key/{key.lower()}"
    return hashlib.md5(text.encode()).hexdigest()[:12]


def member_person_id(project_id: str, key: str) -> str:
    """Migration 25's deterministic staff directory id of member `key` (as stored) in a project.
    Must match `_BACKFILL_DIRECTORY` (drift-guard test)."""
    return hashlib.md5(f"{project_id}/{key}".encode()).hexdigest()[:12]


# Migration 26: one row per submittal revision (docs/superpowers/plans/2026-12-06-submittals-per-revision.md).
# New table only (expand). The per-revision view inputs: the sticky NYA mark and its keys, the current
# flag, group, Received / Responded by NYA. row_key = id || '~' || revision is the table row's identity
# in view_decisions, internal_values, cell_locks and live events (all text, unchanged). Rows are never
# deleted. lock_timeout as migration 22. No REFERENCES (as 22/23).
_MIGRATION_SUBMITTAL_REVISIONS = """SET LOCAL lock_timeout = '5s';
CREATE TABLE submittal_revisions (
    project_id        text NOT NULL,
    id                text NOT NULL,
    revision          int  NOT NULL CHECK (revision >= 0),
    row_key           text GENERATED ALWAYS AS (id || '~' || revision::text) STORED,
    is_current        boolean NOT NULL DEFAULT false,
    received_at       timestamptz,
    responded_at      timestamptz,
    nya_first_seen_at timestamptz,
    nya_seen_by       jsonb,
    view_group        smallint,
    first_seen_at     timestamptz NOT NULL,
    PRIMARY KEY (project_id, id, revision)
);
CREATE UNIQUE INDEX submittal_revisions_key ON submittal_revisions (project_id, row_key);
CREATE INDEX submittal_revisions_group ON submittal_revisions (project_id, view_group)
    WHERE nya_first_seen_at IS NOT NULL;
"""


# Migration 27 (#53): `rfi_derived.open_round_at`, the start of NYA's current answer round when
# the sync saw a status change into an open status (`rfi_rules.reopen_stamp`), or the last
# reopen in the stored activity log (filled by the regroup pass). A co-reviewer RFI NYA answered
# since the round started leaves "With NYA now". Expand only: one nullable column.
_MIGRATION_OPEN_ROUND = """SET LOCAL lock_timeout = '5s';
ALTER TABLE rfi_derived ADD COLUMN open_round_at timestamptz;
"""

# Wave 3 (docs/superpowers/plans/2026-12-08-delete-project.md): a soft-deleted project keeps its
# row and data; `deleted_at` set = hidden everywhere (the store's project reads skip it).
_MIGRATION_PROJECT_DELETED = """SET LOCAL lock_timeout = '5s';
ALTER TABLE projects ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by text;
"""

# Migration 30 (docs/superpowers/plans/2026-12-09-rfi-review-rounds.md): one row per review round of
# an RFI ACC reopened after NYA answered it (`backend/rfi_rounds.py`). Rows exist only for RFIs with
# two or more rounds (round 1 = the bare RFI id as the table row's key, later rounds `<id>~<n>`);
# never deleted, never renumbered. The per-round view inputs: start (and where it came from: 'first'
# = round 1, 'log' = a reopen entry of the stored activity log, 'sync' = the sync saw the reopen),
# Received by NYA and the sticky NYA mark. A view input (`view_generation` rows part). New table +
# index only (expand); 29 and 31 are reserved by other plans. lock_timeout as migration 26.
_MIGRATION_RFI_ROUNDS = """SET LOCAL lock_timeout = '5s';
CREATE TABLE rfi_rounds (
    project_id        text NOT NULL,
    rfi_id            text NOT NULL,
    round_no          int  NOT NULL CHECK (round_no >= 1),
    started_at        timestamptz,
    start_source      text NOT NULL CHECK (start_source IN ('first', 'log', 'sync')),
    received_at       timestamptz,
    nya_first_seen_at timestamptz,
    first_seen_at     timestamptz NOT NULL,
    updated_at        timestamptz NOT NULL,
    PRIMARY KEY (project_id, rfi_id, round_no)
);
CREATE INDEX rfi_rounds_marked ON rfi_rounds (project_id, nya_first_seen_at)
    WHERE nya_first_seen_at IS NOT NULL;
"""


# Migration 32 (docs/superpowers/specs/2026-12-11-autofill-columns-design.md): auto-filled NYA
# columns. `internal_columns.autofill` = the column's rule (NULL: none); the Files type joins the
# type check. DROP / ADD CONSTRAINT takes ACCESS EXCLUSIVE on `internal_columns` for the rest of
# the transaction anyway (NOT VALID + VALIDATE does not shorten that; the table is small, and
# lock_timeout bounds the wait). Still expand-compatible: the new CHECK only widens the old one
# (every stored row passes it) and older builds never write 'files'. `internal_autofill_dismissed` =
# suggestions a person dismissed per cell (never a view input, never in `internal_stamp`). 31 stays
# reserved for the AI-filled columns plan. Expand only.
_MIGRATION_AUTOFILL = """SET LOCAL lock_timeout = '5s';
ALTER TABLE internal_columns ADD COLUMN autofill jsonb;
ALTER TABLE internal_columns DROP CONSTRAINT internal_columns_type_check,
    ADD CONSTRAINT internal_columns_type_check
        CHECK (type IN ('text','notes','date','choice','yesno','number','person','files'))
        NOT VALID;
ALTER TABLE internal_columns VALIDATE CONSTRAINT internal_columns_type_check;
CREATE TABLE internal_autofill_dismissed (
    project_id   text NOT NULL,
    column_id    text NOT NULL,
    item_id      text NOT NULL,
    value        text NOT NULL,
    dismissed_at timestamptz NOT NULL,
    dismissed_by text NOT NULL,
    PRIMARY KEY (project_id, column_id, item_id, value)
);
"""

# (version, sql). Append only; never edit an applied migration.
MIGRATIONS: list[tuple[int, str]] = [
    (1, _MIGRATION_1),
    (2, _MIGRATION_2),
    (3, _MIGRATION_3),
    (4, _MIGRATION_4),
    (5, _MIGRATION_5),
    (6, _MIGRATION_6),
    (7, _MIGRATION_MEMBER_INITIALS),
    (8, _MIGRATION_FIELD_CATALOG),
    (9, _MIGRATION_CONDITIONS),
    (10, _MIGRATION_HIGHLIGHT_RULES),
    (11, _MIGRATION_ATTACHMENT_FILES),
    (12, _MIGRATION_CLOSED_RFIS),
    (13, _MIGRATION_HISTORY_UNREAD),
    (14, _MIGRATION_HISTORY_INACCESSIBLE),
    (15, _MIGRATION_HISTORY_RETRY),
    (16, _MIGRATION_HISTORY_ATTEMPTS),
    (17, _MIGRATION_AUDIT_APPEND_ONLY),
    (18, _MIGRATION_INTERNAL_COLUMNS),
    (19, _MIGRATION_SYNC_RUNS),
    (20, _MIGRATION_AUDIT_SEARCH),
    # 21: unused gap (was reserved for the people directory, which took 25)
    (22, _MIGRATION_SUBMITTALS),
    (23, _MIGRATION_SUBMITTAL_FILES_ATTEMPTS),
    (24, _MIGRATION_CELL_LOCKS),
    (25, _MIGRATION_PEOPLE_DIRECTORY),
    (26, _MIGRATION_SUBMITTAL_REVISIONS),
    (27, _MIGRATION_OPEN_ROUND),
    (28, _MIGRATION_PROJECT_DELETED),
    # 29: reserved (Excel log import plan)
    (30, _MIGRATION_RFI_ROUNDS),
    # 31: reserved (AI-filled columns plan)
    (32, _MIGRATION_AUTOFILL),
]

DATA_TABLES = ("acc_credentials", "acc_identity", "oauth_states", "app_config",
               "review_decisions", "rfis", "sync_state", "user_visits", "people",
               "attachment_crawl", "rfi_derived", "attribute_labels", "highlight_rules", "projects",
               "project_members", "audit_log", "catalog_options", "catalog_fields",
               "catalog_versions", "views", "view_decisions", "history_attempts",
               "internal_columns", "internal_values", "sync_runs", "submittals",
               "submittal_derived", "submittal_crawl", "submittal_lookups",
               "submittal_sync_state", "item_kind_state", "cell_locks", "firm_people",
               "firm_initials", "firm_directory_sync", "directory_people", "directory_initials",
               "submittal_revisions", "rfi_rounds",
               "internal_autofill_dismissed")


def migrate(pool: ConnectionPool) -> list[int]:
    """Apply pending migrations under advisory lock 2 (safe to run concurrently from the API
    and the sync CLI). Each migration runs in its own transaction. Returns the versions applied.
    No statement timeout while migrating (the request pool sets one per connection): waiting
    for the lock and long DDL must not be cancelled; the connection's default is restored."""
    applied_now: list[int] = []
    with pool.connection() as conn:
        conn.autocommit = True
        try:
            conn.execute("SET statement_timeout = 0")
            mark_session_lock(conn)
            conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    " version int PRIMARY KEY,"
                    " applied_at timestamptz NOT NULL DEFAULT now())")
                done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
                for version, ddl in MIGRATIONS:
                    if version in done:
                        continue
                    with conn.transaction():
                        conn.execute(ddl)
                        conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)",
                                     (version,))
                    applied_now.append(version)
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        finally:
            if not conn.closed:
                try:
                    conn.execute("RESET statement_timeout")  # back to the connection default
                except Exception:  # noqa: BLE001 - the pool then drops it
                    conn.close()  # never hand out a connection without its timeout
                else:
                    conn.autocommit = False
    return applied_now


# audit_log refuses TRUNCATE (migration 17) unless the transaction set this to 'on' and the
# database is a test database (only `truncate_all` does).
AUDIT_TRUNCATE_GUC = "cadocmgr.allow_audit_truncate"
# Test database names: "<anything>_test" or "<anything>_test_<suffix>" (per-plan test databases).
# Used by truncate_all (re.fullmatch on current_database()) and, as the same literal, by the
# migration 17 trigger.
TEST_DB_PATTERN = "^[a-z0-9_]*_test(_[a-z0-9_]+)?$"


def is_test_db_name(name: str) -> bool:
    return re.fullmatch(TEST_DB_PATTERN, name or "") is not None


def truncate_all(pool: ConnectionPool) -> None:
    """Empty every data table (tests only). Keeps schema_migrations.

    Refused (RuntimeError, nothing run but the name lookup) unless the database is a test
    database (`TEST_DB_PATTERN`). Every table in the current schema, not just DATA_TABLES: a
    test database can carry tables from a newer branch's migration (with foreign keys to ours),
    and TRUNCATE refuses to empty a referenced table unless its referrers are in the same
    statement."""
    with pool.connection() as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        if not is_test_db_name(name):
            raise RuntimeError(f"truncate_all refused: {name!r} is not a test database "
                               "(name must end in _test or _test_<suffix>)")
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            " AND tablename <> %s ORDER BY tablename", ("schema_migrations",)).fetchall()]
        if tables:
            # audit_log refuses TRUNCATE unless this transaction allows it (migration 17)
            conn.execute(f"SET LOCAL {AUDIT_TRUNCATE_GUC} = 'on'")
            conn.execute(sql.SQL("TRUNCATE {}").format(
                sql.SQL(", ").join(sql.Identifier(t) for t in tables)))
