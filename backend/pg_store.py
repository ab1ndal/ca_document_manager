"""Postgres implementation of the `Store` protocol (see `backend/store.py`).

All timestamps come from the injected clock `now`, never from SQL `now()`.
"""
from __future__ import annotations

import hmac
import secrets
import threading
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, NamedTuple

import orjson
import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

from backend import cell_locks as cl
from backend import db, item_kinds, nya_parties, rfi_rounds, submittal_revisions
from backend.history import last_open_round_at, log_is_current
from backend import firm_rules as fr
from backend import internal_columns as ic
from backend import people_directory as pd
from backend import person_convert as pconv
from backend.errors import (AccAuthExpired, CellLocked, Conflict, DuplicateName, Forbidden,
                            InternalValueConflict, RulesChanged, StaleCatalog,
                            StaleInternalColumn, StaleRule, StaleSettings, StaleView,
                            TooManyLocks, ViewHasInternalColumns)
from backend.entra_people import FirmRow, RefreshPlan
from backend.initials import check_initials, unique_initials
from backend.rfi_columns import extract_columns
from backend.secrets_box import SecretBox, TokenCryptoError
from backend.store import (
    FIRM_LEASE_SECONDS,
    FIRM_REFRESH_OUTCOMES,
    FIRM_REFRESH_SOURCES,
    FirmStatusRefused,
    InitialsTaken,
    PersonConflict,
    StalePerson,
    AuditQuery,
    audit_limit,
    check_audit_ref_keys,
    DECISION_AUDIT_ACTION,
    DECISIONS,
    FIND_CANDIDATES,
    FIND_LIMIT,
    OAUTH_STATE_TTL_SECONDS,
    OPEN_STATUSES,
    STALE_SIGNATURE,
    RUNNING_HEARTBEAT_SECONDS,
    STALE_FULL_SECONDS,
    SYNC_RUN_DETAIL_KEYS,
    SYNC_RUN_KEEP_DAYS,
    SYNC_RUN_LIST_KEYS,
    SYNC_TZ_NAME,
    clip_sync_run,
    sync_run_limit,
    incremental_stale,
    SYNC_KINDS,
    TERMINAL_STATUSES,
    CONNECTION_CHANGED,
    LEGACY_CONNECTION_ID,
    PLATFORM_CONFIG_PREFIXES,
    PLATFORM_PROJECT_LOCKED,
    PROJECT_DATA_TABLES,
    SUBMITTAL_DATA_TABLES,
    CATALOG_FIELD_COLS,
    CATALOG_OPTION_COLS,
    SETTINGS_AUDIT_ACTIONS,
    VIEW_GENERATION_SKIP_CONFIG,
    GENERATION_SEP,
    UNSET,
    VIEW_COLS,
    Credentials,
    StoredRfi,
    ViewDecision,
    catalog_audit_detail,
    check_conditions_mode,
    check_email,
    check_item_kind,
    check_new_project,
    check_platform_project,
    normalize_platform_project_id,
    check_project_changes,
    check_project_name,
    check_member_name,
    check_role,
    check_settings_key,
    check_view_decisions,
    decision_audit_detail,
    clean_people,
    default_scope,
    fallback_in_scope,
    fallback_involved,
    view_group,
    round_start,
    answered_as_reviewer,
    reopen_stamp,
    VIEW_GROUPS,
    IGNORED_STATUSES,
    detail_stale_after,
    enters_with_nya,
    normalize_emails,
    people_source_rank,
    plan_discovered,
    plan_field_update,
    plan_names,
    plan_new_view,
    plan_new_views,
    plan_option_update,
    plan_reorder,
    plan_view_update,
    sort_views,
    view_audit_detail,
    view_audited,
    RULE_COLS,
    check_highlight_source,
    check_rule_changes,
    plan_new_rule,
    plan_replace_rules,
    plan_rule_update,
    plan_rules_reorder,
    rule_audit,
    rule_audit_detail,
    sort_rules,
    number_key,
    number_text,
    rank_number_matches,
    KIND_STATE_COLS,
    SUBMITTAL_CRAWL_COLS,
    SUBMITTAL_DERIVED_COLS,
    SUBMITTAL_SCOPE_KEY,
    SUBMITTAL_SYNC_EXTRA_COLS,
    AUDIT_PER_KEY,
    SETTINGS_REQUIRED,
    StoredSubmittal,
    SubmittalUpsert,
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
    plan_submittal_derivation,
    rank_submittal_matches,
    submittal_stored_data,
    SUBMITTAL_HEALTH_KEYS,
    SUBMITTAL_SHARED_CONFIG_KEYS,
    SubmittalRow,
    check_view_kind,
)
from backend.submittal_rules import IGNORED_STATES as SUBMITTAL_IGNORED_STATES
from backend.submittal_rules import OPEN_STATES as SUBMITTAL_OPEN_STATES

UTC = timezone.utc
BATCH_SIZE = 500
SYNC_LOCK_CLASS = 1
INITIALS_LOCK_CLASS = 3  # per-project xact lock serialising member initials changes
SUBMITTAL_SYNC_LOCK_CLASS = 4  # the submittal sync's session lock (class 3 is never reused)
CELL_LOCK_HOLDER_CLASS = 5  # per-holder xact lock serialising cell lock acquire / take-over
# the sync lock class of each document kind (`try_sync_lock(kind=)`)
_SYNC_LOCK_CLASSES = {"rfi": SYNC_LOCK_CLASS, "submittal": SUBMITTAL_SYNC_LOCK_CLASS}
# app_config keys of a kind that name platform ids (ACC company / role ids): cleared with the
# platform lookups when the platform project changes
_PLATFORM_KIND_CONFIG_KEYS = ("nya_parties:submittal", "nya_parties", "nya_parties_known")
_OPEN = list(OPEN_STATUSES)
# A StoredRfi read: `rfis r` with its derived row's involvement columns (migration 12), so
# every query reading `_RFI_COLS` selects `FROM {_RFI_FROM}` and qualifies its rfis columns
# with `r.` (`FOR UPDATE OF r`). `_RFI_NAMES`: the same columns read back from a subquery.
_RFI_FIELDS = (("r", "data"), ("r", "first_seen_at"), ("r", "became_candidate_at"),
               ("r", "acc_updated_at"), ("r", "has_detail"), ("r", "deleted_at"),
               ("d", "view_group"), ("d", "nya_first_seen_at"), ("d", "nya_seen_source"),
               ("d", "history_inaccessible_at"), ("d", "nya_observed_at"))
# + the RFI's stored review rounds (migration 30) as one JSON array (NULL = none), round order
# a round's log read (`RfiRound.log_read`): the RFI's activity log (current format) stored
# at/after the round was first seen; over `rfis r` + `rfi_derived d` and a round `x`
_LOG_READ_SQL = ("COALESCE(NOT d.history_unread AND d.activity_crawled_at >= x.first_seen_at,"
                 " false)")
_RFI_ROUNDS_SQL = ("(SELECT jsonb_agg(jsonb_build_array(x.round_no, x.started_at, x.start_source,"
                   " x.received_at, x.nya_first_seen_at, x.first_seen_at, "
                   + _LOG_READ_SQL + ") ORDER BY x.round_no)"
                   " FROM rfi_rounds x WHERE x.project_id = r.project_id AND x.rfi_id = r.id)")
_RFI_NAMES = ", ".join(col for _, col in _RFI_FIELDS) + ", rfi_rounds_json"
_RFI_COLS = (", ".join(f"{alias}.{col}" for alias, col in _RFI_FIELDS)
             + f", {_RFI_ROUNDS_SQL} AS rfi_rounds_json")
_RFI_FROM = ("rfis r LEFT JOIN rfi_derived d"
             " ON d.project_id = r.project_id AND d.rfi_id = r.id")
# An activity log stored before entries kept `model`, or not a JSON array (old format: counts
# as unread). SQL form of `not conditions.history.log_is_current` for a non-NULL `{col}` (the
# activity_entries column); CASE keeps jsonb_array_elements off non-arrays.
_LOG_OLD_FORMAT_SQL = ("(CASE WHEN jsonb_typeof({col}) = 'array'"
                       " THEN EXISTS (SELECT 1 FROM jsonb_array_elements({col}) e"
                       " WHERE jsonb_typeof(e) = 'object' AND NOT e ? 'model')"
                       " ELSE true END)")
# SQL form of `store.is_ignored` over `{_RFI_FROM}` (draft/void or history-inaccessible); NULL-safe
# (a NULL status or a missing derived row is not ignored)
_IGNORED_SQL = ("(COALESCE(r.status IN ("
                + ", ".join(f"'{st}'" for st in IGNORED_STATUSES)
                + "), false) OR d.history_inaccessible_at IS NOT NULL)")
# The RFI's current (latest stored) round is only the sync's (`rfi_rounds.current_unconfirmed`)
_UNCONFIRMED_SQL = ("COALESCE((SELECT x.round_no > 1 AND x.start_source = 'sync'"
                    f" AND NOT {_LOG_READ_SQL}"
                    " FROM rfi_rounds x WHERE x.project_id = r.project_id AND x.rfi_id = r.id"
                    " ORDER BY x.round_no DESC LIMIT 1), false)")
# One project's (`%s`) RFIs whose latest stored round is only the sync's, as `l`
# (project_id, rfi_id): read from `rfi_rounds` only (rare rows), then joined
_LATEST_SYNC_ROUND = (
    "(SELECT * FROM (SELECT DISTINCT ON (x.rfi_id) x.project_id, x.rfi_id, x.round_no,"
    "  x.start_source, x.first_seen_at FROM rfi_rounds x WHERE x.project_id = %s"
    "  ORDER BY x.rfi_id, x.round_no DESC) y"
    " WHERE y.round_no > 1 AND y.start_source = 'sync') l")
# `view_health` (every manager view request): counts only, never reads the activity logs
# (`rfi_derived.history_unread`, migration 13, is kept by a trigger)
_VIEW_HEALTH_SQL = (
    "SELECT"
    "  count(*) FILTER (WHERE r.deleted_at IS NULL AND COALESCE(d.history_unread, true)"
    f"    AND NOT {_IGNORED_SQL}),"
    "  count(*) FILTER (WHERE r.deleted_at IS NOT NULL AND d.nya_first_seen_at IS NOT NULL"
    f"    AND NOT {_IGNORED_SQL}),"
    "  count(*) FILTER (WHERE r.deleted_at IS NULL"
    "    AND d.nya_first_seen_at IS NOT NULL AND d.view_group = 3"
    f"    AND (d.detail_stale OR NOT r.has_detail) AND NOT {_IGNORED_SQL}),"
    f"  count(*) FILTER (WHERE r.deleted_at IS NULL AND d.view_group IS NULL"
    f"    AND NOT {_IGNORED_SQL}),"
    "  count(*) FILTER (WHERE r.deleted_at IS NULL AND d.history_inaccessible_at IS NOT NULL)"
    f" FROM {_RFI_FROM} WHERE r.project_id = %s")
_CAT_TABLES = ("catalog_options", "catalog_fields", "catalog_versions")  # delete order (FK)


class _Prev(NamedTuple):
    """A stored rfis row as `_upsert` reads it before writing (with its derived columns)."""
    data: dict
    status: str | None
    deleted: bool
    view_group: int | None
    detail_stale: bool
    written_at: datetime | None  # rfis.row_updated_at: the last write of the stored row
    received_at: datetime | None  # rfi_derived.received_at_v2
    open_round_at: datetime | None


def _catalog_upsert(table: str, cols: tuple[str, ...], key: tuple[str, ...]) -> str:
    """Full-row upsert of a planned catalog row (columns are constants, never input)."""
    return (f"INSERT INTO {table} (project_id, item_kind, {', '.join(cols)})"
            f" VALUES (%(pid)s, %(kind)s, {', '.join(f'%({c})s' for c in cols)})"
            f" ON CONFLICT (project_id, item_kind, {', '.join(key)}) DO UPDATE SET "
            + ", ".join(f"{c} = excluded.{c}" for c in cols if c not in key))


_UPSERT_CATALOG_FIELD = _catalog_upsert("catalog_fields", CATALOG_FIELD_COLS, ("field_key",))
_UPSERT_CATALOG_OPTION = _catalog_upsert("catalog_options", CATALOG_OPTION_COLS,
                                         ("field_key", "option_id"))
_VIEW_SQL_COLS = ", ".join(VIEW_COLS)
_VIEW_JSON_COLS = ("filter", "base_filter", "columns")
# full-row upsert of a planned view row (columns are constants, never input)
_UPSERT_VIEW = (f"INSERT INTO views (project_id, {_VIEW_SQL_COLS})"
                f" VALUES (%(pid)s, {', '.join(f'%({c})s' for c in VIEW_COLS)})"
                " ON CONFLICT (project_id, id) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c in VIEW_COLS if c != "id"))
# decision tables -> the column keying a decision besides (project_id, rfi_id)
_DECISION_KEY = {"review_decisions": "increment", "view_decisions": "view_id"}


def _view_params(project_id: str, row: dict) -> dict:
    # None stays SQL NULL (a private view's CHECK needs `base_filter IS NULL`, not JSON null)
    return {"pid": project_id, **{c: (Jsonb(row[c]) if c in _VIEW_JSON_COLS
                                      and row[c] is not None else row[c]) for c in VIEW_COLS}}


# highlight_rules columns in RULE_COLS order (the rule dict's `kind` is `item_kind`)
_RULE_SQL_COLS = ", ".join("item_kind" if c == "kind" else c for c in RULE_COLS)
_INSERT_RULE = (f"INSERT INTO highlight_rules (project_id, {_RULE_SQL_COLS})"
                f" VALUES (%(pid)s, {', '.join(f'%({c})s' for c in RULE_COLS)})")
_RULE_NAME_INDEX = "highlight_rules_name"


def _rule_params(project_id: str, row: dict) -> dict:
    return {"pid": project_id,
            **{c: (Jsonb(row[c]) if c == "condition" else row[c]) for c in RULE_COLS}}


_SYNC_COLS = ("last_started_at", "last_finished_at", "last_success_at", "heartbeat_at",
              "watermark", "status", "counts", "warnings", "error")


def _lock_key(project_id: str) -> int:
    """crc32 of the project id as a signed int4 (pg_try_advisory_lock(int, int))."""
    c = zlib.crc32(project_id.encode("utf-8"))
    return c - (1 << 32) if c >= (1 << 31) else c


# Firm-wide initials lock: class 3 (initials) with a key no project id can produce (`#` is not
# allowed in a project id), taken before any project initials lock (`_lock_people`).
FIRM_LOCK_KEY = _lock_key("#firm")


# Migration 25's backfill gaps, read live (`people_backfill_gaps`; same counts as the
# migration's NOTICE): members not linked to a firm person, linked members without a staff
# directory row, staff rows whose effective initials are not reserved for them (or flagged).
# `firm_candidates`: the people a PM may assign (active at NYA, not left out, no active staff row
# in the project), one statement; the last column = the project's inactive staff row exists.
_FIRM_CANDIDATES_SQL = (
    "SELECT " + ", ".join(f"f.{c}" for c in fr.CANDIDATE_COLS) + ","
    " EXISTS (SELECT 1 FROM directory_people d WHERE d.project_id = %(p)s"
    "  AND d.kind = 'staff' AND d.firm_person_id = f.id)"
    " FROM firm_people f"
    " WHERE f.firm_status = 'active' AND f.review_state <> 'excluded'"
    "  AND NOT EXISTS (SELECT 1 FROM directory_people d WHERE d.project_id = %(p)s"
    "   AND d.kind = 'staff' AND d.firm_person_id = f.id AND d.inactive_at IS NULL)")
_PEOPLE_GAPS_SQL = (
    "SELECT (SELECT count(*) FROM project_members WHERE firm_person_id IS NULL),"
    " (SELECT count(*) FROM project_members m WHERE m.firm_person_id IS NOT NULL"
    "  AND NOT EXISTS (SELECT 1 FROM directory_people d WHERE d.project_id = m.project_id"
    "  AND d.firm_person_id = m.firm_person_id)),"
    " (SELECT count(*) FROM directory_people d JOIN firm_people f ON f.id = d.firm_person_id"
    "  WHERE d.kind = 'staff' AND (d.conflict_initials IS NOT NULL"
    "  OR (d.initials IS NULL AND f.initials IS NOT NULL AND NOT EXISTS ("
    "  SELECT 1 FROM directory_initials i WHERE i.project_id = d.project_id"
    "  AND i.person_id = d.id AND i.initials = f.initials))))")


def _like_prefix(text: str) -> str:
    """A LIKE pattern (ESCAPE '!') matching values that start with `text` literally."""
    return text.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def _rfi(row) -> StoredRfi:
    (data, first_seen, became, updated, has_detail, deleted, group, nya_first, nya_src,
     hidden_at, observed_at, rounds) = row
    return StoredRfi(data=data, first_seen_at=first_seen, became_candidate_at=became,
                     acc_updated_at=updated, has_detail=has_detail, deleted_at=deleted,
                     view_group=group, nya_first_seen_at=nya_first, nya_seen_source=nya_src,
                     history_inaccessible_at=hidden_at, nya_observed_at=observed_at,
                     rounds=rfi_rounds.rounds_from_json(rounds) if rounds else ())


def _creds(row, box: SecretBox) -> Credentials | None:
    if row is None:
        return None
    return Credentials(access_token=box.open(row[0]), refresh_token=box.open(row[1]),
                       expires_at=row[2], version=int(row[3]))


_PROJECT_KEYS = ("id", "name", "connector", "connector_settings", "item_kinds", "scope",
                 "status", "created_at", "created_by", "updated_at", "updated_by",
                 "scope_version", "scope_hash", "conditions_mode", "highlight_source",
                 "involvement_hash")
_PROJECT_COLS = ", ".join(_PROJECT_KEYS)


def _project(row) -> dict:
    return dict(zip(_PROJECT_KEYS, row))


# --- members on the firm list (Task 3; docs/superpowers/plans/2026-12-05-people-directory.md)

# A staff row needing the heal's initials step (R3.2): no override, and either no flagged clash
# while the value it should show (its member's stored initials, else the firm initials) is not
# reserved for it as such, or a flagged firm-initials clash (no stored initials: the heal derives
# a project-only override). `stored` = the member row's own initials (earliest non-retired row).
_SETTLE_FROM = (
    " FROM directory_people d JOIN firm_people f ON f.id = d.firm_person_id"
    " CROSS JOIN LATERAL (SELECT (SELECT upper(m.initials) FROM project_members m"
    "  WHERE m.project_id = d.project_id AND m.firm_person_id = d.firm_person_id"
    "  AND m.initials IS NOT NULL AND m.initials <> ''"
    "  ORDER BY (left(m.user_key, 7) = 'former:'), m.added_at, m.user_key LIMIT 1) AS stored) w"
    " WHERE d.project_id = %(p)s AND d.kind = 'staff' AND d.initials IS NULL"
    " AND ((d.conflict_initials IS NULL AND COALESCE(w.stored, f.initials) IS NOT NULL"
    "  AND (COALESCE(w.stored, f.initials) IS DISTINCT FROM f.initials OR NOT EXISTS ("
    "  SELECT 1 FROM directory_initials i WHERE i.project_id = d.project_id"
    "  AND i.person_id = d.id AND i.initials = f.initials)))"
    " OR (d.conflict_initials IS NOT NULL AND w.stored IS NULL AND f.initials IS NOT NULL))")
_SETTLE_SQL = ("SELECT d.id, d.firm_person_id, f.initials, w.stored, f.name_override,"
               " f.display_name, f.given_name, f.surname" + _SETTLE_FROM)
# The heal's cheap check: a member without a firm person or a staff row, or a staff row to
# settle. Normal reads find nothing and take no lock.
_HEAL_DUE_SQL = (
    "SELECT EXISTS (SELECT 1 FROM project_members m WHERE m.project_id = %(p)s"
    "  AND m.firm_person_id IS NULL)"
    " OR EXISTS (SELECT 1 FROM project_members m WHERE m.project_id = %(p)s"
    "  AND m.firm_person_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM directory_people d"
    "  WHERE d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id))"
    " OR EXISTS (SELECT 1" + _SETTLE_FROM + ")")
# Open tabs re-resolve person labels when this moves (R2.9 C19): the project's directory rows
# and reservations and every firm person (count + sum of row versions, as view_generation).
_PEOPLE_STAMP_SQL = "SELECT concat_ws('|', " + ", ".join(
    ("(SELECT count(*) || ':' || COALESCE(sum(xmin::text::bigint), 0)"
     f" FROM {t} WHERE {w})") for t, w in (
        ("directory_people", "project_id = %(p)s"),
        ("directory_initials", "project_id = %(p)s"),
        ("firm_people", "true"))) + ")"
# Sign-in matching (R3.1 / R3.4), one statement per request. `me` = the firm row holding the
# token's object id. With `me`, "left" is its status only; without, the email branches run
# against firm rows with no object id (or a users-file one with that UPN, S9) that are not
# blocked. A member row matches by its object id, by `me`, by email while it has no firm
# person (an old-code invite), or (no `me`) through an email-matched firm person.
_ACCESS_CTE = (
    "WITH me AS (SELECT f.id, f.firm_status FROM firm_people f"
    "  WHERE %(oid)s <> '' AND f.entra_oid = %(oid)s),"
    " eml AS (SELECT f.id, f.firm_status, f.review_state FROM firm_people f"
    "  WHERE NOT EXISTS (SELECT 1 FROM me) AND NOT f.link_blocked"
    "  AND ((f.entra_oid IS NULL AND (f.upn = ANY(%(keys)s) OR f.email = ANY(%(keys)s)))"
    "   OR (%(oid)s <> '' AND f.oid_source = 'csv' AND f.upn = ANY(%(keys)s)))) ")
_LEFT_EXPR = ("CASE WHEN EXISTS (SELECT 1 FROM me)"
              " THEN EXISTS (SELECT 1 FROM me WHERE me.firm_status = 'left')"
              " ELSE EXISTS (SELECT 1 FROM eml WHERE eml.firm_status = 'left') END")
_NO_OID = "(m.entra_oid IS NULL OR m.entra_oid = '' OR lower(m.entra_oid) = %(oid)s)"
_MEMBER_MATCH = (
    "((%(oid)s <> '' AND lower(m.entra_oid) = %(oid)s)"
    " OR m.firm_person_id = (SELECT id FROM me)"
    " OR (m.firm_person_id IS NULL AND m.user_key = ANY(%(keys)s) AND " + _NO_OID + ")"
    " OR (NOT EXISTS (SELECT 1 FROM me) AND " + _NO_OID + " AND (m.firm_person_id IN ("
    "  SELECT eml.id FROM eml WHERE eml.firm_status <> 'left'"
    "  AND eml.review_state <> 'excluded')"
    "  OR (m.user_key = ANY(%(keys)s) AND EXISTS (SELECT 1 FROM firm_people g"
    "   WHERE g.id = m.firm_person_id AND g.entra_oid IS NULL AND NOT g.link_blocked"
    "   AND g.review_state <> 'excluded' AND g.firm_status <> 'left')))))")
_MATCH_ORDER = ("(%(oid)s <> '' AND lower(m.entra_oid) IS NOT DISTINCT FROM %(oid)s) DESC,"
                " COALESCE(m.firm_person_id = (SELECT id FROM me), false) DESC, m.user_key")
_MEMBER_JOINS = (" FROM project_members m LEFT JOIN firm_people f ON f.id = m.firm_person_id"
                 " LEFT JOIN directory_people d ON d.project_id = m.project_id"
                 "  AND d.firm_person_id = m.firm_person_id")
# The project's candidate member rows, each branch on an index (`project_members_oid`, the
# primary key, `project_members_firm`); `_MEMBER_MATCH` then picks among them (one OR over all of
# a project's rows evaluated the subplans per row: 2.4 ms at 500 members). Object ids are written
# lower case (Entra issues them so); an upper-case one from old code is found in its exact form,
# and a member row of `me` through its firm person whatever its case. Duplicates are harmless
# (LIMIT 1).
_ACCESS_CANDIDATES = (
    ", cand AS (SELECT m.* FROM project_members m WHERE %(oid)s <> ''"
    "  AND m.entra_oid IN (%(oid)s, upper(%(oid)s)) AND m.project_id = %(p)s"
    " UNION ALL SELECT m.* FROM project_members m WHERE m.project_id = %(p)s"
    "  AND m.user_key = ANY(%(keys)s)"
    " UNION ALL SELECT m.* FROM project_members m WHERE m.project_id = %(p)s"
    "  AND m.firm_person_id IN (SELECT id FROM me UNION ALL SELECT id FROM eml)) ")
_MEMBER_ACCESS_SQL = (
    _ACCESS_CTE + _ACCESS_CANDIDATES + "SELECT " + _LEFT_EXPR + ", (SELECT id FROM me),"
    " x.user_key, x.role, x.entra_oid, x.display_name, x.firm_person_id, x.inactive_at,"
    " x.firm_status, x.did FROM (SELECT 1) one LEFT JOIN LATERAL (SELECT m.user_key, m.role,"
    " m.entra_oid, m.display_name, m.firm_person_id, d.inactive_at, f.firm_status, d.id AS did"
    + _MEMBER_JOINS.replace("FROM project_members m", "FROM cand m")
    + " WHERE " + _MEMBER_MATCH + " ORDER BY " + _MATCH_ORDER + " LIMIT 1) x ON true")
# The usual request (R3.1 fast path): a member row already bound to the token's object id whose
# firm person holds that id (so it is `me`). The full statement ranks such a row first (object
# id, then `me`, then key), so this is its answer; nothing found -> the full statement. Small
# enough to plan in well under a millisecond (the full one takes ~4 ms to plan).
_MEMBER_ACCESS_FAST_SQL = (
    "SELECT f.firm_status = 'left', f.id, m.user_key, m.role, m.entra_oid, m.display_name,"
    " m.firm_person_id, d.inactive_at, f.firm_status, d.id"
    " FROM project_members m JOIN firm_people f ON f.id = m.firm_person_id"
    "  AND f.entra_oid = %(oid)s"
    " LEFT JOIN directory_people d ON d.project_id = m.project_id"
    "  AND d.firm_person_id = m.firm_person_id"
    " WHERE m.project_id = %(p)s AND m.entra_oid = %(oid)s ORDER BY m.user_key LIMIT 1")
_MEMBERSHIPS_SQL = (
    _ACCESS_CTE + "SELECT DISTINCT ON (m.project_id) m.project_id, m.role, d.inactive_at,"
    " f.firm_status, " + _LEFT_EXPR + _MEMBER_JOINS + " WHERE " + _MEMBER_MATCH
    + " ORDER BY m.project_id, " + _MATCH_ORDER)
_FIRM_LEFT_SQL = _ACCESS_CTE + "SELECT " + _LEFT_EXPR


class PgSyncLock:
    """A held `pg_try_advisory_lock` on a dedicated connection."""

    def __init__(self, conn: psycopg.Connection):
        self._conn = conn

    def alive(self) -> bool:
        if self._conn.closed:
            return False
        try:
            self._conn.execute("SELECT 1").fetchone()
            return True
        except psycopg.Error:
            return False


# `view_generation`, per table: row count + the sum of the rows' `xmin` (the id of the
# transaction that wrote each row version). Any committed insert / update / delete changes it
# whatever columns the writer stamps (an update gives the row a newer xid; commit order does
# not matter, unlike max(row_updated_at)); reads and row locks (FOR UPDATE) do not.
_GEN_PART = ("(SELECT count(*) || ':' || COALESCE(sum(xmin::text::bigint), 0)"
             " FROM {t} WHERE {w})")
# Per kind (Task 3): each kind's generation reads its own items, views, decisions, rules,
# catalog and `:<kind>` config keys, plus the shared people, project row and ACC identity.
# A decision of a deleted view (no `views` row) stays in the RFI rows part, as before.
_RFI_KIND = "item_kind = 'rfi'"
_GEN_ROWS = (("rfis", "project_id = %(p)s"),
             ("rfi_derived", "project_id = %(p)s"),
             ("rfi_rounds", "project_id = %(p)s"),
             ("view_decisions", "project_id = %(p)s AND view_id NOT IN (SELECT id FROM views"
                                " WHERE project_id = %(p)s AND item_kind <> 'rfi')"))
_GEN_CONTEXT = (("review_decisions", "project_id = %(p)s"),
                ("views", f"project_id = %(p)s AND {_RFI_KIND}"),
                ("highlight_rules", f"project_id = %(p)s AND {_RFI_KIND}"),
                ("catalog_fields", f"project_id = %(p)s AND {_RFI_KIND}"),
                ("catalog_options", f"project_id = %(p)s AND {_RFI_KIND}"),
                ("catalog_versions", f"project_id = %(p)s AND {_RFI_KIND}"),
                ("attribute_labels", "project_id = %(p)s"),
                ("people", "project_id = %(p)s"),
                ("app_config", "project_id = %(p)s AND key <> ALL(%(skip)s)"
                               " AND NOT (key LIKE ANY(%(kinded)s))"),
                ("projects", "id = %(p)s"))
_SUB_KIND = "item_kind = 'submittal'"
_SUB_GEN_ROWS = (("submittals", "project_id = %(p)s"),
                 ("submittal_derived", "project_id = %(p)s"),
                 ("submittal_revisions", "project_id = %(p)s"),
                 ("view_decisions", "project_id = %(p)s AND view_id IN (SELECT id FROM views"
                                    f" WHERE project_id = %(p)s AND {_SUB_KIND})"))
_SUB_GEN_CONTEXT = (("views", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("highlight_rules", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("catalog_fields", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("catalog_options", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("catalog_versions", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("submittal_lookups", "project_id = %(p)s"),
                    ("item_kind_state", f"project_id = %(p)s AND {_SUB_KIND}"),
                    ("people", "project_id = %(p)s"),
                    ("app_config", "project_id = %(p)s AND key <> ALL(%(skip)s)"
                                   " AND (key LIKE %(suffix)s OR key = ANY(%(shared)s))"),
                    ("projects", "id = %(p)s"))
# The ACC identity by content, not row version: the token refresh (hourly) bumps only its
# `credentials_version` (tokens are no view input), which must not reset every view cache;
# any other column change (reconnect, disconnect, identity re-pick) moves it. Connection
# presence (`connected` as views read it) is the acc_credentials count.
_GEN_IDENTITY = ("(SELECT count(*) || ':' || COALESCE(md5(string_agg("
                 "(to_jsonb(i) - 'credentials_version')::text, '')), '')"
                 " FROM acc_identity i WHERE id = %(p)s)")


def _generation_sql(rows, context) -> str:
    """rows part (items, derived rows, view decisions) GENERATION_SEP context part."""
    return ("SELECT concat_ws('|', " + ", ".join(_GEN_PART.format(t=t, w=w) for t, w in rows)
            + f") || '{GENERATION_SEP}' || concat_ws('|', "
            + ", ".join(_GEN_PART.format(t=t, w=w) for t, w in context)
            + ", " + _GEN_IDENTITY
            + ", (SELECT count(*) FROM acc_credentials WHERE id = %(p)s))")


_VIEW_GENERATION_SQL = _generation_sql(_GEN_ROWS, _GEN_CONTEXT)
_SUB_GENERATION_SQL = _generation_sql(_SUB_GEN_ROWS, _SUB_GEN_CONTEXT)
# `:<kind>` config keys of the non-RFI kinds (LIKE patterns; no `_` / `%` in a kind name)
_KINDED_CONFIG = [f"%:{k}" for k in item_kinds.ALL_KINDS if k != item_kinds.RFI]
# NYA internal columns: never view inputs. Their own fingerprint (`internal_stamp`) uses the
# same count + sum(xmin) technique, so a write committing late with an older updated_at still
# changes it.
# Per kind (Task 3): columns of the kind, values joined through their column's kind.
_INTERNAL_STAMP_SQL = (
    "SELECT concat_ws('|', (SELECT count(*) || ':' || COALESCE(sum(v.xmin::text::bigint), 0)"
    " FROM internal_values v JOIN internal_columns c"
    " ON c.project_id = v.project_id AND c.id = v.column_id"
    " WHERE v.project_id = %(p)s AND c.item_kind = %(k)s), "
    + _GEN_PART.format(t="internal_columns", w="project_id = %(p)s AND item_kind = %(k)s")
    + ")")
_ICOL_SQL_COLS = ", ".join(c for c, _ in ic.COLUMN_FIELDS)
# `internal_columns_stamp`: the internal_columns half of `_INTERNAL_STAMP_SQL`
_ICOL_STAMP_SQL = "SELECT " + _GEN_PART.format(
    t="internal_columns", w="project_id = %(p)s AND item_kind = %(k)s")

# ------------------------------------------------------------------ cell locks (migration 24)
# Expiry is judged by the database's time (now()), never an instance's clock. Lock rows are
# never a view input and never in `_INTERNAL_STAMP_SQL`.
_LOCK_KEYS = ("project_id", "column_id", "item_id", "lease_id", "holder_key", "holder_name",
              "session_id", "view_id", "acquired_at", "renewed_at", "expires_at")
_LOCK_COLS = ", ".join(_LOCK_KEYS)
_LOCK_TTL = "(extract(epoch FROM expires_at - now()) * 1000)::int"
_LOCK_RET = f"{_LOCK_COLS}, {_LOCK_TTL}"
_LOCK_PK = "project_id = %(p)s AND column_id = %(c)s AND item_id = %(i)s"
_LOCK_PURGE = ("DELETE FROM cell_locks WHERE project_id = %(p)s"
               f" AND expires_at < now() - interval '{cl.LOCK_PURGE_AFTER_SECONDS} seconds'")
# one lock per session: this session + holder's other locks (any project)
_LOCK_SESSION_OTHERS = ("DELETE FROM cell_locks WHERE session_id = %(s)s AND holder_key = %(h)s"
                        f" AND NOT ({_LOCK_PK}) RETURNING {_LOCK_RET}")
# the holder's live locks in every project (`LOCK_MAX_PER_USER` is per holder_key), counted
# under the holder's xact lock (`_LOCK_HOLDER`), so two acquires can't both pass the cap
_LOCK_LIVE_COUNT = ("SELECT count(*) FROM cell_locks WHERE holder_key = %(h)s"
                    f" AND expires_at > now() AND NOT ({_LOCK_PK})")
_LOCK_HOLDER = f"SELECT pg_advisory_xact_lock({CELL_LOCK_HOLDER_CLASS}, hashtext(%(h)s))"
_LOCK_SAME = "l.session_id = excluded.session_id AND l.holder_key = excluded.holder_key"
# a live lock of the same session + holder keeps its lease and acquired_at (max hold counts
# from the first acquire); an expired row, or one of the same session past the max hold
# (reopened after a 410 max_hold, before the release landed), starts over with a new lease
_LOCK_KEEP = (f"{_LOCK_SAME} AND l.expires_at > now()"
              " AND l.acquired_at > now() - make_interval(secs => %(max)s)")
_LOCK_UPSERT = (
    f"INSERT INTO cell_locks AS l ({_LOCK_COLS})"
    " VALUES (%(p)s, %(c)s, %(i)s, %(l)s, %(h)s, %(n)s, %(s)s, %(w)s, now(), now(),"
    " now() + make_interval(secs => %(ttl)s))"
    " ON CONFLICT (project_id, column_id, item_id) DO UPDATE SET"
    f" lease_id = CASE WHEN {_LOCK_KEEP} THEN l.lease_id ELSE excluded.lease_id END,"
    " holder_key = excluded.holder_key, holder_name = excluded.holder_name,"
    " session_id = excluded.session_id, view_id = excluded.view_id,"
    f" acquired_at = CASE WHEN {_LOCK_KEEP} THEN l.acquired_at ELSE excluded.acquired_at END,"
    " renewed_at = now(), expires_at = excluded.expires_at"
    f" WHERE l.expires_at <= now() OR ({_LOCK_SAME})"
    f" RETURNING {_LOCK_RET},"
    " (extract(epoch FROM acquired_at + make_interval(secs => %(max)s) - now()) * 1000)::int")
_LOCK_LIVE_ROW = f"SELECT {_LOCK_RET} FROM cell_locks WHERE {_LOCK_PK} AND expires_at > now()"


def _lock_row(r) -> dict:
    out = dict(zip(_LOCK_KEYS, r))
    out["ttl_ms"] = int(r[len(_LOCK_KEYS)])
    return out


def _notify(conn, payload: str) -> None:
    """A live event (`cell_locks.encode` text): delivered to listeners at commit only."""
    conn.execute("SELECT pg_notify(%s, %s)", (cl.CHANNEL, payload))


# `internal_cells` / `internal_changes_since`: a stored cell (Notes as their first n + 1
# characters, as `_ICOLS_AGG`), items the store ignores left out (`_IGNORED_SQL` /
# `_SUB_IGNORED`, by the column's kind). Constants only.
_LIVE_CELL_SELECT = (
    "SELECT v.column_id, v.item_id, CASE WHEN c.type = 'notes' AND %(n)s::int IS NOT NULL"
    " THEN to_jsonb(left(v.value #>> '{}', %(n)s::int + 1)) ELSE v.value END,"
    " v.version, v.updated_at, v.updated_by_name, c.type"
    " FROM internal_values v JOIN internal_columns c"
    " ON c.project_id = v.project_id AND c.id = v.column_id"
    " WHERE v.project_id = %(p)s")
# full-row upsert of a planned column row (columns are constants, never input)
_UPSERT_ICOL = (f"INSERT INTO internal_columns (project_id, {_ICOL_SQL_COLS})"
                f" VALUES (%(pid)s, {', '.join(f'%({c})s' for c, _ in ic.COLUMN_FIELDS)})"
                " ON CONFLICT (project_id, id) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c, _ in ic.COLUMN_FIELDS if c != "id"))
# The values of the listed columns a view may show: one statement (listable + not archived
# folded in), ONE row per column (ids, versions and JSON texts each joined into one string;
# the aggregates of a group see its rows in the same order). Thousands of cells cost a few
# strings to fetch and split instead of a Python tuple per cell (measured 6.5k RFIs x 6
# columns: ~60 ms of row fetching alone). JSON text never holds a raw U+001E (jsonb output
# escapes control characters); an id holding one is caught by the length check.
# `%(n)s` (NULL = whole): Notes come as their first n + 1 characters, one extraction each
# (jsonb -> text of whole 2 kB notes was most of the read: ~130 ms for 6.5k); `_icol_values`
# cuts the ones longer than n.
# The kind is a literal per statement (`item_kinds.ALL_KINDS`, constants): the RFI text is
# today's, so callers and plans of the RFI statement keep their parameters.
_ICOLS_LISTABLE = (
    "WITH c AS MATERIALIZED (SELECT id, type FROM internal_columns"
    " WHERE project_id = %(p)s AND item_kind = 'rfi' AND id = ANY(%(cols)s)"
    " AND archived_at IS NULL"
    " AND (scope = 'project' OR (view_id = %(view)s AND view_created_at = %(created)s)))")
_ICOLS_AGG = (
    "SELECT c.id, c.type, string_agg(v.item_id, chr(30)), string_agg(v.version::text, ','),"
    " string_agg(COALESCE(CASE WHEN c.type = 'notes' AND %(n)s::int IS NOT NULL"
    " THEN to_jsonb(left(v.value #>> '{}', %(n)s::int + 1))::text ELSE v.value::text END,"
    " 'null'), chr(30))")
_INTERNAL_VALUES_SQL = (
    _ICOLS_LISTABLE + " " + _ICOLS_AGG
    + " FROM c JOIN internal_values v ON v.project_id = %(p)s AND v.column_id = c.id"
    " GROUP BY c.id, c.type")

# the same for given RFIs (a group of at most `internal_overlay.RFI_IDS_MAX` rows): one PK
# lookup per (listable column, RFI); OFFSET 0 keeps the planner from flattening the lookups
# into whole-column scans (measured: ~13 ms vs ~75 ms with `item_id = ANY(...)` for 150 RFIs x
# 6 columns on 6.5k)
_INTERNAL_VALUES_BY_ID_SQL = (
    _ICOLS_LISTABLE + " " + _ICOLS_AGG
    + " FROM c CROSS JOIN unnest(%(items)s::text[]) AS i(id)"
    " JOIN LATERAL (SELECT x.item_id, x.value, x.version FROM internal_values x"
    " WHERE x.project_id = %(p)s AND x.column_id = c.id AND x.item_id = i.id OFFSET 0) v"
    " ON true GROUP BY c.id, c.type")
# (all values, given ids) per kind; "rfi" is exactly the two statements above
_INTERNAL_VALUES_BY_KIND = {
    k: (_INTERNAL_VALUES_SQL.replace("item_kind = 'rfi'", f"item_kind = '{k}'", 1),
        _INTERNAL_VALUES_BY_ID_SQL.replace("item_kind = 'rfi'", f"item_kind = '{k}'", 1))
    for k in item_kinds.ALL_KINDS}


def _icol_values(row, preview: int | None) -> tuple[str, ic.ColumnValues]:
    """One `_INTERNAL_VALUES_SQL` row -> (column id, its cells), Notes over `preview`
    characters cut (the statement sent at most one character more)."""
    cid, type_, ids, versions, texts = row
    ids, texts = ids.split("\x1e"), texts.split("\x1e")
    versions = list(map(int, versions.split(",")))
    if not len(ids) == len(texts) == len(versions):
        raise RuntimeError(f"internal values of column {cid} did not split evenly")
    cut = set()
    if type_ == "notes" and preview is not None:
        for i, text in enumerate(texts):
            if len(text) > preview + 2:  # a JSON string text is its characters + 2 at least
                value = orjson.loads(text)
                if len(value) > preview:
                    texts[i] = orjson.dumps(value[:preview]).decode()
                    cut.add(ids[i])
    return cid, ic.ColumnValues(type_, dict(zip(ids, zip(texts, versions))), frozenset(cut))


def _icol_row(r) -> dict:
    return {api: v for (_, api), v in zip(ic.COLUMN_FIELDS, r)}


def _icol_params(project_id: str, row: dict) -> dict:
    def param(c, api):
        if c == "options":
            return Jsonb(row[api])
        if c == "autofill":  # nullable jsonb (migration 32)
            return None if row.get(api) is None else Jsonb(row[api])
        return row[api]
    return {"pid": project_id, **{c: param(c, api) for c, api in ic.COLUMN_FIELDS}}


# ------------------------------------------------------------------ submittals (migration 22)
_SUB_COL_NAMES = ("s.id", "s.data", "s.number", "s.title", "s.state", "s.revision",
                  "s.first_seen_at", "s.source_updated_at", "s.deleted_at", "s.has_detail",
                  "s.in_scope", "d.view_group", "d.nya_first_seen_at", "d.inaccessible_at")
_SUB_COLS = ", ".join(_SUB_COL_NAMES)
_SUB_FROM = ("submittals s LEFT JOIN submittal_derived d"
             " ON d.project_id = s.project_id AND d.id = s.id")
_SUB_FROM_ALL = (_SUB_FROM + " LEFT JOIN submittal_crawl c"
                 " ON c.project_id = s.project_id AND c.id = s.id")
_SUB_DERIVED_SELECT = ", ".join([*(f"d.{c}" for c in SUBMITTAL_DERIVED_COLS),
                                 *(f"c.{c}" for c in SUBMITTAL_CRAWL_COLS)])
# submittal_rules.is_ignored in SQL (constants, never input)
_SUB_IGNORED = ("(s.state IN (" + ", ".join(f"'{x}'" for x in sorted(SUBMITTAL_IGNORED_STATES))
                + ") OR d.inaccessible_at IS NOT NULL)")

# one table row of a submittal (migration 26: a revision row) is ignored: void or refused
# items blank every row, a draft item state its current row only
# (`submittal_revisions.row_ignored`; `r` = the `submittal_revisions` row)
_SUB_IGNORED_REV = ("(s.state = 'void' OR d.inaccessible_at IS NOT NULL OR (r.is_current"
                    " AND s.state IN (" + ", ".join(
                        f"'{x}'" for x in sorted(SUBMITTAL_IGNORED_STATES)) + ")))")
assert "void" in SUBMITTAL_IGNORED_STATES  # the per-row rule above names it apart

# an item's revision rows NYA took part in (any; earlier = not the current one): a draft item
# with a marked earlier row still lists that row ("Closed"), so the crawls, the coverage
# notices and Find keep it (`submittal_revisions.item_hidden`)
_SUB_REV_MARKED = ("EXISTS (SELECT 1 FROM submittal_revisions x WHERE x.project_id = s.project_id"
                   " AND x.id = s.id AND x.nya_first_seen_at IS NOT NULL{extra})")
_SUB_EARLIER_MARKED = _SUB_REV_MARKED.format(extra=" AND NOT x.is_current")
# the item is hidden from the crawls, notices and Find: void / refused, or draft with no
# marked earlier row (`submittal_revisions.item_hidden`)
_SUB_HIDDEN = ("(s.state = 'void' OR d.inaccessible_at IS NOT NULL OR (s.state IN ("
               + ", ".join(f"'{x}'" for x in sorted(SUBMITTAL_IGNORED_STATES))
               + f") AND NOT {_SUB_EARLIER_MARKED}))")

# A submittal cell is keyed by its table row (`submittal_revisions.row_key`): joined through
# the revision row, so a void item hides every row's cells and a draft item its current row's
_LIVE_NOT_IGNORED = (
    " AND NOT EXISTS (SELECT 1 FROM rfis r LEFT JOIN rfi_derived d"
    " ON d.project_id = r.project_id AND d.rfi_id = r.id WHERE c.item_kind = 'rfi'"
    f" AND r.project_id = v.project_id AND r.id = v.item_id AND {_IGNORED_SQL})"
    # a submittal cell needs its revision row, not ignored: a value keyed by a bare id
    # (written before migration 26) matches no row and is never read again
    " AND (c.item_kind <> 'submittal' OR EXISTS (SELECT 1 FROM submittal_revisions sr"
    " JOIN submittals s ON s.project_id = sr.project_id AND s.id = sr.id"
    " LEFT JOIN submittal_derived d ON d.project_id = s.project_id AND d.id = s.id"
    " WHERE sr.project_id = v.project_id AND sr.row_key = v.item_id"
    f" AND NOT {_SUB_IGNORED_REV.replace('r.is_current', 'sr.is_current')}))")
_INTERNAL_CELLS_SQL = (
    _LIVE_CELL_SELECT
    + " AND (v.column_id, v.item_id) IN (SELECT * FROM unnest(%(cs)s::text[], %(is)s::text[]))"
    + _LIVE_NOT_IGNORED)
_INTERNAL_CHANGES_SQL = (
    _LIVE_CELL_SELECT + " AND v.column_id = ANY(%(cols)s) AND v.updated_at >= %(since)s"
    + _LIVE_NOT_IGNORED
    + ' ORDER BY v.updated_at, v.column_id COLLATE "C", v.item_id COLLATE "C"'
    " LIMIT %(lim)s")


def _live_cell(r, preview: int | None) -> dict:
    cid, item, value, version, updated_at, by_name, type_ = r
    value, cut = ic.preview_text(type_, value, preview)
    return {"columnId": cid, "itemId": item, "value": value, "version": version,
            "updatedAt": updated_at, "updatedByName": by_name, "trunc": cut}


def _sql_iso(col: str) -> str:
    """`datetime.isoformat()` of a UTC timestamptz in SQL (microseconds only when non-zero)."""
    return (f"(to_char({col} AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS')"
            f" || CASE WHEN to_char({col}, 'US') <> '000000'"
            f" THEN '.' || to_char({col}, 'US') ELSE '' END || '+00:00')")


# submittal_rules.files_sig(revision, source_updated_at) / detail_sig(..., state) in SQL; equal
# to the Python strings for the UTC datetimes this store returns (`test_detail_sig_sql_matches_
# python`). The sync computes its signatures from UTC times.
_SUB_FILES_BASE = ("(COALESCE(s.revision::text, '-') || '|' || COALESCE("
                   + _sql_iso("s.source_updated_at") + ", '-'))")
_SUB_SIG = f"({_SUB_FILES_BASE} || '|' || COALESCE(s.state, '-'))"
# the record row: written only when its content (raw payload aside) or a column changed, or it
# was deleted; `xmax = 0` tells an insert from an update
_SUB_UPSERT = """
    INSERT INTO submittals AS s (project_id, id, source, number, number_sort, title, state,
        revision, spec_section, package, due_date, required_on_site_date, source_updated_at,
        first_seen_at, last_synced_at, deleted_at, has_detail, in_scope, data)
    SELECT %(pid)s, x.id, x.src, x.num, x.ns, x.title, x.state, x.rev, x.spec, x.pkg, x.due,
           x.ros, x.upd, %(now)s, %(now)s, NULL, false, x.sc, x.data
    FROM unnest(%(ids)s::text[], %(src)s::text[], %(num)s::text[], %(ns)s::text[],
                %(title)s::text[], %(state)s::text[], %(rev)s::int[], %(spec)s::text[],
                %(pkg)s::text[], %(due)s::date[], %(ros)s::date[], %(upd)s::timestamptz[],
                %(sc)s::boolean[], %(data)s::jsonb[])
         AS x(id, src, num, ns, title, state, rev, spec, pkg, due, ros, upd, sc, data)
    ON CONFLICT (project_id, id) DO UPDATE SET
        source = excluded.source, number = excluded.number, number_sort = excluded.number_sort,
        title = excluded.title, state = excluded.state, revision = excluded.revision,
        spec_section = excluded.spec_section, package = excluded.package,
        due_date = excluded.due_date, required_on_site_date = excluded.required_on_site_date,
        source_updated_at = excluded.source_updated_at, in_scope = excluded.in_scope,
        data = excluded.data, deleted_at = NULL, last_synced_at = excluded.last_synced_at
    WHERE (s.data #- '{source,raw}', s.source, s.number, s.number_sort, s.title, s.state,
           s.revision, s.spec_section, s.package, s.due_date, s.required_on_site_date,
           s.source_updated_at, s.in_scope, s.deleted_at IS NULL)
          IS DISTINCT FROM
          (excluded.data #- '{source,raw}', excluded.source, excluded.number,
           excluded.number_sort, excluded.title, excluded.state, excluded.revision,
           excluded.spec_section, excluded.package, excluded.due_date,
           excluded.required_on_site_date, excluded.source_updated_at, excluded.in_scope, true)
    RETURNING s.id, (s.xmax = 0)
"""
# `nya_seen_by` after a write: the sorted union of the stored and the new keys (NULL if none)
_SUB_SEEN_BY_UNION = (
    "(SELECT jsonb_agg(v ORDER BY v COLLATE \"C\") FROM ("
    "SELECT jsonb_array_elements_text(COALESCE(d.nya_seen_by, '[]'::jsonb))"
    " UNION SELECT jsonb_array_elements_text(COALESCE(excluded.nya_seen_by, '[]'::jsonb))"
    ") t(v))")
# the sticky mark: set once (COALESCE), never cleared by a sync
_SUB_MARK_SET = """
        nya_first_seen_at = COALESCE(d.nya_first_seen_at, excluded.nya_first_seen_at),
        nya_seen_source = CASE WHEN d.nya_first_seen_at IS NULL
            THEN excluded.nya_seen_source ELSE d.nya_seen_source END,
        nya_seen_account = CASE WHEN d.nya_first_seen_at IS NULL
            THEN excluded.nya_seen_account ELSE d.nya_seen_account END,
        nya_observed_at = COALESCE(d.nya_observed_at, excluded.nya_observed_at),
        nya_seen_by = """ + _SUB_SEEN_BY_UNION
_SUB_MARK_GUARD = ("d.nya_first_seen_at IS NULL AND excluded.nya_first_seen_at IS NULL, "
                   + _SUB_SEEN_BY_UNION)
_SUB_DERIVED_UPSERT = """
    INSERT INTO submittal_derived AS d (project_id, id, parties, view_group, nya_first_seen_at,
        nya_seen_source, nya_seen_account, nya_observed_at, nya_seen_by)
    SELECT %(pid)s, x.id, x.parties, x.g,
           CASE WHEN x.tp THEN %(now)s::timestamptz END, CASE WHEN x.tp THEN %(src)s::text END,
           CASE WHEN x.tp THEN %(user)s::text END, CASE WHEN x.tp THEN %(now)s::timestamptz END,
           x.sb
    FROM unnest(%(ids)s::text[], %(parties)s::jsonb[], %(g)s::smallint[], %(tp)s::boolean[],
                %(sb)s::jsonb[]) AS x(id, parties, g, tp, sb)
    ON CONFLICT (project_id, id) DO UPDATE SET
        parties = excluded.parties, view_group = excluded.view_group,""" + _SUB_MARK_SET + """
    WHERE (d.parties, d.view_group, d.nya_first_seen_at IS NULL, d.nya_seen_by)
          IS DISTINCT FROM (excluded.parties, excluded.view_group, """ + _SUB_MARK_GUARD + """)
    RETURNING d.id
"""
_SUB_DETAIL_UPSERT = """
    INSERT INTO submittal_derived AS d (project_id, id, parties, revisions, received_at,
        responded_at, view_group, nya_first_seen_at, nya_seen_source, nya_seen_account,
        nya_observed_at, nya_seen_by)
    VALUES (%(pid)s, %(id)s, %(parties)s, %(revs)s, %(rec)s, %(resp)s, %(g)s,
            CASE WHEN %(tp)s::boolean THEN %(now)s::timestamptz END,
            CASE WHEN %(tp)s::boolean THEN 'detail' END,
            CASE WHEN %(tp)s::boolean THEN %(user)s::text END,
            CASE WHEN %(tp)s::boolean THEN %(now)s::timestamptz END, %(sb)s)
    ON CONFLICT (project_id, id) DO UPDATE SET
        parties = excluded.parties, revisions = excluded.revisions,
        received_at = excluded.received_at, responded_at = excluded.responded_at,
        view_group = excluded.view_group, inaccessible_at = NULL,""" + _SUB_MARK_SET + """
    WHERE (d.parties, d.revisions, d.received_at, d.responded_at, d.view_group,
           d.inaccessible_at IS NULL, d.nya_first_seen_at IS NULL, d.nya_seen_by)
          IS DISTINCT FROM (excluded.parties, excluded.revisions, excluded.received_at,
           excluded.responded_at, excluded.view_group, true, """ + _SUB_MARK_GUARD + """)
    RETURNING 1
"""
# Revision rows (migration 26). The store keeps the safeguard: the mark is COALESCEd and the keys
# unioned with the stored ones; a planned undo (`unmark`) clears the mark and replaces the keys
# only by compare-and-set on the keys the plan was made from (`_SUB_REV_UNDO`, run first). Dates:
# a plan that saw no mark on a row the store has marked (a stale snapshot) keeps the stored ones.
_SUB_REV_UNION = _SUB_SEEN_BY_UNION.replace("COALESCE(d.nya_seen_by", "COALESCE(r.nya_seen_by")
assert "COALESCE(r.nya_seen_by" in _SUB_REV_UNION and "excluded.nya_seen_by" in _SUB_REV_UNION
_SUB_REV_STALE = "(excluded.nya_first_seen_at IS NULL AND r.nya_first_seen_at IS NOT NULL)"
_SUB_REV_UNNEST = (
    "unnest(%(ids)s::text[], %(revs)s::int[], %(cur)s::boolean[], %(rec)s::timestamptz[],"
    " %(resp)s::timestamptz[], %(mark)s::timestamptz[], %(sb)s::jsonb[], %(g)s::smallint[],"
    " %(um)s::boolean[], %(ex)s::jsonb[])"
    " AS x(id, rev, cur, rec, resp, mark, sb, g, um, ex)")
_SUB_REV_UNDO = (
    "UPDATE submittal_revisions r SET nya_first_seen_at = NULL, nya_seen_by = x.sb"
    f" FROM {_SUB_REV_UNNEST}"
    " WHERE r.project_id = %(pid)s AND r.id = x.id AND r.revision = x.rev AND x.um"
    " AND r.nya_first_seen_at IS NOT NULL AND r.nya_seen_by IS NOT DISTINCT FROM x.ex"
    " RETURNING r.id")
_SUB_REV_UPSERT = f"""
    INSERT INTO submittal_revisions AS r (project_id, id, revision, is_current, received_at,
        responded_at, nya_first_seen_at, nya_seen_by, view_group, first_seen_at)
    SELECT %(pid)s, x.id, x.rev, x.cur, x.rec, x.resp, x.mark, x.sb, x.g, %(now)s::timestamptz
    FROM {_SUB_REV_UNNEST}
    ON CONFLICT (project_id, id, revision) DO UPDATE SET
        is_current = excluded.is_current, view_group = excluded.view_group,
        received_at = CASE WHEN {_SUB_REV_STALE} THEN r.received_at
            ELSE excluded.received_at END,
        responded_at = CASE WHEN {_SUB_REV_STALE} THEN r.responded_at
            ELSE excluded.responded_at END,
        nya_first_seen_at = COALESCE(r.nya_first_seen_at, excluded.nya_first_seen_at),
        nya_seen_by = {_SUB_REV_UNION}
    WHERE (r.is_current, r.view_group, r.received_at, r.responded_at,
           r.nya_first_seen_at IS NULL, r.nya_seen_by)
          IS DISTINCT FROM (excluded.is_current, excluded.view_group,
           CASE WHEN {_SUB_REV_STALE} THEN r.received_at ELSE excluded.received_at END,
           CASE WHEN {_SUB_REV_STALE} THEN r.responded_at ELSE excluded.responded_at END,
           r.nya_first_seen_at IS NULL AND excluded.nya_first_seen_at IS NULL,
           {_SUB_REV_UNION})
    RETURNING r.id
"""


def _rev_params(project_id: str, pairs, now) -> dict:
    """`_SUB_REV_UPSERT` / `_SUB_REV_UNDO` parameters of `(sid, RevisionDerivation)` pairs."""
    return {
        "pid": project_id, "now": now, "ids": [sid for sid, _ in pairs],
        "revs": [int(r.revision) for _, r in pairs],
        "cur": [bool(r.is_current) for _, r in pairs],
        "rec": [r.received_at for _, r in pairs], "resp": [r.responded_at for _, r in pairs],
        "mark": [r.nya_first_seen_at for _, r in pairs],
        "sb": [_seen_by_param(r.seen_by) for _, r in pairs],
        "g": [r.view_group for _, r in pairs], "um": [bool(r.unmark) for _, r in pairs],
        "ex": [_seen_by_param(r.expected_seen_by) for _, r in pairs]}


def _write_revisions(conn, project_id: str, pairs, now) -> set[str]:
    """Write revision rows in the caller's transaction; the ids of items with a row written."""
    pairs = sorted(pairs, key=lambda p: (p[0], p[1].revision))  # stable lock order
    if not pairs:
        return set()
    params = _rev_params(project_id, pairs, now)
    done = set()
    if any(params["um"]):
        done |= {r[0] for r in conn.execute(_SUB_REV_UNDO, params).fetchall()}
    done |= {r[0] for r in conn.execute(_SUB_REV_UPSERT, params).fetchall()}
    return done


_SUB_CRAWL_DETAIL = """
    INSERT INTO submittal_crawl AS c (project_id, id, detail_sig, detail_read_at,
        detail_attempted_at, detail_error)
    VALUES (%(pid)s, %(id)s, %(sig)s, %(now)s, %(now)s, NULL)
    ON CONFLICT (project_id, id) DO UPDATE SET detail_sig = excluded.detail_sig,
        detail_read_at = excluded.detail_read_at,
        detail_attempted_at = excluded.detail_attempted_at, detail_error = NULL
"""
# the daily "still with NYA" stamp: bookkeeping, at most one write per UTC day
_SUB_LAST_SEEN = """
    INSERT INTO submittal_crawl AS c (project_id, id, nya_last_seen_at)
    SELECT %(pid)s, x.id, %(now)s FROM unnest(%(ids)s::text[]) AS x(id)
    ON CONFLICT (project_id, id) DO UPDATE SET nya_last_seen_at = excluded.nya_last_seen_at
    WHERE c.nya_last_seen_at IS NULL
       OR (c.nya_last_seen_at AT TIME ZONE 'UTC')::date
          <> (excluded.nya_last_seen_at AT TIME ZONE 'UTC')::date
"""
_SUB_DERIVE_WRITE = """
    INSERT INTO submittal_derived AS d (project_id, id, view_group, nya_first_seen_at,
        nya_seen_source, nya_seen_account, nya_observed_at, nya_seen_by, received_at,
        responded_at)
    VALUES (%(pid)s, %(id)s, %(g)s, %(mark)s, %(src)s, %(acct)s, %(obs)s, %(sb)s, %(rec)s,
            %(resp)s)
    ON CONFLICT (project_id, id) DO UPDATE SET view_group = excluded.view_group,
        nya_first_seen_at = excluded.nya_first_seen_at,
        nya_seen_source = excluded.nya_seen_source,
        nya_seen_account = excluded.nya_seen_account,
        nya_observed_at = excluded.nya_observed_at, nya_seen_by = excluded.nya_seen_by,
        received_at = excluded.received_at, responded_at = excluded.responded_at
"""
_SUB_SYNC_COLS = (*("last_started_at", "last_finished_at", "last_success_at", "heartbeat_at",
                    "watermark", "status", "counts", "warnings", "error"),
                  *SUBMITTAL_SYNC_EXTRA_COLS)


def _submittal(row) -> StoredSubmittal:
    return StoredSubmittal(*row)


def _sub_derived(row) -> dict:
    return dict(zip((*SUBMITTAL_DERIVED_COLS, *SUBMITTAL_CRAWL_COLS), row))


def _seen_by_param(keys):
    """`nya_seen_by` as a parameter: a sorted JSON list, SQL NULL when empty."""
    keys = sorted(set(keys or ()))
    return Jsonb(keys) if keys else None


# The view path's submittal row (Task 3): the record without `source.raw` + the derived view
# inputs, in one joined read (`_sub_row` builds every `SubmittalRow`: bulk, single, decision)
_SUB_ROW_COLS = ", ".join([
    *("s.data #- '{source,raw}'" if c == "s.data" else c for c in _SUB_COL_NAMES),
    "d.parties", "d.revisions", "d.received_at", "d.responded_at",
    "COALESCE(jsonb_array_length(d.files), 0)",
    "ARRAY(SELECT f.e->>'name' FROM jsonb_array_elements(COALESCE(d.files, '[]'::jsonb))"
    " WITH ORDINALITY AS f(e, n) WHERE jsonb_typeof(f.e->'name') = 'string' ORDER BY f.n)"])
# `submittals` + `submittal_derived` row versions (never `submittal_crawl`)
_SUB_ROW_VERSION = "s.xmin::text || ':' || COALESCE(d.xmin::text, '0')"
# the view list: live AND in_scope AND marked AND grouped AND not ignored
_SUB_VIEW_WHERE = ("s.project_id = %(pid)s AND s.deleted_at IS NULL AND s.in_scope"
                   " AND d.nya_first_seen_at IS NOT NULL AND d.view_group IS NOT NULL"
                   f" AND NOT {_SUB_IGNORED}")
_SUB_HEALTH_SQL = (
    "SELECT"
    "  count(*) FILTER (WHERE s.deleted_at IS NULL AND NOT {hidden}"
    f"    AND (c.detail_read_at IS NULL OR c.detail_sig IS DISTINCT FROM {_SUB_SIG})),"
    "  count(*) FILTER (WHERE s.deleted_at IS NULL AND {marked}"
    "    AND NOT {hidden} AND c.detail_error IS NOT NULL),"
    "  count(*) FILTER (WHERE s.deleted_at IS NULL AND {marked}"
    "    AND NOT {hidden} AND c.files_error IS NOT NULL),"
    "  count(*) FILTER (WHERE s.deleted_at IS NOT NULL AND {marked}"
    "    AND NOT {hidden}),"
    "  count(*) FILTER (WHERE s.deleted_at IS NULL AND d.inaccessible_at IS NOT NULL),"
    "  count(*) FILTER (WHERE s.deleted_at IS NULL AND NOT {hidden}"
    "    AND rv.id IS NULL)"
    # one hashed pass over the project's revision rows (not a lookup per item); NYA took part
    # in the item: its own mark or any revision row's (a past revision's manager)
    f" FROM {_SUB_FROM_ALL} LEFT JOIN (SELECT x.id,"
    "  bool_or(x.nya_first_seen_at IS NOT NULL) AS marked,"
    "  bool_or(x.nya_first_seen_at IS NOT NULL AND NOT x.is_current) AS earlier"
    "  FROM submittal_revisions x WHERE x.project_id = %(pid)s GROUP BY x.id) rv"
    "  ON rv.id = s.id WHERE s.project_id = %(pid)s").replace(
    "{hidden}", _SUB_HIDDEN.replace(_SUB_EARLIER_MARKED, "COALESCE(rv.earlier, false)")).replace(
    "{marked}", "(d.nya_first_seen_at IS NOT NULL OR COALESCE(rv.marked, false))")
assert "EXISTS" not in _SUB_HEALTH_SQL and "{hidden}" not in _SUB_HEALTH_SQL


def _sub_row(row) -> SubmittalRow:
    """An item-level row (`SubmittalRow.item_level`) of `_SUB_ROW_COLS`."""
    n = len(_SUB_COL_NAMES)
    parties, revisions, received, responded, count, names = row[n:]
    return SubmittalRow.item_level(_submittal(row[:n]), list(parties or []), revisions,
                                   received, responded, int(count), tuple(names or ()))


# One table row per revision (migration 26): the item joined with its revision rows; the row
# version moves when the item, its derived row or the revision row changes
_SUB_FROM_REV = (_SUB_FROM + " JOIN submittal_revisions r"
                 " ON r.project_id = s.project_id AND r.id = s.id")
_SUB_ROW_VERSION_REV = (
    "s.xmin::text || ':' || COALESCE(d.xmin::text, '0') || ':' || r.xmin::text")
_SUB_ROW_COLS_REV = (_SUB_ROW_COLS + ", r.row_key, r.revision, r.is_current, r.received_at,"
                     " r.responded_at, r.nya_first_seen_at, r.view_group, r.first_seen_at")
# the view list per revision row: its own mark, group and ignore rule (the project filter kept)
_SUB_VIEW_WHERE_REV = (_SUB_VIEW_WHERE
                       .replace("d.nya_first_seen_at", "r.nya_first_seen_at")
                       .replace("d.view_group", "r.view_group")
                       .replace(f"NOT {_SUB_IGNORED}", f"NOT {_SUB_IGNORED_REV}"))
assert ("r.nya_first_seen_at" in _SUB_VIEW_WHERE_REV and "r.view_group" in _SUB_VIEW_WHERE_REV
        and _SUB_IGNORED_REV in _SUB_VIEW_WHERE_REV and "d.view_group" not in _SUB_VIEW_WHERE_REV
        and "s.project_id = %(pid)s" in _SUB_VIEW_WHERE_REV)


# The bulk table-row read: one row per item (its JSON fetched and decoded once) plus the
# project's revision rows as flat scalar columns (a second statement of the same transaction:
# one scan, no per-item aggregate subquery or array parsing), joined in Python into one
# `SubmittalRow` per revision sharing the item's decoded values (a 3,000-item project has ~1.6
# revision rows per item). An item without a revision row has no table row. The statements
# see separate snapshots (read committed): a row written between them carries a version that
# differs from the next `item_versions`, so the next build re-reads it.
# a full-table read (cold snapshot) goes through a server-side cursor, FETCHed this many
# rows at a time: each FETCH is its own statement under statement_timeout, so a CPU-busy
# client draining ~34 MB never holds one statement past it; the cursor keeps the snapshot
# it was declared with, so the rows stay consistent
FULL_READ_PAGE_ROWS = 500


def _fetch_paged(conn, name: str, sql: str, params) -> list:
    out: list = []
    with conn.cursor(name=name) as cur:
        cur.execute(sql, params)
        while page := cur.fetchmany(FULL_READ_PAGE_ROWS):
            out.extend(page)
    return out


_SUB_REV_FLAT = ("SELECT x.id, x.row_key, x.revision, x.is_current, x.received_at,"
                 " x.responded_at, x.nya_first_seen_at, x.view_group, x.first_seen_at,"
                 " x.xmin::text FROM submittal_revisions x WHERE x.project_id = %s")


def _sub_rows_rev_flat(item_rows, rev_rows) -> list[tuple[str, SubmittalRow, bool]]:
    """`(row version, SubmittalRow, in_scope)` per revision row: `item_rows` = `(in_scope,
    item version, *_SUB_ROW_COLS)`, `rev_rows` = `_SUB_REV_FLAT` rows (any order; each item's
    rows come out in revision order)."""
    by_item: dict[str, list] = {}
    for r in rev_rows:
        by_item.setdefault(r[0], []).append(r)
    n = len(_SUB_COL_NAMES)
    out = []
    for row in item_rows:
        revs = by_item.get(row[2])  # the item id (first of `_SUB_COL_NAMES`)
        if not revs:
            continue
        if len(revs) > 1:
            revs.sort(key=lambda x: x[2])
        in_scope, item_version = bool(row[0]), row[1]
        item = _submittal(row[2:2 + n])
        parties, revisions, _received, _responded, count, names = row[2 + n:]
        parties, names, count = list(parties or []), tuple(names or ()), int(count)
        for (_, key, rev, cur, rec, resp, mark, grp, first, xm) in revs:
            out.append((f"{item_version}:{xm}",
                        SubmittalRow(item, parties, revisions, rec, resp, count, names, key,
                                     int(rev), bool(cur), mark, grp, first), in_scope))
    return out


def _sub_row_rev(row) -> SubmittalRow:
    """A table row (one revision) of `_SUB_ROW_COLS_REV`."""
    n = len(_SUB_COL_NAMES)
    (parties, revisions, _received, _responded, count, names, key, rev, cur, received,
     responded, mark, group, first) = row[n:]
    return SubmittalRow(_submittal(row[:n]), list(parties or []), revisions, received,
                        responded, int(count), tuple(names or ()), key, int(rev), bool(cur),
                        mark, group, first)



# `rfi_versions`: the row versions of the rfis row and its derived row
# + the xmin of the RFI's stored rounds (migration 30) when it has any (unchanged otherwise)
_ROW_VERSION_SQL = ("r.xmin::text || '.' || COALESCE(d.xmin::text, '-')"
                    " || COALESCE('.' || (SELECT string_agg(x.xmin::text, ',' ORDER BY"
                    " x.round_no) FROM rfi_rounds x WHERE x.project_id = r.project_id"
                    " AND x.rfi_id = r.id), '')")


class PostgresStore:
    def __init__(self, pool: ConnectionPool, now: Callable[[], datetime] | None = None, *,
                 checkout_timeout: float | None = None,
                 statement_timeout_ms: int | None = None, box: SecretBox | None = None):
        """`box` seals the ACC tokens at rest (`SecretBox.from_settings(settings)`); without
        one the store still reads legacy plaintext tokens but refuses to write any.
        `checkout_timeout` (seconds; None = the pool's timeout) and a statement timeout make
        a store for user-facing request paths fail fast (PoolTimeout / QueryCanceled, both
        `psycopg.OperationalError` -> 503). The app's request pool sets the timeout on each
        connection (`db.make_pool(statement_timeout_ms=...)`, no extra round trip);
        `statement_timeout_ms` here adds a `SET LOCAL statement_timeout` to every transaction
        for a pool without one (None = none). Sync paths use a store without them."""
        self._pool = pool
        self._box = box if box is not None else SecretBox()
        self.now = now or (lambda: datetime.now(UTC))
        # one in-process refresher per project (held across the token HTTP call, so per
        # project: a hung refresh never stalls the others); the row lock covers other processes
        self._refresh_locks: dict[str, threading.Lock] = {}
        self._refresh_locks_mu = threading.Lock()
        self._checkout_timeout = checkout_timeout
        self._statement_timeout_ms = (int(statement_timeout_ms)
                                      if statement_timeout_ms is not None else None)

    @contextmanager
    def _tx(self):
        with self._pool.connection(timeout=self._checkout_timeout) as conn:
            with conn.transaction():
                if self._statement_timeout_ms is not None:
                    conn.execute(f"SET LOCAL statement_timeout = {self._statement_timeout_ms}")
                yield conn

    # ------------------------------------------------------------ credentials

    def get_credentials(self, project_id) -> Credentials | None:
        with self._tx() as conn:
            return _creds(conn.execute(
                "SELECT access_token, refresh_token, expires_at, version"
                " FROM acc_credentials WHERE id = %s", (project_id,)).fetchone(), self._box)

    @staticmethod
    def _check_platform(conn, project_id, expect_platform) -> None:
        """Compare-and-set: the stored platform project (row locked until commit, so a
        concurrent set_platform_project waits) must still be `expect_platform`."""
        row = conn.execute("SELECT connector_settings FROM projects WHERE id = %s FOR UPDATE",
                           (project_id,)).fetchone()
        stored = normalize_platform_project_id((row[0] or {}).get("project_id")) if row else None
        if stored is None or stored != normalize_platform_project_id(expect_platform):
            raise ValueError(CONNECTION_CHANGED)

    def connection_generation(self, project_id) -> int:
        with self._tx() as conn:
            row = conn.execute("SELECT version FROM acc_identity WHERE id = %s",
                               (project_id,)).fetchone()
        return int(row[0]) if row else 0

    def replace_connection(self, project_id, access_token, refresh_token, expires_in, user_id,
                           name, *, email="", by="system", expect_platform=None,
                           expect_generation=None) -> int:
        now = self.now()
        sealed_access, sealed_refresh = self._box.seal(access_token), self._box.seal(refresh_token)
        with self._tx() as conn:
            # lock order everywhere: acc_credentials, then projects, then acc_identity
            conn.execute("SELECT 1 FROM acc_credentials WHERE id = %s FOR UPDATE", (project_id,))
            if expect_platform is not None:
                self._check_platform(conn, project_id, expect_platform)
            generation, cred_version = conn.execute(
                "INSERT INTO acc_identity (id, user_id, name, email, connected, version,"
                "                          credentials_version, connected_at, connected_by)"
                " VALUES (%s, %s, %s, %s, true, 1, 1, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET user_id = excluded.user_id,"
                "   name = excluded.name, email = excluded.email, connected = true,"
                "   version = acc_identity.version + 1,"
                "   credentials_version = acc_identity.credentials_version + 1,"
                "   connected_at = excluded.connected_at, connected_by = excluded.connected_by,"
                "   last_error = NULL"
                " RETURNING version, credentials_version",
                (project_id, user_id, name, email or "", now, by)).fetchone()
            # the upsert locked the identity row: version - 1 is the generation it replaced
            # (a first insert returns 1, i.e. replaced 0); raising rolls everything back
            if expect_generation is not None and int(generation) != int(expect_generation) + 1:
                raise ValueError(CONNECTION_CHANGED)
            conn.execute(
                "INSERT INTO acc_credentials (id, access_token, refresh_token, expires_at, version)"
                " VALUES (%s, %s, %s, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET access_token = excluded.access_token,"
                "   refresh_token = excluded.refresh_token, expires_at = excluded.expires_at,"
                "   version = excluded.version",
                (project_id, sealed_access, sealed_refresh,
                 now + timedelta(seconds=int(expires_in)), cred_version))
            conn.execute("DELETE FROM oauth_states WHERE project_id = %s", (project_id,))
            self._audit(conn, project_id, by, "connected", {"name": name, "email": email or ""})
            return int(generation)

    def clear_connection(self, project_id, *, by="system") -> int:
        with self._tx() as conn:
            conn.execute("SELECT 1 FROM acc_credentials WHERE id = %s FOR UPDATE", (project_id,))
            conn.execute("DELETE FROM acc_credentials WHERE id = %s", (project_id,))
            conn.execute("DELETE FROM oauth_states WHERE project_id = %s", (project_id,))
            (generation,) = conn.execute(
                "INSERT INTO acc_identity (id, user_id, name, connected, version)"
                " VALUES (%s, NULL, NULL, false, 1)"
                " ON CONFLICT (id) DO UPDATE SET connected = false,"
                "   version = acc_identity.version + 1"
                " RETURNING version", (project_id,)).fetchone()
            self._audit(conn, project_id, by, "disconnected", {})
            return int(generation)

    def _refresh_lock_for(self, project_id) -> threading.Lock:
        with self._refresh_locks_mu:
            lock = self._refresh_locks.get(project_id)
            if lock is None:
                lock = self._refresh_locks[project_id] = threading.Lock()
            return lock

    def refresh_locked(self, project_id, stale_version: int,
                       do_refresh: Callable[[str], dict]) -> Credentials:
        with self._refresh_lock_for(project_id):
            expired: AccAuthExpired | None = None
            with self._pool.connection() as conn:
                with conn.transaction():
                    conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    conn.execute("SET LOCAL lock_timeout = '15s'")
                    creds = _creds(conn.execute(
                        "SELECT access_token, refresh_token, expires_at, version"
                        " FROM acc_credentials WHERE id = %s FOR UPDATE",
                        (project_id,)).fetchone(), self._box)
                    if creds is None:
                        raise AccAuthExpired()
                    if creds.version != stale_version:
                        return creds  # someone else refreshed (or reconnected) already
                    # ACC rotates the refresh token: never refresh what we could not store
                    self._box.require_sealable()
                    try:
                        tok = do_refresh(creds.refresh_token)
                    except AccAuthExpired as e:
                        # the refresh token is dead: drop the credentials and COMMIT that
                        conn.execute("DELETE FROM acc_credentials WHERE id = %s", (project_id,))
                        conn.execute("UPDATE acc_identity SET connected = false"
                                     " WHERE id = %s", (project_id,))
                        self._audit(conn, project_id, "system", "disconnected",
                                    {"reason": "refresh_failed"})
                        expired = e
                    else:
                        # any other exception propagates and rolls the transaction back
                        refresh_token = tok.get("refresh_token") or creds.refresh_token
                        sealed = (self._box.seal(tok["access_token"]),
                                  self._box.seal(refresh_token))
                        (cred_version,) = conn.execute(
                            "UPDATE acc_identity SET credentials_version = credentials_version + 1"
                            " WHERE id = %s RETURNING credentials_version",
                            (project_id,)).fetchone()
                        new = Credentials(
                            access_token=tok["access_token"],
                            refresh_token=refresh_token,
                            expires_at=self.now() + timedelta(seconds=int(tok["expires_in"])),
                            version=int(cred_version))
                        conn.execute(
                            "UPDATE acc_credentials SET access_token = %s, refresh_token = %s,"
                            " expires_at = %s, version = %s WHERE id = %s",
                            (*sealed, new.expires_at, new.version, project_id))
            if expired is not None:
                raise expired
            return new

    def reseal_tokens(self, *, dry_run: bool = False) -> dict:
        box = self._box
        if not dry_run:
            box.require_sealable()
        counts = {"rows": 0, "resealed": 0, "unreadable": 0}
        with self._tx() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM acc_credentials ORDER BY id")]
        for cid in ids:
            # one short transaction per row; the row lock serialises with refresh/replace
            with self._tx() as conn:
                row = conn.execute("SELECT access_token, refresh_token FROM acc_credentials"
                                   " WHERE id = %s FOR UPDATE", (cid,)).fetchone()
                if row is None:
                    continue  # disconnected meanwhile
                counts["rows"] += 1
                try:
                    stale = [box.needs_reseal(v) for v in row]
                except TokenCryptoError:
                    counts["unreadable"] += 1
                    continue
                if not any(stale):
                    continue
                counts["resealed"] += 1
                if not dry_run:
                    # same tokens, so the credential version is unchanged
                    conn.execute("UPDATE acc_credentials SET access_token = %s,"
                                 " refresh_token = %s WHERE id = %s",
                                 (box.reseal(row[0]), box.reseal(row[1]), cid))
        return counts

    def get_acc_identity(self, project_id) -> dict | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT user_id, name, email, version, connected_at, connected_by,"
                "  EXISTS (SELECT 1 FROM acc_credentials WHERE id = %s)"
                " FROM acc_identity WHERE id = %s AND user_id IS NOT NULL",
                (project_id, project_id)).fetchone()
        if row is None:
            return None
        user_id, name, email, version, at, by, connected = row
        return {"user_id": user_id, "name": name, "email": email or "",
                "connected": bool(connected), "version": int(version),
                "connected_at": at.astimezone(UTC).isoformat() if at else None,
                "connected_by": by}

    def set_connection_user(self, project_id, user_id, name, email, by, *,
                            expect_platform=None, expect_generation=None) -> int:
        with self._tx() as conn:
            # lock order everywhere: projects, then acc_identity
            if expect_platform is not None:
                self._check_platform(conn, project_id, expect_platform)
            row = conn.execute(
                "UPDATE acc_identity SET user_id = %s, name = %s, email = %s,"
                "  version = version + 1 WHERE id = %s RETURNING version",
                (user_id, name, email or "", project_id)).fetchone()
            if row is None:
                raise KeyError(project_id)
            if expect_generation is not None and int(row[0]) != int(expect_generation) + 1:
                raise ValueError(CONNECTION_CHANGED)  # rolls the update back
            self._audit(conn, project_id, by, "connection_user_set",
                        {"name": name, "email": email or ""})
            return int(row[0])

    def clear_connection_user(self, project_id, by) -> bool:
        with self._tx() as conn:
            return self._clear_connection_user(conn, project_id, by)

    def _clear_connection_user(self, conn, project_id, by) -> bool:
        row = conn.execute(
            "UPDATE acc_identity SET user_id = NULL, name = NULL, email = '',"
            "  version = version + 1 WHERE id = %s AND user_id IS NOT NULL"
            " RETURNING version", (project_id,)).fetchone()
        if row is None:
            return False
        self._audit(conn, project_id, by, "connection_user_cleared", {})
        return True

    # ------------------------------------------------------------ oauth state

    def create_oauth_state(self, project_id, admin_oid, admin_upn,
                           admin_emails=()) -> tuple[str, str]:
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = self.now()
        with self._tx() as conn:
            conn.execute("DELETE FROM oauth_states WHERE expires_at < %s", (now,))
            conn.execute(
                "INSERT INTO oauth_states (state, browser_nonce, admin_oid, expires_at,"
                "  project_id, admin_upn, admin_emails) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (state, nonce, admin_oid, now + timedelta(seconds=OAUTH_STATE_TTL_SECONDS),
                 project_id, admin_upn, normalize_emails(admin_emails)))
        return state, nonce

    def consume_oauth_state(self, state, browser_nonce):
        with self._tx() as conn:  # single use, even on mismatch
            row = conn.execute(
                "DELETE FROM oauth_states WHERE state = %s"
                " RETURNING browser_nonce, admin_oid, expires_at, project_id, admin_upn,"
                "   admin_emails",
                (state,)).fetchone()
        if row is None:
            return None
        nonce, oid, expires, project_id, upn, emails = row
        if (project_id is None or self.now() > expires
                or not hmac.compare_digest(nonce, browser_nonce or "")):
            return None
        return project_id, oid, upn or "", tuple(normalize_emails(emails or ()))

    # ------------------------------------------------------------ register existing

    @staticmethod
    def _row_counts(conn, project_id, tables=PROJECT_DATA_TABLES) -> dict[str, int]:
        # table names come from the PROJECT_DATA_TABLES / SUBMITTAL_DATA_TABLES constants,
        # never from input
        sql = " UNION ALL ".join(
            f"SELECT '{t}', count(*) FROM {t} WHERE project_id = %(pid)s"
            for t in tables)
        rows = dict(conn.execute(sql, {"pid": project_id}).fetchall())
        return {t: int(rows.get(t, 0)) for t in tables}

    def project_row_counts(self, project_id) -> dict[str, int]:
        with self._tx() as conn:
            return self._row_counts(conn, project_id,
                                    PROJECT_DATA_TABLES + SUBMITTAL_DATA_TABLES)

    def register_existing(self, project_id, name, by, seed_people) -> dict:
        check_new_project(project_id, "acc")
        name = check_project_name(name)
        legacy = LEGACY_CONNECTION_ID
        now = self.now()
        with self._tx() as conn:
            # lock order everywhere: acc_credentials, then acc_identity
            conn.execute("SELECT 1 FROM acc_credentials WHERE id IN (%s, %s) FOR UPDATE",
                         (legacy, project_id))
            if conn.execute("SELECT 1 FROM projects WHERE id = %s",
                            (project_id,)).fetchone() is not None:
                raise ValueError(f"project {project_id!r} already exists")
            has_legacy = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM acc_credentials WHERE id = %(g)s)"
                "    OR EXISTS (SELECT 1 FROM acc_identity WHERE id = %(g)s)",
                {"g": legacy}).fetchone()[0]
            counts = self._row_counts(conn, project_id)
            if not has_legacy and not any(counts.values()):
                raise ValueError(f"nothing to register under {project_id!r}")
            if has_legacy and conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM acc_credentials WHERE id = %(p)s)"
                    "    OR EXISTS (SELECT 1 FROM acc_identity WHERE id = %(p)s)",
                    {"p": project_id}).fetchone()[0]:
                raise ValueError(f"project {project_id!r} already has a connection")
            # conditions mode + highlight rules: the only live path (legacy mode is retired)
            conn.execute(
                "INSERT INTO projects (id, name, connector, connector_settings, scope, status,"
                " conditions_mode, highlight_source, created_at, created_by, updated_at,"
                " updated_by)"
                " VALUES (%s, %s, 'acc', %s, %s, 'active', 'conditions', 'rules',"
                " %s, %s, %s, %s)",
                (project_id, name, Jsonb({"project_id": project_id}), Jsonb(default_scope()),
                 now, by, now, by))
            if has_legacy:
                conn.execute("UPDATE acc_credentials SET id = %s WHERE id = %s",
                             (project_id, legacy))
                conn.execute("UPDATE acc_identity SET id = %s WHERE id = %s",
                             (project_id, legacy))
            seeded = self._merge_people(conn, project_id, seed_people or {}, "seed", None)
            self._audit(conn, project_id, by, "project_registered",
                        {"name": name, "connectionRelabeled": bool(has_legacy),
                         "seedPeople": seeded})
        return {"connectionRelabeled": bool(has_legacy), "seedPeople": seeded,
                "rowsUnderProject": counts}

    def unregister_existing(self, project_id, by) -> None:
        legacy = LEGACY_CONNECTION_ID
        with self._tx() as conn:
            conn.execute("SELECT 1 FROM acc_credentials WHERE id IN (%s, %s) FOR UPDATE",
                         (legacy, project_id))
            if conn.execute("SELECT 1 FROM projects WHERE id = %s FOR UPDATE",
                            (project_id,)).fetchone() is None:
                raise KeyError(project_id)
            if conn.execute("SELECT 1 FROM project_members WHERE project_id = %s LIMIT 1",
                            (project_id,)).fetchone() is not None:
                raise ValueError(f"project {project_id!r} has members")
            if conn.execute("SELECT 1 FROM directory_people WHERE project_id = %s LIMIT 1",
                            (project_id,)).fetchone() is not None:
                raise ValueError(f"project {project_id!r} has people")
            if conn.execute("SELECT 1 FROM projects WHERE id <> %s LIMIT 1",
                            (project_id,)).fetchone() is not None:
                raise ValueError("another project exists")
            if conn.execute("SELECT 1 FROM internal_columns WHERE project_id = %s"
                            " AND archived_at IS NULL LIMIT 1", (project_id,)).fetchone():
                raise ValueError(f"project {project_id!r} has NYA columns; archive them first")
            if conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM acc_credentials WHERE id = %(g)s)"
                    "    OR EXISTS (SELECT 1 FROM acc_identity WHERE id = %(g)s)",
                    {"g": legacy}).fetchone()[0]:
                raise ValueError("a legacy connection already exists")
            conn.execute("UPDATE acc_credentials SET id = %s WHERE id = %s", (legacy, project_id))
            conn.execute("UPDATE acc_identity SET id = %s WHERE id = %s", (legacy, project_id))
            conn.execute("DELETE FROM oauth_states WHERE project_id = %s", (project_id,))
            # the rows referencing the project row (constants, not input: the catalog, views
            # and highlight rules); view decisions, internal_columns and internal_values have
            # no foreign key and stay, as review_decisions do
            for table in (*_CAT_TABLES, "views", "highlight_rules"):
                conn.execute(f"DELETE FROM {table} WHERE project_id = %s", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = %s", (project_id,))
            self._audit(conn, project_id, by, "project_unregistered", {})

    # ------------------------------------------------------------ projects, members, audit

    def _audit(self, conn, project_id, by, action, detail) -> None:
        conn.execute(
            "INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)"
            " SELECT %s, %s, %s, %s, d, octet_length(d::text) FROM (SELECT %s::jsonb AS d) x",
            (self.now(), by, project_id, action, Jsonb(detail)))

    @staticmethod
    def _need_project(conn, project_id) -> None:
        if conn.execute("SELECT 1 FROM projects WHERE id = %s", (project_id,)).fetchone() is None:
            raise KeyError(project_id)

    @staticmethod
    def _lock_project(conn, project_id) -> None:
        """Lock the project row (serialises the project's settings and views, also a first
        write that has no row of its own to lock yet)."""
        if conn.execute("SELECT 1 FROM projects WHERE id = %s FOR UPDATE",
                        (project_id,)).fetchone() is None:
            raise KeyError(project_id)

    def create_project(self, project_id, name, connector, by, item_kinds=None) -> dict:
        check_new_project(project_id, connector)
        kinds = checked_item_kinds(["rfi"] if item_kinds is None else item_kinds)
        now = self.now()
        try:
            with self._tx() as conn:
                row = conn.execute(
                    # conditions_mode named (the column default is still 'legacy')
                    "INSERT INTO projects (id, name, connector, scope, status, conditions_mode,"
                    " item_kinds, created_at, created_by, updated_at, updated_by)"
                    " VALUES (%s, %s, %s, %s, 'setup', 'conditions', %s, %s, %s, %s, %s)"
                    f" RETURNING {_PROJECT_COLS}",
                    (project_id, name, connector, Jsonb(default_scope()), Jsonb(kinds),
                     now, by, now, by)
                ).fetchone()
                self._audit(conn, project_id, by, "project_created",
                            {"name": name, "connector": connector})
        except psycopg.errors.UniqueViolation:
            raise ValueError(f"project {project_id!r} already exists") from None
        return _project(row)

    def get_project(self, project_id) -> dict | None:
        with self._tx() as conn:
            row = conn.execute(f"SELECT {_PROJECT_COLS} FROM projects"
                               " WHERE id = %s AND deleted_at IS NULL",
                               (project_id,)).fetchone()
        return _project(row) if row else None

    def list_projects(self, *, include_deleted: bool = False) -> list[dict]:
        where = "" if include_deleted else " WHERE deleted_at IS NULL"
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_PROJECT_COLS} FROM projects{where} ORDER BY name, id").fetchall()
        return [_project(r) for r in rows]

    def delete_project(self, project_id, by) -> None:
        with self._tx() as conn:
            row = conn.execute(
                "UPDATE projects SET deleted_at = %s, deleted_by = %s"
                " WHERE id = %s AND deleted_at IS NULL RETURNING name, status",
                (self.now(), by, project_id)).fetchone()
            if row is None:
                raise KeyError(project_id)
            self._audit(conn, project_id, by, "project_deleted",
                        {"name": row[0], "status": row[1]})

    def update_project(self, project_id, changes, by) -> dict:
        check_project_changes(changes)
        sets, params = [], []
        for key, value in changes.items():
            sets.append(f"{key} = %s")  # key is one of the whitelisted names
            params.append(Jsonb(value) if key == "scope" else value)
        with self._tx() as conn:
            row = conn.execute(
                f"UPDATE projects SET {', '.join(sets)}, updated_at = %s, updated_by = %s"
                f" WHERE id = %s RETURNING {_PROJECT_COLS}",
                (*params, self.now(), by, project_id)).fetchone()
            if row is None:
                raise KeyError(project_id)
            self._audit(conn, project_id, by, "project_updated", {"changes": changes})
        return _project(row)

    def set_platform_project(self, project_id, hub_id, platform_project_id, name, region,
                             by) -> dict:
        settings = check_platform_project(hub_id, platform_project_id, name, region)
        with self._tx() as conn:
            row = conn.execute("SELECT connector_settings FROM projects WHERE id = %s"
                               " FOR UPDATE", (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            old = normalize_platform_project_id((row[0] or {}).get("project_id"))
            changed = old != settings["project_id"]
            if changed:
                # a running sync of any kind (holding its session lock) is about to write
                # rows: locked too
                (free,) = conn.execute("SELECT pg_try_advisory_xact_lock(%s, %s)",
                                       (SYNC_LOCK_CLASS, _lock_key(project_id))).fetchone()
                (sub_free,) = conn.execute(
                    "SELECT pg_try_advisory_xact_lock(%s, %s)",
                    (SUBMITTAL_SYNC_LOCK_CLASS, _lock_key(project_id))).fetchone()
                (has_data,) = conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM rfis WHERE project_id = %(p)s)"
                    "    OR EXISTS (SELECT 1 FROM sync_state WHERE project_id = %(p)s)"
                    "    OR EXISTS (SELECT 1 FROM submittals WHERE project_id = %(p)s)"
                    "    OR EXISTS (SELECT 1 FROM submittal_sync_state"
                    "               WHERE project_id = %(p)s)",
                    {"p": project_id}).fetchone()
                if has_data or not free or not sub_free:
                    raise ValueError(PLATFORM_PROJECT_LOCKED)
                conn.execute("DELETE FROM app_config WHERE project_id = %s AND ("
                             + " OR ".join("starts_with(key, %s)"
                                           for _ in PLATFORM_CONFIG_PREFIXES)
                             + " OR key = ANY(%s))",
                             (project_id, *PLATFORM_CONFIG_PREFIXES,
                              list(_PLATFORM_KIND_CONFIG_KEYS)))
                # table names are constants, never input
                for table in ("people", "attachment_crawl", "rfi_derived", "history_attempts",
                              "attribute_labels", *_CAT_TABLES, "submittal_lookups",
                              "item_kind_state"):
                    conn.execute(f"DELETE FROM {table} WHERE project_id = %s", (project_id,))
            out = conn.execute(
                "UPDATE projects SET connector_settings = %s, updated_at = %s, updated_by = %s"
                f" WHERE id = %s RETURNING {_PROJECT_COLS}",
                (Jsonb(settings), self.now(), by, project_id)).fetchone()
            self._audit(conn, project_id, by, "platform_project_set",
                        {"name": settings["name"], "region": settings["region"],
                         "changed": changed})
            if changed:
                # the identity was proven against the previous pick: not syncable until
                # identified against this one (same tx, so no sync sees the stale identity)
                self._clear_connection_user(conn, project_id, by)
        return _project(out)

    # ------------------------------------------------------------ members on the firm list
    # (Task 3.) A member = a project_members row (the sign-in role) linked to a firm person,
    # whose assignment to the project is a staff directory row (active / inactive). Members are
    # never deleted: "remove" marks the assignment inactive. Lock order everywhere: firm lock ->
    # project locks (sorted) -> firm rows -> directory rows -> member rows.

    _MEMBER_KEYS = ("user_key", "entra_oid", "display_name", "initials", "role", "added_at",
                    "added_by", "firm_person_id")
    _MEMBER_SELECT = (
        "SELECT " + ", ".join(f"m.{c}" for c in _MEMBER_KEYS) + ", "
        + ", ".join(f"f.{c}" for c in fr.FIRM_COLS) + ", "
        + ", ".join(f"d.{c}" for c in fr.DIR_COLS) + ", (fi.person_id IS NOT NULL)"
        " FROM project_members m LEFT JOIN firm_people f ON f.id = m.firm_person_id"
        " LEFT JOIN directory_people d ON d.project_id = m.project_id"
        "  AND d.firm_person_id = m.firm_person_id"
        " LEFT JOIN directory_initials fi ON fi.project_id = d.project_id"
        "  AND fi.person_id = d.id AND fi.initials = f.initials")

    def _member_out(self, row) -> dict:
        nm, nf, nd = len(self._MEMBER_KEYS), len(fr.FIRM_COLS), len(fr.DIR_COLS)
        m = dict(zip(self._MEMBER_KEYS, row[:nm]))
        f = dict(zip(fr.FIRM_COLS, row[nm:nm + nf]))
        d = dict(zip(fr.DIR_COLS, row[nm + nf:nm + nf + nd]))
        f, d = (f if f["id"] else None), (d if d["id"] else None)
        shown = fr.effective_initials(d, f, bool(row[nm + nf + nd])) if d else ""
        return fr.member_view(m, f, d, shown)

    def list_members(self, project_id) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(self._MEMBER_SELECT + " WHERE m.project_id = %s"
                                " ORDER BY m.user_key", (project_id,)).fetchall()
        return [self._member_out(r) for r in rows]

    def _member_one(self, conn, project_id, key) -> dict:
        row = conn.execute(self._MEMBER_SELECT + " WHERE m.project_id = %s AND m.user_key = %s",
                           (project_id, key)).fetchone()
        return self._member_out(row)

    @staticmethod
    def _member_by_email(conn, project_id, key):
        """(user_key, firm person id) of the member an old route names by `key`: the row keyed
        by it, else the row of the firm person whose UPN / email it is; None when neither."""
        return conn.execute(
            "SELECT m.user_key, m.firm_person_id FROM project_members m"
            " LEFT JOIN firm_people f ON f.id = m.firm_person_id"
            " WHERE m.project_id = %(p)s AND (m.user_key = %(k)s OR f.upn = %(k)s"
            "  OR f.email = %(k)s)"
            " ORDER BY (m.user_key = %(k)s) DESC, (left(m.user_key, 7) = 'former:'),"
            " m.added_at, m.user_key LIMIT 1", {"p": project_id, "k": key}).fetchone()

    @staticmethod
    def _primary_key(conn, project_id, firm_person_id) -> str | None:
        row = conn.execute(
            "SELECT user_key FROM project_members WHERE project_id = %s AND firm_person_id = %s"
            " ORDER BY (left(user_key, 7) = 'former:'), added_at, user_key LIMIT 1",
            (project_id, firm_person_id)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _lock_initials(conn, project_id) -> None:
        """One project's initials lock; called only by `_lock_people` (lock order)."""
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                     (INITIALS_LOCK_CLASS, _lock_key(project_id)))

    # --- the directory heal

    def _heal_if_due(self, conn, project_id) -> bool:
        """Heal the project (`_ensure_member_rows`) when the cheap check finds work, so normal
        reads stay lock-free. True when it healed."""
        if not conn.execute(_HEAL_DUE_SQL, {"p": project_id}).fetchone()[0]:
            return False
        self._lock_people(conn, [project_id])
        self._ensure_member_rows(conn, project_id, by=fr.HEAL_BY)
        return True

    def _ensure_member_rows(self, conn, project_id, *, by, oid: str = "",
                            key: str | None = None) -> None:
        """The heal (the caller holds `_lock_people` for the project): link every member row
        without a firm person (`_find_firm`, else a new firm person, source 'member'), add the
        missing staff directory rows, then settle the staff rows' initials (R3.2 / R3.3).
        `oid` = a sign-in token's object id, used to link member `key`."""
        for user_key, moid, name, added_at, added_by in conn.execute(
                "SELECT user_key, entra_oid, display_name, added_at, added_by"
                " FROM project_members WHERE project_id = %s AND firm_person_id IS NULL"
                " ORDER BY added_at, user_key", (project_id,)).fetchall():
            moid = (moid or "").strip().lower()
            use = moid or (oid if user_key == key else "")
            emails = [user_key.lower()] if fr.addressable(user_key) else []
            hit = self._find_firm(conn, use, emails)
            if hit is not None:
                fid = hit[0]["id"]
                if moid and not hit[0]["entra_oid"] and conn.execute(
                        "UPDATE firm_people SET entra_oid = %(o)s, oid_source = 'member'"
                        " WHERE id = %(id)s AND entra_oid IS NULL AND NOT EXISTS ("
                        "  SELECT 1 FROM firm_people o WHERE o.entra_oid = %(o)s) RETURNING 1",
                        {"o": moid, "id": fid}).fetchone():
                    self._audit(conn, None, by, "firm_person_linked",
                                {"person": fid, "via": "member"})
            else:
                fid = self._create_member_firm(conn, user_key, moid, name, added_at, added_by,
                                               by=by)
            conn.execute("UPDATE project_members SET firm_person_id = %s WHERE project_id = %s"
                         " AND user_key = %s AND firm_person_id IS NULL",
                         (fid, project_id, user_key))
        for fid, user_key, added_at, added_by in conn.execute(
                "SELECT DISTINCT ON (m.firm_person_id) m.firm_person_id, m.user_key, m.added_at,"
                " m.added_by FROM project_members m WHERE m.project_id = %s"
                " AND m.firm_person_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM directory_people d"
                "  WHERE d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id)"
                " ORDER BY m.firm_person_id, (left(m.user_key, 7) = 'former:'), m.added_at,"
                " m.user_key", (project_id,)).fetchall():
            self._insert_staff_row(conn, project_id, fid, by=by,
                                   preferred_id=db.member_person_id(project_id, user_key),
                                   created_at=added_at, created_by=added_by)
        self._settle_staff_initials(conn, project_id, by=by)

    def _create_member_firm(self, conn, user_key, moid, name, added_at, added_by, *,
                            by) -> str:
        """A firm person for a member row nobody on the firm list matches (old code's invite
        during the deploy window): known staff, so review 'kept', source 'member'."""
        email = user_key.lower() if "@" in user_key and fr.addressable(user_key) else None
        values = {"upn": email, "email": email, "display_name": name or None,
                  "source": "member", "created_at": added_at, "created_by": added_by}
        if moid:
            values.update(entra_oid=moid, oid_source="member")
        fid = self._insert_firm_person(
            conn, values, by=by, upsert_oid=bool(moid), review_state="kept",
            person_id=db.firm_backfill_id(oid=moid) if moid
            else db.firm_backfill_id(key=user_key.lower()))
        if fid is None:  # another row holds that object id meanwhile
            return conn.execute("SELECT id FROM firm_people WHERE entra_oid = %s",
                                (moid,)).fetchone()[0]
        self._audit(conn, None, by, "firm_person_added", {"person": fid, "via": "member"})
        return fid

    def _insert_staff_row(self, conn, project_id, firm_person_id, *, by,
                          preferred_id: str | None = None, created_at=None,
                          created_by: str | None = None) -> str:
        """The person's staff row in the project (created when missing; `preferred_id` first,
        a random id on a clash). Returns its id."""
        now = self.now()
        for attempt in range(4):
            did = preferred_id if attempt == 0 and preferred_id else secrets.token_hex(6)
            got = conn.execute(
                "INSERT INTO directory_people (project_id, id, kind, firm_person_id,"
                " created_at, created_by, updated_at, updated_by)"
                " VALUES (%s, %s, 'staff', %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id",
                (project_id, did, firm_person_id, created_at or now, created_by or by, now, by)
            ).fetchone()
            if got:
                return got[0]
            have = conn.execute("SELECT id FROM directory_people WHERE project_id = %s"
                                " AND firm_person_id = %s", (project_id, firm_person_id)).fetchone()
            if have:
                return have[0]
        raise RuntimeError("no free directory id")  # pragma: no cover

    def _reserve(self, conn, project_id, value: str, person_id: str, by: str) -> bool:
        """Reserve `value` in the project for `person_id`; True when it is (now or already)
        theirs, False when someone else holds it."""
        if conn.execute(
                "INSERT INTO directory_initials (project_id, initials, person_id, reserved_at,"
                " reserved_by) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING 1",
                (project_id, value, person_id, self.now(), by)).fetchone():
            return True
        own = conn.execute("SELECT person_id FROM directory_initials WHERE project_id = %s"
                           " AND initials = %s", (project_id, value)).fetchone()
        return own is not None and own[0] == person_id

    @staticmethod
    def _project_taken(conn, project_id) -> set[str]:
        return {r[0] for r in conn.execute(
            "SELECT initials FROM directory_initials WHERE project_id = %s", (project_id,))}

    def _project_holder(self, conn, project_id, value) -> InitialsTaken:
        row = conn.execute(
            "SELECT p.name, d.kind, d.name, d.initials, d.firm_person_id"
            " FROM directory_initials i JOIN projects p ON p.id = i.project_id"
            " JOIN directory_people d ON d.project_id = i.project_id AND d.id = i.person_id"
            " WHERE i.project_id = %s AND i.initials = %s", (project_id, value)).fetchone()
        if row is None:  # pragma: no cover - only called when held
            return InitialsTaken("someone else")
        pname, kind, name, initials, fid = row
        firm = self._firm_rows(conn, "f.id = %s", (fid,))[0][0] if fid else None
        return InitialsTaken(fr.directory_label(
            {"kind": kind, "name": name, "initials": initials or value}, firm), pname)

    def _mirror_member(self, conn, project_id, firm_person_id, value: str) -> None:
        """Mirror a staff row's shown initials into the person's member row (old readers),
        guarded by migration 7's per-project unique index; a skipped mirror is a WARNING."""
        if not value:
            return
        params = {"v": value, "p": project_id, "f": firm_person_id}
        if conn.execute(
                "UPDATE project_members m SET initials = %(v)s WHERE m.project_id = %(p)s"
                " AND m.user_key = (SELECT o.user_key FROM project_members o"
                "  WHERE o.project_id = %(p)s AND o.firm_person_id = %(f)s"
                "  ORDER BY (left(o.user_key, 7) = 'former:'), o.added_at, o.user_key LIMIT 1)"
                " AND m.initials IS DISTINCT FROM %(v)s AND NOT EXISTS (SELECT 1"
                "  FROM project_members x WHERE x.project_id = m.project_id"
                "  AND x.user_key <> m.user_key AND upper(x.initials) = %(v)s) RETURNING 1",
                params).fetchone():
            return
        key = self._primary_key(conn, project_id, firm_person_id)
        if key is not None and conn.execute(
                "SELECT 1 FROM project_members WHERE project_id = %s AND user_key = %s"
                " AND initials IS DISTINCT FROM %s", (project_id, key, value)).fetchone():
            fr.LOG.warning("people: member initials mirror skipped (1 row)")

    def _settle_staff_initials(self, conn, project_id, *, by) -> None:
        """R3.2 / R3.3 for every staff row without an override or a flagged clash whose wanted
        value is not reserved for it: reserve the member's stored initials (they win, as in the
        migration), else the firm initials; a held firm value -> a derived project-only
        override; a held stored value, or nothing derivable -> `conflict_initials` (never an
        unreserved value)."""
        for did, fid, finit, stored, *names in conn.execute(
                _SETTLE_SQL + " ORDER BY d.created_at, d.id", {"p": project_id}).fetchall():
            want = fr.wanted_initials(stored, finit)
            override = None
            if stored:
                if fr.fits_reservation(want) and self._reserve(conn, project_id, want, did, by):
                    override = want if want != finit else None
                    self._mirror_member(conn, project_id, fid, want)
                else:
                    self._flag_conflict(conn, project_id, did, want)
                    continue
            elif self._reserve(conn, project_id, finit, did, by):
                self._mirror_member(conn, project_id, fid, finit)
            else:
                name = pd.firm_name(dict(zip(("name_override", "display_name", "given_name",
                                              "surname"), names)))
                value = unique_initials(name, self._project_taken(conn, project_id))
                if not value or not self._reserve(conn, project_id, value, did, by):
                    self._flag_conflict(conn, project_id, did, finit)
                    continue
                override = value
                self._audit(conn, project_id, by, "person_initials_override",
                            {"person": did, "kind": "staff", "initials": value})
                self._mirror_member(conn, project_id, fid, value)
            conn.execute("UPDATE directory_people SET initials = %s, conflict_initials = NULL"
                         " WHERE project_id = %s AND id = %s AND (initials, conflict_initials)"
                         " IS DISTINCT FROM (%s::text, NULL::text)",
                         (override, project_id, did, override))

    @staticmethod
    def _flag_conflict(conn, project_id, did, want) -> None:
        if conn.execute("UPDATE directory_people SET conflict_initials = %s WHERE project_id = %s"
                        " AND id = %s AND conflict_initials IS DISTINCT FROM %s RETURNING 1",
                        (want, project_id, did, want)).fetchone() is None:
            return  # already flagged: one WARNING per value
        fr.LOG.warning("people: initials clash in a project (1 row); listed under"
                       " initials needed")

    # --- the project directory

    _DIR_SELECT = (
        "SELECT " + ", ".join(f"d.{c}" for c in fr.DIR_COLS) + ", "
        + ", ".join(f"f.{c}" for c in fr.FIRM_COLS)
        + ", m.user_key, m.role, m.entra_oid, (fi.person_id IS NOT NULL),"
        " COALESCE(ph.hist, '{}'::text[]),"
        " ARRAY(SELECT i.initials FROM firm_initials i WHERE i.firm_person_id = d.firm_person_id"
        "  AND NOT EXISTS (SELECT 1 FROM directory_initials y WHERE y.project_id = d.project_id"
        "   AND y.initials = i.initials AND y.person_id <> d.id)"
        "  ORDER BY i.reserved_at, i.initials),"
        " COALESCE(cf.n > 1 OR cf.one <> d.id, false)"
        " FROM directory_people d LEFT JOIN firm_people f ON f.id = d.firm_person_id"
        " LEFT JOIN LATERAL (SELECT x.user_key, x.role, x.entra_oid FROM project_members x"
        "  WHERE x.project_id = d.project_id AND x.firm_person_id = d.firm_person_id"
        "  ORDER BY (left(x.user_key, 7) = 'former:'), x.added_at, x.user_key LIMIT 1) m ON true"
        " LEFT JOIN directory_initials fi ON fi.project_id = d.project_id"
        "  AND fi.person_id = d.id AND fi.initials = f.initials"
        # the project's reservations and initials clashes, each read once and hash-joined (the
        # correlated per-row subqueries they replace were O(people^2): ~30 ms at 300 people);
        # the project filter reaches both through the join's equivalence on project_id
        " LEFT JOIN (SELECT i.project_id, i.person_id,"
        "  array_agg(i.initials ORDER BY i.reserved_at, i.initials) AS hist"
        "  FROM directory_initials i GROUP BY i.project_id, i.person_id) ph"
        "  ON ph.project_id = d.project_id AND ph.person_id = d.id"
        " LEFT JOIN (SELECT o.project_id, o.conflict_initials, count(*) AS n, min(o.id) AS one"
        "  FROM directory_people o WHERE o.conflict_initials IS NOT NULL"
        "  GROUP BY o.project_id, o.conflict_initials) cf"
        "  ON cf.project_id = d.project_id AND cf.conflict_initials = COALESCE(d.initials,"
        "  CASE WHEN fi.person_id IS NOT NULL THEN f.initials END)")

    @staticmethod
    def _dir_view(row) -> dict:
        nd, nf = len(fr.DIR_COLS), len(fr.FIRM_COLS)
        d = dict(zip(fr.DIR_COLS, row[:nd]))
        f = dict(zip(fr.FIRM_COLS, row[nd:nd + nf]))
        key, role, oid, reserved, phist, fhist, holder = row[nd + nf:]
        member = {"user_key": key, "role": role, "entra_oid": oid} if key is not None else None
        return fr.directory_view(d, f if f["id"] else None, member, firm_reserved=bool(reserved),
                                 history=[*(phist or []), *(fhist or [])],
                                 holder_conflict=bool(holder))

    def _dir_views(self, conn, where: str, params) -> list[dict]:
        return [self._dir_view(r) for r in conn.execute(
            self._DIR_SELECT + " WHERE " + where, params).fetchall()]

    def _dir_one(self, conn, project_id, person_id) -> dict:
        views = self._dir_views(conn, "d.project_id = %s AND d.id = %s", (project_id, person_id))
        if not views:
            raise KeyError(person_id)
        return views[0]

    def list_directory(self, project_id) -> list[dict]:
        with self._tx() as conn:
            self._heal_if_due(conn, project_id)
            return fr.directory_sorted(self._dir_views(conn, "d.project_id = %s", (project_id,)))

    def directory_person(self, project_id, person_id) -> dict | None:
        with self._tx() as conn:
            views = self._dir_views(conn, "d.project_id = %s AND d.id = %s",
                                    (project_id, person_id))
        return views[0] if views else None

    def directory_labels(self, project_id, ids) -> dict[str, dict]:
        wanted = sorted({str(i) for i in ids or () if i})
        if not wanted:
            return {}
        with self._tx() as conn:
            views = self._dir_views(conn, "d.project_id = %s AND d.id = ANY(%s)",
                                    (project_id, wanted))
        return {v["id"]: fr.label_entry(v) for v in views}

    def people_stamp(self, project_id) -> str:
        with self._tx() as conn:
            return conn.execute(_PEOPLE_STAMP_SQL, {"p": project_id}).fetchone()[0]

    def _lock_dir_row(self, conn, project_id, person_id) -> dict:
        row = conn.execute("SELECT " + ", ".join(fr.DIR_COLS) + " FROM directory_people"
                           " WHERE project_id = %s AND id = %s FOR UPDATE",
                           (project_id, person_id)).fetchone()
        if row is None:
            raise KeyError(person_id)
        return dict(zip(fr.DIR_COLS, row))

    def _check_dir_version(self, conn, d, expected_version) -> None:
        if expected_version is not None and int(d["version"]) != int(expected_version):
            raise StalePerson(self._dir_one(conn, d["project_id"], d["id"]))

    def _bump_dir(self, conn, project_id, person_id, by, **sets) -> None:
        cols = "".join(f"{c} = %({c})s, " for c in sets)
        conn.execute(f"UPDATE directory_people SET {cols}version = version + 1,"
                     " updated_at = %(at)s, updated_by = %(by)s"
                     " WHERE project_id = %(p)s AND id = %(id)s",
                     {**sets, "at": self.now(), "by": by, "p": project_id, "id": person_id})

    def add_directory_person(self, project_id, kind, *, name, company=None, email=None,
                             initials=None, by, confirm_duplicate=False) -> dict:
        clean = pd.check_person_input(kind, name=name, company=company, email=email,
                                      initials=initials)
        with self._tx() as conn:
            self._need_project(conn, project_id)
            self._lock_people(conn, [project_id])
            n = conn.execute("SELECT count(*) FROM directory_people WHERE project_id = %s",
                             (project_id,)).fetchone()[0]
            if n >= pd.MAX_PEOPLE_PER_PROJECT:
                raise PersonConflict("directory_full")
            if not confirm_duplicate:
                dup = pd.find_duplicate(self._dir_views(conn, "d.project_id = %s", (project_id,)),
                                        clean["name"], clean["company"])
                if dup is not None:
                    raise PersonConflict("person_exists", dup)
            taken = self._project_taken(conn, project_id)
            if clean["initials"] and clean["initials"] in taken:
                raise self._project_holder(conn, project_id, clean["initials"])
            value = pd.pick_initials(kind, clean["name"], taken, clean["initials"])
            now = self.now()
            for _attempt in range(4):
                did = secrets.token_hex(6)
                if conn.execute(
                        "INSERT INTO directory_people (project_id, id, kind, name, company, email,"
                        " initials, created_at, created_by, updated_at, updated_by)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                        " ON CONFLICT DO NOTHING RETURNING 1",
                        (project_id, did, kind, clean["name"], clean["company"], clean["email"],
                         value, now, by, now, by)).fetchone():
                    break
            else:  # pragma: no cover
                raise RuntimeError("no free directory id")
            if not self._reserve(conn, project_id, value, did, by):
                raise RuntimeError("project initials not reserved under the initials lock")
            self._audit(conn, project_id, by, "person_added",
                        {"person": did, "kind": kind, "initials": value})
            return self._dir_one(conn, project_id, did)

    def update_directory_person(self, project_id, person_id, *, expected_version, by,
                                name=None, company=None, email=None) -> dict:
        with self._tx() as conn:
            self._lock_people(conn, [project_id])
            d = self._lock_dir_row(conn, project_id, person_id)
            if d["kind"] == "staff":
                raise pd.PersonInputError("staff_fields_on_firm_list")
            self._check_dir_version(conn, d, expected_version)
            clean = pd.check_person_input(
                d["kind"], name=d["name"] if name is None else name,
                company=d["company"] if company is None else company,
                email=d["email"] if email is None else email)
            changed = {k: clean[k] for k in ("name", "company", "email") if clean[k] != d[k]}
            if changed:
                self._bump_dir(conn, project_id, person_id, by, **changed)
                self._audit(conn, project_id, by, "person_updated",
                            {"person": person_id, "kind": d["kind"], "fields": sorted(changed)})
            return self._dir_one(conn, project_id, person_id)

    def set_directory_initials(self, project_id, person_id, initials, *, expected_version,
                               by) -> dict:
        with self._tx() as conn:
            self._lock_people(conn, [project_id])
            d = self._lock_dir_row(conn, project_id, person_id)
            self._check_dir_version(conn, d, expected_version)
            if d["kind"] == "staff":
                typed = (initials or "").strip()
                self._lock_people(conn, [], firm_person_ids=[d["firm_person_id"]])
                self._set_staff_override(conn, project_id, d,
                                         check_initials(typed) if typed else None, by)
                return self._dir_one(conn, project_id, person_id)
            value = pd.check_typed_initials(d["kind"], initials)
            if value != d["initials"]:
                if not self._reserve(conn, project_id, value, person_id, by):
                    raise self._project_holder(conn, project_id, value)
                self._bump_dir(conn, project_id, person_id, by, initials=value)
                self._audit(conn, project_id, by, "person_initials_set",
                            {"person": person_id, "kind": d["kind"], "from": d["initials"],
                             "to": value})
            return self._dir_one(conn, project_id, person_id)

    def _set_staff_override(self, conn, project_id, d: dict, value: str | None, by) -> bool:
        """Set (`value`) or clear (None, or the firm initials) a staff row's project-only
        override; the caller holds `_lock_people`. A value held in the project by someone else,
        or another firm person's firm initials -> InitialsTaken. True when it changed."""
        r = self._firm_rows(conn, "f.id = %s", (d["firm_person_id"],), lock=True)[0][0]
        finit, did = r["initials"], d["id"]
        if value is None or value == finit:
            target = None
            if finit and not self._reserve(conn, project_id, finit, did, by):
                raise self._project_holder(conn, project_id, finit)
        else:
            held = conn.execute("SELECT person_id FROM directory_initials WHERE project_id = %s"
                                " AND initials = %s", (project_id, value)).fetchone()
            if held is not None and held[0] != did:
                raise self._project_holder(conn, project_id, value)
            firm = conn.execute("SELECT firm_person_id FROM firm_initials WHERE initials = %s",
                                (value,)).fetchone()
            if firm is not None and firm[0] != r["id"]:
                raise InitialsTaken(fr.firm_label(
                    self._firm_rows(conn, "f.id = %s", (firm[0],))[0][0]))
            if not self._reserve(conn, project_id, value, did, by):  # pragma: no cover
                raise RuntimeError("project initials not reserved under the initials lock")
            target = value
        if d["initials"] == target and not d["conflict_initials"]:
            return False
        self._bump_dir(conn, project_id, did, by, initials=target, conflict_initials=None)
        shown = target or finit or ""
        self._mirror_member(conn, project_id, r["id"], shown)
        self._audit(conn, project_id, by, "person_initials_override",
                    {"person": did, "kind": "staff", "initials": shown})
        return True

    def _set_active(self, conn, project_id, person_id, active: bool, expected_version,
                    by) -> None:
        d = self._lock_dir_row(conn, project_id, person_id)
        self._check_dir_version(conn, d, expected_version)
        if (d["inactive_at"] is None) == bool(active):
            return
        now = self.now()
        self._bump_dir(conn, project_id, person_id, by,
                       inactive_at=None if active else now, inactive_by=None if active else by)
        shown = self._dir_one(conn, project_id, person_id)["initials"]
        self._audit(conn, project_id, by, "person_reactivated" if active else "person_inactivated",
                    {"person": person_id, "kind": d["kind"], "initials": shown})

    def set_directory_active(self, project_id, person_id, active, *, expected_version,
                             by) -> dict:
        with self._tx() as conn:
            self._lock_people(conn, [project_id])
            self._set_active(conn, project_id, person_id, active, expected_version, by)
            return self._dir_one(conn, project_id, person_id)

    # --- assignment

    def _retire_key(self, conn, project_id, user_key, firm_person_id, by) -> None:
        """Re-key a member row whose key (a re-used UPN) now belongs to someone else to
        `former:<its directory id>` (R3.4); audited `member_key_retired`."""
        did = self._insert_staff_row(conn, project_id, firm_person_id, by=by)
        conn.execute("UPDATE project_members SET user_key = %s WHERE project_id = %s"
                     " AND user_key = %s", (fr.former_key(did), project_id, user_key))
        self._audit(conn, project_id, by, "member_key_retired", {"person": did})

    def _retire_blocked_keys(self, conn, firm_person_id, by) -> None:
        """A blocked person's member rows keyed by their (re-used) UPN / email (R3.1 / R3.4)."""
        for pid, key in conn.execute(
                "SELECT m.project_id, m.user_key FROM project_members m"
                " JOIN firm_people f ON f.id = m.firm_person_id"
                " WHERE m.firm_person_id = %s AND left(m.user_key, 7) <> 'former:'"
                " AND (lower(m.user_key) = f.upn OR lower(m.user_key) = f.email)"
                " ORDER BY m.project_id, m.user_key FOR UPDATE OF m",
                (firm_person_id,)).fetchall():
            self._retire_key(conn, pid, key, firm_person_id, by)

    def _insert_member(self, conn, project_id, r: dict, role: str, by) -> str:
        """The member row of firm person `r` (key = UPN, else email); a row of another person
        holding that key (a re-used UPN) is retired first. Returns the key."""
        key = r["upn"] or r["email"]
        if not key:
            raise PersonConflict("person_no_email", self._firm_view(conn, r["id"]))
        held = conn.execute("SELECT firm_person_id FROM project_members WHERE project_id = %s"
                            " AND user_key = %s FOR UPDATE", (project_id, key)).fetchone()
        if held is not None and held[0] in (None, r["id"]):
            conn.execute("UPDATE project_members SET firm_person_id = %s, role = %s"
                         " WHERE project_id = %s AND user_key = %s",
                         (r["id"], role, project_id, key))
            return key
        if held is not None:
            self._retire_key(conn, project_id, key, held[0], by)
        conn.execute(  # entra_oid stays empty until they sign in (`signIn: invited`)
            "INSERT INTO project_members (project_id, user_key, display_name, role, added_at,"
            " added_by, firm_person_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (project_id, key, pd.firm_name(r) or None, role, self.now(), by, r["id"]))
        return key

    def _derive_override(self, conn, project_id, did, r, by) -> str:
        """A project-only override derived from the person's name, reserved; "" when none."""
        value = unique_initials(pd.firm_name(r), self._project_taken(conn, project_id)
                                | self._all_firm_initials(conn))
        if not value or not self._reserve(conn, project_id, value, did, by):
            return ""
        conn.execute("UPDATE directory_people SET initials = %s, conflict_initials = NULL"
                     " WHERE project_id = %s AND id = %s", (value, project_id, did))
        return value

    @staticmethod
    def _all_firm_initials(conn) -> set[str]:
        return {r[0] for r in conn.execute("SELECT initials FROM firm_initials")}

    def _assign(self, conn, project_id, firm_person_id, role, *, by, typed: str | None,
                reactivate: bool, derive_on_clash: bool, inactive: bool = False) -> str:
        """Assign firm person to the project (the caller holds `_lock_people` for the project
        and the person); returns the staff row id. See `Store.assign_firm_person`."""
        rows = self._firm_rows(conn, "f.id = %s", (firm_person_id,), lock=True)
        if not rows:
            raise KeyError(firm_person_id)
        r = rows[0][0]
        refusal = fr.firm_refusal(r, inactive=inactive)
        if refusal:
            raise PersonConflict(refusal, self._firm_views(conn, rows)[0])
        have = conn.execute("SELECT " + ", ".join(fr.DIR_COLS) + " FROM directory_people"
                            " WHERE project_id = %s AND firm_person_id = %s FOR UPDATE",
                            (project_id, firm_person_id)).fetchone()
        if have is not None and inactive:
            return have[fr.DIR_COLS.index("id")]  # already listed: nothing changes
        if have is not None:
            d = dict(zip(fr.DIR_COLS, have))
            did = d["id"]
            if d["inactive_at"] is not None:
                if not reactivate:
                    raise PersonConflict("person_inactive", self._dir_one(conn, project_id, did))
                self._set_active(conn, project_id, did, True, None, by)
            key = self._primary_key(conn, project_id, firm_person_id)
            if key is None:
                self._insert_member(conn, project_id, r, role, by)
            else:
                old = conn.execute("SELECT role FROM project_members WHERE project_id = %s"
                                   " AND user_key = %s FOR UPDATE", (project_id, key)).fetchone()
                if old[0] != role:
                    conn.execute("UPDATE project_members SET role = %s WHERE project_id = %s"
                                 " AND user_key = %s", (role, project_id, key))
                    self._audit(conn, project_id, by, "role_changed",
                                {"person": did, "from": old[0], "to": role})
            if typed is not None:
                self._set_staff_override(conn, project_id, self._lock_dir_row(
                    conn, project_id, did), typed, by)
            return did
        n = conn.execute("SELECT count(*) FROM directory_people WHERE project_id = %s",
                         (project_id,)).fetchone()[0]
        if n >= pd.MAX_PEOPLE_PER_PROJECT:
            raise PersonConflict("directory_full")
        if typed is not None:
            held = conn.execute("SELECT 1 FROM directory_initials WHERE project_id = %s"
                                " AND initials = %s", (project_id, typed)).fetchone()
            if held is not None:
                raise self._project_holder(conn, project_id, typed)
            firm = conn.execute("SELECT firm_person_id FROM firm_initials WHERE initials = %s",
                                (typed,)).fetchone()
            if firm is not None and firm[0] != firm_person_id:
                raise InitialsTaken(fr.firm_label(self._firm_rows(conn, "f.id = %s",
                                                                  (firm[0],))[0][0]))
        did = self._insert_staff_row(conn, project_id, firm_person_id, by=by)
        self._insert_member(conn, project_id, r, role, by)
        override = ""
        if typed is not None:
            if not self._reserve(conn, project_id, typed, did, by):  # pragma: no cover
                raise RuntimeError("project initials not reserved under the initials lock")
            conn.execute("UPDATE directory_people SET initials = %s WHERE project_id = %s"
                         " AND id = %s", (typed, project_id, did))
            override = typed
        if r["review_state"] == "new":
            self._audit(conn, None, by, "firm_person_assigned_unreviewed",
                        {"person": firm_person_id, "project": project_id})
            if not override and not r["initials"]:
                override = self._derive_override(conn, project_id, did, r, by)
        elif not r["initials"]:
            staff = self._staff_rows(conn, firm_person_id)
            value = fr.derive_firm_initials(
                r, self._taken_for(conn, firm_person_id, staff),
                [] if typed else [s["initials"] for s in staff if s["initials"]])
            if value:
                self._set_firm_initials(conn, firm_person_id, value, staff, by)
                r["initials"] = value
        if not override and r["initials"] \
                and not self._reserve(conn, project_id, r["initials"], did, by):
            if not derive_on_clash:
                raise self._project_holder(conn, project_id, r["initials"])
            override = self._derive_override(conn, project_id, did, r, by)
            if not override:
                self._flag_conflict(conn, project_id, did, r["initials"])
        shown = self._dir_one(conn, project_id, did)["initials"]
        self._mirror_member(conn, project_id, firm_person_id, shown)
        detail = {"person": did, "role": role}
        if shown:
            detail["initials"] = shown
        self._audit(conn, project_id, by, "member_added", detail)
        if override:
            self._audit(conn, project_id, by, "person_initials_override",
                        {"person": did, "kind": "staff", "initials": override})
        if inactive:
            self._set_active(conn, project_id, did, False, None, by)
        return did

    def assign_firm_person(self, project_id, firm_person_id, role, *, by,
                           initials: str | None = None, reactivate: bool = False,
                           inactive: bool = False) -> dict:
        check_role(role)
        if inactive and reactivate:
            raise ValueError("inactive and reactivate are exclusive")
        typed = check_initials(initials) if initials not in (None, "") else None
        with self._tx() as conn:
            self._need_project(conn, project_id)
            self._lock_people(conn, [project_id], firm_person_ids=[firm_person_id])
            self._heal_if_due(conn, project_id)
            did = self._assign(conn, project_id, firm_person_id, role, by=by, typed=typed,
                               reactivate=reactivate, derive_on_clash=False,
                               inactive=inactive)
            return self._dir_one(conn, project_id, did)

    def upsert_member(self, project_id, email, role, by, name="", *,
                      create_firm_person: bool = False) -> dict:
        check_role(role)
        key = check_email(email)
        name = check_member_name(name)
        with self._tx() as conn:
            self._need_project(conn, project_id)
            self._lock_people(conn, [project_id])
            self._heal_if_due(conn, project_id)
            hit = self._member_by_email(conn, project_id, key)
            if hit is not None:
                if not fr.addressable(hit[0]):
                    raise PersonConflict("member_not_addressable")
                fid = hit[1]
            else:
                found = self._find_firm(conn, "", [key])
                if found is not None:
                    fid = found[0]["id"]
                elif create_firm_person:
                    fid = self._insert_firm_person(
                        conn, {"email": key, "display_name": name or None, "source": "manual"},
                        by=by, review_state="kept")
                    self._audit(conn, None, by, "firm_person_added", {"person": fid})
                else:
                    raise PersonConflict("not_in_firm_list")
            self._lock_people(conn, [], firm_person_ids=[fid])
            self._assign(conn, project_id, fid, role, by=by, typed=None, reactivate=False,
                         derive_on_clash=True)
            user_key = self._primary_key(conn, project_id, fid)
            if name:
                self._fill_name(conn, project_id, user_key, fid, name, by)
            return self._member_one(conn, project_id, user_key)

    def _fill_name(self, conn, project_id, key, firm_person_id, name, by) -> dict:
        """Fill an empty member name (never overwrites), the firm person's name when they have
        none, then their initials: firm initials when kept without any (Task 2 rule), else the
        project row's (R3.2); audited `member_name_filled` when something changed. The caller
        holds `_lock_people` for the project and the person."""
        name_set = False
        if name:
            name_set = conn.execute(
                "UPDATE project_members SET display_name = %s WHERE project_id = %s"
                " AND user_key = %s AND (display_name IS NULL OR display_name = '')"
                " RETURNING 1", (name, project_id, key)).fetchone() is not None
        stored = conn.execute("SELECT display_name FROM project_members WHERE project_id = %s"
                              " AND user_key = %s", (project_id, key)).fetchone()[0]
        rows = self._firm_rows(conn, "f.id = %s", (firm_person_id,), lock=True)
        r = rows[0][0]
        if not pd.firm_name(r) and stored:
            conn.execute("UPDATE firm_people SET display_name = %s WHERE id = %s"
                         " AND (display_name IS NULL OR display_name = '')",
                         (stored, firm_person_id))
            r["display_name"] = stored
        did = self._insert_staff_row(conn, project_id, firm_person_id, by=by)
        before = self._dir_one(conn, project_id, did)["initials"]
        if not r["initials"] and r["review_state"] == "kept":
            self._lock_people(conn, [], firm_person_ids=[firm_person_id])
            staff = self._staff_rows(conn, firm_person_id)
            value = fr.derive_firm_initials(r, self._taken_for(conn, firm_person_id, staff),
                                            [s["initials"] for s in staff if s["initials"]])
            if value:
                self._set_firm_initials(conn, firm_person_id, value, staff, by)
                r["initials"] = value
        self._settle_staff_initials(conn, project_id, by=by)
        if not r["initials"] and not self._dir_one(conn, project_id, did)["initials"]:
            value = self._derive_override(conn, project_id, did, r, by)
            if value:
                self._audit(conn, project_id, by, "person_initials_override",
                            {"person": did, "kind": "staff", "initials": value})
        after = self._dir_one(conn, project_id, did)["initials"]
        if after:
            self._mirror_member(conn, project_id, firm_person_id, after)
        out = {"email": key, "nameSet": name_set, "initials": after if after != before else ""}
        if name_set or out["initials"]:
            self._audit(conn, project_id, by, "member_name_filled", out)
        return out

    def set_member_initials(self, project_id, email, initials, by) -> dict:
        value = check_initials(initials)
        key = (email or "").strip().lower()
        with self._tx() as conn:
            self._need_project(conn, project_id)
            self._lock_people(conn, [project_id])
            self._heal_if_due(conn, project_id)
            hit = self._member_by_email(conn, project_id, key)
            if hit is None:
                raise KeyError(key)
            user_key, fid = hit
            if not fr.addressable(user_key):
                raise PersonConflict("member_not_addressable")
            self._lock_people(conn, [], firm_person_ids=[fid])
            did = self._insert_staff_row(conn, project_id, fid, by=by)
            self._set_staff_override(conn, project_id, self._lock_dir_row(conn, project_id, did),
                                     value, by)
            return self._member_one(conn, project_id, user_key)

    def fill_member_name(self, project_id, email, name, by) -> dict:
        name = check_member_name(name)
        key = (email or "").strip().lower()
        with self._tx() as conn:
            self._lock_people(conn, [project_id])
            self._heal_if_due(conn, project_id)
            hit = self._member_by_email(conn, project_id, key)
            if hit is None:
                raise KeyError(key)
            self._lock_people(conn, [], firm_person_ids=[hit[1]])
            return self._fill_name(conn, project_id, hit[0], hit[1], name, by)

    def remove_member(self, project_id, email, by) -> bool:
        """Marks the member's assignment inactive (never deletes); True when the member
        exists (already inactive: True, nothing written)."""
        key = (email or "").strip().lower()
        with self._tx() as conn:
            self._lock_people(conn, [project_id])
            self._heal_if_due(conn, project_id)
            hit = self._member_by_email(conn, project_id, key)
            if hit is None:
                return False
            if not fr.addressable(hit[0]):
                raise PersonConflict("member_not_addressable")
            did = self._insert_staff_row(conn, project_id, hit[1], by=by)
            self._set_active(conn, project_id, did, False, None, by)
        return True

    # --- sign-in

    def member_access(self, project_id, oid, emails, display_name="") -> tuple[str | None, bool]:
        oid = (oid or "").strip().lower()
        keys = normalize_emails(emails)
        params = {"p": project_id, "oid": oid, "keys": keys}
        with self._tx() as conn:
            row = conn.execute(_MEMBER_ACCESS_FAST_SQL, params).fetchone() if oid else None
            if row is None:
                row = conn.execute(_MEMBER_ACCESS_SQL, params).fetchone()
            left, me_id, user_key, role, m_oid, m_name, fid, inactive_at, fstatus, did = row
            left = bool(left)
            if user_key is None:
                return None, left
            active = not left and inactive_at is None and fstatus not in ("inactive", "left")
            if not left:
                need_oid = bool(oid) and (m_oid or "").strip().lower() != oid
                need_name = bool(display_name) and not m_name
                if need_oid or need_name or fid is None or did is None:
                    self._sign_in_fill(conn, project_id, user_key, oid, me_id,
                                       display_name if need_name else "", need_oid)
            return (role if active else None), left

    def member_role(self, project_id, oid, emails, display_name="") -> str | None:
        return self.member_access(project_id, oid, emails, display_name)[0]

    def _sign_in_fill(self, conn, project_id, user_key, oid, me_id, name, need_oid) -> None:
        """The sign-in writes (R3.1): link the member row (heal), bind the token's object id
        only to the member's own firm person, fill an empty name and derive initials."""
        self._lock_people(conn, [project_id])
        fid = conn.execute("SELECT firm_person_id FROM project_members WHERE project_id = %s"
                           " AND user_key = %s", (project_id, user_key)).fetchone()[0]
        if fid is None or not conn.execute(
                "SELECT 1 FROM directory_people WHERE project_id = %s AND firm_person_id = %s",
                (project_id, fid)).fetchone():
            self._ensure_member_rows(conn, project_id, by=fr.HEAL_BY, oid=oid, key=user_key)
            fid = conn.execute("SELECT firm_person_id FROM project_members WHERE project_id = %s"
                               " AND user_key = %s", (project_id, user_key)).fetchone()[0]
        self._lock_people(conn, [], firm_person_ids=[fid])
        if need_oid and oid:
            r = self._firm_rows(conn, "f.id = %s", (fid,), lock=True)[0][0]
            bound = r["entra_oid"] == oid
            if not bound and me_id is None and r["entra_oid"] is None \
                    and not fr.firm_refusal(r) and not r["link_blocked"]:
                bound = conn.execute(
                    "UPDATE firm_people SET entra_oid = %(o)s, oid_source = 'token',"
                    " link_candidate_oid = NULL WHERE id = %(id)s AND entra_oid IS NULL"
                    " AND NOT EXISTS (SELECT 1 FROM firm_people o WHERE o.entra_oid = %(o)s)"
                    " RETURNING 1", {"o": oid, "id": fid}).fetchone() is not None
                if bound:
                    self._audit(conn, None, user_key, "firm_person_linked",
                                {"person": fid, "via": "sign_in"})
            elif not bound and me_id is None and r["oid_source"] == "csv" \
                    and not r["link_blocked"]:
                bound = conn.execute(
                    "UPDATE firm_people SET entra_oid = %(o)s, oid_source = 'token'"
                    " WHERE id = %(id)s AND oid_source = 'csv' AND NOT EXISTS ("
                    "  SELECT 1 FROM firm_people o WHERE o.entra_oid = %(o)s) RETURNING 1",
                    {"o": oid, "id": fid}).fetchone() is not None
                if bound:
                    fr.LOG.warning("people: sign-in re-linked a list entry imported from a"
                                   " users file (1 row)")
                    self._audit(conn, None, user_key, "firm_person_relinked",
                                {"person": fid, "via": "sign_in"})
            if bound:
                conn.execute("UPDATE project_members SET entra_oid = %s WHERE project_id = %s"
                             " AND user_key = %s AND (entra_oid IS NULL OR entra_oid = '')",
                             (oid, project_id, user_key))
        if name:
            self._fill_name(conn, project_id, user_key, fid, name, user_key)

    def memberships(self, oid, emails) -> dict[str, str]:
        oid = (oid or "").strip().lower()
        with self._tx() as conn:
            rows = conn.execute(_MEMBERSHIPS_SQL, {"oid": oid,
                                                   "keys": normalize_emails(emails)}).fetchall()
        if any(r[4] for r in rows):
            return {}
        return {pid: role for pid, role, inactive_at, fstatus, _left in rows
                if inactive_at is None and fstatus not in ("inactive", "left")}

    def firm_left(self, oid, emails) -> bool:
        oid = (oid or "").strip().lower()
        with self._tx() as conn:
            return bool(conn.execute(_FIRM_LEFT_SQL, {"oid": oid,
                                                      "keys": normalize_emails(emails)}
                                     ).fetchone()[0])

    # ------------------------------------------------------------ NYA firm list (migration 25)
    # Lock order everywhere: firm initials lock -> project initials locks (sorted) -> rows by id.

    def _lock_people(self, conn, project_ids: Iterable[str] = (), *,
                     firm_person_ids: Iterable[str] = ()) -> list[str]:
        """Take the firm initials lock, then the initials locks of `project_ids` plus every
        project where one of `firm_person_ids` has a staff row (read under the firm lock, so
        stable: assignments take it too), in sorted order. Returns the locked project ids."""
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (INITIALS_LOCK_CLASS, FIRM_LOCK_KEY))
        pids = set(project_ids)
        ids = sorted(set(firm_person_ids))
        if ids:
            pids.update(r[0] for r in conn.execute(
                "SELECT DISTINCT project_id FROM directory_people WHERE firm_person_id = ANY(%s)",
                (ids,)))
        for pid in sorted(pids):
            self._lock_initials(conn, pid)
        return sorted(pids)

    _FIRM_SELECT = ("SELECT " + ", ".join(f"f.{c}" for c in fr.FIRM_COLS)
                    + ", ARRAY(SELECT i.initials FROM firm_initials i"
                    "  WHERE i.firm_person_id = f.id ORDER BY i.reserved_at, i.initials)"
                    " FROM firm_people f")

    @staticmethod
    def _firm_dict(row) -> tuple[dict, list[str]]:
        n = len(fr.FIRM_COLS)
        return dict(zip(fr.FIRM_COLS, row[:n])), list(row[n] or [])

    def _firm_rows(self, conn, where: str = "", params=(), *, lock: bool = False):
        sql = self._FIRM_SELECT + (f" WHERE {where}" if where else "") + " ORDER BY f.id"
        if lock:
            sql += " FOR UPDATE OF f"
        return [self._firm_dict(r) for r in conn.execute(sql, params).fetchall()]

    @staticmethod
    def _firm_projects(conn, ids: list[str] | None) -> dict[str, list[dict]]:
        rows = conn.execute(
            "SELECT DISTINCT ON (d.project_id, d.id) d.firm_person_id, d.project_id, p.name,"
            " m.role, d.inactive_at, f.firm_status"
            " FROM directory_people d JOIN projects p ON p.id = d.project_id"
            " JOIN firm_people f ON f.id = d.firm_person_id"
            " LEFT JOIN project_members m ON m.project_id = d.project_id"
            "  AND m.firm_person_id = d.firm_person_id"
            " WHERE d.kind = 'staff' AND p.deleted_at IS NULL" + (" AND d.firm_person_id = ANY(%s)" if ids is not None
                                         else "")
            + " ORDER BY d.project_id, d.id, m.added_at",
            (ids,) if ids is not None else ()).fetchall()
        out: dict[str, list[dict]] = {}
        for fid, pid, name, role, inactive_at, status in sorted(
                rows, key=lambda r: (r[2].casefold(), r[1])):
            out.setdefault(fid, []).append(fr.project_entry(pid, name, role, inactive_at, status))
        return out

    def _firm_views(self, conn, rows, domains=frozenset()) -> list[dict]:
        projects = self._firm_projects(conn, [r["id"] for r, _ in rows]) if rows else {}
        return [fr.firm_view(r, h, projects.get(r["id"], []), domains) for r, h in rows]

    def _firm_view(self, conn, person_id) -> dict:
        rows = self._firm_rows(conn, "f.id = %s", (person_id,))
        if not rows:
            raise KeyError(person_id)
        return self._firm_views(conn, rows)[0]

    def list_firm_people(self, *, domains: frozenset[str] = frozenset()) -> list[dict]:
        with self._tx() as conn:
            rows = self._firm_rows(conn)
            projects = self._firm_projects(conn, None)
        return fr.sort_people([fr.firm_view(r, h, projects.get(r["id"], []), domains)
                               for r, h in rows])

    def firm_person(self, person_id, *, domains: frozenset[str] = frozenset()) -> dict | None:
        with self._tx() as conn:
            rows = self._firm_rows(conn, "f.id = %s", (person_id,))
            return self._firm_views(conn, rows, domains)[0] if rows else None

    def firm_labels(self, ids) -> dict[str, str]:
        wanted = sorted({str(i) for i in ids or () if i})
        if not wanted:
            return {}
        cols = ("id", "name_override", "display_name", "given_name", "surname", "initials")
        with self._tx() as conn:
            rows = conn.execute("SELECT " + ", ".join(cols) + " FROM firm_people"
                                " WHERE id = ANY(%s)", (wanted,)).fetchall()
        return {r[0]: fr.firm_label(dict(zip(cols, r))) for r in rows}

    def firm_candidates(self, project_id: str) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(_FIRM_CANDIDATES_SQL, {"p": project_id}).fetchall()
        return fr.candidates_sorted(
            [fr.candidate_view(dict(zip(fr.CANDIDATE_COLS, r[:-1])), r[-1]) for r in rows])

    def _find_firm(self, conn, oid: str, keys: list[str]):
        """`find_firm_person`'s match (R2.3, two modes; link-blocked rows never match by
        email) as (row, initials history), or None."""
        if oid:
            rows = self._firm_rows(conn, "f.entra_oid = %s", (oid,))
            if rows:
                return rows[0]
            if not keys:
                return None
            rows = self._firm_rows(
                conn, "(f.upn = ANY(%s) OR f.email = ANY(%s)) AND f.entra_oid IS NULL"
                " AND f.firm_status <> 'left' AND f.review_state <> 'excluded'"
                " AND NOT f.link_blocked", (keys, keys))
        else:
            if not keys:
                return None
            rows = self._firm_rows(conn, "(f.upn = ANY(%s) OR f.email = ANY(%s))"
                                   " AND NOT f.link_blocked", (keys, keys))
        hit = fr.pick_match([r for r, _ in rows], with_oid=bool(oid))
        return next(((r, h) for r, h in rows if r["id"] == hit), None)

    def find_firm_person(self, *, oid: str = "", emails: Iterable[str] = ()) -> dict | None:
        oid = (oid or "").strip().lower()
        keys = normalize_emails(emails)
        with self._tx() as conn:
            hit = self._find_firm(conn, oid, keys)
            return self._firm_views(conn, [hit])[0] if hit else None

    def firm_refresh_rows(self) -> list[FirmRow]:
        with self._tx() as conn:
            return [fr.firm_row(r) for r, _ in self._firm_rows(conn)]

    def firm_initials_taken(self) -> set[str]:
        with self._tx() as conn:
            return {r[0] for r in conn.execute("SELECT initials FROM firm_initials")}

    def people_backfill_gaps(self) -> dict:
        with self._tx() as conn:
            row = conn.execute(_PEOPLE_GAPS_SQL).fetchone()
        return {"unlinked": int(row[0]), "noDirectoryRow": int(row[1]),
                "initialsNotReserved": int(row[2])}

    # --- refresh

    def apply_firm_refresh(self, plan: RefreshPlan, *, holder: str, source: str,
                           by: str) -> dict:
        if source not in FIRM_REFRESH_SOURCES:
            raise ValueError(f"unknown refresh source {source!r}")
        with self._tx() as conn:
            fenced = conn.execute(
                "SELECT 1 FROM firm_directory_sync WHERE id = 1 AND lease_holder = %s"
                " AND lease_until > now() FOR UPDATE", (holder,)).fetchone()
            if fenced is None:
                return {"status": "lease_lost"}
            counts = self._apply_plan(conn, plan, source=source, by=by)
        return {"status": "applied", "counts": counts, "warnings": list(plan.warnings)}

    def _apply_plan(self, conn, plan: RefreshPlan, *, source: str, by: str) -> dict:
        """The refresh writes, idempotent: every write is guarded so a second applier of the same
        plan writes (and audits) nothing; never touches firm status, review state, initials or
        `version` (an Admin's open review never goes stale)."""
        self._lock_people(conn, ())
        now = self.now()
        counts = dict.fromkeys(fr.WRITE_COUNTS, 0)
        oid_source = fr.OID_SOURCE[source]

        def audit(action, person, **extra):
            self._audit(conn, None, by, action, {"person": person, **extra})

        for rid, u in plan.links:
            if conn.execute(
                    "UPDATE firm_people SET entra_oid = %(o)s, oid_source = %(s)s,"
                    " link_candidate_oid = NULL WHERE id = %(id)s AND entra_oid IS NULL"
                    " AND NOT link_blocked AND NOT EXISTS (SELECT 1 FROM firm_people o"
                    "  WHERE o.entra_oid = %(o)s) RETURNING id",
                    {"o": u.oid, "s": oid_source, "id": rid}).fetchone():
                counts["links"] += 1
                audit("firm_person_linked", rid)
        for rid, u in plan.relinks:
            if conn.execute(
                    "UPDATE firm_people SET entra_oid = %(o)s, oid_source = 'graph'"
                    " WHERE id = %(id)s AND oid_source = 'csv' AND entra_oid IS DISTINCT FROM %(o)s"
                    " AND NOT EXISTS (SELECT 1 FROM firm_people o WHERE o.entra_oid = %(o)s)"
                    " RETURNING id", {"o": u.oid, "id": rid}).fetchone():
                counts["relinks"] += 1
                audit("firm_person_relinked", rid)
        for rid, changes in plan.updates:
            values = fr.entra_values(changes)
            if not values:
                continue
            cols = list(values)
            sets = ", ".join(f"{c} = %({c})s" for c in cols)
            distinct = (f"({', '.join(cols)}) IS DISTINCT FROM"
                        f" ({', '.join(f'%({c})s::text' for c in cols)})")
            if conn.execute(f"UPDATE firm_people SET {sets}, entra_changed_at = %(now)s"
                            f" WHERE id = %(id)s AND {distinct} RETURNING id",
                            {**values, "now": now, "id": rid}).fetchone():
                counts["updates"] += 1
                audit("firm_person_entra_updated", rid, fields=sorted(changes))
        changed: set[str] = set()
        for rid, state in plan.states.items():
            if conn.execute("UPDATE firm_people SET entra_state = %s, entra_changed_at = %s"
                            " WHERE id = %s AND entra_state IS DISTINCT FROM %s RETURNING id",
                            (state, now, rid, state)).fetchone():
                changed.add(rid)
        for event, action in fr.STATE_AUDIT:
            for rid in getattr(plan, event):
                if rid in changed:
                    counts[event] += 1
                    audit(action, rid)
        for rid, oid in plan.link_candidates:
            if conn.execute("UPDATE firm_people SET link_candidate_oid = %s WHERE id = %s"
                            " AND entra_oid IS NULL AND link_candidate_oid IS DISTINCT FROM %s"
                            " RETURNING id", (oid, rid, oid)).fetchone():
                counts["linkCandidates"] += 1
        for rid, _oid in plan.blocks:
            if conn.execute("UPDATE firm_people SET link_blocked = true,"
                            " link_candidate_oid = NULL WHERE id = %s AND NOT link_blocked"
                            " RETURNING id", (rid,)).fetchone():
                counts["blocks"] += 1
                audit("firm_person_link_refused", rid)
                self._retire_blocked_keys(conn, rid, by)
        for u in plan.adds:
            new_id = self._insert_firm_person(conn, {
                **fr.new_person_values(u), "oid_source": oid_source, "source": source,
                "entra_seen_at": now, "entra_changed_at": now}, by=by, upsert_oid=True)
            if new_id is not None:
                counts["adds"] += 1
                audit("firm_person_imported", new_id)
        if plan.seen_oids:
            conn.execute(
                "UPDATE firm_people f SET entra_seen_at = %s FROM unnest(%s::text[]) o(oid)"
                " WHERE f.entra_oid = o.oid AND (f.entra_seen_at IS NULL OR f.entra_seen_at < %s)",
                (now, list(plan.seen_oids), fr.seen_cutoff(now)))
        self._audit(conn, None, by, "firm_directory_refreshed",
                    {"source": source, "counts": counts, "warnings": list(plan.warnings)})
        return counts

    def _insert_firm_person(self, conn, values: dict, *, by: str, upsert_oid: bool = False,
                            review_state: str = "new", person_id: str | None = None
                            ) -> str | None:
        """Insert a firm person with `person_id`, else a random id (a random one again, in a
        savepoint, on an id clash). `upsert_oid`: an existing row with the same object id wins
        (None returned)."""
        now = self.now()
        row = {"review_state": review_state, "firm_status": "active", "version": 1,
               "created_at": now, "created_by": by, "updated_at": now, "updated_by": by,
               **values}
        cols = list(row)
        sql = (f"INSERT INTO firm_people (id, {', '.join(cols)})"
               f" VALUES (%(id)s, {', '.join(f'%({c})s' for c in cols)})")
        if upsert_oid:
            sql += " ON CONFLICT (entra_oid) WHERE entra_oid IS NOT NULL DO NOTHING"
        sql += " RETURNING id"
        for attempt in (0, 1, 2):
            new_id = person_id if attempt == 0 and person_id else secrets.token_hex(6)
            try:
                with conn.transaction():
                    got = conn.execute(sql, {**row, "id": new_id}).fetchone()
                return got[0] if got else None
            except psycopg.errors.UniqueViolation:
                if attempt == 2:
                    raise
        return None  # pragma: no cover

    # --- lease

    def claim_firm_refresh(self, holder: str, *, lease_seconds: int = FIRM_LEASE_SECONDS,
                           trigger: str) -> bool:
        with self._tx() as conn:
            return conn.execute(
                "INSERT INTO firm_directory_sync (id, lease_holder, lease_until, last_trigger,"
                " last_started_at) VALUES (1, %(h)s, now() + make_interval(secs => %(s)s),"
                " %(t)s, now())"
                " ON CONFLICT (id) DO UPDATE SET lease_holder = EXCLUDED.lease_holder,"
                " lease_until = EXCLUDED.lease_until, last_trigger = EXCLUDED.last_trigger,"
                " last_started_at = now()"
                " WHERE firm_directory_sync.lease_until IS NULL"
                "  OR firm_directory_sync.lease_until < now() RETURNING 1",
                {"h": holder, "s": int(lease_seconds), "t": trigger}).fetchone() is not None

    def renew_firm_refresh(self, holder: str, lease_seconds: int = FIRM_LEASE_SECONDS) -> bool:
        with self._tx() as conn:
            return conn.execute(
                "UPDATE firm_directory_sync SET lease_until = now() + make_interval(secs => %s)"
                " WHERE id = 1 AND lease_holder = %s AND lease_until > now() RETURNING 1",
                (int(lease_seconds), holder)).fetchone() is not None

    def finish_firm_refresh(self, holder: str, *, status: str, counts: dict,
                            error: str | None = None) -> bool:
        if status not in FIRM_REFRESH_OUTCOMES:
            raise ValueError(f"unknown refresh status {status!r}")
        with self._tx() as conn:
            return conn.execute(
                "UPDATE firm_directory_sync SET lease_holder = NULL, lease_until = NULL,"
                " last_finished_at = now(), last_status = %(st)s, last_error = %(e)s,"
                " last_counts = %(c)s, last_success_at = CASE WHEN %(st)s IN ('ok', 'warning')"
                "  THEN now() ELSE last_success_at END"
                " WHERE id = 1 AND lease_holder = %(h)s RETURNING 1",
                {"st": status, "e": error, "c": Jsonb(counts or {}), "h": holder}
            ).fetchone() is not None

    def record_firm_refresh_outcome(self, status: str, error: str | None = None) -> None:
        if status not in FIRM_REFRESH_OUTCOMES:
            raise ValueError(f"unknown refresh status {status!r}")
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO firm_directory_sync (id, last_finished_at, last_status, last_error)"
                " VALUES (1, now(), %(st)s, %(e)s) ON CONFLICT (id) DO UPDATE SET"
                " last_finished_at = now(), last_status = %(st)s, last_error = %(e)s",
                {"st": status, "e": error})

    def firm_refresh_state(self) -> dict:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT last_trigger, last_started_at, last_finished_at, last_status,"
                " last_error, last_counts, last_success_at,"
                " (lease_holder IS NOT NULL AND lease_until > now())"
                " FROM firm_directory_sync WHERE id = 1").fetchone()
        if row is None:
            return fr.refresh_state_view(None, False)
        keys = ("last_trigger", "last_started_at", "last_finished_at", "last_status",
                "last_error", "last_counts", "last_success_at")
        return fr.refresh_state_view(dict(zip(keys, row[:7])), row[7])

    # --- Admin edits

    def _stale_check(self, conn, row: dict, history, expected_version) -> None:
        if expected_version is not None and int(row["version"]) != int(expected_version):
            raise StalePerson(self._firm_views(conn, [(row, history)])[0])

    def _bump(self, conn, person_id, by, **sets) -> None:
        cols = ", ".join(f"{c} = %({c})s" for c in sets)
        conn.execute(f"UPDATE firm_people SET {cols}{', ' if cols else ''}version = version + 1,"
                     " updated_at = %(at)s, updated_by = %(by)s WHERE id = %(id)s",
                     {**sets, "at": self.now(), "by": by, "id": person_id})

    def _staff_rows(self, conn, person_id, *, live_only: bool = False) -> list[dict]:
        """The person's staff rows; `live_only`: not in a deleted project (firm-level
        initials / review checks ignore deleted projects; their rows stay as they are)."""
        keys = ("project_id", "id", "initials", "conflict_initials")
        live = (" AND d.project_id IN (SELECT id FROM projects WHERE deleted_at IS NULL)"
                if live_only else "")
        return [dict(zip(keys, r)) for r in conn.execute(
            "SELECT d.project_id, d.id, d.initials, d.conflict_initials FROM directory_people d"
            " WHERE d.firm_person_id = %s" + live + " ORDER BY d.created_at, d.project_id",
            (person_id,))]

    def _initials_holders(self, conn, value: str, person_id: str,
                          staff: list[dict]) -> InitialsTaken | None:
        """Who holds `value` against firm person `person_id` (R2.6): another firm person in
        `firm_initials` (current or old), or someone else in a project where this person has a
        staff row without an override. None = free for them."""
        held = conn.execute(
            "SELECT f.id FROM firm_initials i JOIN firm_people f ON f.id = i.firm_person_id"
            " WHERE i.initials = %s", (value,)).fetchone()
        if held and held[0] != person_id:
            rows = self._firm_rows(conn, "f.id = %s", (held[0],))
            return InitialsTaken(fr.firm_label(rows[0][0]))
        plain = [s for s in staff if not s["initials"]]
        if not plain:
            return None
        hit = conn.execute(
            "SELECT i.project_id, p.name, d.kind, d.name, d.initials, d.firm_person_id"
            " FROM directory_initials i JOIN projects p ON p.id = i.project_id"
            " JOIN directory_people d ON d.project_id = i.project_id AND d.id = i.person_id"
            " WHERE i.initials = %s AND (i.project_id, i.person_id) <> ALL ("
            "  SELECT * FROM unnest(%s::text[], %s::text[]))"
            " AND i.project_id = ANY(%s) AND p.deleted_at IS NULL"
            " ORDER BY p.name, i.project_id LIMIT 1",
            (value, [s["project_id"] for s in plain], [s["id"] for s in plain],
             [s["project_id"] for s in plain])).fetchone()
        if hit is None:
            return None
        _pid, pname, kind, name, initials, fid = hit
        firm = self._firm_rows(conn, "f.id = %s", (fid,))[0][0] if fid else None
        return InitialsTaken(fr.directory_label(
            {"kind": kind, "name": name, "initials": initials or value}, firm), pname)

    def _taken_for(self, conn, person_id, staff: list[dict]) -> set[str]:
        """Values firm person `person_id` cannot take: other firm people's (current or old)
        and, in projects where they show their firm initials, values held by someone else."""
        taken = {r[0] for r in conn.execute(
            "SELECT initials FROM firm_initials WHERE firm_person_id <> %s", (person_id,))}
        plain = [s for s in staff if not s["initials"]]
        if plain:
            taken.update(r[0] for r in conn.execute(
                "SELECT i.initials FROM directory_initials i WHERE i.project_id = ANY(%s)"
                " AND (i.project_id, i.person_id) <> ALL ("
                "  SELECT * FROM unnest(%s::text[], %s::text[]))",
                ([s["project_id"] for s in plain], [s["project_id"] for s in plain],
                 [s["id"] for s in plain])))
        return taken

    def _set_firm_initials(self, conn, person_id: str, value: str, staff: list[dict],
                           by: str) -> None:
        """Reserve `value` firm-wide for the person (old values stay theirs), show it, reserve it
        in every project where they show their firm initials (or where their override equals
        it, which is then cleared) and mirror it into their member rows there. The caller holds
        `_lock_people` for the person and checked `value` is free for them."""
        now = self.now()
        conn.execute("INSERT INTO firm_initials (initials, firm_person_id, reserved_at,"
                     " reserved_by) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                     (value, person_id, now, by))
        holder = conn.execute("SELECT firm_person_id FROM firm_initials WHERE initials = %s",
                              (value,)).fetchone()
        if holder is None or holder[0] != person_id:
            raise RuntimeError("firm initials not reserved under the firm lock")
        conn.execute("UPDATE firm_people SET initials = %s WHERE id = %s", (value, person_id))
        for s in staff:
            if s["initials"] and s["initials"] != value:
                continue  # a project-only override stays
            got = conn.execute(
                "INSERT INTO directory_initials (project_id, initials, person_id, reserved_at,"
                " reserved_by) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
                " RETURNING 1", (s["project_id"], value, s["id"], now, by)).fetchone()
            if got is None:
                own = conn.execute("SELECT person_id FROM directory_initials WHERE project_id = %s"
                                   " AND initials = %s", (s["project_id"], value)).fetchone()
                if own is None or own[0] != s["id"]:
                    raise RuntimeError("project initials not reserved under the initials lock")
            conn.execute("UPDATE directory_people SET initials = NULL, conflict_initials = NULL"
                         " WHERE project_id = %s AND id = %s", (s["project_id"], s["id"]))
            self._mirror_member(conn, s["project_id"], person_id, value)

    def set_firm_review(self, changes, *, by: str) -> list[dict]:
        items = fr.check_review_changes(changes)
        if not items:
            return []
        ids = [c["id"] for c in items]
        with self._tx() as conn:
            self._lock_people(conn, (), firm_person_ids=ids)
            rows = {r["id"]: (r, h) for r, h in self._firm_rows(conn, "f.id = ANY(%s)", (ids,),
                                                              lock=True)}
            missing = [i for i in ids if i not in rows]
            if missing:
                raise KeyError(missing[0])
            stale = [rows[c["id"]] for c in items if int(rows[c["id"]][0]["version"]) != c["version"]]
            if stale:
                raise StalePerson(self._firm_views(conn, stale))
            on_projects = {r[0] for r in conn.execute(  # deleted projects don't count
                "SELECT DISTINCT d.firm_person_id FROM directory_people d"
                " JOIN projects p ON p.id = d.project_id"
                " WHERE d.firm_person_id = ANY(%s) AND p.deleted_at IS NULL", (ids,))}
            for c in items:
                r, h = rows[c["id"]]
                if c["state"] == "excluded" and r["review_state"] != "excluded" \
                        and c["id"] in on_projects:
                    raise PersonConflict("person_on_projects", self._firm_views(conn, [(r, h)])[0])
            for c in items:
                r, _ = rows[c["id"]]
                if c["state"] == r["review_state"]:
                    continue
                detail = {}
                self._bump(conn, c["id"], by, review_state=c["state"])
                if c["state"] == "kept" and not r["initials"]:
                    staff = self._staff_rows(conn, c["id"], live_only=True)
                    value = fr.derive_firm_initials(
                        r, self._taken_for(conn, c["id"], staff),
                        [s["initials"] for s in staff if s["initials"]])
                    if value:
                        self._set_firm_initials(conn, c["id"], value, staff, by)
                        detail["initials"] = value
                self._audit(conn, None, by, fr.REVIEW_AUDIT[c["state"]],
                            {"person": c["id"], **detail})
            return self._firm_views(conn, self._firm_rows(conn, "f.id = ANY(%s)", (ids,)))

    _GUARD_COLS = ("id", "entra_oid", "oid_source", "link_blocked", "upn", "email",
                   "firm_status")

    def set_firm_status(self, person_id, status, *, expected_version, by, guard=None) -> dict:
        status = fr.check_firm_status(status)
        with self._tx() as conn:
            self._lock_people(conn, ())
            rows = self._firm_rows(conn, "f.id = %s", (person_id,), lock=True)
            if not rows:
                raise KeyError(person_id)
            r, h = rows[0]
            self._stale_check(conn, r, h, expected_version)
            if guard is not None:  # under the firm lock: every status write is serialized
                everyone = [dict(zip(self._GUARD_COLS, x)) for x in conn.execute(
                    "SELECT " + ", ".join(self._GUARD_COLS) + " FROM firm_people").fetchall()]
                refused = fr.status_refusal(everyone, person_id, status, guard)
                if refused:
                    raise FirmStatusRefused(refused)
            if r["firm_status"] != status:
                self._bump(conn, person_id, by, firm_status=status, status_at=self.now(),
                           status_by=by)
                n = conn.execute("SELECT count(*) FROM directory_people WHERE firm_person_id = %s",
                                 (person_id,)).fetchone()[0]
                self._audit(conn, None, by, "firm_person_status_set",
                            {"person": person_id, "from": r["firm_status"], "to": status,
                             "projects": int(n)})
            return self._firm_view(conn, person_id)

    def set_firm_person(self, person_id, *, expected_version, by, name_override=None,
                        initials=None) -> dict:
        name = fr.check_name_override(name_override) if name_override is not None else None
        value = check_initials(initials) if initials is not None else None
        with self._tx() as conn:
            self._lock_people(conn, (), firm_person_ids=[person_id])
            rows = self._firm_rows(conn, "f.id = %s", (person_id,), lock=True)
            if not rows:
                raise KeyError(person_id)
            r, h = rows[0]
            self._stale_check(conn, r, h, expected_version)
            changed = False
            if name_override is not None and name != r["name_override"]:
                conn.execute("UPDATE firm_people SET name_override = %s WHERE id = %s",
                             (name, person_id))
                self._audit(conn, None, by, "firm_person_renamed", {"person": person_id})
                changed = True
            if value is not None and value != r["initials"]:
                staff = self._staff_rows(conn, person_id, live_only=True)
                taken = self._initials_holders(conn, value, person_id, staff)
                if taken is not None:
                    raise taken
                self._set_firm_initials(conn, person_id, value, staff, by)
                self._audit(conn, None, by, "firm_person_initials_set",
                            {"person": person_id, "from": r["initials"] or "", "to": value})
                changed = True
            if changed:
                self._bump(conn, person_id, by)
            return self._firm_view(conn, person_id)

    def add_firm_person_manual(self, *, email, name, initials=None, by) -> dict:
        key = check_email(email)
        name = check_member_name(name)
        if not name:
            raise ValueError("name is required")
        typed = check_initials(initials) if initials not in (None, "") else None
        with self._tx() as conn:
            self._lock_people(conn, ())
            same = self._firm_rows(conn, "f.upn = %s OR f.email = %s", (key, key))
            if same:
                raise PersonConflict("person_exists", self._firm_views(conn, same[:1])[0])
            if typed is not None:
                held = self._initials_holders(conn, typed, "", [])
                if held is not None:
                    raise held
                value = typed
            else:
                value = fr.derive_firm_initials({"display_name": name},
                                                self._taken_for(conn, "", []))
            new_id = self._insert_firm_person(
                conn, {"email": key, "display_name": name, "source": "manual",
                       "initials": value or None}, by=by, review_state="kept")
            if value:
                conn.execute("INSERT INTO firm_initials (initials, firm_person_id, reserved_at,"
                             " reserved_by) VALUES (%s, %s, %s, %s)",
                             (value, new_id, self.now(), by))
            self._audit(conn, None, by, "firm_person_added", {"person": new_id})
            return self._firm_view(conn, new_id)

    def resolve_firm_link(self, person_id, decision, *, expected_version, by) -> dict:
        if decision not in ("same", "new"):
            raise ValueError(f"unknown link decision {decision!r}")
        with self._tx() as conn:
            self._lock_people(conn, ())
            rows = self._firm_rows(conn, "f.id = %s", (person_id,), lock=True)
            if not rows:
                raise KeyError(person_id)
            r, h = rows[0]
            self._stale_check(conn, r, h, expected_version)
            cand = r["link_candidate_oid"]
            if not cand or r["entra_oid"]:
                raise PersonConflict("no_link_candidate", self._firm_views(conn, rows)[0])
            if decision == "same":
                if r["firm_status"] == "left":
                    raise PersonConflict("person_left", self._firm_views(conn, rows)[0])
                other = self._firm_rows(conn, "f.entra_oid = %s", (cand,))
                if other:
                    raise PersonConflict("oid_in_use", self._firm_views(conn, other)[0])
                self._bump(conn, person_id, by, entra_oid=cand, oid_source="graph",
                           link_candidate_oid=None)
                self._audit(conn, None, by, "firm_person_linked", {"person": person_id})
            else:
                self._bump(conn, person_id, by, link_blocked=True, link_candidate_oid=None)
                self._audit(conn, None, by, "firm_person_link_refused", {"person": person_id})
                self._retire_blocked_keys(conn, person_id, by)
            return self._firm_view(conn, person_id)

    def add_audit(self, project_id, by, action, detail) -> None:
        with self._tx() as conn:
            self._audit(conn, project_id, by, action, detail)

    def list_audit(self, project_id, limit=100) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT at, by_user, action, detail FROM audit_log WHERE project_id = %s"
                " ORDER BY at DESC, id DESC LIMIT %s", (project_id, limit)).fetchall()
        return [{"at": at.isoformat(), "by": by, "action": action, "detail": detail}
                for at, by, action, detail in rows]

    # ------------------------------------------------------------ cross-project audit search

    @staticmethod
    def _audit_where(q: AuditQuery) -> tuple[str, dict]:
        """WHERE clause (fixed fragments, values as parameters) for `q`."""
        where, args = [], {}
        if q.firm_only:
            where.append("project_id IS NULL")
        elif q.project_id is not None:
            where.append("project_id = %(pid)s")
            args["pid"] = q.project_id
        if q.actions:
            where.append("action = ANY(%(actions)s)")
            args["actions"] = list(q.actions)
        if q.by is not None:
            where.append("by_user = %(by)s")
            args["by"] = q.by
        if q.since is not None:
            where.append("at >= %(since)s")
            args["since"] = q.since
        if q.until is not None:
            where.append("at < %(until)s")
            args["until"] = q.until
        if q.before is not None:
            where.append("(at, id) < (%(b_at)s, %(b_id)s)")
            args["b_at"], args["b_id"] = q.before[0], int(q.before[1])
        if q.max_id is not None:
            where.append("id <= %(max_id)s")
            args["max_id"] = int(q.max_id)
        if q.person is not None:
            where.append("detail->>'person' = %(person)s")
            args["person"] = q.person
        return (" WHERE " + " AND ".join(where)) if where else "", args

    def search_audit(self, q, limit) -> list[dict]:
        where, args = self._audit_where(q)
        args["limit"] = audit_limit(limit)
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, at, by_user, project_id, action, detail FROM audit_log" + where
                + " ORDER BY at DESC, id DESC LIMIT %(limit)s", args).fetchall()
        return [{"id": i, "at": at, "by": by, "projectId": pid, "action": action,
                 "detail": detail} for i, at, by, pid, action, detail in rows]

    def count_audit(self, q, cap) -> tuple[int, bool, int | None]:
        cap = max(0, int(cap))
        where, args = self._audit_where(q)
        args["lim"] = cap + 1
        with self._tx() as conn:
            n, top = conn.execute(
                "SELECT count(*), max(id) FROM (SELECT id FROM audit_log" + where
                + " LIMIT %(lim)s) t", args).fetchone()
        return min(n, cap), n > cap, top

    def audit_detail_bytes(self, q) -> int:
        where, args = self._audit_where(q)
        with self._tx() as conn:
            (total,) = conn.execute(
                "SELECT coalesce(sum(coalesce(detail_bytes, octet_length(detail::text))), 0)"
                " FROM audit_log" + where,
                args).fetchone()
        return int(total)

    def audit_export_refs(self, q, limit, ref_keys) -> list[dict]:
        keys = check_audit_ref_keys(ref_keys)
        where, args = self._audit_where(q)
        args["limit"] = audit_limit(limit)
        args["keys"] = keys
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, at, project_id, action,"
                " CASE WHEN jsonb_typeof(detail) = 'object' THEN"
                "  (SELECT jsonb_object_agg(e.key, e.value) FROM jsonb_each(detail) e"
                "   WHERE e.key = ANY(%(keys)s)) END"
                " FROM audit_log" + where
                + " ORDER BY at DESC, id DESC LIMIT %(limit)s", args).fetchall()
        return [{"id": i, "at": at, "projectId": pid, "action": action, "refs": refs or {}}
                for i, at, pid, action, refs in rows]

    # recursive skip scan: one index probe per distinct value (column names are fixed literals)
    _SKIP_SCAN = ("WITH RECURSIVE t(v) AS ("
                  " (SELECT {c} FROM audit_log ORDER BY {c} LIMIT 1)"
                  " UNION ALL"
                  " SELECT (SELECT {c} FROM audit_log WHERE {c} > t.v ORDER BY {c} LIMIT 1)"
                  " FROM t WHERE t.v IS NOT NULL)"
                  " SELECT v FROM t WHERE v IS NOT NULL")

    def _skip_scan(self, column: str) -> list[str]:
        assert column in ("by_user", "action")
        with self._tx() as conn:
            rows = conn.execute(self._SKIP_SCAN.format(c=column)).fetchall()
        return sorted(v for (v,) in rows)

    def audit_by_values(self) -> list[str]:
        return self._skip_scan("by_user")

    def audit_actions_seen(self) -> list[str]:
        return self._skip_scan("action")

    def rfi_numbers(self, project_id, ids) -> dict[str, str | None]:
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, custom_identifier FROM rfis WHERE project_id = %s AND id = ANY(%s)",
                (project_id, ids)).fetchall()
        return {i: (c or None) for i, c in rows}

    def view_names(self, project_id, ids) -> dict[str, tuple[str, str]]:
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, name, visibility FROM views WHERE project_id = %s AND id = ANY(%s)",
                (project_id, ids)).fetchall()
        return {i: (name, vis) for i, name, vis in rows}

    # ------------------------------------------------------------ config

    def get_config(self, project_id, key) -> Any | None:
        with self._tx() as conn:
            row = conn.execute("SELECT value FROM app_config WHERE project_id = %s AND key = %s",
                               (project_id, key)).fetchone()
        return row[0] if row else None

    def set_config(self, project_id, key, value) -> None:
        with self._tx() as conn:
            self._put_config(conn, project_id, key, value)

    def _put_config(self, conn, project_id, key, value) -> None:
        conn.execute(
            "INSERT INTO app_config (project_id, key, value, row_updated_at)"
            " VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (project_id, key) DO UPDATE SET value = excluded.value,"
            "   row_updated_at = excluded.row_updated_at"
            # an unchanged value writes nothing (no new row version: `view_generation` and
            # `row_updated_at` stay put)
            " WHERE app_config.value IS DISTINCT FROM excluded.value",
            (project_id, key, Jsonb(value), self.now()))

    # ------------------------------------------------------------ condition-builder settings

    def set_conditions_mode(self, project_id, mode, by) -> dict:
        check_conditions_mode(mode)
        with self._tx() as conn:
            cur = conn.execute("SELECT conditions_mode FROM projects WHERE id = %s FOR UPDATE",
                               (project_id,)).fetchone()
            if cur is None:
                raise KeyError(project_id)
            row = conn.execute(
                f"UPDATE projects SET conditions_mode = %s WHERE id = %s"
                f" RETURNING {_PROJECT_COLS}", (mode, project_id)).fetchone()
            self._audit(conn, project_id, by, "conditions_mode_set",
                        {"before": cur[0], "after": mode})
        return _project(row)

    @staticmethod
    def _settings_doc(conn, project_id, key, lock: bool) -> dict:
        if key == SUBMITTAL_SCOPE_KEY:  # item_kind_state, never the projects row
            row = conn.execute(
                "SELECT scope_version, scope FROM item_kind_state"
                " WHERE project_id = %s AND item_kind = 'submittal'"
                + (" FOR UPDATE" if lock else ""), (project_id,)).fetchone()
            return {"version": row[0], "value": row[1]} if row else {"version": 0,
                                                                      "value": None}
        if key == "scope":
            row = conn.execute(
                "SELECT scope_version, scope FROM projects WHERE id = %s"
                + (" FOR UPDATE" if lock else ""), (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            return {"version": row[0], "value": row[1]}
        row = conn.execute("SELECT value FROM app_config WHERE project_id = %s AND key = %s",
                           (project_id, key)).fetchone()
        return row[0] if row else {"version": 0, "value": None}

    def get_settings_doc(self, project_id, key) -> dict:
        check_settings_key(key)
        with self._tx() as conn:
            return self._settings_doc(conn, project_id, key, lock=False)

    def put_settings_doc(self, project_id, key, value, expected_version, by) -> int:
        return self.put_settings_docs(project_id, [(key, value, expected_version)], by)[0]

    def put_settings_docs(self, project_id, writes, by, *, audit=AUDIT_PER_KEY) -> list[int]:
        for key, value, _ in writes:
            check_settings_key(key)
            if key in SETTINGS_REQUIRED and value is None:
                raise ValueError("scope cannot be empty")
        out = []
        with self._tx() as conn:
            self._lock_project(conn, project_id)
            for key, value, expected_version in writes:
                cur = self._settings_doc(conn, project_id, key, lock=True)
                if cur["version"] != expected_version:
                    raise StaleSettings(cur["version"], cur["value"])
                version = cur["version"] + 1
                if key == "scope":
                    conn.execute("UPDATE projects SET scope = %s, scope_version = %s"
                                 " WHERE id = %s", (Jsonb(value), version, project_id))
                elif key == SUBMITTAL_SCOPE_KEY:
                    self._set_kind_state(conn, project_id, "submittal",
                                         {"scope": value, "scope_version": version}, by)
                else:
                    self._put_config(conn, project_id, key,
                                     {"version": version, "value": value})
                if audit is AUDIT_PER_KEY:
                    self._audit(conn, project_id, by, SETTINGS_AUDIT_ACTIONS[key],
                                {"before": cur["value"], "after": value})
                out.append(version)
            if audit is not AUDIT_PER_KEY and audit is not None:
                action, detail = audit  # a SETTINGS_AUDIT_ACTIONS value (callers)
                self._audit(conn, project_id, by, action, detail)
        return out

    # ------------------------------------------------------------ saved views

    @staticmethod
    def _views(conn, project_id) -> list[dict]:
        rows = conn.execute(f"SELECT {_VIEW_SQL_COLS} FROM views WHERE project_id = %s",
                            (project_id,)).fetchall()
        return [dict(zip(VIEW_COLS, r)) for r in rows]

    def list_views(self, project_id, kind, owner_key) -> list[dict]:
        check_item_kind(kind)
        with self._tx() as conn:
            return sort_views(self._views(conn, project_id), kind, owner_key)

    def list_all_views(self, project_id, kind) -> list[dict]:
        check_item_kind(kind)
        with self._tx() as conn:
            views = self._views(conn, project_id)
        return sorted((v for v in views if v["item_kind"] == kind),
                      key=lambda v: v["id"].encode("utf-8"))

    def get_view_def(self, project_id, view_id) -> dict | None:
        with self._tx() as conn:
            row = conn.execute(f"SELECT {_VIEW_SQL_COLS} FROM views"
                               " WHERE project_id = %s AND id = %s",
                               (project_id, view_id)).fetchone()
        return dict(zip(VIEW_COLS, row)) if row else None

    def _locked_views(self, conn, project_id, view_id=None, expected_version=None):
        """(the project's views, the view `view_id` checked against `expected_version`) with
        the project row locked; unknown project or view -> KeyError, stale -> StaleView."""
        self._lock_project(conn, project_id)
        views = self._views(conn, project_id)
        if view_id is None:
            return views, None
        cur = next((v for v in views if v["id"] == view_id), None)
        if cur is None:
            raise KeyError(view_id)
        if cur["version"] != expected_version:
            raise StaleView(cur)
        return views, cur

    def _audit_view(self, conn, project_id, by, action, view_id, before, after) -> None:
        if view_audited(before, after):
            self._audit(conn, project_id, by, action, view_audit_detail(view_id, before, after))

    def create_view(self, project_id, kind, view, by, *, strip_foreign=False,
                    copy_internal=False) -> dict:
        dropped, copied, created = [], [], []
        with self._tx() as conn:
            views, _ = self._locked_views(conn, project_id)
            now = self.now()
            row = plan_new_view(views, kind, view, by, now)
            if copy_internal or ic.has_internal_keys(row["columns"]):
                row, dropped, copied, created = ic.plan_created_view(
                    row, self._icols(conn, project_id), strip_foreign=strip_foreign,
                    copy_internal=copy_internal, by=by, now=now)
            conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
            self._audit_view(conn, project_id, by, "view_created", row["id"], None, row)
            for col, origin in created:
                conn.execute(_UPSERT_ICOL, _icol_params(project_id, col))
                self._audit(conn, project_id, by, "internal_column_created",
                            ic.created_audit(col, origin))
            _notify(conn, cl.view_notify(project_id, row["id"]))
            if created:
                _notify(conn, cl.columns_notify(project_id, "view", row["id"]))
        out = dict(row)
        if strip_foreign or copy_internal:
            out["_dropped_internal"] = dropped
        if copy_internal:
            out["_copied_internal"] = copied
        return out

    def create_views_atomic(self, project_id, kind, views, by, *, require_no_shared=True,
                            starter=None) -> list[dict]:
        ids = [v.get("id") for v in views if isinstance(v.get("id"), str)]
        with self._tx() as conn:
            current, _ = self._locked_views(conn, project_id)
            used = {r[0] for r in conn.execute(
                "SELECT view_id FROM view_decisions WHERE project_id = %(p)s"
                " AND view_id = ANY(%(ids)s)"
                " UNION SELECT view FROM user_visits WHERE project_id = %(p)s"
                " AND view = ANY(%(ids)s)", {"p": project_id, "ids": ids}).fetchall()}
            rows = plan_new_views(current, kind, views, by, self.now(),
                                  require_no_shared=require_no_shared, used_ids=used)
            if any(ic.has_internal_keys(r["columns"]) for r in rows):
                cols = self._icols(conn, project_id)
                for row in rows:
                    ic.plan_view_columns(row, cols)
            for row in rows:
                conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
                self._audit_view(conn, project_id, by, "view_created", row["id"], None, row)
                _notify(conn, cl.view_notify(project_id, row["id"]))
            if starter is not None:
                self._audit(conn, project_id, by, "views_created_from_starter", starter)
        return rows

    def update_view(self, project_id, view_id, changes, expected_version, by) -> dict:
        with self._tx() as conn:
            views, cur = self._locked_views(conn, project_id, view_id, expected_version)
            row = plan_view_update(views, cur, changes, by, self.now())
            row = self._check_view_internal(conn, project_id, row)
            conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
            self._audit_view(conn, project_id, by, "view_updated", view_id, cur, row)
            _notify(conn, cl.view_notify(project_id, view_id))
        return row

    def update_views(self, project_id, updates, by) -> list[dict]:
        ids = [u[0] for u in updates]
        if len(set(ids)) != len(ids):
            raise ValueError("each view may be updated only once")
        out: list[dict] = []
        with self._tx() as conn:  # any raise rolls the whole batch back
            views, _ = self._locked_views(conn, project_id)
            by_id = {v["id"]: v for v in views}
            for view_id, _, expected in updates:
                cur = by_id.get(view_id)
                if cur is None:
                    raise KeyError(view_id)
                if cur["version"] != expected:
                    raise StaleView(cur)
            now = self.now()
            for view_id, changes, _ in updates:
                cur = by_id[view_id]
                row = plan_view_update(list(by_id.values()), cur, changes, by, now)
                row = self._check_view_internal(conn, project_id, row)
                by_id[view_id] = row
                conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
                self._audit_view(conn, project_id, by, "view_updated", view_id, cur, row)
                _notify(conn, cl.view_notify(project_id, view_id))
                out.append(row)
        return out

    def _check_view_internal(self, conn, project_id, row) -> dict:
        """`internal_columns.plan_view_columns` for a view row about to be written (reads
        the columns only when the row is private or lists `nya:` keys)."""
        if row["visibility"] != "private" and not ic.has_internal_keys(row["columns"]):
            return row
        return ic.plan_view_columns(row, self._icols(conn, project_id))[0]

    def delete_view(self, project_id, view_id, expected_version, by) -> None:
        with self._tx() as conn:
            _, cur = self._locked_views(conn, project_id, view_id, expected_version)
            names = ic.owned_live_names([_icol_row(r) for r in conn.execute(
                f"SELECT {_ICOL_SQL_COLS} FROM internal_columns WHERE project_id = %s"
                " AND view_id = %s ORDER BY created_at, id", (project_id, view_id)).fetchall()],
                cur)
            if names:
                raise ViewHasInternalColumns(view_id, names)
            conn.execute("DELETE FROM views WHERE project_id = %s AND id = %s",
                         (project_id, view_id))
            self._audit_view(conn, project_id, by, "view_deleted", view_id, cur, None)
            _notify(conn, cl.view_notify(project_id, view_id))

    def reorder_views(self, project_id, kind, ids, by) -> None:
        with self._tx() as conn:
            views, _ = self._locked_views(conn, project_id)
            before = plan_reorder(views, kind, ids)
            with conn.cursor() as cur:
                cur.executemany(
                    "UPDATE views SET position = %s WHERE project_id = %s AND id = %s",
                    [(i, project_id, vid) for i, vid in enumerate(ids)])
            # no live `view` notify: an order changes no stream's access, view or columns
            self._audit(conn, project_id, by, "views_reordered",
                        {"before": before, "after": list(ids)})

    # ------------------------------------------------------------ NYA internal columns

    @staticmethod
    def _icols(conn, project_id, *, lock: bool = False) -> list[dict]:
        rows = conn.execute(f"SELECT {_ICOL_SQL_COLS} FROM internal_columns"
                            " WHERE project_id = %s ORDER BY created_at, id"
                            + (" FOR UPDATE" if lock else ""), (project_id,)).fetchall()
        return [_icol_row(r) for r in rows]

    def list_internal_columns(self, project_id, *, include_archived=False,
                              kind=None) -> list[dict]:
        if kind is not None:
            check_view_kind(kind)
        with self._tx() as conn:
            cols = [c for c in self._icols(conn, project_id)
                    if kind is None or c["itemKind"] == kind]
            views = (self._views(conn, project_id)
                     if any(c["scope"] == "view" for c in cols) else [])
        return [ic.column_out(c, views) for c in cols
                if include_archived or c["archivedAt"] is None]

    def internal_stamp(self, project_id, kind="rfi") -> str:
        check_view_kind(kind)
        with self._tx() as conn:
            return conn.execute(_INTERNAL_STAMP_SQL, {"p": project_id, "k": kind}
                                ).fetchone()[0]

    def get_view_decision(self, project_id, view_id, rfi_id) -> ViewDecision | None:
        with self._tx() as conn:
            r = conn.execute(
                "SELECT rfi_id, view_id, decision, signature, version, decided_at, decided_by"
                " FROM view_decisions WHERE project_id = %s AND view_id = %s AND rfi_id = %s",
                (project_id, view_id, rfi_id)).fetchone()
        return ViewDecision(*r) if r else None

    def get_internal_cell(self, project_id, column_ids, rfi_id) -> dict[str, dict]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT column_id, value, version, updated_at, updated_by_name"
                " FROM internal_values WHERE project_id = %s AND column_id = ANY(%s)"
                " AND item_id = %s", (project_id, list(column_ids), rfi_id)).fetchall()
        return {r[0]: {"value": r[1], "version": r[2], "updatedAt": r[3],
                       "updatedByName": r[4]} for r in rows}

    def _ic_list_on_view(self, views, view_id, expected_version, draft, new_cols, all_cols,
                         by, now):
        cur = next((v for v in views if v["id"] == view_id), None)
        if cur is None:
            raise KeyError(view_id)
        if cur["version"] != expected_version:
            raise StaleView(cur)
        base = draft if draft is not None else cur["columns"]
        cols = [*base, *(ic.nya_entry(c) for c in new_cols)]
        row = plan_view_update(views, cur, {"columns": cols}, by, now)
        row, _ = ic.plan_view_columns(row, all_cols)
        return cur, row

    def _ic_write_view(self, conn, project_id, by, cur, row) -> dict:
        conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
        self._audit_view(conn, project_id, by, "view_updated", row["id"], cur, row)
        _notify(conn, cl.view_notify(project_id, row["id"]))
        return row

    def create_internal_column(self, project_id, column, *, by, by_name=None,
                               add_to_view=None):
        definition = ic.check_new_column(column)
        with self._tx() as conn:
            views, _ = self._locked_views(conn, project_id)
            created_at = ic.scope_view_created_at(views, definition)
            existing = self._icols(conn, project_id)
            now = self.now()
            row = ic.plan_column(existing, definition, by=by, by_name=by_name, now=now,
                                 view_created_at=created_at)
            plan = None
            if add_to_view is not None:
                view_id, version, draft = add_to_view
                plan = self._ic_list_on_view(views, view_id, version, draft, [row],
                                             [*existing, row], by, now)
            conn.execute(_UPSERT_ICOL, _icol_params(project_id, row))
            self._audit(conn, project_id, by, "internal_column_created", ic.created_audit(row))
            _notify(conn, cl.columns_notify(project_id, row["scope"], row.get("viewId")))
            updated = self._ic_write_view(conn, project_id, by, *plan) if plan else None
        if updated is not None:
            views = [updated if v["id"] == updated["id"] else v for v in views]
        return ic.column_out(row, views), updated

    def _icol_for_write(self, conn, project_id, col_id, expected_version):
        """(project views, all columns, the column) with the project row locked."""
        views, _ = self._locked_views(conn, project_id)
        cols = self._icols(conn, project_id)
        cur = next((c for c in cols if c["id"] == col_id), None)
        if cur is None:
            raise KeyError(col_id)
        if cur["version"] != expected_version:
            raise StaleInternalColumn(ic.column_out(cur, views))
        return views, cols, cur

    def update_internal_column(self, project_id, col_id, *, expected_version, by,
                               by_name=None, name=None, options=None, type_=None,
                               autofill=ic.UNSET) -> dict:
        with self._tx() as conn:
            views, cols, cur = self._icol_for_write(conn, project_id, col_id,
                                                    expected_version)
            changes = ic.plan_column_update(cols, cur, name=name, options=options,
                                            type_=type_, autofill=autofill)
            new = {**cur, **changes, "version": cur["version"] + 1, "updatedAt": self.now(),
                   "updatedBy": by, "updatedByName": by_name}
            conn.execute(_UPSERT_ICOL, _icol_params(project_id, new))
            _notify(conn, cl.columns_notify(project_id, cur["scope"], cur.get("viewId")))
            self._audit(conn, project_id, by, "internal_column_updated",
                        ic.column_update_audit(col_id, cur, new))
        return ic.column_out(new, views)

    def set_internal_column_archived(self, project_id, col_id, archived, *, expected_version,
                                     by, by_name=None) -> dict:
        with self._tx() as conn:
            views, cols, cur = self._icol_for_write(conn, project_id, col_id,
                                                    expected_version)
            if (cur["archivedAt"] is not None) == bool(archived):
                return ic.column_out(cur, views)
            if not archived:
                ic.check_restore(cols, cur, views)
            now = self.now()
            new = {**cur, "archivedAt": now if archived else None,
                   "archivedBy": by if archived else None,
                   "archivedByName": by_name if archived else None,
                   "version": cur["version"] + 1, "updatedAt": now, "updatedBy": by,
                   "updatedByName": by_name}
            conn.execute(_UPSERT_ICOL, _icol_params(project_id, new))
            _notify(conn, cl.columns_notify(project_id, cur["scope"], cur.get("viewId")))
            self._audit(conn, project_id, by, "internal_column_archived" if archived
                        else "internal_column_restored", {"column": col_id, "name": cur["name"]})
        return ic.column_out(new, views)

    def views_owning_internal_columns(self, project_id, view_ids) -> dict[str, list[str]]:
        with self._tx() as conn:
            cols = self._icols(conn, project_id)
            views = {v["id"]: v for v in self._views(conn, project_id)} if cols else {}
        out = {}
        for vid in view_ids:
            names = ic.owned_live_names(cols, views[vid]) if vid in views else []
            if names:
                out[vid] = names
        return out

    def get_internal_values(self, project_id, column_ids, view_id, view_created_at,
                            rfi_ids=None, *, preview=None, kind="rfi"):
        check_view_kind(kind)
        sql = _INTERNAL_VALUES_BY_KIND[kind][0 if rfi_ids is None else 1]
        with self._tx() as conn:
            rows = conn.execute(sql, {"p": project_id, "cols": list(column_ids),
                                      "view": view_id, "created": view_created_at,
                                      "items": list(rfi_ids or []), "n": preview}).fetchall()
        return dict(_icol_values(r, preview) for r in rows)

    @staticmethod
    def _icell(conn, project_id, column_id, rfi_id) -> dict | None:
        r = conn.execute("SELECT value, version, updated_at, updated_by, updated_by_name"
                         " FROM internal_values WHERE project_id = %s AND column_id = %s"
                         " AND item_id = %s FOR UPDATE",
                         (project_id, column_id, rfi_id)).fetchone()
        if r is None:
            return None
        return {"value": r[0], "version": r[1], "updatedAt": r[2], "updatedBy": r[3],
                "updatedByName": r[4]}

    @staticmethod
    def _value_lock(conn, project_id, column_id, item_id, lease_id, session_id, by):
        """The caller's lock row of the cell (its lease or session + holder `by`; locked FOR
        UPDATE), None when there is none or only an expired one of someone else; a live one
        of someone else -> CellLocked."""
        r = conn.execute(f"SELECT {_LOCK_RET}, expires_at > now() FROM cell_locks"
                         f" WHERE {_LOCK_PK} FOR UPDATE",
                         {"p": project_id, "c": column_id, "i": item_id}).fetchone()
        if r is None:
            return None
        row = _lock_row(r)
        if row["holder_key"] == by and (
                (lease_id is not None and row["lease_id"] == lease_id)
                or (session_id is not None and row["session_id"] == session_id)):
            return row
        if r[-1]:
            raise CellLocked(row)
        return None

    @staticmethod
    def _lock_saved(conn, mine, version) -> None:
        """A save by the lock's holder frees the cell (`unlock` saved, after the `cell`)."""
        if mine is None:
            return
        conn.execute(f"DELETE FROM cell_locks WHERE {_LOCK_PK} AND lease_id = %(l)s",
                     {"p": mine["project_id"], "c": mine["column_id"], "i": mine["item_id"],
                      "l": mine["lease_id"]})
        _notify(conn, cl.unlock_notify(mine, "saved", version=version))

    @staticmethod
    def _team_people(conn, project_id, ids: list[str]) -> dict[str, dict]:
        """The firm rows of `ids`' staff (FOR SHARE, id order), then the directory rows of `ids`
        (FOR SHARE, id order): firm before directory, the order of every people write
        (`_lock_people` -> firm rows -> directory rows), so a save never waits in a cycle with a
        firm initials / status change. Read under the locks, so a firm status committed
        meanwhile is the one judged (a staff row's firm person never changes) ->
        `ic.team_person` dicts (initials as shown: firm initials only when reserved for the
        row in the project)."""
        if not ids:
            return {}
        want = sorted(set(ids))
        fids = [r[0] for r in conn.execute(
            "SELECT DISTINCT firm_person_id FROM directory_people WHERE project_id = %s"
            " AND id = ANY(%s) AND firm_person_id IS NOT NULL ORDER BY 1",
            (project_id, want)).fetchall()]
        firm = {f[0]: dict(zip(("firm_status", "name_override", "display_name", "given_name",
                                "surname", "initials"), f[1:]))
                for f in (conn.execute(
                    "SELECT id, firm_status, name_override, display_name, given_name, surname,"
                    " initials FROM firm_people WHERE id = ANY(%s) ORDER BY id FOR SHARE",
                    (fids,)).fetchall() if fids else [])}
        rows = conn.execute(
            "SELECT id, kind, name, initials, inactive_at, firm_person_id FROM directory_people"
            " WHERE project_id = %s AND id = ANY(%s) ORDER BY id FOR SHARE",
            (project_id, want)).fetchall()
        reserved = {(r[0], r[1]) for r in conn.execute(
            "SELECT person_id, initials FROM directory_initials WHERE project_id = %s"
            " AND person_id = ANY(%s)", (project_id, want)).fetchall()}
        out = {}
        for r in rows:
            f = firm.get(r[5])
            out[r[0]] = ic.team_person(
                dict(zip(("id", "kind", "name", "initials", "inactive_at"), r[:5])), f,
                firm_reserved=bool(f and f["initials"] and (r[0], f["initials"]) in reserved))
        return out

    def set_internal_value(self, project_id, *, column_id, rfi_id, value, expected_version,
                           by, by_name, audit, lease_id=None, session_id=None,
                           ignore_locks=False, allow_inactive=False,
                           strict=False) -> dict:
        with self._tx() as conn:
            r = conn.execute(f"SELECT {_ICOL_SQL_COLS} FROM internal_columns"
                             " WHERE project_id = %s AND id = %s FOR SHARE",
                             (project_id, column_id)).fetchone()
            if r is None:
                raise KeyError(column_id)
            col = _icol_row(r)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            team = ic.team_ids(col, value)  # Person: InvalidValue before any person lock
            people = self._team_people(conn, project_id, team) if team else {}
            mine = None if ignore_locks else self._value_lock(
                conn, project_id, column_id, rfi_id, lease_id, session_id, by)
            stored = self._icell(conn, project_id, column_id, rfi_id)
            action, normalized = ic.plan_value(col, stored, value, expected_version,
                                               strict=strict)
            if action == "noop":
                self._lock_saved(conn, mine, stored["version"] if stored else None)
                return ic.cell_out(stored)
            added_inactive = ic.check_team(col, people, normalized, stored,
                                           allow_inactive=allow_inactive)
            now = self.now()
            params = {"p": project_id, "c": column_id, "i": rfi_id, "now": now, "by": by,
                      "name": by_name, "v": None if normalized is None else Jsonb(normalized),
                      "exp": expected_version}
            written = 0
            if stored is None:
                written = conn.execute(
                    "INSERT INTO internal_values (project_id, column_id, item_id, value,"
                    " version, updated_at, updated_by, updated_by_name)"
                    " VALUES (%(p)s, %(c)s, %(i)s, %(v)s, 1, %(now)s, %(by)s, %(name)s)"
                    " ON CONFLICT DO NOTHING", params).rowcount
                if not written:  # a first writer won meanwhile: judge against its row
                    stored = self._icell(conn, project_id, column_id, rfi_id)
                    action, normalized = ic.plan_value(col, stored, value, expected_version,
                                               strict=strict)
                    if action == "noop":
                        self._lock_saved(conn, mine, stored["version"])
                        return ic.cell_out(stored)
                    added_inactive = ic.check_team(col, people, normalized, stored,
                                                   allow_inactive=allow_inactive)
                    params["v"] = None if normalized is None else Jsonb(normalized)
                    params["exp"] = stored["version"]
            if stored is not None:
                written = conn.execute(
                    "UPDATE internal_values SET value = %(v)s, version = version + 1,"
                    " updated_at = %(now)s, updated_by = %(by)s, updated_by_name = %(name)s"
                    " WHERE project_id = %(p)s AND column_id = %(c)s AND item_id = %(i)s"
                    " AND version = %(exp)s", params).rowcount
                if not written:
                    raise InternalValueConflict(ic.cell_out(
                        self._icell(conn, project_id, column_id, rfi_id)))
            new = {"value": normalized, "version": (stored["version"] if stored else 0) + 1,
                   "updatedAt": now, "updatedBy": by, "updatedByName": by_name}
            self._audit(conn, project_id, by, "internal_value_set", {
                **audit, "before": stored["value"] if stored else None, "after": normalized,
                "version": new["version"]})
            for detail in ic.inactive_audits(audit, added_inactive):
                self._audit(conn, project_id, by, "inactive_person_assigned", detail)
            _notify(conn, cl.cell_notify(project_id, column_id, rfi_id, new["version"]))
            self._lock_saved(conn, mine, new["version"])
        return ic.cell_out(new)

    def set_internal_values_bulk(self, project_id, *, column_id, items, by, by_name,
                                 audit_run, allow_inactive=False,
                                 refill_cleared_by=None) -> dict:
        with self._tx() as conn:
            r = conn.execute(f"SELECT {_ICOL_SQL_COLS} FROM internal_columns"
                             " WHERE project_id = %s AND id = %s FOR SHARE",
                             (project_id, column_id)).fetchone()
            if r is None:
                raise KeyError(column_id)
            col = _icol_row(r)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            normalized = ic.bulk_normalize(col, items)  # InvalidValue before any lock
            if not normalized:
                return {"written": [], "skipped_not_empty": [], "locked": []}
            team = ic.bulk_team_ids(col, normalized)
            people = self._team_people(conn, project_id, team) if team else {}
            ids = sorted(i for i, _ in normalized)
            q = {"p": project_id, "c": column_id, "ids": ids}
            # lock order as the single write (`_value_lock`): column -> people -> the cells'
            # lock rows (expired ones too, FOR UPDATE in id order, so an `acquire_cell_lock`
            # taking over an expired row waits for this transaction, or this one sees its
            # live lease) -> values (FOR UPDATE in id order)
            locked = {x[0] for x in conn.execute(
                "SELECT item_id, expires_at > now() FROM cell_locks WHERE project_id = %(p)s"
                " AND column_id = %(c)s AND item_id = ANY(%(ids)s) ORDER BY item_id"
                " FOR UPDATE", q).fetchall() if x[1]}
            stored = {x[0]: {"value": x[1], "version": x[2], "updatedBy": x[3]}
                      for x in conn.execute(
                "SELECT item_id, value, version, updated_by FROM internal_values"
                " WHERE project_id = %(p)s AND column_id = %(c)s AND item_id = ANY(%(ids)s)"
                " ORDER BY item_id FOR UPDATE", q).fetchall()}
            writes, skipped, held = ic.plan_bulk(
                col, normalized, stored, locked, people, allow_inactive=allow_inactive,
                refill_cleared_by=refill_cleared_by)
            now = self.now()
            base = {"p": project_id, "c": column_id, "now": now, "by": by, "name": by_name}
            # id order for every write, so concurrent bulk calls never wait in a cycle
            new_rows = sorted((i, v) for i, v, row, _ in writes if row is None)
            cleared = [(i, v) for i, v, row, _ in writes if row is not None]
            written: set[str] = set()
            if new_rows:
                got = conn.execute(
                    "INSERT INTO internal_values (project_id, column_id, item_id, value,"
                    " version, updated_at, updated_by, updated_by_name)"
                    " SELECT %(p)s, %(c)s, u.i, u.v::jsonb, 1, %(now)s, %(by)s, %(name)s"
                    " FROM unnest(%(i)s::text[], %(v)s::text[]) AS u(i, v)"
                    " ON CONFLICT DO NOTHING RETURNING item_id",
                    {**base, "i": [i for i, _ in new_rows],
                     "v": [orjson.dumps(v).decode() for _, v in new_rows]}).fetchall()
                written.update(x[0] for x in got)
                # a first writer won meanwhile: its row is judged as any stored one
                lost = [(i, v) for i, v in new_rows if i not in written]
                if lost:
                    again = {x[0]: (x[1], x[2]) for x in conn.execute(
                        "SELECT item_id, value, updated_by FROM internal_values"
                        " WHERE project_id = %(p)s AND column_id = %(c)s"
                        " AND item_id = ANY(%(ids)s) ORDER BY item_id FOR UPDATE",
                        {**q, "ids": sorted(i for i, _ in lost)}).fetchall()}
                    for i, v in lost:  # id order (new_rows is)
                        got_v, got_by = again.get(i, (None, None))
                        if got_v is None and ic.refillable(got_by, refill_cleared_by):
                            cleared.append((i, v))
                        else:
                            skipped.append(i)
            if cleared:
                cleared.sort()
                got = conn.execute(
                    "UPDATE internal_values AS t SET value = u.v::jsonb,"
                    " version = t.version + 1, updated_at = %(now)s, updated_by = %(by)s,"
                    " updated_by_name = %(name)s"
                    " FROM unnest(%(i)s::text[], %(v)s::text[]) AS u(i, v)"
                    " WHERE t.project_id = %(p)s AND t.column_id = %(c)s AND t.item_id = u.i"
                    " AND t.value IS NULL"
                    " AND (%(only)s::text IS NULL OR t.updated_by = %(only)s::text)"
                    " RETURNING t.item_id",
                    {**base, "only": refill_cleared_by, "i": [i for i, _ in cleared],
                     "v": [orjson.dumps(v).decode() for _, v in cleared]}).fetchall()
                done = {x[0] for x in got}
                skipped.extend(i for i, _ in cleared if i not in done)
                written.update(done)
            order = [i for i, _ in normalized]
            skipped_set = set(skipped)
            out = {"written": [i for i in order if i in written],
                   "skipped_not_empty": [i for i in order if i in skipped_set],
                   "locked": held}
            if written:
                self._audit(conn, project_id, by, "internal_values_bulk_set", ic.bulk_audit(
                    col, requested=len(normalized), written=len(written),
                    skipped=len(out["skipped_not_empty"]), locked=len(held),
                    inactive=ic.bulk_inactive(writes, written), audit_run=audit_run))
                _notify(conn, cl.columns_notify(project_id, col["scope"], col.get("viewId")))
        return out

    def update_autofilled_values(self, project_id, *, column_id, items, by, by_name,
                                 audit_run) -> dict:
        with self._tx() as conn:
            r = conn.execute(f"SELECT {_ICOL_SQL_COLS} FROM internal_columns"
                             " WHERE project_id = %s AND id = %s FOR SHARE",
                             (project_id, column_id)).fetchone()
            if r is None:
                raise KeyError(column_id)
            col = _icol_row(r)
            if col["archivedAt"] is not None:
                raise ValueError("archived")
            planned = ic.autofill_normalize(col, items)
            if not planned:
                return {"written": [], "skipped": [], "locked": []}
            ids = sorted(i for i, _, _ in planned)
            q = {"p": project_id, "c": column_id, "ids": ids}
            # lock order as the bulk fill: the cells' lock rows, then the values (id order)
            locked = {x[0] for x in conn.execute(
                "SELECT item_id, expires_at > now() FROM cell_locks WHERE project_id = %(p)s"
                " AND column_id = %(c)s AND item_id = ANY(%(ids)s) ORDER BY item_id"
                " FOR UPDATE", q).fetchall() if x[1]}
            stored = {x[0]: {"value": x[1], "version": x[2], "updatedBy": x[3]}
                      for x in conn.execute(
                "SELECT item_id, value, version, updated_by FROM internal_values"
                " WHERE project_id = %(p)s AND column_id = %(c)s AND item_id = ANY(%(ids)s)"
                " ORDER BY item_id FOR UPDATE", q).fetchall()}
            writes, skipped, held = ic.plan_autofill_updates(planned, stored, locked, by=by)
            now = self.now()
            written = []
            for item_id, value, version in sorted(writes, key=lambda w: w[0]):
                n = conn.execute(
                    "UPDATE internal_values SET value = %(v)s, version = version + 1,"
                    " updated_at = %(now)s, updated_by = %(by)s, updated_by_name = %(name)s"
                    " WHERE project_id = %(p)s AND column_id = %(c)s AND item_id = %(i)s"
                    " AND version = %(exp)s AND updated_by = %(by)s",
                    {"p": project_id, "c": column_id, "i": item_id, "now": now, "by": by,
                     "name": by_name, "exp": version,
                     "v": None if value is None else Jsonb(value)}).rowcount
                if n == 1:
                    written.append((item_id, version + 1))
                else:  # the row moved under the guarded UPDATE: not written
                    skipped.append(item_id)
            if len(written) > ic.AUTOFILL_CELL_EVENTS_MAX:
                _notify(conn, cl.columns_notify(project_id, col["scope"], col.get("viewId")))
            else:
                for item_id, version in written:
                    _notify(conn, cl.cell_notify(project_id, column_id, item_id, version))
            written = [i for i, _ in written]
            if written:
                self._audit(conn, project_id, by, "internal_values_autofill_updated",
                            ic.autofill_update_audit(col, written=written, skipped=skipped,
                                                     locked=held, audit_run=audit_run))
        return {"written": written, "skipped": skipped, "locked": held}

    def internal_cells_meta(self, project_id, column_id, item_ids=None) -> dict[str, dict]:
        sql = ("SELECT item_id, value, version, updated_by, updated_at FROM internal_values"
               " WHERE project_id = %(p)s AND column_id = %(c)s")
        if item_ids is not None:
            sql += " AND item_id = ANY(%(i)s)"
        with self._tx() as conn:
            rows = conn.execute(sql, {"p": project_id, "c": column_id,
                                      "i": list(item_ids or [])}).fetchall()
        return {r[0]: {"value": r[1], "version": r[2], "updatedBy": r[3], "updatedAt": r[4]}
                for r in rows}

    def dismiss_autofill(self, project_id, *, column_id, item_id, values, by) -> int:
        values = ic.dismiss_values(values)
        if not values:
            return 0
        with self._tx() as conn:
            got = conn.execute(
                "INSERT INTO internal_autofill_dismissed (project_id, column_id, item_id, value,"
                " dismissed_at, dismissed_by) SELECT %(p)s, %(c)s, %(i)s, u.v, %(now)s, %(by)s"
                " FROM unnest(%(vs)s::text[]) AS u(v) ON CONFLICT DO NOTHING",
                {"p": project_id, "c": column_id, "i": item_id, "now": self.now(), "by": by,
                 "vs": values}).rowcount
        return got

    def autofill_dismissed(self, project_id, column_ids, item_ids=None):
        sql = ("SELECT column_id, item_id, value FROM internal_autofill_dismissed"
               " WHERE project_id = %(p)s AND column_id = ANY(%(c)s)")
        if item_ids is not None:
            sql += " AND item_id = ANY(%(i)s)"
        with self._tx() as conn:
            rows = conn.execute(sql, {"p": project_id, "c": list(column_ids),
                                      "i": list(item_ids or [])}).fetchall()
        out: dict[tuple[str, str], set[str]] = {}
        for c, i, v in rows:
            out.setdefault((c, i), set()).add(v)
        return out

    def rfi_ids_changed_since(self, project_id, since) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id COLLATE \"C\" AS rid FROM rfis WHERE project_id = %(p)s"
                " AND row_updated_at >= %(s)s"
                " UNION SELECT rfi_id FROM rfi_derived WHERE project_id = %(p)s"
                " AND row_updated_at >= %(s)s"
                " UNION SELECT rfi_id FROM rfi_rounds WHERE project_id = %(p)s"
                " AND updated_at >= %(s)s ORDER BY rid",
                {"p": project_id, "s": since}).fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------ cell locks + live (24)

    @staticmethod
    def _release_session_others(conn, q) -> None:
        for r in conn.execute(_LOCK_SESSION_OTHERS, q).fetchall():
            _notify(conn, cl.unlock_notify(_lock_row(r), "released"))

    def acquire_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                          holder_name, session_id, view_id, ttl_s, max_hold_s,
                          max_per_user) -> dict:
        q = {"p": project_id, "c": column_id, "i": item_id, "l": lease_id, "h": holder_key,
             "n": holder_name, "s": session_id, "w": view_id, "ttl": float(ttl_s),
             "max": float(max_hold_s)}
        with self._tx() as conn:
            conn.execute(_LOCK_HOLDER, q)  # first: session cleanup + cap are per holder
            conn.execute(_LOCK_PURGE, q)
            self._release_session_others(conn, q)
            if conn.execute(_LOCK_LIVE_COUNT, q).fetchone()[0] >= max_per_user:
                raise TooManyLocks()
            for _ in range(2):  # a refusal whose holder went in between: one retry
                r = conn.execute(_LOCK_UPSERT, q).fetchone()
                if r is not None:
                    break
                current = conn.execute(_LOCK_LIVE_ROW, q).fetchone()
                if current is not None:
                    raise CellLocked(_lock_row(current))
            else:
                raise CellLocked(None)
            row = _lock_row(r)
            row["max_hold_ms"] = int(r[-1])
            _notify(conn, cl.lock_notify(row))
        return row

    def renew_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                        ttl_s, max_hold_s) -> int | None:
        q = {"p": project_id, "c": column_id, "i": item_id, "l": lease_id, "h": holder_key,
             "ttl": float(ttl_s), "max": float(max_hold_s)}
        with self._tx() as conn:
            r = conn.execute(
                "UPDATE cell_locks SET renewed_at = now(),"
                " expires_at = now() + make_interval(secs => %(ttl)s)"
                f" WHERE {_LOCK_PK} AND lease_id = %(l)s AND holder_key = %(h)s"
                " AND expires_at > now()"
                " AND acquired_at > now() - make_interval(secs => %(max)s)"
                f" RETURNING {_LOCK_RET}", q).fetchone()
            if r is None:
                return None
            row = _lock_row(r)
            _notify(conn, cl.lock_notify(row))
        return row["ttl_ms"]

    def release_cell_lock(self, project_id, *, column_id, item_id, lease_id, holder_key,
                          reason="released") -> bool:
        q = {"p": project_id, "c": column_id, "i": item_id, "l": lease_id, "h": holder_key}
        with self._tx() as conn:
            r = conn.execute(f"DELETE FROM cell_locks WHERE {_LOCK_PK} AND lease_id = %(l)s"
                             f" AND holder_key = %(h)s RETURNING {_LOCK_RET}", q).fetchone()
            if r is not None:
                _notify(conn, cl.unlock_notify(_lock_row(r), reason))
        return r is not None

    def take_over_cell_lock(self, project_id, *, column_id, item_id, by_key, by_name,
                            session_id, view_id, lease_id, ttl_s, max_per_user, audit,
                            may_take_others=True):
        q = {"p": project_id, "c": column_id, "i": item_id, "l": lease_id, "h": by_key,
             "n": by_name, "s": session_id, "w": view_id, "ttl": float(ttl_s)}
        with self._tx() as conn:
            conn.execute(_LOCK_HOLDER, q)  # before the row lock, as acquire (no cycle)
            r = conn.execute(f"SELECT {_LOCK_RET}, expires_at > now() FROM cell_locks"
                             f" WHERE {_LOCK_PK} FOR UPDATE", q).fetchone()
            if r is None or not r[-1]:
                return None, None
            prev = _lock_row(r)
            if prev["holder_key"] != by_key and not may_take_others:
                raise Forbidden()  # judged on the locked row: no check-then-act race
            self._release_session_others(conn, q)
            if conn.execute(_LOCK_LIVE_COUNT, q).fetchone()[0] >= max_per_user:
                raise TooManyLocks()
            conn.execute(f"DELETE FROM cell_locks WHERE {_LOCK_PK}", q)
            _notify(conn, cl.unlock_notify(prev, "taken_over", by_name=by_name,
                                           by_you=prev["holder_key"] == by_key))
            new = _lock_row(conn.execute(
                f"INSERT INTO cell_locks ({_LOCK_COLS})"
                " VALUES (%(p)s, %(c)s, %(i)s, %(l)s, %(h)s, %(n)s, %(s)s, %(w)s, now(),"
                " now(), now() + make_interval(secs => %(ttl)s))"
                f" RETURNING {_LOCK_RET}", q).fetchone())
            _notify(conn, cl.lock_notify(new))
            if prev["holder_key"] != by_key:  # "Edit here" from one's own tab: no audit
                self._audit(conn, project_id, by_key, "cell_lock_taken_over",
                            {**audit, "from": prev["holder_name"], "to": by_name})
        return prev, new

    def release_session_locks(self, session_id, *, holder_key, grace_s) -> list[dict]:
        with self._tx() as conn:
            rows = [_lock_row(r) for r in conn.execute(
                "DELETE FROM cell_locks WHERE session_id = %s AND holder_key = %s"
                " AND renewed_at < now() - make_interval(secs => %s)"
                f" RETURNING {_LOCK_RET}",
                (session_id, holder_key, float(grace_s))).fetchall()]
            rows.sort(key=lambda x: (x["project_id"], x["column_id"], x["item_id"]))
            for row in rows:
                _notify(conn, cl.unlock_notify(row, "session_closed"))
        return rows

    def list_cell_locks(self, project_id, column_ids) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_LOCK_RET} FROM cell_locks WHERE project_id = %s"
                " AND column_id = ANY(%s) AND expires_at > now()"
                ' ORDER BY column_id COLLATE "C", item_id COLLATE "C"',
                (project_id, list(column_ids))).fetchall()
        return [_lock_row(r) for r in rows]

    def cell_lock_health(self) -> dict:
        with self._tx() as conn:
            n, usage = conn.execute(
                "SELECT (SELECT count(*) FROM cell_locks WHERE expires_at > now()),"
                " pg_notification_queue_usage()").fetchone()
        return {"locksActive": int(n), "notifyQueueUsage": float(usage)}

    def internal_columns_stamp(self, project_id, kind="rfi") -> str:
        check_view_kind(kind)
        with self._tx() as conn:
            return conn.execute(_ICOL_STAMP_SQL, {"p": project_id, "k": kind}).fetchone()[0]

    def internal_columns_changed_since(self, project_id, kind, since) -> bool:
        check_view_kind(kind)
        with self._tx() as conn:
            return bool(conn.execute(
                "SELECT EXISTS (SELECT 1 FROM internal_columns WHERE project_id = %s"
                " AND item_kind = %s AND updated_at >= %s)",
                (project_id, kind, since)).fetchone()[0])

    def internal_cells(self, project_id, pairs, preview):
        pairs = list(pairs)
        if not pairs:
            return {}
        with self._tx() as conn:
            rows = conn.execute(_INTERNAL_CELLS_SQL, {
                "p": project_id, "cs": [c for c, _ in pairs], "is": [i for _, i in pairs],
                "n": preview}).fetchall()
        return {(r[0], r[1]): _live_cell(r, preview) for r in rows}

    def internal_changes_since(self, project_id, column_ids, since, limit, preview):
        with self._tx() as conn:
            rows = conn.execute(_INTERNAL_CHANGES_SQL, {
                "p": project_id, "cols": list(column_ids), "since": since,
                "lim": int(limit) + 1, "n": preview}).fetchall()
        if len(rows) > limit:
            return None
        return [_live_cell(r, preview) for r in rows]

    def get_internal_value_times(self, project_id, column_ids, rfi_ids):
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT column_id, item_id, updated_at FROM internal_values"
                " WHERE project_id = %s AND column_id = ANY(%s) AND item_id = ANY(%s)"
                " AND value IS NOT NULL",
                (project_id, list(column_ids), list(rfi_ids))).fetchall()
        return {(r[0], r[1]): r[2] for r in rows}

    def count_internal_values(self, project_id) -> dict[str, int]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT column_id, count(*) FROM internal_values WHERE project_id = %s"
                " AND value IS NOT NULL GROUP BY column_id", (project_id,)).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def internal_column_values(self, project_id, col_id) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT item_id, value, updated_at, updated_by, updated_by_name, version"
                " FROM internal_values WHERE project_id = %s AND column_id = %s"
                " AND value IS NOT NULL ORDER BY item_id COLLATE \"C\"",
                (project_id, col_id)).fetchall()
        return [{"rfiId": r[0], "value": r[1], "updatedAt": r[2], "updatedBy": r[3],
                 "updatedByName": r[4], "version": r[5]} for r in rows]

    # ------------------------------------------------------------ Text -> Person (Task 5b)

    def convert_internal_columns_to_person(self, project_id, col_ids, *, expected_versions,
                                           expected_values_hash, by, by_name) -> dict:
        ids = sorted({str(c) for c in col_ids})
        with self._tx() as conn:
            self._lock_project(conn, project_id)  # first: as every column write
            locked = {r[0] for r in conn.execute(
                "SELECT id FROM internal_columns WHERE project_id = %s AND id = ANY(%s)"
                " ORDER BY id FOR UPDATE", (project_id, ids)).fetchall()}
            views = self._views(conn, project_id)
            views_by_id = {v["id"]: v for v in views}
            columns = self._icols(conn, project_id)
            by_id = {c["id"]: c for c in columns}
            for cid in ids:
                if cid not in locked:
                    raise KeyError(cid)
                if by_id[cid]["version"] != expected_versions.get(cid):
                    raise StaleInternalColumn(ic.column_out(by_id[cid], views))
            sources = pconv.check_sources(columns, list(col_ids), views_by_id)
            rows = conn.execute(
                "SELECT column_id, item_id, value, version FROM internal_values"
                " WHERE project_id = %s AND column_id = ANY(%s) AND value IS NOT NULL"
                " LIMIT %s", (project_id, ids, pconv.MAX_VALUES + 1)).fetchall()
            if len(rows) > pconv.MAX_VALUES:
                raise pconv.TooManyValues()
            values = [{"columnId": r[0], "itemId": r[1], "value": r[2], "version": r[3]}
                      for r in rows]
            if pconv.values_hash(values) != expected_values_hash:
                raise pconv.StalePreview()
            people = self._dir_views(conn, "d.project_id = %s", (project_id,))
            plan = pconv.plan_person_conversion(sources, values, people, views_by_id)
            matched = {i: r["ids"] for i, r in plan["items"].items()
                       if r["result"] == "matched"}
            team = self._team_people(conn, project_id,
                                     sorted({p for t in matched.values() for p in t}))
            numbers = dict(conn.execute(
                "SELECT id, data->>'customIdentifier' FROM rfis WHERE project_id = %s"
                " AND id = ANY(%s)", (project_id, sorted(plan["items"]))).fetchall())
            now = self.now()
            archived, column, origin = pconv.convert_rows(columns, sources, by=by,
                                                          by_name=by_name, now=now)
            for row in archived:
                conn.execute(_UPSERT_ICOL, _icol_params(project_id, row))
                self._audit(conn, project_id, by, "internal_column_archived",
                            {"column": row["id"], "name": row["name"], "source": "convert"})
                _notify(conn, cl.columns_notify(project_id, row["scope"], row.get("viewId")))
            conn.execute(_UPSERT_ICOL, _icol_params(project_id, column))
            self._audit(conn, project_id, by, "internal_column_created",
                        pconv.created_detail(column, origin, sources, views_by_id))
            _notify(conn, cl.columns_notify(project_id, "project", None))
            audits = pconv.value_audits(column, matched, numbers, team)
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO internal_values (project_id, column_id, item_id, value,"
                    " version, updated_at, updated_by, updated_by_name)"
                    " VALUES (%s, %s, %s, %s, 1, %s, %s, %s)",
                    [(project_id, column["id"], item_id, Jsonb(matched[item_id]), now, by,
                      by_name) for item_id in sorted(matched)])
                cur.executemany(
                    "INSERT INTO audit_log (at, by_user, project_id, action, detail,"
                    " detail_bytes) SELECT %s, %s, %s, %s, d, octet_length(d::text)"
                    " FROM (SELECT %s::jsonb AS d) x",
                    [(now, by, project_id, action, Jsonb(d)) for action, d in audits])
            all_cols = pconv.columns_after(columns, archived, column)
            updated = []
            for cur_view, new_cols in pconv.views_to_update(views, sources, column):
                row = plan_view_update(views, cur_view, {"columns": new_cols}, by, now)
                row, _ = ic.plan_view_columns(row, all_cols)
                conn.execute(_UPSERT_VIEW, _view_params(project_id, row))
                self._audit_view(conn, project_id, by, "view_updated", row["id"], cur_view,
                                 row)
                _notify(conn, cl.view_notify(project_id, row["id"]))
                updated.append(row["id"])
            self._audit(conn, project_id, by, "internal_column_converted",
                        pconv.summary_audit(plan, sources, views_by_id, column, numbers))
        return {"column": ic.column_out(column, views),
                "sources": [ic.column_out(c, views) for c in archived], "plan": plan,
                "numbers": numbers, "views": updated}

    def internal_columns_converted(self, project_id) -> dict[str, list[dict]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT detail FROM audit_log WHERE action = 'internal_column_converted'"
                " AND project_id = %s ORDER BY at, id", (project_id,)).fetchall()
        return pconv.converted_map(r[0] for r in rows)

    def add_internal_columns(self, project_id, definitions, *, view_id, expected_version,
                             draft_columns, by, by_name):
        with self._tx() as conn:
            views, _ = self._locked_views(conn, project_id)
            view = next((v for v in views if v["id"] == view_id), None)
            if view is None:
                raise ValueError("view_missing")
            if view["visibility"] != "shared":
                raise ValueError("view_not_shared")
            if view["version"] != expected_version:
                raise StaleView(view)
            existing = self._icols(conn, project_id)
            now = self.now()
            planned, skipped = ic.plan_added_columns(definitions, view, existing, by=by,
                                                     by_name=by_name, now=now)
            if not planned:
                return [], skipped, view
            new_cols = [c for c, _ in planned]
            cur, row = self._ic_list_on_view(views, view_id, expected_version, draft_columns,
                                             new_cols, [*existing, *new_cols], by, now)
            for col, origin in planned:
                conn.execute(_UPSERT_ICOL, _icol_params(project_id, col))
                self._audit(conn, project_id, by, "internal_column_created",
                            ic.created_audit(col, origin))
            _notify(conn, cl.columns_notify(project_id, "view", view_id))
            updated = self._ic_write_view(conn, project_id, by, cur, row)
        views = [updated if v["id"] == view_id else v for v in views]
        return [ic.column_out(c, views) for c in new_cols], skipped, updated

    # ------------------------------------------------------------ highlight rules

    @staticmethod
    def _rules(conn, project_id, kind) -> list[dict]:
        rows = conn.execute(
            f"SELECT {_RULE_SQL_COLS} FROM highlight_rules"
            " WHERE project_id = %s AND item_kind = %s", (project_id, kind)).fetchall()
        return sort_rules([dict(zip(RULE_COLS, r)) for r in rows])

    def _locked_rules(self, conn, project_id, kind, rule_id=None, expected_version=None):
        """(the kind's rules, the rule `rule_id` row-locked and checked against
        `expected_version`) with the project row locked (serialises the cap, names and
        positions); unknown project or rule -> KeyError, stale -> StaleRule(current)."""
        self._lock_project(conn, project_id)
        if rule_id is not None:
            conn.execute("SELECT 1 FROM highlight_rules"
                         " WHERE project_id = %s AND item_kind = %s AND id = %s FOR UPDATE",
                         (project_id, kind, rule_id))
        rules = self._rules(conn, project_id, kind)
        if rule_id is None:
            return rules, None
        cur = next((r for r in rules if r["id"] == rule_id), None)
        if cur is None:
            raise KeyError(rule_id)
        if cur["version"] != expected_version:
            raise StaleRule(cur)
        return rules, cur

    @contextmanager
    def _rule_names(self, name):
        """Map the unique index on lower(name) to DuplicateName (the planned check
        already catches it under the project lock; this is the database's backstop)."""
        try:
            yield
        except psycopg.errors.UniqueViolation as e:
            if e.diag.constraint_name == _RULE_NAME_INDEX:
                raise DuplicateName(name, "rule") from None
            raise

    def list_highlight_rules(self, project_id, kind) -> list[dict]:
        check_item_kind(kind)
        with self._tx() as conn:
            self._need_project(conn, project_id)
            return self._rules(conn, project_id, kind)

    def create_highlight_rule(self, project_id, kind, *, name, color, condition,
                              enabled=True, by, rule_id=None) -> dict:
        check_item_kind(kind)
        with self._rule_names(name), self._tx() as conn:
            rules, _ = self._locked_rules(conn, project_id, kind)
            row = plan_new_rule(rules, kind, name=name, color=color, condition=condition,
                                enabled=enabled, by=by, now=self.now(), rule_id=rule_id)
            conn.execute(_INSERT_RULE, _rule_params(project_id, row))
            self._audit(conn, project_id, by, "highlight_rule_created",
                        rule_audit_detail(kind, None, row))
        return row

    def update_highlight_rule(self, project_id, kind, rule_id, *, expected_version, by,
                              name=UNSET, color=UNSET, condition=UNSET,
                              enabled=UNSET) -> dict:
        check_item_kind(kind)
        changes = check_rule_changes(
            {k: v for k, v in (("name", name), ("color", color), ("condition", condition),
                               ("enabled", enabled)) if v is not UNSET})
        with self._rule_names(changes.get("name")), self._tx() as conn:
            rules, cur = self._locked_rules(conn, project_id, kind, rule_id, expected_version)
            row, action = plan_rule_update(rules, cur, changes, by, self.now())
            if action is None:  # nothing changed: no write, no audit, no version bump
                return cur
            conn.execute(
                "UPDATE highlight_rules SET name = %(name)s, color = %(color)s,"
                " condition = %(condition)s, enabled = %(enabled)s, version = %(version)s,"
                " updated_at = %(updated_at)s, updated_by = %(updated_by)s"
                " WHERE project_id = %(pid)s AND item_kind = %(kind)s AND id = %(id)s",
                _rule_params(project_id, row))
            self._audit(conn, project_id, by, action, rule_audit_detail(kind, cur, row))
        return row

    @staticmethod
    def _set_positions(conn, project_id, kind, ids) -> None:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE highlight_rules SET position = %s"
                " WHERE project_id = %s AND item_kind = %s AND id = %s AND position <> %s",
                [(i, project_id, kind, rid, i) for i, rid in enumerate(ids)])

    def delete_highlight_rule(self, project_id, kind, rule_id, *, expected_version,
                              by) -> None:
        check_item_kind(kind)
        with self._tx() as conn:
            rules, cur = self._locked_rules(conn, project_id, kind, rule_id, expected_version)
            conn.execute("DELETE FROM highlight_rules"
                         " WHERE project_id = %s AND item_kind = %s AND id = %s",
                         (project_id, kind, rule_id))
            self._set_positions(conn, project_id, kind,
                                [r["id"] for r in rules if r["id"] != rule_id])
            self._audit(conn, project_id, by, "highlight_rule_deleted",
                        rule_audit_detail(kind, cur, None))

    def reorder_highlight_rules(self, project_id, kind, ids, *, by) -> list[dict]:
        check_item_kind(kind)
        with self._tx() as conn:
            rules, _ = self._locked_rules(conn, project_id, kind)
            before = plan_rules_reorder(rules, ids)
            if before == list(ids):  # same order: nothing written
                return rules
            self._set_positions(conn, project_id, kind, ids)
            self._audit(conn, project_id, by, "highlight_rule_reordered",
                        {"kind": kind, "before": before, "after": list(ids)})
            return self._rules(conn, project_id, kind)

    def replace_highlight_rules(self, project_id, kind, rules, *, by, expect_empty=False) -> int:
        rows = plan_replace_rules(kind, rules, by, self.now())
        with self._rule_names(next((r["name"] for r in rows), "")), self._tx() as conn:
            before, _ = self._locked_rules(conn, project_id, kind)
            if expect_empty and before:
                raise RulesChanged(before)
            conn.execute("DELETE FROM highlight_rules WHERE project_id = %s AND item_kind = %s",
                         (project_id, kind))
            with conn.cursor() as cur:
                cur.executemany(_INSERT_RULE, [_rule_params(project_id, r) for r in rows])
            self._audit(conn, project_id, by, "highlight_rules_migrated",
                        {"kind": kind, "before": [rule_audit(r) for r in before],
                         "after": [rule_audit(r) for r in rows]})
        return len(rows)

    def set_highlight_source(self, project_id, source, *, by) -> dict:
        check_highlight_source(source)
        with self._tx() as conn:
            cur = conn.execute("SELECT highlight_source FROM projects WHERE id = %s FOR UPDATE",
                               (project_id,)).fetchone()
            if cur is None:
                raise KeyError(project_id)
            row = conn.execute(
                "UPDATE projects SET highlight_source = %s, updated_at = %s, updated_by = %s"
                f" WHERE id = %s RETURNING {_PROJECT_COLS}",
                (source, self.now(), by, project_id)).fetchone()
            if cur[0] != source:
                self._audit(conn, project_id, by, "highlight_source_set",
                            {"from": cur[0], "to": source})
        return _project(row)

    # ------------------------------------------------------------ lookups

    def merge_people(self, project_id, people, source, companies=None) -> int:
        people_source_rank(source)
        if not clean_people(people):
            return 0
        with self._tx() as conn:
            return self._merge_people(conn, project_id, people, source, companies)

    def _merge_people(self, conn, project_id, people, source, companies) -> int:
        rank = people_source_rank(source)
        people = clean_people(people)
        if not people:
            return 0
        companies = {k: v for k, v in clean_people(companies).items() if k in people}
        now = self.now()
        stored = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
            "SELECT user_id, name, source_rank, company FROM people"
            " WHERE project_id = %s AND user_id = ANY(%s) FOR UPDATE",
            (project_id, list(people))).fetchall()}
        writes, changed = [], 0
        for uid, name in people.items():
            old = stored.get(uid)
            # nothing to write: a higher-ranked name, or the same name and rank without a new
            # company (every sync re-reads the same people; sources of one rank, attachment
            # and activity, never flip the row back and forth)
            if old is not None and (old[1] > rank or (
                    old[:2] == (name, rank)
                    and (uid not in companies or companies[uid] == old[2]))):
                continue
            if old is None or old[0] != name:
                changed += 1
            writes.append((uid, name))
        if writes:
            # the rank guard also covers rows another transaction inserted meanwhile
            conn.execute(
                "INSERT INTO people (project_id, user_id, name, source, source_rank,"
                "                    row_updated_at, company)"
                " SELECT %s, u, n, %s, %s, %s, c"
                " FROM unnest(%s::text[], %s::text[], %s::text[]) AS t(u, n, c)"
                " ON CONFLICT (project_id, user_id) DO UPDATE SET name = excluded.name,"
                "   source = excluded.source, source_rank = excluded.source_rank,"
                "   row_updated_at = excluded.row_updated_at,"
                "   company = COALESCE(excluded.company, people.company)"
                " WHERE people.source_rank <= excluded.source_rank"
                "   AND (people.name, people.source_rank, people.company) IS DISTINCT FROM"
                "     (excluded.name, excluded.source_rank,"
                "      COALESCE(excluded.company, people.company))",
                (project_id, source, rank, now, [w[0] for w in writes],
                 [w[1] for w in writes], [companies.get(w[0]) for w in writes]))
        if companies:
            # a missing company is filled whatever the rank of the stored name
            conn.execute(
                "UPDATE people SET company = t.c"
                " FROM unnest(%s::text[], %s::text[]) AS t(u, c)"
                " WHERE people.project_id = %s AND people.user_id = t.u"
                "   AND people.company IS NULL",
                (list(companies), list(companies.values()), project_id))
        return changed

    def fill_people_companies(self, project_id, companies) -> int:
        companies = clean_people(companies)
        if not companies:
            return 0
        with self._tx() as conn:
            return conn.execute(
                "UPDATE people SET company = t.c"
                " FROM unnest(%s::text[], %s::text[]) AS t(u, c)"
                " WHERE people.project_id = %s AND people.user_id = t.u"
                "   AND people.company IS NULL",
                (list(companies), list(companies.values()), project_id)).rowcount

    def get_people(self, project_id) -> dict[str, str]:
        with self._tx() as conn:
            return {r[0]: r[1] for r in conn.execute(
                "SELECT user_id, name FROM people WHERE project_id = %s", (project_id,))}

    def get_companies(self, project_id) -> dict[str, str]:
        with self._tx() as conn:
            return {r[0]: r[1] for r in conn.execute(
                "SELECT user_id, company FROM people WHERE project_id = %s"
                " AND company IS NOT NULL", (project_id,))}

    def set_locations(self, project_id, locations) -> None:
        self.set_config(project_id, "locations",
                        {str(k): str(v) for k, v in (locations or {}).items()})

    def get_locations(self, project_id) -> dict[str, str]:
        value = self.get_config(project_id, "locations")
        return dict(value) if isinstance(value, dict) else {}

    def get_crawl_signatures(self, project_id, ids=None) -> dict[str, str]:
        sql = "SELECT rfi_id, signature FROM attachment_crawl WHERE project_id = %s"
        params: tuple = (project_id,)
        if ids is not None:
            ids = list(ids)
            if not ids:
                return {}
            sql += " AND rfi_id = ANY(%s)"
            params = (project_id, ids)
        with self._tx() as conn:
            return {r[0]: r[1] for r in conn.execute(sql, params)}

    def set_crawl_signatures(self, project_id, signatures) -> None:
        items = [(str(k), str(v)) for k, v in (signatures or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO attachment_crawl (project_id, rfi_id, signature, crawled_at)"
                    " SELECT %s, r, s, %s FROM unnest(%s::text[], %s::text[]) AS t(r, s)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   signature = excluded.signature, crawled_at = excluded.crawled_at",
                    (project_id, now, [b[0] for b in batch], [b[1] for b in batch]))

    # ------------------------------------------------------------ derived

    def get_activity_signatures(self, project_id, ids=None) -> dict[str, str]:
        sql = ("SELECT rfi_id, activity_signature FROM rfi_derived WHERE project_id = %s"
               " AND activity_signature IS NOT NULL")
        params: tuple = (project_id,)
        if ids is not None:
            ids = list(ids)
            if not ids:
                return {}
            sql += " AND rfi_id = ANY(%s)"
            params = (project_id, ids)
        with self._tx() as conn:
            return {r[0]: r[1] for r in conn.execute(sql, params)}

    def set_activity_results(self, project_id, results) -> None:
        items = [(str(k), str(v[0]), v[1]) for k, v in (results or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO rfi_derived (project_id, rfi_id, activity_signature,"
                    "  received_at, activity_crawled_at, row_updated_at)"
                    " SELECT %s, r, s, t, %s, %s"
                    " FROM unnest(%s::text[], %s::text[], %s::timestamptz[]) AS x(r, s, t)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   activity_signature = excluded.activity_signature,"
                    "   received_at = excluded.received_at,"
                    "   activity_crawled_at = excluded.activity_crawled_at,"
                    "   row_updated_at = excluded.row_updated_at"
                    " WHERE (rfi_derived.activity_signature, rfi_derived.received_at)"
                    "   IS DISTINCT FROM (excluded.activity_signature, excluded.received_at)",
                    (project_id, now, now, [b[0] for b in batch], [b[1] for b in batch],
                     [b[2] for b in batch]))

    def set_activity_log(self, project_id, results) -> None:
        items = [(str(k), str(v[0]), v[1], Jsonb(list(v[2] or [])))
                 for k, v in (results or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO rfi_derived (project_id, rfi_id, activity_signature,"
                    "  received_at, activity_entries, activity_crawled_at, row_updated_at)"
                    " SELECT %s, r, s, t, e, %s, %s"
                    " FROM unnest(%s::text[], %s::text[], %s::timestamptz[], %s::jsonb[])"
                    "   AS x(r, s, t, e)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   activity_signature = excluded.activity_signature,"
                    "   received_at = excluded.received_at,"
                    "   activity_entries = excluded.activity_entries,"
                    "   received_def_hash = NULL,"
                    "   history_inaccessible_at = NULL,"
                    "   activity_crawled_at = excluded.activity_crawled_at,"
                    "   row_updated_at = excluded.row_updated_at"
                    # the same log again writes nothing (its received date, derived from
                    # these entries, stays current); a read still clears the inaccessible mark
                    " WHERE (rfi_derived.activity_signature, rfi_derived.received_at,"
                    "        rfi_derived.activity_entries) IS DISTINCT FROM"
                    "   (excluded.activity_signature, excluded.received_at,"
                    "    excluded.activity_entries)"
                    "   OR rfi_derived.history_inaccessible_at IS NOT NULL",
                    (project_id, now, now, [b[0] for b in batch], [b[1] for b in batch],
                     [b[2] for b in batch], [b[3] for b in batch]))

    def set_rfi_comments(self, project_id, results) -> None:
        items = [(str(k), str(v[0]), Jsonb(list(v[1] or [])))
                 for k, v in (results or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO rfi_derived (project_id, rfi_id, comments_signature,"
                    "  comments, comments_crawled_at, row_updated_at)"
                    " SELECT %s, r, s, c, %s, %s"
                    " FROM unnest(%s::text[], %s::text[], %s::jsonb[]) AS x(r, s, c)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   comments_signature = excluded.comments_signature,"
                    "   comments = excluded.comments,"
                    "   comments_crawled_at = excluded.comments_crawled_at,"
                    "   row_updated_at = excluded.row_updated_at"
                    " WHERE (rfi_derived.comments_signature, rfi_derived.comments)"
                    "   IS DISTINCT FROM (excluded.comments_signature, excluded.comments)",
                    (project_id, now, now, [b[0] for b in batch], [b[1] for b in batch],
                     [b[2] for b in batch]))

    def get_history_signatures(self, project_id, ids) -> dict[str, tuple[str | None, str | None]]:
        ids = list(ids)
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT rfi_id,"
                "  CASE WHEN activity_entries IS NOT NULL AND NOT "
                + _LOG_OLD_FORMAT_SQL.format(col="activity_entries") +
                "   THEN activity_signature END,"
                "  CASE WHEN comments IS NOT NULL THEN comments_signature END"
                " FROM rfi_derived WHERE project_id = %s AND rfi_id = ANY(%s)"
                "  AND ((activity_entries IS NOT NULL AND activity_signature IS NOT NULL)"
                "    OR (comments IS NOT NULL AND comments_signature IS NOT NULL))",
                (project_id, ids)).fetchall()
        # an old-format log (entries without `model`) counts as unread (history.log_is_current)
        return {r[0]: (r[1], r[2]) for r in rows if r[1] is not None or r[2] is not None}

    def mark_history_stale(self, project_id, ids, attachments=True) -> None:
        ids = sorted({str(i) for i in ids})
        if not ids:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(ids), BATCH_SIZE):
                batch = ids[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO rfi_derived (project_id, rfi_id, activity_signature,"
                    "  row_updated_at)"
                    " SELECT %s, r, %s, %s FROM unnest(%s::text[]) AS x(r)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   activity_signature = excluded.activity_signature,"
                    "   row_updated_at = excluded.row_updated_at"
                    " WHERE rfi_derived.activity_signature IS DISTINCT FROM"
                    "   excluded.activity_signature",
                    (project_id, STALE_SIGNATURE, now, batch))
                if attachments:
                    conn.execute(
                        "UPDATE attachment_crawl SET signature = %s"
                        " WHERE project_id = %s AND rfi_id = ANY(%s)",
                        (STALE_SIGNATURE, project_id, batch))

    def stale_history_ids(self, project_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT d.rfi_id FROM rfi_derived d JOIN rfis r"
                "  ON r.project_id = d.project_id AND r.id = d.rfi_id AND r.deleted_at IS NULL"
                " WHERE d.project_id = %s AND d.activity_signature = %s"
                " UNION SELECT a.rfi_id FROM attachment_crawl a JOIN rfis r"
                "  ON r.project_id = a.project_id AND r.id = a.rfi_id AND r.deleted_at IS NULL"
                " WHERE a.project_id = %s AND a.signature = %s",
                (project_id, STALE_SIGNATURE, project_id, STALE_SIGNATURE)).fetchall()
        return {r[0] for r in rows}

    def get_rfi_history(self, project_id, rfi_id) -> dict:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT activity_entries, comments FROM rfi_derived"
                " WHERE project_id = %s AND rfi_id = %s", (project_id, rfi_id)).fetchone()
        if row is None:
            return {"activity": None, "comments": None}
        return {"activity": row[0], "comments": row[1]}

    def set_attachment_names(self, project_id, names, *, files=None) -> None:
        files = files or {}
        items = [(str(k), Jsonb([str(x) for x in v or []]),
                  Jsonb(list(files[k])) if files.get(k) is not None else None)
                 for k, v in (names or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(
                    "INSERT INTO rfi_derived (project_id, rfi_id, attachment_names,"
                    "  attachment_files, row_updated_at)"
                    " SELECT %s, r, n, f, %s"
                    " FROM unnest(%s::text[], %s::jsonb[], %s::jsonb[]) AS x(r, n, f)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   attachment_names = excluded.attachment_names,"
                    "   attachment_files = excluded.attachment_files,"
                    "   row_updated_at = excluded.row_updated_at"
                    " WHERE (rfi_derived.attachment_names, rfi_derived.attachment_files)"
                    "   IS DISTINCT FROM (excluded.attachment_names,"
                    "                     excluded.attachment_files)",
                    (project_id, now, [b[0] for b in batch], [b[1] for b in batch],
                     [b[2] for b in batch]))

    def get_rfi_derived(self, project_id, ids) -> dict[str, dict]:
        ids = list(ids)
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT rfi_id, received_at, attachment_names, received_at_v2,"
                "  received_def_hash, attachment_files, nya_first_seen_at, nya_last_seen_at,"
                "  nya_seen_source, nya_seen_account, view_group, detail_stale, open_round_at"
                " FROM rfi_derived WHERE project_id = %s AND rfi_id = ANY(%s)",
                (project_id, ids)).fetchall()
        return {r[0]: {"receivedAt": r[1], "attachmentNames": list(r[2] or []),
                       "attachmentFiles": list(r[5]) if r[5] is not None else None,
                       "receivedAtV2": r[3], "receivedDefHash": r[4],
                       "nyaFirstSeenAt": r[6], "nyaLastSeenAt": r[7], "nyaSeenSource": r[8],
                       "nyaSeenAccount": r[9], "viewGroup": r[10], "detailStale": bool(r[11]),
                       "openRoundAt": r[12]}
                for r in rows}

    def rfi_received(self, project_id, ids) -> dict[str, dict]:
        ids = list(ids)
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT rfi_id, received_at, received_at_v2, received_def_hash FROM rfi_derived"
                " WHERE project_id = %s AND rfi_id = ANY(%s)", (project_id, ids)).fetchall()
        return {r[0]: {"receivedAt": r[1], "receivedAtV2": r[2], "receivedDefHash": r[3]}
                for r in rows}

    def nya_seen_accounts(self, project_id) -> frozenset[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT DISTINCT nya_seen_account FROM rfi_derived"
                " WHERE project_id = %s AND nya_seen_account IS NOT NULL",
                (project_id,)).fetchall()
        return frozenset(r[0] for r in rows)

    def conditions_since(self, project_id):
        with self._tx() as conn:
            row = conn.execute(
                "SELECT max(at) FROM audit_log WHERE project_id = %s"
                " AND action = 'conditions_mode_set' AND detail->>'after' = 'conditions'"
                " AND detail->>'before' IS DISTINCT FROM 'conditions'",
                (project_id,)).fetchone()
        return row[0] if row else None

    # The history half (Store protocol): a received date marks the RFI; the earliest sighting
    # wins (time, source 'history', the identity account); last seen only moves forward; a
    # None date never clears anything.
    # `excluded` replaces the first sighting: a date earlier than the stored one (or none).
    _EARLIER = "excluded.received_at_v2 < COALESCE(d.nya_first_seen_at, 'infinity')"
    _RECEIVED_V2_UPSERT = f"""
        INSERT INTO rfi_derived AS d (project_id, rfi_id, received_at_v2, received_def_hash,
                                      row_updated_at, nya_first_seen_at, nya_last_seen_at,
                                      nya_seen_source, nya_seen_account)
        SELECT %(pid)s, x.r, x.t, x.h, %(now)s, x.t, x.t,
               CASE WHEN x.t IS NOT NULL THEN 'history' END,
               CASE WHEN x.t IS NOT NULL THEN %(user)s::text END
        FROM unnest(%(ids)s::text[], %(t)s::timestamptz[], %(h)s::text[]) AS x(r, t, h)
        ON CONFLICT (project_id, rfi_id) DO UPDATE SET
            received_at_v2 = excluded.received_at_v2,
            received_def_hash = excluded.received_def_hash,
            row_updated_at = excluded.row_updated_at,
            nya_first_seen_at = LEAST(d.nya_first_seen_at, excluded.received_at_v2),
            nya_seen_source = CASE WHEN {_EARLIER} THEN 'history' ELSE d.nya_seen_source END,
            nya_seen_account = CASE WHEN {_EARLIER}
                THEN excluded.nya_seen_account ELSE d.nya_seen_account END,
            nya_last_seen_at = CASE WHEN excluded.received_at_v2 IS NULL THEN d.nya_last_seen_at
                ELSE GREATEST(d.nya_last_seen_at, excluded.received_at_v2) END
        -- the same values again write nothing (source / account move only with the first
        -- sighting, which is compared)
        WHERE (d.received_at_v2, d.received_def_hash, d.nya_first_seen_at, d.nya_last_seen_at)
            IS DISTINCT FROM (excluded.received_at_v2, excluded.received_def_hash,
                              LEAST(d.nya_first_seen_at, excluded.received_at_v2),
                              CASE WHEN excluded.received_at_v2 IS NULL
                                  THEN d.nya_last_seen_at
                                  ELSE GREATEST(d.nya_last_seen_at, excluded.received_at_v2)
                              END)
    """

    @staticmethod
    def _identity_user(conn, project_id) -> str | None:
        """The project's connected ACC user id (None: no identity)."""
        row = conn.execute("SELECT user_id FROM acc_identity WHERE id = %s",
                           (project_id,)).fetchone()
        return row[0] if row else None

    def set_received_v2(self, project_id, values) -> None:
        items = [(str(k), v[0], str(v[1])) for k, v in (values or {}).items()]
        if not items:
            return
        now = self.now()
        with self._tx() as conn:
            user_id = self._identity_user(conn, project_id)
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i + BATCH_SIZE]
                conn.execute(self._RECEIVED_V2_UPSERT, {
                    "pid": project_id, "now": now, "user": user_id,
                    "ids": [b[0] for b in batch], "t": [b[1] for b in batch],
                    "h": [b[2] for b in batch]})

    def received_backlog(self, project_id, def_hash, limit) -> dict[str, list[dict]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT d.rfi_id, d.activity_entries FROM rfi_derived d"
                " LEFT JOIN rfis r ON r.project_id = d.project_id AND r.id = d.rfi_id"
                " WHERE d.project_id = %s AND d.activity_entries IS NOT NULL"
                "   AND d.received_def_hash IS DISTINCT FROM %s"
                " ORDER BY COALESCE(r.in_scope AND r.deleted_at IS NULL, false) DESC,"
                "   r.acc_updated_at DESC NULLS LAST, d.rfi_id COLLATE \"C\""
                " LIMIT %s", (project_id, def_hash, int(limit))).fetchall()
        return {r[0]: r[1] for r in rows}

    def merge_attribute_labels(self, project_id, attributes, options) -> dict[str, int]:
        writes: list[tuple[str, str, str]] = [
            (aid, "", name) for aid, name in clean_people(attributes).items()]
        for aid, labels in (options or {}).items():
            aid = str(aid or "").strip()
            if aid:
                writes.extend((aid, oid, label) for oid, label in clean_people(labels).items())
        if not writes:
            return {"attributes": 0, "options": 0}
        now = self.now()
        with self._tx() as conn:
            stored = {(r[0], r[1]): r[2] for r in conn.execute(
                "SELECT attr_id, option_id, label FROM attribute_labels"
                " WHERE project_id = %s FOR UPDATE", (project_id,)).fetchall()}
            changed = [w for w in writes if stored.get((w[0], w[1])) != w[2]]
            if changed:
                conn.execute(
                    "INSERT INTO attribute_labels (project_id, attr_id, option_id, label,"
                    "  row_updated_at)"
                    " SELECT %s, a, o, l, %s FROM unnest(%s::text[], %s::text[], %s::text[])"
                    "   AS t(a, o, l)"
                    " ON CONFLICT (project_id, attr_id, option_id) DO UPDATE SET"
                    "   label = excluded.label, row_updated_at = excluded.row_updated_at",
                    (project_id, now, [c[0] for c in changed], [c[1] for c in changed],
                     [c[2] for c in changed]))
        n_attr = sum(1 for c in changed if c[1] == "")
        return {"attributes": n_attr, "options": len(changed) - n_attr}

    def get_attribute_labels(self, project_id) -> dict:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT attr_id, option_id, label FROM attribute_labels WHERE project_id = %s",
                (project_id,)).fetchall()
        out: dict = {"attributes": {}, "options": {}}
        for aid, oid, label in rows:
            if oid == "":
                out["attributes"][aid] = label
            else:
                out["options"].setdefault(aid, {})[oid] = label
        return out

    # ------------------------------------------------------------ field catalog

    @staticmethod
    def _catalog_rows(conn, project_id, kind) -> tuple[dict[str, dict], dict[tuple, dict]]:
        fields = {r[0]: dict(zip(CATALOG_FIELD_COLS, r)) for r in conn.execute(
            f"SELECT {', '.join(CATALOG_FIELD_COLS)} FROM catalog_fields"
            " WHERE project_id = %s AND item_kind = %s ORDER BY field_key COLLATE \"C\"",
            (project_id, kind)).fetchall()}
        options = {(r[0], r[1]): dict(zip(CATALOG_OPTION_COLS, r)) for r in conn.execute(
            f"SELECT {', '.join(CATALOG_OPTION_COLS)} FROM catalog_options"
            " WHERE project_id = %s AND item_kind = %s"
            " ORDER BY field_key COLLATE \"C\", option_id COLLATE \"C\"",
            (project_id, kind)).fetchall()}
        return fields, options

    def get_catalog(self, project_id, kind) -> dict:
        check_item_kind(kind)
        with self._tx() as conn:
            row = conn.execute("SELECT version FROM catalog_versions"
                               " WHERE project_id = %s AND item_kind = %s",
                               (project_id, kind)).fetchone()
            fields, options = self._catalog_rows(conn, project_id, kind)
        return {"version": int(row[0]) if row else 0, "fields": list(fields.values()),
                "options": list(options.values())}

    def _lock_catalog(self, conn, project_id, kind) -> int:
        """The project's catalog lock: its `catalog_versions` row (created at 0), held FOR
        UPDATE until the transaction ends. Returns the current version. Lock order as
        `set_platform_project` (which clears the catalog): the project row first (KEY SHARE,
        so a concurrent platform change finishes first), then the version row."""
        if conn.execute("SELECT 1 FROM projects WHERE id = %s FOR KEY SHARE",
                        (project_id,)).fetchone() is None:
            raise KeyError(project_id)
        conn.execute("INSERT INTO catalog_versions (project_id, item_kind, version)"
                     " VALUES (%s, %s, 0) ON CONFLICT (project_id, item_kind) DO NOTHING",
                     (project_id, kind))
        (version,) = conn.execute(
            "SELECT version FROM catalog_versions WHERE project_id = %s AND item_kind = %s"
            " FOR UPDATE", (project_id, kind)).fetchone()
        return int(version)

    @staticmethod
    def _write_catalog(conn, project_id, kind, fields, options, bump: bool) -> int | None:
        """Upsert planned rows (fields first: options reference them); bump the version once
        when `bump`. Returns the new version (None when not bumped)."""
        ids = {"pid": project_id, "kind": kind}
        with conn.cursor() as cur:
            if fields:
                cur.executemany(_UPSERT_CATALOG_FIELD, [{**r, **ids} for r in fields])
            if options:
                cur.executemany(_UPSERT_CATALOG_OPTION, [{**r, **ids} for r in options])
        if not bump:
            return None
        (version,) = conn.execute(
            "INSERT INTO catalog_versions (project_id, item_kind, version) VALUES (%s, %s, 1)"
            " ON CONFLICT (project_id, item_kind)"
            " DO UPDATE SET version = catalog_versions.version + 1 RETURNING version",
            (project_id, kind)).fetchone()
        return int(version)

    def record_discovered(self, project_id, kind, discovered, seen_at) -> int:
        check_item_kind(kind)
        if not discovered:
            return 0
        with self._tx() as conn:
            self._lock_catalog(conn, project_id, kind)
            fields, options = self._catalog_rows(conn, project_id, kind)
            new_fields, new_options, n = plan_discovered(fields, options, discovered, seen_at,
                                                         self.now())
            self._write_catalog(conn, project_id, kind, new_fields, new_options, n > 0)
        return n

    def set_catalog_names(self, project_id, kind, source, fields, options, by, *,
                          clear=None) -> dict:
        check_item_kind(kind)
        with self._tx() as conn:
            self._lock_catalog(conn, project_id, kind)
            cur_fields, cur_options = self._catalog_rows(conn, project_id, kind)
            new_fields, new_options, counts = plan_names(cur_fields, cur_options, source,
                                                         fields, options, by, self.now(),
                                                         clear)
            self._write_catalog(conn, project_id, kind, new_fields, new_options,
                                any(counts.values()))
        return counts

    def update_catalog_field(self, project_id, kind, key, *, name=UNSET, hidden=UNSET,
                             expected_version, by) -> int:
        check_item_kind(kind)
        with self._tx() as conn:
            version = self._lock_catalog(conn, project_id, kind)
            if version != expected_version:
                raise StaleCatalog(version)
            fields, _ = self._catalog_rows(conn, project_id, kind)
            row, before, after = plan_field_update(fields, key, name, hidden, by, self.now(),
                                                   item_kind=kind)
            if row is None:
                return version
            version = self._write_catalog(conn, project_id, kind, [row], [], True)
            self._audit(conn, project_id, by, "field_updated",
                        catalog_audit_detail(key, None, before, after))
        return version

    def update_catalog_option(self, project_id, kind, key, option_id, *, name=UNSET,
                              hidden=UNSET, expected_version, by) -> int:
        check_item_kind(kind)
        with self._tx() as conn:
            version = self._lock_catalog(conn, project_id, kind)
            if version != expected_version:
                raise StaleCatalog(version)
            fields, options = self._catalog_rows(conn, project_id, kind)
            row, before, after = plan_option_update(fields, options, key, option_id, name,
                                                    hidden, by, self.now(), item_kind=kind)
            if row is None:
                return version
            version = self._write_catalog(conn, project_id, kind, [], [row], True)
            self._audit(conn, project_id, by, "option_updated",
                        catalog_audit_detail(key, option_id, before, after))
        return version

    def get_rfi_data_version(self, project_id) -> str:
        with self._tx() as conn:
            count, last = conn.execute(
                "SELECT count(*), max(row_updated_at) FROM rfis WHERE project_id = %s",
                (project_id,)).fetchone()
        return f"{int(count)}:{last.isoformat() if last else ''}"

    def view_generation(self, project_id, kind="rfi") -> str:
        check_view_kind(kind)
        args = {"p": project_id, "skip": list(VIEW_GENERATION_SKIP_CONFIG)}
        if kind == item_kinds.RFI:
            sql, args["kinded"] = _VIEW_GENERATION_SQL, _KINDED_CONFIG
        else:
            sql = _SUB_GENERATION_SQL
            args.update(suffix=f"%:{kind}", shared=list(SUBMITTAL_SHARED_CONFIG_KEYS))
        with self._tx() as conn:
            (gen,) = conn.execute(sql, args).fetchone()
        return str(gen)

    # ------------------------------------------------------------ kind-addressed reads
    # For "rfi" each returns today's method's result (RFI callers keep calling those).

    def item_versions(self, project_id, kind) -> dict[str, str]:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.rfi_versions(project_id)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.row_key, {_SUB_ROW_VERSION_REV} FROM {_SUB_FROM_REV}"
                " WHERE s.project_id = %s AND s.deleted_at IS NULL", (project_id,)).fetchall()
        return {r[0]: r[1] for r in rows}

    def item_rows_versioned(self, project_id, kind, ids) -> dict:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.rfi_rows_versioned(project_id, ids)
        sql = (f"SELECT s.in_scope, {_SUB_ROW_VERSION}, {_SUB_ROW_COLS} FROM {_SUB_FROM}"
               " WHERE s.project_id = %s AND s.deleted_at IS NULL")
        rev_sql = _SUB_REV_FLAT
        params: tuple = (project_id,)
        want = None
        if ids is not None:
            want = {str(i) for i in ids}
            sids = set()
            for key in want:
                try:
                    sid, rev = submittal_revisions.parse_row_key(key)
                except ValueError:
                    continue
                if rev is not None:  # a bare id matches nothing
                    sids.add(sid)
            if not sids:
                return {}
            sql += " AND s.id = ANY(%s)"
            rev_sql += " AND x.id = ANY(%s)"
            params = (project_id, sorted(sids))
        with self._tx() as conn:
            if ids is None:
                rows = _fetch_paged(conn, "sub_rows_full", sql, params)
                revs = _fetch_paged(conn, "sub_revs_full", rev_sql, params) if rows else []
            else:
                rows = conn.execute(sql, params).fetchall()
                revs = conn.execute(rev_sql, params).fetchall() if rows else []
        out = {}
        for version, row, in_scope in _sub_rows_rev_flat(rows, revs):
            if want is None or row.row_key in want:
                out[row.row_key] = (version, row, in_scope)
        return out

    def item_rows_live(self, project_id, kind) -> list:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            raise ValueError("item_rows_live is for non-RFI kinds")
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_SUB_ROW_COLS} FROM {_SUB_FROM} WHERE s.project_id = %s"
                " AND s.deleted_at IS NULL ORDER BY s.id COLLATE \"C\"",
                (project_id,)).fetchall()
        return [_sub_row(r) for r in rows]

    def get_submittal_row(self, project_id, sid) -> SubmittalRow | None:
        item_id, rev = submittal_revisions.parse_row_key(sid)
        with self._tx() as conn:
            if rev is not None:
                row = conn.execute(f"SELECT {_SUB_ROW_COLS_REV} FROM {_SUB_FROM_REV}"
                                   " WHERE s.project_id = %s AND s.id = %s AND r.revision = %s",
                                   (project_id, item_id, rev)).fetchone()
                return _sub_row_rev(row) if row else None
            row = conn.execute(f"SELECT {_SUB_ROW_COLS_REV} FROM {_SUB_FROM_REV}"
                               " WHERE s.project_id = %s AND s.id = %s AND r.is_current"
                               " ORDER BY r.revision DESC LIMIT 1",
                               (project_id, item_id)).fetchone()
            if row:
                return _sub_row_rev(row)
            row = conn.execute(f"SELECT {_SUB_ROW_COLS} FROM {_SUB_FROM}"
                               " WHERE s.project_id = %s AND s.id = %s",
                               (project_id, item_id)).fetchone()
        return _sub_row(row) if row else None

    def item_view_rows(self, project_id, kind, group) -> list:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.view_rows(project_id, group)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_SUB_ROW_COLS_REV} FROM {_SUB_FROM_REV} WHERE {_SUB_VIEW_WHERE_REV}"
                " AND (%(g)s::smallint IS NULL OR r.view_group = %(g)s::smallint)"
                " ORDER BY r.row_key COLLATE \"C\"", {"pid": project_id, "g": group}).fetchall()
        return [_sub_row_rev(r) for r in rows]

    def item_group_counts(self, project_id, kind) -> dict[int, int]:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.view_group_counts(project_id)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.view_group, count(*) FROM {_SUB_FROM_REV}"
                f" WHERE {_SUB_VIEW_WHERE_REV} GROUP BY r.view_group",
                {"pid": project_id}).fetchall()
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        out.update({int(g): int(n) for g, n in rows if g in out})
        return out

    def item_scope_ids(self, project_id, kind) -> set[str]:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.scope_ids(project_id)
        with self._tx() as conn:
            rows = conn.execute("SELECT id FROM submittals WHERE project_id = %s"
                                " AND deleted_at IS NULL AND in_scope", (project_id,)).fetchall()
        return {r[0] for r in rows}

    def item_health(self, project_id, kind) -> dict:
        check_view_kind(kind)
        if kind == item_kinds.RFI:
            return self.view_health(project_id)
        with self._tx() as conn:
            row = conn.execute(_SUB_HEALTH_SQL, {"pid": project_id}).fetchone()
        return dict(zip(SUBMITTAL_HEALTH_KEYS, (int(n) for n in row)))

    def rfi_versions(self, project_id) -> dict[str, str]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id, {_ROW_VERSION_SQL} FROM {_RFI_FROM}"
                " WHERE r.project_id = %s AND r.deleted_at IS NULL", (project_id,)).fetchall()
        return {r[0]: r[1] for r in rows}

    def rfi_rows_versioned(self, project_id, ids) -> dict[str, tuple[str, StoredRfi, bool]]:
        sql = (f"SELECT r.id, {_ROW_VERSION_SQL}, r.in_scope, {_RFI_COLS} FROM {_RFI_FROM}"
               " WHERE r.project_id = %s AND r.deleted_at IS NULL")
        params: tuple = (project_id,)
        if ids is not None:
            ids = sorted({str(i) for i in ids})
            if not ids:
                return {}
            sql += " AND r.id = ANY(%s)"
            params = (project_id, ids)
        with self._tx() as conn:
            if ids is None:
                rows = _fetch_paged(conn, "rfi_rows_full", sql, params)
            else:
                rows = conn.execute(sql, params).fetchall()
        return {r[0]: (r[1], _rfi(r[3:]), bool(r[2])) for r in rows}

    def list_rfis(self, project_id) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT data FROM rfis WHERE project_id = %s AND deleted_at IS NULL"
                " ORDER BY id COLLATE \"C\"", (project_id,)).fetchall()
        return [r[0] for r in rows]

    def list_custom_attributes(self, project_id) -> list[tuple[str, list]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT COALESCE(data->>'customIdentifier', ''), data->'customAttributes'"
                " FROM rfis WHERE project_id = %s AND deleted_at IS NULL"
                " ORDER BY id COLLATE \"C\"", (project_id,)).fetchall()
        return [(ident, attrs if isinstance(attrs, list) else []) for ident, attrs in rows]

    # ------------------------------------------------------------ decisions

    def get_view_decisions(self, project_id, view_id) -> dict[str, ViewDecision]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT rfi_id, view_id, decision, signature, version, decided_at, decided_by"
                " FROM view_decisions WHERE project_id = %s AND view_id = %s",
                (project_id, view_id)).fetchall()
        return {r[0]: ViewDecision(*r) for r in rows}

    def decide_view_atomic(self, project_id, view_id, rfi_id, decision, expected_version,
                           expected_signature, evaluate, decided_by, *,
                           kind="rfi") -> ViewDecision:
        version, now = self._decide("view_decisions", project_id, view_id, rfi_id, decision,
                                    expected_version, expected_signature, evaluate,
                                    decided_by, kind=kind)
        return ViewDecision(rfi_id=rfi_id, view_id=view_id, decision=decision,
                            signature=expected_signature, version=version, decided_at=now,
                            decided_by=decided_by)

    @staticmethod
    def _insert_decision_sql(table: str, on_conflict: str) -> str:
        # table and key column come from _DECISION_KEY (constants, never input)
        col = _DECISION_KEY[table]
        return (f"INSERT INTO {table} (project_id, {col}, rfi_id, decision, signature, version,"
                "  decided_at, decided_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                f" ON CONFLICT (project_id, {col}, rfi_id) {on_conflict}")

    def _decide(self, table, project_id, key, rfi_id, decision, expected_version,
                expected_signature, evaluate, decided_by, *,
                kind="rfi") -> tuple[int, datetime]:
        """The compare-and-set of `decide_view_atomic` on `table` (keyed by `key`), in one
        transaction, with the item row of `kind` locked. Returns (new version, decided_at)."""
        check_view_kind(kind)
        if decision not in DECISIONS:
            raise ValueError(f"invalid decision {decision!r}")
        now = self.now()
        col = _DECISION_KEY[table]
        with self._tx() as conn:
            if kind == item_kinds.RFI:
                row = conn.execute(
                    f"SELECT {_RFI_COLS} FROM {_RFI_FROM} WHERE r.project_id = %s"
                    " AND r.id = %s FOR UPDATE OF r",
                    (project_id, rfi_id)).fetchone()
                stored = _rfi(row) if row else None
            else:
                # a table row: one revision row, locked with its item (a bare id never
                # decides: refused before any read)
                try:
                    item_id, rev = submittal_revisions.parse_row_key(rfi_id)
                except ValueError:
                    raise Conflict() from None
                if rev is None:
                    raise Conflict()
                row = conn.execute(
                    f"SELECT {_SUB_ROW_COLS_REV} FROM {_SUB_FROM_REV} WHERE s.project_id = %s"
                    " AND s.id = %s AND r.revision = %s FOR UPDATE OF s, r",
                    (project_id, item_id, rev)).fetchone()
                stored = _sub_row_rev(row) if row else None
            sig, eligible = evaluate(stored)
            if not eligible or sig != expected_signature:
                raise Conflict()
            cur = conn.execute(
                f"SELECT version, decision FROM {table}"
                f" WHERE project_id = %s AND {col} = %s AND rfi_id = %s FOR UPDATE",
                (project_id, key, rfi_id)).fetchone()
            current_version = cur[0] if cur else None
            if expected_version != current_version:
                raise Conflict()
            version = (current_version or 0) + 1
            if cur is None:
                written = conn.execute(
                    self._insert_decision_sql(table, "DO NOTHING"),
                    (project_id, key, rfi_id, decision, expected_signature, version, now,
                     decided_by)).rowcount
                if written != 1:  # a concurrent writer created it first
                    raise Conflict()
            else:
                conn.execute(
                    f"UPDATE {table} SET decision = %s, signature = %s, version = %s,"
                    "  decided_at = %s, decided_by = %s"
                    f" WHERE project_id = %s AND {col} = %s AND rfi_id = %s",
                    (decision, expected_signature, version, now, decided_by,
                     project_id, key, rfi_id))
            self._audit(conn, project_id, decided_by, DECISION_AUDIT_ACTION, decision_audit_detail(
                table, key, rfi_id, cur[1] if cur else None, decision, kind))
        return version, now

    def replace_view_decisions(self, project_id, view_id, rows) -> int:
        rows = list(rows)
        check_view_decisions(view_id, rows)
        with self._tx() as conn:
            conn.execute("DELETE FROM view_decisions WHERE project_id = %s AND view_id = %s",
                         (project_id, view_id))
            if rows:
                with conn.cursor() as cur:
                    cur.executemany(
                        self._insert_decision_sql("view_decisions", "DO NOTHING"),
                        [(project_id, view_id, r.rfi_id, r.decision, r.signature, r.version,
                          r.decided_at, r.decided_by) for r in rows])
        return len(rows)

    # ------------------------------------------------------------ rfis

    # The current-data half of every written row (Store protocol: sticky mark, group,
    # detail_stale). Not-involved rows send NULL mark values, so COALESCE keeps the stored ones.
    _DERIVED_UPSERT = """
        INSERT INTO rfi_derived AS d (project_id, rfi_id, row_updated_at, view_group,
                                      nya_first_seen_at, nya_last_seen_at, nya_seen_source,
                                      nya_seen_account, detail_stale, nya_observed_at,
                                      open_round_at)
        SELECT %(pid)s, x.id, %(now)s, x.g,
               CASE WHEN x.inv THEN %(now)s::timestamptz END,
               CASE WHEN x.inv THEN %(now)s::timestamptz END,
               CASE WHEN x.inv THEN 'current' END,
               CASE WHEN x.inv THEN %(user)s::text END, x.ds,
               CASE WHEN x.inv AND %(observed)s THEN %(now)s::timestamptz END, x.orr
        FROM unnest(%(ids)s::text[], %(g)s::smallint[], %(inv)s::boolean[], %(ds)s::boolean[],
                    %(orr)s::timestamptz[])
             AS x(id, g, inv, ds, orr)
        ON CONFLICT (project_id, rfi_id) DO UPDATE SET
            view_group = excluded.view_group,
            open_round_at = excluded.open_round_at,
            nya_observed_at = COALESCE(d.nya_observed_at, excluded.nya_observed_at),
            nya_first_seen_at = COALESCE(d.nya_first_seen_at, excluded.nya_first_seen_at),
            nya_last_seen_at = COALESCE(excluded.nya_last_seen_at, d.nya_last_seen_at),
            nya_seen_source = COALESCE(d.nya_seen_source, excluded.nya_seen_source),
            nya_seen_account = CASE WHEN excluded.nya_last_seen_at IS NOT NULL
                THEN COALESCE(d.nya_seen_account, excluded.nya_seen_account)
                ELSE d.nya_seen_account END,
            detail_stale = excluded.detail_stale,
            row_updated_at = excluded.row_updated_at
    """

    def _upsert(self, project_id, rows: Iterable[dict], detail: bool, scope, involved) -> int:
        # Fold duplicate ids (one statement cannot touch a row twice), keeping input semantics.
        folded: dict[str, dict] = {}
        for rfi in rows:
            rid = rfi["id"]
            folded[rid] = rfi if detail or rid not in folded else {**folded[rid], **rfi}
        ids = sorted(folded)  # stable lock order
        now = self.now()
        new_data = ("excluded.data" if detail else "rfis.data || excluded.data")
        # A row with no view_group (written by code from before migration 12, e.g. an old
        # instance sharing the database) is rewritten even when its data is unchanged.
        changed = ("(rfis.data IS DISTINCT FROM excluded.data OR rfis.deleted_at IS NOT NULL"
                   " OR NOT rfis.has_detail" if detail else
                   "(rfis.data IS DISTINCT FROM (rfis.data || excluded.data)"
                   " OR rfis.deleted_at IS NOT NULL") + (
                   " OR NOT EXISTS (SELECT 1 FROM rfi_derived g"
                   " WHERE g.project_id = rfis.project_id AND g.rfi_id = rfis.id"
                   " AND g.view_group IS NOT NULL))")
        # became_candidate_at: `u.bn` = stamp now. Legacy (no scope): an insert in scope, an
        # update newly in scope (SQL below). Conditions: computed per row (group 1 entry).
        became = ("CASE WHEN excluded.in_scope AND NOT (rfis.deleted_at IS NULL AND rfis.in_scope)"
                  " THEN excluded.became_candidate_at ELSE rfis.became_candidate_at END"
                  if scope is None else
                  "COALESCE(excluded.became_candidate_at, rfis.became_candidate_at)")
        sql = f"""
            INSERT INTO rfis (project_id, id, custom_identifier, status, assigned_ids,
                              rfi_type_id, created_at, acc_updated_at, first_seen_at,
                              became_candidate_at, last_synced_at, row_updated_at, deleted_at,
                              has_detail, data, in_scope)
            SELECT %(pid)s, u.id, u.ci, u.st, u.ai, u.rt, u.ca, u.ua, %(now)s,
                   CASE WHEN u.bn THEN %(now)s::timestamptz END,
                   %(now)s, %(now)s, NULL, %(detail)s, u.data, u.sc
            FROM (
                SELECT x.id, x.ci, x.st,
                       ARRAY(SELECT jsonb_array_elements_text(x.ai))::text[] AS ai,
                       x.rt, x.ca, x.ua, x.data, x.sc, x.bn
                FROM unnest(%(ids)s::text[], %(ci)s::text[], %(st)s::text[], %(ai)s::jsonb[],
                            %(rt)s::text[], %(ca)s::timestamptz[], %(ua)s::timestamptz[],
                            %(data)s::jsonb[], %(sc)s::boolean[], %(bn)s::boolean[])
                     AS x(id, ci, st, ai, rt, ca, ua, data, sc, bn)
            ) u
            ON CONFLICT (project_id, id) DO UPDATE SET
                data = {new_data},
                custom_identifier = excluded.custom_identifier,
                status = excluded.status,
                assigned_ids = excluded.assigned_ids,
                rfi_type_id = excluded.rfi_type_id,
                created_at = excluded.created_at,
                acc_updated_at = excluded.acc_updated_at,
                became_candidate_at = {became},
                in_scope = excluded.in_scope,
                last_synced_at = excluded.last_synced_at,
                row_updated_at = excluded.row_updated_at,
                deleted_at = NULL,
                has_detail = rfis.has_detail OR excluded.has_detail
            WHERE {changed}
            RETURNING id
        """
        written = 0
        # D5's set, read once before any transaction (a third connection inside one would
        # exhaust a CLI's two-connection pool); errors propagate
        answer_set = nya_parties.answers_set(self, project_id) if ids else None
        for start in range(0, len(ids), BATCH_SIZE):
            batch = ids[start:start + BATCH_SIZE]
            with self._tx() as conn:
                old = {r[0]: _Prev(*r[1:]) for r in conn.execute(
                    "SELECT r.id, r.data, r.status, r.deleted_at IS NOT NULL, d.view_group,"
                    "  COALESCE(d.detail_stale, false), r.row_updated_at, d.received_at_v2,"
                    "  d.open_round_at"
                    f" FROM {_RFI_FROM} WHERE r.project_id = %s AND r.id = ANY(%s)"
                    " ORDER BY r.id FOR UPDATE OF r", (project_id, batch)).fetchall()}
                if detail:
                    merged = {rid: folded[rid] for rid in batch}
                else:
                    merged = {rid: {**(old[rid].data if rid in old else {}), **folded[rid]}
                              for rid in batch}
                user_id = self._identity_user(conn, project_id)
                if scope is None:  # today's rule with the project's identity user
                    sc = [fallback_in_scope(merged[rid], user_id) for rid in batch]
                else:
                    sc = [bool(scope(merged[rid])) for rid in batch]
                inv = [bool(involved(merged[rid])) if involved is not None
                       else fallback_involved(merged[rid], user_id) for rid in batch]
                cols = [extract_columns(merged[rid]) for rid in batch]
                orr = [None if rid not in old else reopen_stamp(
                    old[rid].status, c["status"], old[rid].written_at, old[rid].open_round_at)
                    for rid, c in zip(batch, cols)]
                answerers = nya_parties.answerers(answer_set, user_id)
                # a current round only the sync saw (a reopen in this write, or a stored latest
                # round 'sync') counts as not answered until the log confirms it
                unconfirmed = self._unconfirmed_now(conn, project_id, batch, old, cols)
                grp = [view_group(c["status"], i, i and answered_as_reviewer(
                    merged[rid], answerers,
                    None if rid in unconfirmed else
                    round_start(old[rid].received_at if rid in old else None, o)))
                    for rid, c, i, o in zip(batch, cols, inv, orr)]
                bn, ds = [], []
                for rid, s, g, c in zip(batch, sc, grp, cols):
                    prev = old.get(rid)
                    new = prev is None
                    bn.append(s if scope is None else enters_with_nya(
                        g, is_new=new, prev_group=None if new else prev.view_group,
                        prev_deleted=not new and prev.deleted))
                    ds.append(detail_stale_after(
                        detail=detail, is_new=new, prev_status=None if new else prev.status,
                        new_status=c["status"], prev_stale=not new and prev.detail_stale))
                params = {
                    "pid": project_id, "now": now, "detail": detail, "sc": sc, "bn": bn,
                    "ids": batch,
                    "ci": [c["custom_identifier"] for c in cols],
                    "st": [c["status"] for c in cols],
                    "ai": [Jsonb(c["assigned_ids"]) for c in cols],
                    "rt": [c["rfi_type_id"] for c in cols],
                    "ca": [c["created_at"] for c in cols],
                    "ua": [c["acc_updated_at"] for c in cols],
                    "data": [Jsonb(merged[rid]) for rid in batch],
                }
                done = {r[0] for r in conn.execute(sql, params).fetchall()}
                written += len(done)
                at = [k for k, rid in enumerate(batch) if rid in done]
                if at:
                    conn.execute(self._DERIVED_UPSERT, {
                        "pid": project_id, "now": now, "user": user_id, "observed": True,
                        "ids": [batch[k] for k in at], "g": [grp[k] for k in at],
                        "inv": [inv[k] for k in at], "ds": [ds[k] for k in at],
                        "orr": [orr[k] for k in at]})
                # review rounds (migration 30): a reopen the sync saw starts a round at the
                # row's previous write (`rfi_rounds.observe_reopen`)
                reopened = {batch[k]: old[batch[k]].written_at for k in at
                            if batch[k] in old and rfi_rounds.is_reopen(
                                old[batch[k]].status, cols[k]["status"])
                            and old[batch[k]].written_at is not None}
                if reopened:
                    self._observe_reopens(conn, project_id, reopened, now)
                if detail:  # a detail read clears the flag, identical payloads included
                    conn.execute(
                        "UPDATE rfi_derived SET detail_stale = false WHERE project_id = %s"
                        " AND rfi_id = ANY(%s) AND detail_stale", (project_id, batch))
        return written

    # ------------------------------------------------------------ review rounds (migration 30)

    def _unconfirmed_now(self, conn, project_id, batch, old: dict, cols: list) -> set[str]:
        """`_upsert`'s RFIs of `batch` whose current round is unconfirmed: a reopen seen in
        this write (`rfi_rounds.is_reopen`) or a stored latest round 'sync'
        (`rfi_rounds.current_unconfirmed`; one rounds read per batch)."""
        out = {rid for rid, c in zip(batch, cols) if rid in old
               and old[rid].written_at is not None
               and rfi_rounds.is_reopen(old[rid].status, c["status"])}
        stored = self._stored_rounds(conn, project_id, [rid for rid in batch if rid in old])
        out |= {rid for rid, rounds in stored.items() if rfi_rounds.current_unconfirmed(rounds)}
        return out

    @staticmethod
    def _stored_rounds(conn, project_id, ids) -> dict[str, list]:
        got: dict[str, list] = {}
        for r in conn.execute(
                "SELECT x.rfi_id, x.round_no, x.started_at, x.start_source, x.received_at,"
                f" x.nya_first_seen_at, x.first_seen_at, {_LOG_READ_SQL} FROM rfi_rounds x"
                " LEFT JOIN rfi_derived d ON d.project_id = x.project_id AND d.rfi_id = x.rfi_id"
                " WHERE x.project_id = %s AND x.rfi_id = ANY(%s) ORDER BY x.rfi_id, x.round_no",
                (project_id, sorted(ids))).fetchall():
            got.setdefault(r[0], []).append(rfi_rounds.RfiRound(*r[1:7], log_read=r[7]))
        return got

    def _observe_reopens(self, conn, project_id, starts: dict, now) -> None:
        """In the upsert's transaction (rfis rows locked): the rounds after each observed
        reopen, new rows only (`rfi_rounds.observe_reopen`)."""
        stored = self._stored_rounds(conn, project_id, starts)
        plans = {}
        for rid, start in starts.items():
            have = stored.get(rid) or []
            after = rfi_rounds.observe_reopen(have, start, now)
            if len(after) > len(have):
                plans[rid] = after[len(have):]
        if plans:
            self._write_rounds(conn, project_id, plans, now)

    _ROUNDS_UPSERT = (
        "INSERT INTO rfi_rounds (project_id, rfi_id, round_no, started_at, start_source,"
        "  received_at, nya_first_seen_at, first_seen_at, updated_at)"
        " SELECT %(pid)s, x.r, x.n, x.s, x.src, x.rec, x.mark, COALESCE(x.fs, %(now)s), %(now)s"
        " FROM unnest(%(r)s::text[], %(n)s::int[], %(s)s::timestamptz[], %(src)s::text[],"
        "  %(rec)s::timestamptz[], %(mark)s::timestamptz[], %(fs)s::timestamptz[])"
        "  AS x(r, n, s, src, rec, mark, fs)"
        " ON CONFLICT (project_id, rfi_id, round_no) DO UPDATE SET"
        "  started_at = excluded.started_at, start_source = excluded.start_source,"
        "  received_at = excluded.received_at, nya_first_seen_at = excluded.nya_first_seen_at,"
        "  updated_at = excluded.updated_at"
        " WHERE (rfi_rounds.started_at, rfi_rounds.start_source, rfi_rounds.received_at,"
        "  rfi_rounds.nya_first_seen_at) IS DISTINCT FROM (excluded.started_at,"
        "  excluded.start_source, excluded.received_at, excluded.nya_first_seen_at)"
        " RETURNING 1")

    def _write_rounds(self, conn, project_id, plans: dict, now) -> int:
        items = [(str(rid), r) for rid, rounds in sorted(plans.items()) for r in rounds]
        if not items:
            return 0
        rows = conn.execute(self._ROUNDS_UPSERT, {
            "pid": project_id, "now": now, "r": [i[0] for i in items],
            "n": [i[1].round_no for i in items], "s": [i[1].started_at for i in items],
            "src": [i[1].start_source for i in items],
            "rec": [i[1].received_at for i in items],
            "mark": [i[1].nya_first_seen_at for i in items],
            "fs": [i[1].first_seen_at for i in items]}).fetchall()
        return len(rows)

    def upsert_rfi_rounds(self, project_id, rounds) -> int:
        plans = {str(rid): list(v) for rid, v in (rounds or {}).items() if v}
        rfi_rounds.check_plans(plans)  # a bad id, round or source: ValueError, nothing written
        if not plans:
            return 0
        with self._tx() as conn:
            return self._write_rounds(conn, project_id, plans, self.now())

    def rfi_round_inputs(self, project_id, ids) -> dict[str, dict]:
        ids = sorted({str(i) for i in ids})
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT r.id, r.data, d.activity_entries, d.received_at_v2,"
                "  d.nya_first_seen_at, r.first_seen_at FROM rfis r LEFT JOIN rfi_derived d"
                "  ON d.project_id = r.project_id AND d.rfi_id = r.id"
                " WHERE r.project_id = %s AND r.id = ANY(%s)", (project_id, ids)).fetchall()
            stored = self._stored_rounds(conn, project_id, [r[0] for r in rows])
        return {r[0]: {"data": r[1], "log": r[2], "logCurrent": log_is_current(r[2]),
                       "receivedAt": r[3], "nyaFirstSeenAt": r[4], "firstSeenAt": r[5],
                       "rounds": tuple(stored.get(r[0]) or ())} for r in rows}

    def rfi_round_ids(self, project_id, since=None, *, pending=False) -> list[str]:
        sql = ("SELECT DISTINCT x.rfi_id COLLATE \"C\" AS rid FROM rfi_rounds x JOIN rfis r"
               " ON r.project_id = x.project_id AND r.id = x.rfi_id"
               " WHERE x.project_id = %s")
        params: tuple = (project_id,)
        if since is not None:
            sql += " AND r.row_updated_at >= %s"
            params = (project_id, since)
        if pending:
            # a round only the sync saw, or no round marked yet (never planned)
            sql += (" AND (x.start_source = 'sync' OR NOT EXISTS (SELECT 1 FROM rfi_rounds y"
                    " WHERE y.project_id = x.project_id AND y.rfi_id = x.rfi_id"
                    " AND y.nya_first_seen_at IS NOT NULL))")
        with self._tx() as conn:
            rows = conn.execute(sql + " ORDER BY rid", params).fetchall()
        return [r[0] for r in rows]

    def rfi_rounds_health(self, project_id) -> dict:
        with self._tx() as conn:
            (n,) = conn.execute(
                f"SELECT count(*) FROM {_LATEST_SYNC_ROUND} JOIN {_RFI_FROM}"
                "  ON r.project_id = l.project_id AND r.id = l.rfi_id"
                " WHERE r.deleted_at IS NULL AND d.nya_first_seen_at IS NOT NULL"
                " AND d.view_group = 1"
                f" AND NOT {_IGNORED_SQL} AND NOT {_LOG_READ_SQL.replace('x.', 'l.')}",
                (project_id,)).fetchone()
        return {"unsplit": int(n)}

    def unconfirmed_round_ids(self, project_id) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id FROM {_LATEST_SYNC_ROUND} JOIN {_RFI_FROM}"
                "  ON r.project_id = l.project_id AND r.id = l.rfi_id"
                f" WHERE r.deleted_at IS NULL AND NOT {_LOG_READ_SQL.replace('x.', 'l.')}"
                " ORDER BY r.id COLLATE \"C\"",
                (project_id,)).fetchall()
        return [r[0] for r in rows]

    @staticmethod
    def _regroup_ids(ids) -> list[str]:
        return sorted({str(i) for i in ids or () if i and rfi_rounds.SEP not in str(i)})

    def regroup_after_rounds(self, project_id, ids, *, involved=None) -> int:
        return self.write_rounds_and_regroup(project_id, {}, ids, involved=involved)[1]

    def write_rounds_and_regroup(self, project_id, rounds, ids, *,
                                 involved=None) -> tuple[int, int]:
        plans = {str(rid): list(v) for rid, v in (rounds or {}).items() if v}
        rfi_rounds.check_plans(plans)  # a bad id, round or source: ValueError, nothing written
        ids = self._regroup_ids(ids)
        if not plans and not ids:
            return 0, 0
        now = self.now()
        # D5's set, read once before the transaction (as `_upsert`)
        answer_set = nya_parties.answers_set(self, project_id) if ids else None
        with self._tx() as conn:
            # the upsert's lock order: the rfis rows first, then their rounds / derived rows
            conn.execute("SELECT 1 FROM rfis WHERE project_id = %s AND id = ANY(%s)"
                         " ORDER BY id FOR UPDATE", (project_id, sorted(set(ids) | set(plans))))
            wrote = self._write_rounds(conn, project_id, plans, now) if plans else 0
            regrouped = 0
            for start in range(0, len(ids), BATCH_SIZE):
                regrouped += self._regroup_in(conn, project_id, ids[start:start + BATCH_SIZE],
                                              involved, answer_set, now)
        return wrote, regrouped

    def _regroup_in(self, conn, project_id, batch, involved, answer_set, now) -> int:
        """`regroup_after_rounds` of `batch` in the caller's transaction."""
        rows = conn.execute(
            "SELECT r.id, r.data, r.status, d.view_group, d.received_at_v2, d.open_round_at"
            f" FROM {_RFI_FROM} WHERE r.project_id = %s AND r.id = ANY(%s)"
            " AND r.deleted_at IS NULL AND d.view_group IS NOT NULL"
            " ORDER BY r.id FOR UPDATE OF r", (project_id, batch)).fetchall()
        if not rows:
            return 0
        stored = self._stored_rounds(conn, project_id, [r[0] for r in rows])
        user_id = self._identity_user(conn, project_id)
        answerers = nya_parties.answerers(answer_set, user_id)
        todo = []
        for rid, data, status, old_group, received, old_orr in rows:
            got = rfi_rounds.regroup_plan(
                stored.get(rid), data, status, received, old_orr, involved=involved,
                user_id=user_id, answerers=answerers)
            if got is not None and got != (old_group, old_orr):
                todo.append((rid, *got, old_group))
        if not todo:
            return 0
        done = {r[0] for r in conn.execute(
            "UPDATE rfi_derived d SET view_group = x.g, open_round_at = x.o,"
            "  row_updated_at = %(now)s"
            " FROM unnest(%(ids)s::text[], %(g)s::smallint[], %(o)s::timestamptz[])"
            "  AS x(id, g, o)"
            " WHERE d.project_id = %(pid)s AND d.rfi_id = x.id"
            " AND (d.view_group, d.open_round_at) IS DISTINCT FROM (x.g, x.o)"
            " RETURNING d.rfi_id",
            {"pid": project_id, "now": now, "ids": [t[0] for t in todo],
             "g": [t[1] for t in todo], "o": [t[2] for t in todo]}).fetchall()}
        # an entry into "With NYA now" is stamped as the upsert does (`enters_with_nya`):
        # "awaiting" is measured from it (`nya_ball`)
        entered = [t[0] for t in todo if t[0] in done and enters_with_nya(
            t[1], is_new=False, prev_group=t[3], prev_deleted=False)]
        if entered:
            conn.execute("UPDATE rfis SET became_candidate_at = %s WHERE project_id = %s"
                         " AND id = ANY(%s)", (now, project_id, entered))
        return len(done)

    def upsert_search_rows(self, project_id, rows, *, scope=None, involved=None) -> int:
        return self._upsert(project_id, rows, detail=False, scope=scope, involved=involved)

    def upsert_detail_rows(self, project_id, rows, *, scope=None, involved=None) -> int:
        return self._upsert(project_id, rows, detail=True, scope=scope, involved=involved)

    def scope_ids(self, project_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id FROM rfis WHERE project_id = %s AND deleted_at IS NULL AND in_scope",
                (project_id,)).fetchall()
        return {r[0] for r in rows}

    def scope_rows(self, project_id) -> list[StoredRfi]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_RFI_COLS} FROM {_RFI_FROM} WHERE r.project_id = %s"
                " AND r.deleted_at IS NULL AND r.in_scope ORDER BY r.id COLLATE \"C\"",
                (project_id,)).fetchall()
        return [_rfi(r) for r in rows]

    # the view list: live AND in_scope AND marked AND not ignored (rfi_derived_view_group
    # index)
    _VIEW_WHERE = ("r.project_id = %(pid)s AND r.deleted_at IS NULL AND r.in_scope"
                   " AND d.nya_first_seen_at IS NOT NULL AND d.view_group IS NOT NULL"
                   f" AND NOT {_IGNORED_SQL}")

    def view_rows(self, project_id, group) -> list[StoredRfi]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_RFI_COLS} FROM {_RFI_FROM} WHERE {self._VIEW_WHERE}"
                " AND (%(g)s::smallint IS NULL OR d.view_group = %(g)s::smallint)"
                " ORDER BY r.id COLLATE \"C\"",
                {"pid": project_id, "g": group}).fetchall()
        return [_rfi(r) for r in rows]

    def view_group_counts(self, project_id) -> dict[int, int]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT d.view_group, count(*) FROM {_RFI_FROM} WHERE {self._VIEW_WHERE}"
                " GROUP BY d.view_group", {"pid": project_id}).fetchall()
        out = dict.fromkeys(VIEW_GROUPS.values(), 0)
        out.update({int(g): int(n) for g, n in rows if g in out})
        return out

    def view_health(self, project_id) -> dict:
        with self._tx() as conn:
            row = conn.execute(_VIEW_HEALTH_SQL, (project_id,)).fetchone()
        return {"history_unread": int(row[0]), "history_inaccessible": int(row[4]),
                "gone_from_acc": int(row[1]), "detail_waiting": int(row[2]),
                "ungrouped": int(row[3])}

    def history_unread_ids(self, project_id, inaccessible=False) -> list[str]:
        if inaccessible is None:
            selected = "(COALESCE(d.history_unread, true) OR d.history_inaccessible_at IS NOT NULL)"
        elif inaccessible:
            selected = "d.history_inaccessible_at IS NOT NULL"
        else:
            selected = "COALESCE(d.history_unread, true) AND d.history_inaccessible_at IS NULL"
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id FROM {_RFI_FROM} LEFT JOIN history_attempts a"
                " ON a.project_id = r.project_id AND a.rfi_id = r.id"
                " WHERE r.project_id = %s AND r.deleted_at IS NULL"
                f" AND {selected} AND NOT COALESCE(r.status = ANY(%s), false)"
                ' ORDER BY a.attempted_at NULLS FIRST, r.id COLLATE "C"',
                (project_id, list(IGNORED_STATUSES))).fetchall()
        return [r[0] for r in rows]

    def set_history_attempted(self, project_id, ids) -> None:
        # its own table: never a view input (`view_generation` does not read it)
        ids = sorted({str(i) for i in ids})
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(ids), BATCH_SIZE):
                conn.execute(
                    "INSERT INTO history_attempts (project_id, rfi_id, attempted_at)"
                    " SELECT %s, r, %s FROM unnest(%s::text[]) AS x(r)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    " attempted_at = excluded.attempted_at",
                    (project_id, now, ids[i:i + BATCH_SIZE]))

    def history_attempted(self, project_id, ids) -> dict[str, datetime]:
        ids = sorted({str(i) for i in ids})
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT rfi_id, attempted_at FROM history_attempts"
                " WHERE project_id = %s AND rfi_id = ANY(%s)", (project_id, ids)).fetchall()
        return {r[0]: r[1] for r in rows}

    def set_history_inaccessible(self, project_id, ids) -> None:
        # a row already marked is not written (a new row version would move view_generation)
        ids = sorted({str(i) for i in ids})
        if not ids:
            return
        now = self.now()
        with self._tx() as conn:
            for i in range(0, len(ids), BATCH_SIZE):
                conn.execute(
                    "INSERT INTO rfi_derived AS d (project_id, rfi_id, history_inaccessible_at,"
                    "  row_updated_at)"
                    " SELECT %s, r, %s, %s FROM unnest(%s::text[]) AS x(r)"
                    " ON CONFLICT (project_id, rfi_id) DO UPDATE SET"
                    "   history_inaccessible_at = excluded.history_inaccessible_at,"
                    "   row_updated_at = excluded.row_updated_at"
                    " WHERE d.history_inaccessible_at IS NULL",
                    (project_id, now, now, ids[i:i + BATCH_SIZE]))

    def rfi_marks(self, project_id) -> list[dict]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT r.id, COALESCE(r.data->>'customIdentifier', ''),"
                " r.deleted_at IS NOT NULL, d.nya_first_seen_at IS NOT NULL,"
                f" COALESCE(r.in_scope, false), d.view_group, {_IGNORED_SQL} FROM {_RFI_FROM}"
                " WHERE r.project_id = %s ORDER BY r.id COLLATE \"C\"",
                (project_id,)).fetchall()
        return [{"id": r[0], "number": r[1], "deleted": bool(r[2]), "marked": bool(r[3]),
                 "inScope": bool(r[4]),
                 "viewGroup": None if r[5] is None else int(r[5]),
                 "ignored": bool(r[6])} for r in rows]

    def detail_due(self, project_id, limit) -> list[str]:
        limit = max(int(limit), 0)
        if not limit:
            return []
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id FROM {_RFI_FROM}"
                " WHERE r.project_id = %s AND r.deleted_at IS NULL AND ("
                "   COALESCE(d.detail_stale, false)"
                "   OR (d.nya_first_seen_at IS NOT NULL AND d.view_group = 3"
                "       AND NOT r.has_detail))"
                " ORDER BY COALESCE(d.detail_stale, false) DESC,"
                "   r.acc_updated_at ASC NULLS FIRST, r.id COLLATE \"C\""
                " LIMIT %s", (project_id, limit)).fetchall()
        return [r[0] for r in rows]

    def nonterminal_without_detail(self, project_id) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id FROM {_RFI_FROM}"
                " WHERE r.project_id = %s AND r.deleted_at IS NULL"
                " AND r.in_scope AND NOT r.has_detail AND d.nya_first_seen_at IS NOT NULL"
                " AND (r.status IS NULL OR NOT r.status = ANY(%s))"
                " ORDER BY r.id COLLATE \"C\"",
                (project_id, list(TERMINAL_STATUSES))).fetchall()
        return [r[0] for r in rows]

    def rescope(self, project_id, scope, scope_hash) -> int:
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM projects WHERE id = %s FOR UPDATE",
                            (project_id,)).fetchone() is None:
                raise KeyError(project_id)
            rows = conn.execute(
                "SELECT id, data, in_scope FROM rfis WHERE project_id = %s"
                " ORDER BY id FOR UPDATE", (project_id,)).fetchall()
            flips = [(rid, not was) for rid, data, was in rows if bool(scope(data)) != was]
            for i in range(0, len(flips), BATCH_SIZE):
                batch = flips[i:i + BATCH_SIZE]
                conn.execute(  # became_candidate_at kept: a scope edit is never "new"
                    "UPDATE rfis SET in_scope = x.sc"
                    " FROM unnest(%s::text[], %s::boolean[]) AS x(id, sc)"
                    " WHERE rfis.project_id = %s AND rfis.id = x.id",
                    ([b[0] for b in batch], [b[1] for b in batch], project_id))
            conn.execute("UPDATE projects SET scope_hash = %s WHERE id = %s",
                         (scope_hash, project_id))
        return len(flips)

    def refresh_involvement(self, project_id, involved, involvement_hash) -> dict:
        now = self.now()
        answer_set = nya_parties.answers_set(self, project_id)  # before the transaction
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM projects WHERE id = %s FOR UPDATE",
                            (project_id,)).fetchone() is None:
                raise KeyError(project_id)
            user_id = self._identity_user(conn, project_id)
            answerers = nya_parties.answerers(answer_set, user_id)
            # the activity log only where it may fill a missing round start (#53): open rows
            rows = conn.execute(
                "SELECT r.id, r.data, r.status, d.view_group, d.nya_first_seen_at IS NOT NULL,"
                "  COALESCE(d.detail_stale, false), d.received_at_v2, d.open_round_at,"
                "  CASE WHEN r.status = ANY(%s) AND d.open_round_at IS NULL"
                "    THEN d.activity_entries END,"
                f"  {_UNCONFIRMED_SQL}"
                f" FROM {_RFI_FROM} WHERE r.project_id = %s ORDER BY r.id FOR UPDATE OF r",
                (_OPEN, project_id)).fetchall()
            marked = regrouped = 0
            todo = []  # (id, group, inv, detail_stale, round): rows whose derived columns change
            for (rid, data, status, old_group, was_marked, stale, received, orr, log,
                 unconfirmed) in rows:
                inv = bool(involved(data))
                filled = orr is None and log is not None and (
                    orr := last_open_round_at(log)) is not None
                # a current round only the sync saw: not answered until the log confirms it
                grp = view_group(status, inv, inv and answered_as_reviewer(
                    data, answerers, None if unconfirmed else round_start(received, orr)))
                marked += inv and not was_marked
                regrouped += grp != old_group
                if inv or grp != old_group or filled:
                    todo.append((rid, grp, inv, stale, orr))
            for i in range(0, len(todo), BATCH_SIZE):
                batch = todo[i:i + BATCH_SIZE]
                conn.execute(self._DERIVED_UPSERT, {  # detail_stale written back unchanged
                    "pid": project_id, "now": now, "user": user_id, "observed": False,
                    "ids": [b[0] for b in batch], "g": [b[1] for b in batch],
                    "inv": [b[2] for b in batch], "ds": [b[3] for b in batch],
                    "orr": [b[4] for b in batch]})
            conn.execute("UPDATE projects SET involvement_hash = %s WHERE id = %s",
                         (involvement_hash, project_id))
        return {"marked": int(marked), "regrouped": int(regrouped)}

    def open_without_detail(self, project_id) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id FROM rfis WHERE project_id = %s AND deleted_at IS NULL"
                " AND status = ANY(%s) AND NOT has_detail ORDER BY id COLLATE \"C\"",
                (project_id, _OPEN)).fetchall()
        return [r[0] for r in rows]

    def candidate_ids(self, project_id, user_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id FROM rfis WHERE project_id = %s AND deleted_at IS NULL"
                " AND status = ANY(%s) AND assigned_ids @> ARRAY[%s]::text[]",
                (project_id, _OPEN, user_id)).fetchall()
        return {r[0] for r in rows}

    def open_candidates(self, project_id, user_id) -> list[StoredRfi]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_RFI_COLS} FROM {_RFI_FROM} WHERE r.project_id = %s"
                " AND r.deleted_at IS NULL"
                " AND r.status = ANY(%s) AND r.assigned_ids @> ARRAY[%s]::text[]"
                " ORDER BY r.id COLLATE \"C\"",
                (project_id, _OPEN, user_id)).fetchall()
        return [_rfi(r) for r in rows]

    def get_rfi(self, project_id, rfi_id) -> StoredRfi | None:
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_RFI_COLS} FROM {_RFI_FROM} WHERE r.project_id = %s AND r.id = %s",
                (project_id, rfi_id)).fetchone()
        return _rfi(row) if row else None

    def find_rfis_by_number(self, project_id, text, limit=FIND_LIMIT):
        # Candidates in one read of the project's live rows: every number that starts with
        # the text (without leading zeros, or as stored); the same-number ones (the exact and
        # suffix matches) first, then in `rank_number_matches`' prefix order. That Python rule
        # then decides each match, so every store shares one definition.
        q, key = number_text(text), number_key(text)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT ident, {_RFI_NAMES} FROM ("
                f" SELECT r.custom_identifier AS ident, r.id, {_RFI_COLS},"
                r"  regexp_replace(lower(btrim(r.custom_identifier)), '^0+([0-9])', '\1') AS k,"
                "   lower(btrim(r.custom_identifier)) AS lit"
                f"  FROM {_RFI_FROM} WHERE r.project_id = %(pid)s AND r.deleted_at IS NULL"
                "   AND r.custom_identifier IS NOT NULL) t"
                " WHERE k LIKE %(kp)s ESCAPE '!' OR lit LIKE %(lp)s ESCAPE '!'"
                " ORDER BY split_part(k, '.', 1) = %(key)s DESC, length(k),"
                "  k COLLATE \"C\", id COLLATE \"C\""
                " LIMIT %(n)s",
                {"pid": project_id, "kp": _like_prefix(key), "lp": _like_prefix(q),
                 "key": key, "n": max(FIND_CANDIDATES, 5 * limit)}).fetchall()
        return rank_number_matches([(r[0], _rfi(r[1:])) for r in rows], text, limit)

    def get_rfis(self, project_id, ids) -> dict[str, StoredRfi]:
        ids = sorted({str(i) for i in ids})
        if not ids:
            return {}
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT r.id, {_RFI_COLS} FROM {_RFI_FROM}"
                " WHERE r.project_id = %s AND r.id = ANY(%s)",
                (project_id, ids)).fetchall()
        return {r[0]: _rfi(r[1:]) for r in rows}

    def all_ids(self, project_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id FROM rfis WHERE project_id = %s AND deleted_at IS NULL",
                (project_id,)).fetchall()
        return {r[0] for r in rows}

    def mark_deleted(self, project_id, ids) -> int:
        ids = sorted(ids)
        if not ids:
            return 0
        now = self.now()
        written = 0
        for start in range(0, len(ids), BATCH_SIZE):
            with self._tx() as conn:
                written += conn.execute(
                    "UPDATE rfis SET deleted_at = %s, row_updated_at = %s"
                    " WHERE project_id = %s AND id = ANY(%s) AND deleted_at IS NULL",
                    (now, now, project_id, ids[start:start + BATCH_SIZE])).rowcount
        return written

    def list_live_statuses(self, project_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT DISTINCT status FROM rfis WHERE project_id = %s AND deleted_at IS NULL",
                (project_id,)).fetchall()
        return {r[0] for r in rows}

    # ------------------------------------------------------------ sync state

    @staticmethod
    def _check_kind(kind):
        if kind not in SYNC_KINDS:
            raise ValueError(f"invalid sync kind {kind!r}")

    @staticmethod
    def _sync_table(item_kind) -> tuple[str, tuple[str, ...]]:
        """(state table, its columns) of a document kind (constants, never input)."""
        check_sync_item_kind(item_kind)
        if item_kind == "rfi":
            return "sync_state", _SYNC_COLS
        return "submittal_sync_state", _SUB_SYNC_COLS

    def _sync_row(self, conn, project_id, kind, *, item_kind="rfi") -> dict | None:
        table, cols = self._sync_table(item_kind)
        row = conn.execute(
            f"SELECT {', '.join(cols)} FROM {table}"
            " WHERE project_id = %s AND kind = %s", (project_id, kind)).fetchone()
        return dict(zip(cols, row)) if row else None

    def get_sync_state(self, project_id, kind, *, item_kind="rfi") -> dict | None:
        self._check_kind(kind)
        with self._tx() as conn:
            return self._sync_row(conn, project_id, kind, item_kind=item_kind)

    def start_sync(self, project_id, kind, *, item_kind="rfi") -> None:
        self._check_kind(kind)
        t, _ = self._sync_table(item_kind)
        with self._tx() as conn:
            # a previous run still marked "running" never finished: record it as interrupted
            conn.execute(
                f"INSERT INTO {t} (project_id, kind, last_started_at, heartbeat_at,"
                "  status, counts, warnings)"
                " VALUES (%(p)s, %(k)s, %(now)s, %(now)s, 'running', '{}', '[]')"
                " ON CONFLICT (project_id, kind) DO UPDATE SET"
                f"  error = CASE WHEN {t}.status = 'running' THEN 'interrupted'"
                f"               ELSE {t}.error END,"
                f"  last_finished_at = CASE WHEN {t}.status = 'running' THEN %(now)s"
                f"               ELSE {t}.last_finished_at END,"
                "  last_started_at = %(now)s, heartbeat_at = %(now)s, status = 'running',"
                "  counts = '{}', warnings = '[]'",
                {"p": project_id, "k": kind, "now": self.now()})

    def heartbeat(self, project_id, kind, *, item_kind="rfi") -> None:
        self._check_kind(kind)
        t, _ = self._sync_table(item_kind)
        with self._tx() as conn:
            conn.execute(f"UPDATE {t} SET heartbeat_at = %s"
                         " WHERE project_id = %s AND kind = %s", (self.now(), project_id, kind))

    def finish_sync(self, project_id, kind, status, counts, warnings, error, watermark, *,
                    item_kind="rfi") -> None:
        self._check_kind(kind)
        t, _ = self._sync_table(item_kind)
        now = self.now()
        success = now if status in ("ok", "warning") else None
        with self._tx() as conn:
            conn.execute(
                f"INSERT INTO {t} (project_id, kind, last_finished_at, last_success_at,"
                "  watermark, status, counts, warnings, error)"
                " VALUES (%(p)s, %(k)s, %(now)s, %(success)s, %(wm)s, %(status)s, %(counts)s,"
                "  %(warnings)s, %(error)s)"
                " ON CONFLICT (project_id, kind) DO UPDATE SET"
                "  last_finished_at = excluded.last_finished_at,"
                "  last_success_at = COALESCE(excluded.last_success_at,"
                f"                             {t}.last_success_at),"
                f"  watermark = COALESCE(excluded.watermark, {t}.watermark),"
                "  status = excluded.status, counts = excluded.counts,"
                "  warnings = excluded.warnings, error = excluded.error",
                {"p": project_id, "k": kind, "now": now, "success": success, "wm": watermark,
                 "status": status, "counts": Jsonb(counts or {}),
                 "warnings": Jsonb(list(warnings or [])), "error": error})

    def set_submittal_detail_state(self, project_id, *, detail_complete_at=UNSET,
                                   uncapped_detail_on=UNSET) -> None:
        cols = {c: v for c, v in (("detail_complete_at", detail_complete_at),
                                  ("uncapped_detail_on", uncapped_detail_on))
                if v is not UNSET}
        if not cols:
            return
        names = sorted(cols)  # constants
        with self._tx() as conn:
            conn.execute(
                f"INSERT INTO submittal_sync_state (project_id, kind, {', '.join(names)})"
                f" VALUES (%s, 'full', {', '.join(['%s'] * len(names))})"
                " ON CONFLICT (project_id, kind) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c in names),
                (project_id, *(cols[c] for c in names)))

    def sync_health(self, project_id, *, item_kind="rfi") -> dict:
        now = self.now()
        with self._tx() as conn:
            inc = self._sync_row(conn, project_id, "incremental", item_kind=item_kind) or {}
            full = self._sync_row(conn, project_id, "full", item_kind=item_kind) or {}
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
            "lastIncrementalSuccessAt": inc_ok.astimezone(UTC).isoformat() if inc_ok else None,
            "lastFullSuccessAt": full_ok.astimezone(UTC).isoformat() if full_ok else None,
            "lastError": errs[-1]["error"] if errs else None,
            "stale": bool(stale),
        }
        if item_kind != "rfi":
            done = full.get("detail_complete_at")
            out["detailCompleteAt"] = done.astimezone(UTC).isoformat() if done else None
        return out

    # ------------------------------------------------------------ sync run history

    def begin_sync_run(self, project_id, kind, trigger, app_version, *, item_kind="rfi") -> int:
        self._check_kind(kind)
        check_sync_item_kind(item_kind)
        now = self.now()
        with self._tx() as conn:
            # the caller holds the kind's sync lock: an older `running` row of it is dead
            conn.execute(
                "UPDATE sync_runs SET status = 'interrupted', finished_at = %s"
                " WHERE project_id = %s AND status = 'running' AND item_kind = %s"
                "   AND kind IN ('incremental', 'full')", (now, project_id, item_kind))
            return conn.execute(
                "INSERT INTO sync_runs (project_id, platform_project_id, kind, trigger, status,"
                "  started_at, app_version, item_kind)"
                " SELECT %(p)s, (SELECT connector_settings->>'project_id' FROM projects"
                "                WHERE id = %(p)s), %(k)s, %(t)s, 'running', %(now)s, %(v)s,"
                "  %(ik)s RETURNING id",
                {"p": project_id, "k": kind, "t": trigger, "now": now,
                 "v": app_version, "ik": item_kind}).fetchone()[0]

    def finish_sync_run(self, run_id, status, changed, counts, warnings, error,
                        durations_ms) -> None:
        ws, err = clip_sync_run(warnings, error)
        with self._tx() as conn:
            conn.execute(
                "UPDATE sync_runs SET status = %s, finished_at = %s, changed = %s,"
                "  counts = %s, warnings = %s, error = %s, durations_ms = %s WHERE id = %s",
                (status, self.now(), changed, Jsonb(counts or {}), Jsonb(ws), err,
                 Jsonb(durations_ms or {}), run_id))

    def set_sync_run_acc(self, run_id, total, by_template) -> None:
        with self._tx() as conn:
            conn.execute("UPDATE sync_runs SET acc_calls = %s, acc = %s WHERE id = %s",
                         (int(total), Jsonb(dict(by_template or {})), run_id))

    # `stopped` (never judged from started_at: a healthy full sync runs many minutes), against
    # the run's own kind: its state row and the newest run of (project, item kind, kind)
    _SYNC_RUN_SELECT = (
        "SELECT r.id, r.project_id, r.platform_project_id, r.kind, r.trigger, r.status,"
        " r.started_at, r.finished_at, r.changed, r.error, r.acc_calls, r.app_version,"
        " jsonb_array_length(r.warnings),"
        " (r.status = 'running' AND (ss.status IS DISTINCT FROM 'running'"
        "   OR ss.heartbeat_at IS NULL"
        "   OR ss.heartbeat_at < %(now)s - make_interval(secs => %(beat)s)"
        "   OR r.id <> (SELECT max(x.id) FROM sync_runs x"
        "               WHERE x.project_id = r.project_id AND x.item_kind = r.item_kind"
        "               AND x.kind = r.kind)))")
    # the state rows a run is judged against, per document kind (None = every kind)
    _SYNC_RUN_STATE = {
        "rfi": " FROM sync_runs r LEFT JOIN sync_state ss"
               " ON ss.project_id = r.project_id AND ss.kind = r.kind",
        "submittal": " FROM sync_runs r LEFT JOIN submittal_sync_state ss"
                     " ON ss.project_id = r.project_id AND ss.kind = r.kind",
        None: " FROM sync_runs r LEFT JOIN ("
              "SELECT project_id, kind, status, heartbeat_at, 'rfi'::text AS item_kind"
              " FROM sync_state UNION ALL"
              " SELECT project_id, kind, status, heartbeat_at, 'submittal'"
              " FROM submittal_sync_state) ss"
              " ON ss.project_id = r.project_id AND ss.kind = r.kind"
              " AND ss.item_kind = r.item_kind",
    }

    def _run_from(self, item_kind, where: list[str], args: dict) -> str:
        if item_kind is not None:
            check_sync_item_kind(item_kind)
            where.append("r.item_kind = %(ik)s")
            args["ik"] = item_kind
        return self._SYNC_RUN_STATE[item_kind]

    def list_sync_runs(self, project_ids, kind, limit, before_id, *,
                       item_kind="rfi") -> list[dict]:
        where, args = [], {"now": self.now(), "beat": RUNNING_HEARTBEAT_SECONDS,
                           "limit": sync_run_limit(limit)}
        if project_ids is not None:
            where.append("r.project_id = ANY(%(pids)s)")
            args["pids"] = list(project_ids)
        if kind is not None:
            where.append("r.kind = %(kind)s")
            args["kind"] = kind
        if before_id is not None:
            where.append("r.id < %(before)s")
            args["before"] = int(before_id)
        source = self._run_from(item_kind, where, args)
        keys = SYNC_RUN_LIST_KEYS + (("item_kind",) if item_kind is None else ())
        with self._tx() as conn:
            rows = conn.execute(
                self._SYNC_RUN_SELECT + (", r.item_kind" if item_kind is None else "")
                + source + (" WHERE " + " AND ".join(where) if where else "")
                + " ORDER BY r.id DESC LIMIT %(limit)s", args).fetchall()
        return [dict(zip(keys, row)) for row in rows]

    def get_sync_run(self, run_id, *, item_kind="rfi") -> dict | None:
        where, args = ["r.id = %(id)s"], {"now": self.now(), "beat": RUNNING_HEARTBEAT_SECONDS,
                                          "id": int(run_id)}
        source = self._run_from(item_kind, where, args)
        keys = (SYNC_RUN_LIST_KEYS + SYNC_RUN_DETAIL_KEYS
                + (("item_kind",) if item_kind is None else ()))
        with self._tx() as conn:
            row = conn.execute(
                self._SYNC_RUN_SELECT + ", r.counts, r.warnings, r.durations_ms, r.acc"
                + (", r.item_kind" if item_kind is None else "")
                + source + " WHERE " + " AND ".join(where), args).fetchone()
        return None if row is None else dict(zip(keys, row))

    def sync_run_summary(self, project_ids, since, tz=SYNC_TZ_NAME, *,
                         item_kind="rfi") -> list[dict]:
        args = {"since": since, "tz": tz}
        where = "started_at >= %(since)s"
        if project_ids is not None:
            where += " AND project_id = ANY(%(pids)s)"
            args["pids"] = list(project_ids)
        if item_kind is not None:
            check_sync_item_kind(item_kind)
            where += " AND item_kind = %(ik)s"
            args["ik"] = item_kind
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT project_id, (started_at AT TIME ZONE %(tz)s)::date AS day, kind,"
                " item_kind, count(*), count(*) FILTER (WHERE status = 'error'),"
                " sum(changed) FILTER (WHERE kind = 'full'),"
                " percentile_disc(0.95) WITHIN GROUP"
                "   (ORDER BY extract(epoch FROM finished_at - started_at) * 1000)"
                f" FROM sync_runs WHERE {where} GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4",
                args).fetchall()
        return [{"project_id": pid, "day": day, "kind": kind, "item_kind": ik, "runs": int(n),
                 "errors": int(errors), "changed": None if changed is None else int(changed),
                 "p95_ms": None if p95 is None else round(float(p95), 1)}
                for pid, day, kind, ik, n, errors, changed, p95 in rows]

    def prune_sync_runs(self, project_id, now, *, item_kind="rfi") -> int:
        if item_kind is not None:
            check_sync_item_kind(item_kind)
        with self._tx() as conn:
            cur = conn.execute(
                "DELETE FROM sync_runs WHERE project_id = %s AND ("
                " (kind = 'incremental' AND started_at < %s)"
                " OR (kind = 'full' AND started_at < %s))"
                + ("" if item_kind is None else " AND item_kind = %s"),
                (project_id, now - timedelta(days=SYNC_RUN_KEEP_DAYS["incremental"]),
                 now - timedelta(days=SYNC_RUN_KEEP_DAYS["full"]),
                 *(() if item_kind is None else (item_kind,))))
            return cur.rowcount

    # ------------------------------------------------------------ submittals (migration 22)

    def upsert_submittals(self, project_id, rows, *, now) -> dict[str, int]:
        folded: dict[str, SubmittalUpsert] = {}
        for r in rows:
            folded[str(r.id)] = r
        ids = sorted(folded)  # stable lock order
        inserted: set[str] = set()
        updated: set[str] = set()
        for start in range(0, len(ids), BATCH_SIZE):
            batch = ids[start:start + BATCH_SIZE]
            rs = [folded[i] for i in batch]
            data = [submittal_stored_data(r.data) for r in rs]
            with self._tx() as conn:
                done = conn.execute(_SUB_UPSERT, {
                    "pid": project_id, "now": now, "ids": batch,
                    "src": [str(((d.get("source") or {}).get("name")) or "acc") for d in data],
                    "num": [r.number for r in rs], "ns": [r.number_sort for r in rs],
                    "title": [r.title for r in rs], "state": [r.state for r in rs],
                    "rev": [r.revision for r in rs], "spec": [r.spec_section for r in rs],
                    "pkg": [r.package for r in rs], "due": [r.due_date for r in rs],
                    "ros": [r.required_on_site_date for r in rs],
                    "upd": [r.source_updated_at for r in rs],
                    "sc": [bool(r.in_scope) for r in rs], "data": [Jsonb(d) for d in data],
                }).fetchall()
                for sid, is_new in done:
                    (inserted if is_new else updated).add(sid)
                user = self._identity_user(conn, project_id)
                derived = conn.execute(_SUB_DERIVED_UPSERT, {
                    "pid": project_id, "now": now, "user": user, "src": "list", "ids": batch,
                    "parties": [Jsonb(list(r.parties or [])) for r in rs],
                    "g": [r.view_group for r in rs], "tp": [bool(r.took_part) for r in rs],
                    "sb": [_seen_by_param(r.seen_by) for r in rs],
                }).fetchall()
                updated |= {r[0] for r in derived}
                updated |= _write_revisions(conn, project_id, [
                    (r.id, rev) for r in rs for rev in r.revisions], now)
                seen = [r.id for r in rs if r.took_part]
                if seen:
                    conn.execute(_SUB_LAST_SEEN, {"pid": project_id, "now": now, "ids": seen})
        updated -= inserted
        return {"inserted": len(inserted), "updated": len(updated),
                "unchanged": len(ids) - len(inserted) - len(updated)}

    def submittal_revision_marks(self, project_id, ids) -> dict[str, dict[int, dict]]:
        ids = sorted({str(i) for i in ids or ()})
        out: dict[str, dict[int, dict]] = {}
        if not ids:
            return out
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT id, revision, nya_first_seen_at, nya_seen_by, is_current, view_group,"
                " received_at, responded_at"
                " FROM submittal_revisions WHERE project_id = %s AND id = ANY(%s)"
                " ORDER BY id, revision", (project_id, ids)).fetchall()
        for sid, rev, mark, seen_by, cur, group, rec, resp in rows:
            out.setdefault(sid, {})[int(rev)] = {
                "nya_first_seen_at": mark, "nya_seen_by": list(seen_by or []),
                "is_current": bool(cur), "view_group": group,
                "received_at": rec, "responded_at": resp}
        return out

    def submittal_rederive_rows(self, project_id) -> list[tuple[StoredSubmittal, dict]]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_SUB_COLS}, {_SUB_DERIVED_SELECT} FROM {_SUB_FROM_ALL}"
                " WHERE s.project_id = %s AND s.deleted_at IS NULL ORDER BY s.id",
                (project_id,)).fetchall()
        n = len(_SUB_COL_NAMES)
        return [(_submittal(r[:n]), _sub_derived(r[n:])) for r in rows]

    def apply_submittal_derivations(self, project_id, rows, *, now) -> dict[str, int]:
        out = {"marked": 0, "unmarked": 0, "regrouped": 0, "rescoped": 0, "unchanged": 0,
               "revisionsMarked": 0, "revisionsUnmarked": 0}
        folded = {str(r.id): r for r in rows}
        ids = sorted(folded)
        for start in range(0, len(ids), BATCH_SIZE):
            batch = ids[start:start + BATCH_SIZE]
            with self._tx() as conn:
                user = self._identity_user(conn, project_id)
                cur = {r[0]: r[1:] for r in conn.execute(
                    "SELECT s.id, s.in_scope, d.id IS NOT NULL, d.view_group,"
                    " d.nya_first_seen_at, d.nya_seen_source, d.nya_seen_account,"
                    " d.nya_observed_at, d.nya_seen_by, d.received_at, d.responded_at"
                    " FROM submittals s LEFT JOIN submittal_derived d"
                    "  ON d.project_id = s.project_id AND d.id = s.id"
                    " WHERE s.project_id = %s AND s.id = ANY(%s) ORDER BY s.id"
                    " FOR UPDATE OF s", (project_id, batch)).fetchall()}
                for sid in batch:
                    if sid not in cur:
                        continue
                    r = folded[sid]
                    (in_scope, has_row, group, mark, src, account, observed, seen_by,
                     received, responded) = cur[sid]
                    new = plan_submittal_derivation(r, now, user, mark, src, account,
                                                    observed, seen_by)
                    written = False
                    after = (r.view_group, *new, r.received_at, r.responded_at)
                    before = (group, mark, src, account, observed, seen_by or None, received,
                              responded)
                    if not has_row or after != before:
                        conn.execute(_SUB_DERIVE_WRITE, {
                            "pid": project_id, "id": sid, "g": r.view_group, "mark": new[0],
                            "src": new[1], "acct": new[2], "obs": new[3],
                            "sb": _seen_by_param(new[4]), "rec": r.received_at,
                            "resp": r.responded_at})
                        written = True
                    if bool(in_scope) != bool(r.in_scope):
                        conn.execute("UPDATE submittals SET in_scope = %s"
                                     " WHERE project_id = %s AND id = %s",
                                     (bool(r.in_scope), project_id, sid))
                        out["rescoped"] += 1
                        written = True
                    if mark is None and new[0] is not None:
                        out["marked"] += 1
                    elif mark is not None and new[0] is None:
                        out["unmarked"] += 1
                    if group != r.view_group:
                        out["regrouped"] += 1
                    if not written:
                        out["unchanged"] += 1
                marks_sql = ("SELECT id, revision, nya_first_seen_at IS NOT NULL"
                             " FROM submittal_revisions WHERE project_id = %s"
                             " AND id = ANY(%s)")
                before = {(i, int(n)): m for i, n, m in conn.execute(
                    marks_sql, (project_id, batch)).fetchall()}
                if _write_revisions(conn, project_id, [
                        (sid, rev) for sid in batch if sid in cur
                        for rev in folded[sid].revisions], now):
                    after = {(i, int(n)): m for i, n, m in conn.execute(
                        marks_sql, (project_id, batch)).fetchall()}
                    marked, unmarked = submittal_revisions.mark_changes(before, after)
                    out["revisionsMarked"] += marked
                    out["revisionsUnmarked"] += unmarked
        return out

    def set_submittal_detail(self, project_id, sid, *, revisions, parties, received_at,
                             responded_at, took_part, view_group, sig, now,
                             seen_by=None, revision_rows=()) -> bool:
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM submittals WHERE project_id = %s AND id = %s"
                            " FOR UPDATE", (project_id, sid)).fetchone() is None:
                raise KeyError(sid)
            changed = conn.execute(
                "UPDATE submittals SET has_detail = true"
                " WHERE project_id = %s AND id = %s AND NOT has_detail",
                (project_id, sid)).rowcount > 0
            changed |= conn.execute(_SUB_DETAIL_UPSERT, {
                "pid": project_id, "id": sid, "parties": Jsonb(list(parties or [])),
                "revs": Jsonb(list(revisions or [])), "rec": received_at, "resp": responded_at,
                "g": view_group, "tp": bool(took_part), "now": now,
                "user": self._identity_user(conn, project_id),
                "sb": _seen_by_param(seen_by)}).fetchone() is not None
            changed |= bool(_write_revisions(conn, project_id,
                                             [(sid, r) for r in revision_rows], now))
            conn.execute(_SUB_CRAWL_DETAIL, {"pid": project_id, "id": sid, "sig": sig,
                                             "now": now})
            if took_part:
                conn.execute(_SUB_LAST_SEEN, {"pid": project_id, "now": now, "ids": [sid]})
        return changed

    def set_submittal_detail_error(self, project_id, sid, error, *, inaccessible, now,
                                   revision_rows=()) -> None:
        with self._tx() as conn:
            if revision_rows and conn.execute(
                    "SELECT 1 FROM submittals WHERE project_id = %s AND id = %s FOR UPDATE",
                    (project_id, sid)).fetchone() is not None:
                _write_revisions(conn, project_id, [(sid, r) for r in revision_rows], now)
            conn.execute(
                "INSERT INTO submittal_crawl AS c (project_id, id, detail_attempted_at,"
                "  detail_error) VALUES (%(pid)s, %(id)s, %(now)s, %(err)s)"
                " ON CONFLICT (project_id, id) DO UPDATE SET"
                "  detail_attempted_at = excluded.detail_attempted_at,"
                "  detail_error = excluded.detail_error",
                {"pid": project_id, "id": sid, "now": now, "err": str(error)})
            if inaccessible:
                # once: re-marking an already marked item writes no view-input column
                conn.execute(
                    "INSERT INTO submittal_derived AS d (project_id, id, inaccessible_at)"
                    " VALUES (%(pid)s, %(id)s, %(now)s)"
                    " ON CONFLICT (project_id, id) DO UPDATE SET"
                    "  inaccessible_at = excluded.inaccessible_at, view_group = NULL"
                    " WHERE d.inaccessible_at IS NULL",
                    {"pid": project_id, "id": sid, "now": now})

    def submittal_detail_unattempted(self, project_id, *, limit) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT s.id FROM {_SUB_FROM_ALL} WHERE s.project_id = %s"
                f" AND s.deleted_at IS NULL AND NOT {_SUB_HIDDEN}"
                " AND c.detail_attempted_at IS NULL ORDER BY s.id LIMIT %s",
                (project_id, max(0, int(limit)))).fetchall()
        return [r[0] for r in rows]

    def submittal_detail_due(self, project_id, *, limit, open_slice, now) -> list[str]:
        live = (f"s.project_id = %(p)s AND s.deleted_at IS NULL AND NOT {_SUB_HIDDEN}")
        with self._tx() as conn:
            due = [r[0] for r in conn.execute(
                f"SELECT s.id FROM {_SUB_FROM_ALL} WHERE {live}"
                f" AND (c.detail_read_at IS NULL OR c.detail_sig IS DISTINCT FROM {_SUB_SIG})"
                " ORDER BY c.detail_read_at IS NOT NULL, c.detail_attempted_at NULLS FIRST,"
                " s.id LIMIT %(n)s", {"p": project_id, "n": max(0, int(limit))}).fetchall()]
            if open_slice and open_slice > 0:
                due += [r[0] for r in conn.execute(
                    f"SELECT s.id FROM {_SUB_FROM_ALL} WHERE {live}"
                    " AND s.state = ANY(%(open)s) AND NOT (s.id = ANY(%(due)s))"
                    " ORDER BY c.detail_read_at NULLS FIRST, s.id LIMIT %(n)s",
                    {"p": project_id, "open": sorted(SUBMITTAL_OPEN_STATES), "due": due,
                     "n": int(open_slice)}).fetchall()]
        return due

    def submittal_current_sigs(self, project_id) -> dict[str, str]:
        with self._tx() as conn:
            rows = conn.execute(f"SELECT s.id, {_SUB_SIG} FROM submittals s"
                                " WHERE s.project_id = %s AND s.deleted_at IS NULL",
                                (project_id,)).fetchall()
        return dict(rows)

    def set_submittal_files(self, project_id, sid, files, sig, *, error=None, now) -> bool:
        with self._tx() as conn:
            if error is not None:  # earlier files and signature kept; the attempt stamped
                conn.execute(
                    "INSERT INTO submittal_crawl AS c (project_id, id, files_error,"
                    "  files_attempted_at) VALUES (%s, %s, %s, %s)"
                    " ON CONFLICT (project_id, id) DO UPDATE SET"
                    " files_error = excluded.files_error,"
                    " files_attempted_at = excluded.files_attempted_at",
                    (project_id, sid, str(error), now))
                return False
            changed = conn.execute(
                "INSERT INTO submittal_derived AS d (project_id, id, files)"
                " VALUES (%s, %s, %s) ON CONFLICT (project_id, id) DO UPDATE SET"
                " files = excluded.files WHERE d.files IS DISTINCT FROM excluded.files"
                " RETURNING 1", (project_id, sid, Jsonb(list(files or [])))
            ).fetchone() is not None
            conn.execute(
                "INSERT INTO submittal_crawl AS c (project_id, id, files_sig, files_read_at,"
                "  files_error, files_attempted_at) VALUES (%s, %s, %s, %s, NULL, %s)"
                " ON CONFLICT (project_id, id) DO UPDATE SET files_sig = excluded.files_sig,"
                " files_read_at = excluded.files_read_at, files_error = NULL,"
                " files_attempted_at = excluded.files_attempted_at",
                (project_id, sid, sig, now, now))
        return changed

    def submittal_files_due(self, project_id, *, limit) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT s.id FROM {_SUB_FROM_ALL} WHERE s.project_id = %(p)s"
                f" AND s.deleted_at IS NULL AND NOT {_SUB_HIDDEN}"
                " AND (c.files_read_at IS NULL OR c.files_error IS NOT NULL"
                f"  OR c.files_sig IS NULL OR NOT (c.files_sig = {_SUB_FILES_BASE}"
                f"  OR left(c.files_sig, length({_SUB_FILES_BASE}) + 1)"
                f"     = {_SUB_FILES_BASE} || '|'))"
                # never tried first, then the oldest attempt (a listing that keeps failing
                # rotates behind the rest instead of taking the whole cap every run)
                " ORDER BY c.files_attempted_at NULLS FIRST, c.files_read_at IS NOT NULL,"
                " c.files_read_at, s.id LIMIT %(n)s",
                {"p": project_id, "n": max(0, int(limit))}).fetchall()
        return [r[0] for r in rows]

    def submittal_live_ids(self, project_id) -> set[str]:
        with self._tx() as conn:
            rows = conn.execute("SELECT id FROM submittals WHERE project_id = %s"
                                " AND deleted_at IS NULL", (project_id,)).fetchall()
        return {r[0] for r in rows}

    def mark_submittals_deleted(self, project_id, ids, *, now) -> int:
        ids = sorted({str(i) for i in ids})
        written = 0
        for start in range(0, len(ids), BATCH_SIZE):
            with self._tx() as conn:
                written += conn.execute(
                    "UPDATE submittals SET deleted_at = %s WHERE project_id = %s"
                    " AND id = ANY(%s) AND deleted_at IS NULL",
                    (now, project_id, ids[start:start + BATCH_SIZE])).rowcount
        return written

    def get_submittal(self, project_id, sid) -> StoredSubmittal | None:
        with self._tx() as conn:
            row = conn.execute(f"SELECT {_SUB_COLS} FROM {_SUB_FROM}"
                               " WHERE s.project_id = %s AND s.id = %s",
                               (project_id, sid)).fetchone()
        return _submittal(row) if row else None

    def get_submittal_derived(self, project_id, sid) -> dict | None:
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_SUB_DERIVED_SELECT}, d.id IS NOT NULL OR c.id IS NOT NULL"
                " FROM (SELECT %(p)s::text AS project_id, %(id)s::text AS id) k"
                " LEFT JOIN submittal_derived d ON d.project_id = k.project_id AND d.id = k.id"
                " LEFT JOIN submittal_crawl c ON c.project_id = k.project_id AND c.id = k.id",
                {"p": project_id, "id": sid}).fetchone()
        return _sub_derived(row[:-1]) if row[-1] else None

    def find_submittals_by_number(self, project_id, text, *, limit=FIND_LIMIT):
        q = (text or "").strip().lower()
        if not q:
            return []
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_SUB_COLS}, {_SUB_EARLIER_MARKED} FROM {_SUB_FROM}"
                " WHERE s.project_id = %(p)s"
                f" AND s.deleted_at IS NULL AND s.number IS NOT NULL AND NOT {_SUB_HIDDEN}"
                " AND (lower(s.number) LIKE %(pref)s ESCAPE '!'"
                "  OR strpos(lower(COALESCE(s.title, '')), %(q)s) > 0)"
                " ORDER BY lower(s.number) = %(q)s DESC,"
                "  lower(s.number) LIKE %(pref)s ESCAPE '!' DESC,"
                "  s.number COLLATE \"C\", s.id COLLATE \"C\" LIMIT %(n)s",
                {"p": project_id, "q": q, "pref": _like_prefix(q),
                 "n": max(FIND_CANDIDATES, 5 * int(limit))}).fetchall()
        return rank_submittal_matches([_submittal(r[:-1]) for r in rows], q, limit,
                                      keep={r[0] for r in rows if r[-1]})

    def submittal_numbers(self, project_id, ids) -> dict[str, str | None]:
        return {k: n for k, (n, _) in self.submittal_heads(project_id, ids).items()}

    def submittal_heads(self, project_id, ids) -> dict[str, tuple[str | None, str | None]]:
        # keys: row keys or bare ids, each answered by its submittal id (a malformed key is
        # left out); returned under the key given
        by_sid: dict[str, list[str]] = {}
        for key in dict.fromkeys(ids):
            try:
                sid, _ = submittal_revisions.parse_row_key(key)
            except ValueError:
                continue
            by_sid.setdefault(sid, []).append(key)
        if not by_sid:
            return {}
        with self._tx() as conn:
            rows = conn.execute("SELECT id, number, title FROM submittals"
                                " WHERE project_id = %s AND id = ANY(%s)",
                                (project_id, list(by_sid))).fetchall()
        got = {i: (n or None, t or None) for i, n, t in rows}
        return {key: got[sid] for sid, keys in by_sid.items() if sid in got for key in keys}

    def set_submittal_scope(self, project_id, in_scope_ids, *, scope_hash) -> int:
        ids = sorted({str(i) for i in in_scope_ids})
        with self._tx() as conn:
            n = conn.execute(
                "UPDATE submittals SET in_scope = (id = ANY(%(ids)s))"
                " WHERE project_id = %(p)s AND in_scope IS DISTINCT FROM (id = ANY(%(ids)s))",
                {"p": project_id, "ids": ids}).rowcount
            self._set_kind_state(conn, project_id, "submittal", {"scope_hash": scope_hash})
        return n

    def get_submittal_lookups(self, project_id) -> dict[str, dict]:
        with self._tx() as conn:
            rows = conn.execute("SELECT list, data FROM submittal_lookups"
                                " WHERE project_id = %s ORDER BY list", (project_id,)).fetchall()
        return dict(rows)

    def set_party_names(self, project_id, kind, names, source) -> int:
        check_party_names(kind, source)
        name = f"{kind}_names"
        with self._tx() as conn:
            row = conn.execute("SELECT data FROM submittal_lookups"
                               " WHERE project_id = %s AND list = %s FOR UPDATE",
                               (project_id, name)).fetchone()
            data, n = plan_party_names(row[0] if row else {}, names, source)
            if not n:
                return 0
            conn.execute(
                "INSERT INTO submittal_lookups AS l (project_id, list, data, read_at)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT (project_id, list) DO UPDATE SET"
                " data = excluded.data", (project_id, name, Jsonb(data), self.now()))
        return n

    def set_submittal_lookups(self, project_id, lists, *, now) -> bool:
        check_lookup_lists(lists)
        changed = False
        with self._tx() as conn:
            for name in sorted(lists):
                if name in ("company_names", "role_names"):
                    row = conn.execute("SELECT data FROM submittal_lookups"
                                       " WHERE project_id = %s AND list = %s FOR UPDATE",
                                       (project_id, name)).fetchone()
                    lists = {**lists, name: keep_history_names(row[0] if row else None,
                                                               lists[name])}
                changed |= conn.execute(
                    "INSERT INTO submittal_lookups AS l (project_id, list, data, read_at)"
                    " VALUES (%s, %s, %s, %s) ON CONFLICT (project_id, list) DO UPDATE SET"
                    " data = excluded.data, read_at = excluded.read_at"
                    " WHERE l.data IS DISTINCT FROM excluded.data RETURNING 1",
                    (project_id, name, Jsonb(lists[name] or {}), now)).fetchone() is not None
        return changed

    def get_kind_state(self, project_id, kind) -> dict:
        check_state_kind(kind)
        with self._tx() as conn:
            row = conn.execute(f"SELECT {', '.join(KIND_STATE_COLS)} FROM item_kind_state"
                               " WHERE project_id = %s AND item_kind = %s",
                               (project_id, kind)).fetchone()
        if row is None:
            return {c: (0 if c == "scope_version" else None) for c in KIND_STATE_COLS}
        return dict(zip(KIND_STATE_COLS, row))

    def set_kind_state(self, project_id, kind, **fields) -> bool:
        check_state_kind(kind)
        fields = check_kind_state_fields(fields)
        if not fields:
            return False
        with self._tx() as conn:
            return self._set_kind_state(conn, project_id, kind, fields)

    def _set_kind_state(self, conn, project_id, kind, fields: dict, by: str = "system") -> bool:
        cols = sorted(fields)  # whitelisted names (KIND_STATE_FIELDS / scope columns)
        vals = [Jsonb(fields[c]) if c in ("account_parties", "scope") and fields[c] is not None
                else fields[c] for c in cols]
        sql = (f"INSERT INTO item_kind_state AS k (project_id, item_kind, {', '.join(cols)},"
               " updated_at, updated_by)"
               f" VALUES (%s, %s, {', '.join(['%s'] * len(cols))}, %s, %s)"
               " ON CONFLICT (project_id, item_kind) DO UPDATE SET "
               + ", ".join(f"{c} = excluded.{c}" for c in cols)
               + ", updated_at = excluded.updated_at, updated_by = excluded.updated_by"
               f" WHERE ROW({', '.join(f'k.{c}' for c in cols)})"
               f" IS DISTINCT FROM ROW({', '.join(f'excluded.{c}' for c in cols)}) RETURNING 1")
        return conn.execute(sql, (project_id, kind, *vals, self.now(), by)
                            ).fetchone() is not None

    def set_item_kinds(self, project_id, kinds, by, *, expect=None) -> dict:
        after = checked_item_kinds(kinds)
        with self._tx() as conn:
            row = conn.execute("SELECT item_kinds FROM projects WHERE id = %s FOR UPDATE",
                               (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            if expect is not None and stored_kinds(row[0]) != list(expect):
                raise KindsChanged()
            before = list(row[0] or [item_kinds.RFI])
            if before == after:
                row = conn.execute(f"SELECT {_PROJECT_COLS} FROM projects WHERE id = %s",
                                   (project_id,)).fetchone()
                return _project(row)
            row = conn.execute(
                "UPDATE projects SET item_kinds = %s, updated_at = %s, updated_by = %s"
                f" WHERE id = %s RETURNING {_PROJECT_COLS}",
                (Jsonb(after), self.now(), by, project_id)).fetchone()
            self._audit(conn, project_id, by, "item_kinds_set", {"before": before, "after": after})
        return _project(row)

    # ------------------------------------------------------------ visits

    def get_last_seen(self, project_id, user_oid, view) -> datetime | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT last_seen_at FROM user_visits"
                " WHERE project_id = %s AND user_oid = %s AND view = %s",
                (project_id, user_oid, view)).fetchone()
        return row[0] if row else None

    def set_last_seen(self, project_id, user_oid, view, cutoff):
        # Lock-then-insert-or-update, not one CTE: `SELECT ... FOR UPDATE` locks nothing when
        # the row does not exist, so two concurrent first marks would both report None and the
        # loser's Undo would delete the winner's mark.
        key = {"p": project_id, "u": user_oid, "v": view, "c": cutoff}
        locked = ("SELECT last_seen_at FROM user_visits"
                  " WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s FOR UPDATE")
        with self._tx() as conn:
            row = conn.execute(locked, key).fetchone()
            # A concurrent first mark can win our INSERT and then be undone (deleted) before
            # we read it back: insert again. Each round needs another mark + Undo pair in
            # between, so a few rounds always settle.
            for _ in range(5):
                if row is not None:
                    break
                made = conn.execute(
                    "INSERT INTO user_visits (project_id, user_oid, view, last_seen_at)"
                    " VALUES (%(p)s, %(u)s, %(v)s, %(c)s)"
                    " ON CONFLICT (project_id, user_oid, view) DO NOTHING"
                    " RETURNING last_seen_at", key).fetchone()
                if made is not None:
                    return None, made[0]
                # a concurrent first mark won (ON CONFLICT waited for its commit): its value
                row = conn.execute(locked, key).fetchone()
            if row is None:
                raise RuntimeError("visit mark kept vanishing under concurrent marks")
            stored = conn.execute(
                "UPDATE user_visits SET last_seen_at = GREATEST(last_seen_at, %(c)s)"
                " WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s"
                " RETURNING last_seen_at", key).fetchone()[0]
        return row[0], stored

    def undo_last_seen(self, project_id, user_oid, view, *, cutoff, previous) -> bool:
        key = {"p": project_id, "u": user_oid, "v": view, "c": cutoff, "prev": previous}
        with self._tx() as conn:
            if previous is None:
                cur = conn.execute(
                    "DELETE FROM user_visits WHERE project_id = %(p)s AND user_oid = %(u)s"
                    " AND view = %(v)s AND last_seen_at = %(c)s", key)
            elif previous >= cutoff:
                return False
            else:
                cur = conn.execute(
                    "UPDATE user_visits SET last_seen_at = %(prev)s"
                    " WHERE project_id = %(p)s AND user_oid = %(u)s AND view = %(v)s"
                    " AND last_seen_at = %(c)s", key)
            return cur.rowcount == 1

    def copy_visits(self, project_id, mapping) -> int:
        n = 0
        with self._tx() as conn:
            for old, new in mapping.items():
                if old == new:
                    continue
                # rowcount = rows inserted plus rows advanced (the WHERE skips later ones)
                n += conn.execute(
                    "INSERT INTO user_visits (project_id, user_oid, view, last_seen_at)"
                    " SELECT project_id, user_oid, %s, last_seen_at FROM user_visits"
                    " WHERE project_id = %s AND view = %s"
                    " ON CONFLICT (project_id, user_oid, view) DO UPDATE"
                    " SET last_seen_at = excluded.last_seen_at"
                    " WHERE user_visits.last_seen_at < excluded.last_seen_at",
                    (new, project_id, old)).rowcount
        return n

    # ------------------------------------------------------------ locks

    @contextmanager
    def try_sync_lock(self, project_id, *, timeout: float | None = None, kind: str = "rfi",
                      share=None):
        try:
            lock_class = _SYNC_LOCK_CLASSES[kind]
        except (KeyError, TypeError):
            raise ValueError(f"unknown item kind: {kind!r}") from None
        key = _lock_key(project_id)
        if share is not None:  # another kind's lock on the held lock's own connection
            conn = share._conn
            (got,) = conn.execute("SELECT pg_try_advisory_lock(%s, %s)",
                                  (lock_class, key)).fetchone()
            if not got:
                yield None
                return
            try:
                yield PgSyncLock(conn)
            finally:
                try:
                    conn.execute("SELECT pg_advisory_unlock(%s, %s)", (lock_class, key))
                except Exception:
                    conn.close()  # the outer lock's release returns it to the pool
            return
        if timeout is None:
            conn = self._pool.getconn()  # dedicated to this lock until released
        else:
            try:
                conn = self._pool.getconn(timeout=timeout)
            except PoolTimeout:  # pool exhausted: "cannot start now", never a long stall
                yield None
                return
        try:
            db.mark_session_lock(conn)  # the pool reset unlocks it before any reuse
            conn.autocommit = True  # session lock, no idle-in-transaction while held
            (got,) = conn.execute("SELECT pg_try_advisory_lock(%s, %s)",
                                  (lock_class, key)).fetchone()
        except BaseException:
            self._release_conn(conn)
            raise
        if not got:
            self._release_conn(conn)
            yield None
            return
        try:
            yield PgSyncLock(conn)
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(%s, %s)", (lock_class, key))
            except Exception:
                conn.close()  # closing the session releases the lock server-side
            self._release_conn(conn)

    def _release_conn(self, conn) -> None:
        if not conn.closed:
            try:
                conn.autocommit = False
            except psycopg.Error:
                conn.close()
        self._pool.putconn(conn)


def open_store(settings) -> tuple[PostgresStore, ConnectionPool]:
    """(store, pool) for a CLI: a small migrated pool and tokens sealed with the settings' keys.
    The caller closes the pool."""
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
        return PostgresStore(pool, box=SecretBox.from_settings(settings)), pool
    except BaseException:
        pool.close()
        raise


def open_from_env() -> tuple[PostgresStore, ConnectionPool]:
    """`open_store` with settings from the environment / `.env` (prod refuses without keys)."""
    from backend.settings import Settings

    return open_store(Settings.from_env(require_entra=False))
