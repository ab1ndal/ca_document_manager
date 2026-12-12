"""Background sync of ACC RFIs into the store.

`run_sync(acc, store, project_id, mode)` runs one sync under the project's sync lock:

- **incremental**: page the `updatedAt` window (watermark - 15 min) with count verification
  and, concurrently, reconcile the candidate set (open + assigned to the connected ACC user),
  detail-fetching candidates that dropped out (404 = deleted). Then fetch details for open
  window rows whose stored detail is missing or older than the search row's `updatedAt`, plus
  open rows still missing a detail. The watermark advances only when the window verified.
  ACC changes some fields (assignedTo, coReviewers, responses, draftResponses) without moving
  `updatedAt`, so background incrementals also re-read every non-terminal RFI (every known
  non-terminal status + unknown stored codes; one search pass, concurrent) and the details of a
  rotating slice of `OPEN_DETAIL_SLICE` open RFIs (detail-only fields such as draftResponses).
  Non-terminal rows any non-window search finds changed (ids compared order-insensitively,
  volatile keys ignored) are upserted (in scope / candidate / mark / group re-evaluated), get a
  detail call and have their history marked stale in the store (`mark_history_stale`), so the
  activity crawl (and, only when responses or attachmentsCount changed, the attachment crawl)
  re-reads them first and retries until read (at most
  `OPEN_CHANGED_MAX` per run; counts `open_refreshed` / `open_changed` / `open_details` /
  `history_stale`).
- **full**: page every RFI (`createdAt ASC`) with count verification, confirm missing ids by
  detail call (404 = deleted; quarantined when too many are missing), fetch details for every
  open row, and set both watermarks. Rows equal to what is stored (volatile keys such as the
  daily-moving `hash` and member order ignored) are not rewritten; open rows with a stored
  detail are decided by their detail re-read. Any detail read that finds a stored detail
  changed under the same `updatedAt` marks its history stale (attachments when ATTACHMENT_KEYS
  changed).

Every batch first heartbeats and checks fencing: the lock connection must be alive and the ACC
connection generation (`acc.credentials_version()`) unchanged. Credentials are never modified.
The RFI type map is re-read by every full sync, otherwise at most once per `TYPES_MAX_AGE` (6 h,
config `"rfi_types_at"`); always when missing.
The result's `changed` = rows whose stored data changed (search + detail upserts) + deletions.
Custom fields/options seen (`backend.discovery`) are recorded once at the end of a run (a full
sync rescans every stored RFI); a failure there is one warning `field list not updated`.

Project scope and NYA involvement (`backend.conditions.project`): every upsert materialises
`in_scope` with the compiled scope (an unusable scope -> the fallback rule, open + assigned to
the identity user, + warning) and the NYA mark / view group with the received rule on current
data (`involved=`; an unusable rule -> the stores' fallback rule, assigned to the identity user,
+ warning). A project row still on a retired mode (`legacy` / `shadow`) syncs the same way
(`effective_mode` logs it at ERROR). ACC searches stay
narrow whatever the scope (R4): the reconcile is always open + assigned to the identity user.
Every background run (never the on-open refresh, which reads only the window, the reconcile
and changed rows) also re-reads up to `DETAIL_DUE_MAX` details from the store's queue
(`detail_due`: status crossed terminal / non-terminal, then NYA-marked closed rows never read;
count `detail_due`); with a usable scope they also read non-terminal in-scope rows missing a
detail.
The open refresh sends only status codes ACC's search accepts (`REFRESH_STATUSES`); codes ACC
refuses with 400 ENUM_MISMATCH are dropped and the pass retried once. Rows with
NYA now lead the activity crawl, then in-scope rows (usable scope). The crawl stores
"received by NYA" v2 beside the v1 time; at the end the rule pipeline runs
(`cproject.apply_rules`: received re-derivation, NYA marks / groups on a received-rule change,
re-scope on a scope change; a failure is one warning).

CLI: `python -m backend.sync --project <id> --mode incremental|full [--every SECONDS]`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

from backend import history_names, item_kinds, obs, rounds_pass
from backend.acc import stats as acc_stats
from backend.version import APP_VERSION
from backend.activity import activity_signature, harvest_people, received_at
from backend.catalog import load_catalog
from backend.conditions import history as chistory
from backend.conditions import project as cproject
from backend.conditions.model import CompileError
from backend.discovery import ITEM_KIND, Discovery, rescan
from backend.history import comments_signature, has_no_comments, json_safe, trim_activity_checked
from backend.errors import AccAuthExpired, AccError
from backend.attachments import file_entries
from backend.lookups import (crawl_signature, item_names,
                             location_paths, people_from_items)
from backend.rfi_columns import extract_columns, parse_ts
from backend.store import (IGNORED_STATUSES, NON_TERMINAL_STATUSES, OPEN_STATUSES, STALE_SIGNATURE, SYNC_KINDS,
                           AccLike, Store, SyncLock, error_text, is_candidate, is_syncable, is_terminal,
                           normalize_platform_project_id)

logger = logging.getLogger(__name__)

UTC = timezone.utc
PAGE_LIMIT = 200
WINDOW_OVERLAP = timedelta(minutes=15)
OPEN_END = "9999-12-31T23:59:59Z"
DETAIL_WORKERS = 8
DETAIL_CHUNK = 40  # detail fetches between two fencing checks / heartbeats
# Background incremental runs re-read this many open RFI details (rotating, cursor in config
# OPEN_DETAIL_CURSOR): detail-only fields (draftResponses; search covers the rest) change
# without moving updatedAt. Kept small: each is one ACC call per background run.
OPEN_DETAIL_SLICE = 15
OPEN_DETAIL_CURSOR = "open_detail_cursor"
# Open RFIs changed without a new updatedAt that get a detail call + history re-read per run.
OPEN_CHANGED_MAX = 100
# A stored detail whose search row differs although the detail itself is unchanged (live: open
# RFIs with draft responses, whose search `responses` never equals the detail's): per (project,
# RFI) the fingerprints (search row, stored data) of a pair a detail re-read proved to be the same
# RFI. The open refresh then leaves the row alone while both stay equal, instead of rewriting it
# and re-reading its detail, history and folder every run. Process memory only: after a restart
# each such RFI costs one detail read again. Cleared when it grows past the cap.
_SAME_SHAPE: dict[tuple[str, str], tuple[str, str]] = {}
_SAME_SHAPE_MU = threading.Lock()
SAME_SHAPE_MAX = 5000  # was 20000 (memory, 2026-12-08)


def _fingerprint(value) -> str:
    return hashlib.sha1(json.dumps(_norm(value), sort_keys=True, default=str)
                        .encode("utf-8")).hexdigest()


def reset_same_shape() -> None:
    """Forget every proven search/detail pair (tests)."""
    with _SAME_SHAPE_MU:
        _SAME_SHAPE.clear()


# Details re-read per run from the store's detail queue (`detail_due`: rows whose status
# crossed terminal / non-terminal, then NYA-marked closed rows never read in detail).
DETAIL_DUE_MAX = 60
# Status codes ACC's search filter refuses (400 ENUM_MISMATCH path filter.status; live:
# answeredRev2). Rows with them are still covered by the updatedAt window.
SEARCH_UNSUPPORTED_STATUSES = frozenset({"answeredRev2"})
# The open refresh's status filter: the known non-terminal codes ACC's search accepts.
REFRESH_STATUSES = tuple(s for s in NON_TERMINAL_STATUSES
                         if s not in SEARCH_UNSUPPORTED_STATUSES)
# Codes ACC's search refused at runtime (parsed from a 400 ENUM_MISMATCH): never sent again
# by this process.
_SEARCH_REJECTED: set[str] = set()
_SEARCH_REJECTED_MU = threading.Lock()
# Keys that change without the RFI changing (or differ per user): never a content change.
VOLATILE_KEYS = frozenset({"permittedActions", "isEditable", "hash", "syncVersion",
                           "bridgeSyncOutdated"})
# Keys of a silent change (same updatedAt) that can change the attachment folder's contents
# (`lookups.crawl_signature`: count + responses; updatedAt did not move): only a change of
# one of these marks the attachment crawl stale. Others (assignedTo, coReviewers...) re-read
# the activity log only: a folder re-read is a few ACC calls per RFI for nothing.
ATTACHMENT_KEYS = ("responses", "attachmentsCount")
# Keys ACC's default search shows differently from the detail of an unchanged RFI (live:
# `responses` of RFIs with draft responses). A search row differing from an unchanged
# detail only in these is the same RFI; any other differing key is a real change seen first
# by the search, whose history (and attachments, ATTACHMENT_KEYS) is marked stale.
SEARCH_SHAPE_KEYS = frozenset({"responses"})
# Keys whose change alone does not mark a detail-read silent change's history stale: new
# comments are re-read by their own signature (`comments_signature`), not the activity log.
HISTORY_NEUTRAL_KEYS = frozenset({"commentsCount"})
QUARANTINE_MIN = 20
QUARANTINE_FRACTION = 0.02
MAX_ERROR_LEN = 500
DEFAULT_MAX_ATTEMPTS = 3  # search passes per paged read (count verification retries)
MAX_IDS_IN_WARNING = 50
# Incremental runs re-read the RFI type map at most this often (full syncs always do): types
# rarely change; 6 h keeps a new type's RFIs placed the same working day.
TYPES_MAX_AGE = timedelta(hours=6)
FULL_SYNC_REQUIRED = "full_sync_required"
PLATFORM_PICK_CHANGED = "platform_project_changed"
PROJECT_DELETED = "project_deleted"  # the project was deleted while the run was going
# received-by (v2) re-derivations per sync end: background syncs / the on-open refresh
REDERIVE_LIMIT = 2000
ON_OPEN_REDERIVE_LIMIT = 200
# run_sync(expect_platform=NO_PICK_CHECK): no under-lock re-check. Tests only - every
# production caller passes the platform project its client was built for (no default).
NO_PICK_CHECK = object()

# Attachment-folder crawl (people lookup). Capped per run so a sync never takes much longer;
# the rest is picked up by the next run (newest RFIs first). The incremental cap is small
# because the on-open refresh waits for it.
FULL_CRAWL_MAX_FOLDERS = 600
FULL_CRAWL_BUDGET_SECONDS = 300.0
INCREMENTAL_CRAWL_MAX_FOLDERS = 24
INCREMENTAL_CRAWL_BUDGET_SECONDS = 5.0
CRAWL_CHUNK = 16  # folders between two fencing checks / budget checks

# Activity-log crawl (people names + companies, "received by NYA" time): same pattern as the
# attachment crawl; signature = updatedAt; NYA candidates first, then newest first.
FULL_ACTIVITY_MAX_RFIS = 600
FULL_ACTIVITY_BUDGET_SECONDS = 300.0
INCREMENTAL_ACTIVITY_MAX_RFIS = 24
INCREMENTAL_ACTIVITY_BUDGET_SECONDS = 4.0
# Unread stored RFIs ACC's search did not return (never draft/void ones: ignored), read by id per
# full sync / history backfill: at most this many (readable first, then those ACC refused
# as not visible).
HISTORY_BY_ID_MAX = 100
# RFIs marked history-inaccessible (ACC: no view permission, maybe transient) that each
# scheduled incremental run re-reads by id, oldest attempt first (never the on-open refresh:
# no extra ACC calls there; full syncs retry them via `unread_rows_by_id`): an unchanged RFI
# outside the window is otherwise only retried by the next full sync (hidden until then).
INCREMENTAL_INACCESSIBLE_RETRY_MAX = 6
# ... but each such RFI at most once per this interval (its last history attempt, table
# `history_attempts`, stamped when a read starts): private RFIs mostly stay private, so
# retrying the same ones every run only spends ACC calls. Full syncs (once a day) and the
# history backfill retry them whatever the age.
INCREMENTAL_INACCESSIBLE_RETRY_EVERY = timedelta(hours=6)
# ACC's 403 body title for an RFI the connected account can't see: history inaccessible, not a
# retryable failure (`Store.set_history_inaccessible`; cleared by a later successful read).
NO_VIEW_PERMISSION = "no view permission on rfi"
# Comments: stop asking for the rest of a run after this many refusals in a row.
COMMENTS_BREAKER_STRIKES = 5

# Search without `fields` omits customAttributes (live-verified); an explicit `fields` list
# returns them (and openedAt) but rejects responses/virtualFolderUrn/permittedActions.
ATTRIBUTE_FIELDS = ["id", "customAttributes", "openedAt"]


class Fenced(Exception):
    """The sync lock was lost or the ACC connection changed under a running sync."""


class ProjectGone(Fenced):
    """The project was deleted under a running sync: the run stops at its next batch and
    ends `skipped` (error `project_deleted`)."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def closed_range(start: datetime) -> str:
    """ACC date filter: closed range from `start` (floored to whole seconds) to the far future."""
    return f"{start.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}..{OPEN_END}"


# The detail call adds permission flags for the connected user ("isEditable" on each response,
# "permittedActions"); search results omit them. Storing them would make every search/detail
# pair look like a change (needless writes, false "changed" on refresh). They are not RFI data.
PER_USER_KEYS = frozenset({"isEditable", "permittedActions"})


def strip_per_user(value):
    if isinstance(value, list):
        return [strip_per_user(v) for v in value]
    if isinstance(value, dict):
        return {k: strip_per_user(v) for k, v in value.items() if k not in PER_USER_KEYS}
    return value


def _is_open(row: dict) -> bool:
    return row.get("status") in OPEN_STATUSES


def _norm(value):
    """A value for change comparison: volatile keys dropped, lists of objects with ids in id
    order (ACC lists the same members in varying order)."""
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items() if k not in VOLATILE_KEYS}
    if isinstance(value, list):
        items = [_norm(v) for v in value]
        if items and all(isinstance(v, dict) and "id" in v for v in items):
            items.sort(key=lambda v: (str(v["id"]), json.dumps(v, sort_keys=True, default=str)))
        return items
    return value


def _ids_text(ids) -> str:
    ids = sorted(ids)
    more = f" (+{len(ids) - MAX_IDS_IN_WARNING} more)" if len(ids) > MAX_IDS_IN_WARNING else ""
    return ", ".join(ids[:MAX_IDS_IN_WARNING]) + more


def enum_rejected(body: str, sent) -> set[str]:
    """The codes of `sent` an ACC 400 `ENUM_MISMATCH` body names in its `params` (JSON body:
    any nested ENUM_MISMATCH entry; else the text after `params`). Empty when the body is
    another error or names nothing that was sent."""
    body = body or ""
    if "ENUM_MISMATCH" not in body:
        return set()
    found: set[str] = set()

    def strings(v):
        if isinstance(v, str):
            found.add(v)
        elif isinstance(v, list):
            for x in v:
                strings(x)

    def walk(node):
        if isinstance(node, dict):
            if "ENUM_MISMATCH" in str(node.get("code") or ""):
                strings(node.get("params"))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    try:
        walk(json.loads(body))
    except ValueError:
        pass
    if not found:
        for group in re.findall(r"params\W*\[([^\]]*)\]", body):
            found |= set(re.findall(r"[A-Za-z0-9_]+", group))
    return found & {s for s in sent if isinstance(s, str)}


def _result(status: str, mode: str, counts=None, warnings=None, durations=None,
            error: str | None = None, run_id: int | None = None) -> dict:
    counts = dict(counts or {})
    return {"status": status, "mode": mode, "counts": counts,
            "warnings": list(warnings or []), "durations_ms": dict(durations or {}),
            "error": error, "changed": int(counts.get("changed", 0)), "runId": run_id}


def _safe_history(what: str, fn, *args):
    """A sync run history write (`sync_runs`): never fails or slows the sync; None on error."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - history is best effort, the sync result stands
        logger.warning("sync run history: %s failed: %s", what, error_text(e, limit=200))
        return None


def record_run_extras(store: Store, project_id: str, result: dict, acc_calls: dict[str, int],
                      now: Callable[[], datetime]) -> None:
    """After a run (server and CLI alike): its ACC calls onto the run row, and a successful
    full run prunes the project's old run rows (once a day)."""
    run_id = (result or {}).get("runId")
    if run_id is None:
        return
    _safe_history("acc calls", store.set_sync_run_acc, run_id, sum(acc_calls.values()),
                  acc_calls)
    if result.get("mode") == "full" and result.get("status") in ("ok", "warning"):
        _safe_history("prune", store.prune_sync_runs, project_id, now())


class _Run:
    """State of one locked sync run."""

    def __init__(self, acc: AccLike, store: Store, project_id: str, kind: str, lock: SyncLock,
                 max_attempts: int, executor: ThreadPoolExecutor,
                 now: Callable[[], datetime] = _utcnow, rederive_limit: int = REDERIVE_LIMIT,
                 background: bool = True):
        self.acc = acc
        self.store = store
        self.pid = project_id
        self.kind = kind
        self.lock = lock
        self.max_attempts = max_attempts
        self.executor = executor
        self.now = now
        self.gen: int | None = None
        self.counts: dict[str, int] = {"searched": 0, "upserted": 0, "details": 0,
                                       "detail_changed": 0, "detail_failed": 0, "deleted": 0}
        self.warnings: list[str] = []
        self.durations: dict[str, int] = {}
        self._mu = threading.Lock()  # counts / durations / pre are shared by the search threads
        self._page_mu = threading.Lock()  # one page compared + upserted at a time (page_all)
        # (has_detail, acc_updated_at) per open RFI as stored BEFORE this run upserted it
        self.pre: dict[str, tuple[bool, datetime | None]] = {}
        self.rows_seen: dict[str, dict] = {}  # search rows of this run (lookups step input)
        # open rows whose stored content a non-window search changed (same updatedAt):
        # detail + activity re-read. `_checked`: ids already compared by this run.
        self.silent_changes: dict[str, dict] = {}
        # ... of which a key the attachment crawl signature reads changed (ATTACHMENT_KEYS):
        # only these get their attachment crawl marked stale too
        self.silent_attachment_changes: set[str] = set()
        # ... of which the stored row has a detail: not rewritten with the search row; the
        # detail re-read decides (`settle_silent_changes`). rid -> (stored data, search row)
        self.silent_deferred: dict[str, tuple[dict, dict]] = {}
        self.detail_ok: set[str] = set()  # ids whose detail this run read and stored
        # ... of which the detail differed from the stored data (before the write)
        self.detail_moved: set[str] = set()
        self._checked: set[str] = set()
        # stored acc_updated_at before this run's first search upsert of the row (None = new)
        self.pre_updated: dict[str, datetime | None] = {}
        # ... of which the first comparison left the row alone: a later pass of this run
        # (reconcile and open refresh both list NYA's open RFIs) keeps that decision
        self._suppressed: set[str] = set()
        # ids marked stale by this run (mark_stale) -> with attachments, so a second path does
        # not mark them again
        self._staled: dict[str, bool] = {}
        # background run (not the on-open refresh): open refresh + rotating detail slice
        self.background = background
        self.open_seen: set[str] = set()  # open RFIs listed by this run's open refresh
        self.discovery = Discovery()  # custom fields/options seen by this run (recorded once)
        # custom field/option names read from activity logs (recorded once, after the fields)
        self.history_fields: history_names.FieldNames = {}
        self.history_options: history_names.OptionNames = {}
        # company / role names seen in the activity logs read (`history_names.party_names`)
        self.history_parties: history_names.PartyNames = {}
        self._comments_strikes = 0  # consecutive refused comment reads (breaker)
        self._comments_off = False
        self.inaccessible: set[str] = set()  # RFIs ACC refused as not visible (this run)
        # RFIs whose activity log this run stored (the review-rounds pass reads them)
        self.logs_saved: set[str] = set()
        # project scope (condition builder), set by load_scope at run start. scope_fn None =
        # the scope could not be used: the stores' fallback rule (open + assigned to the
        # identity user) and a warning; only `scoped` runs add the in-scope detail backlog and
        # crawl order
        self.scope_fn = None
        # the received rule on current data ("NYA took part now"), passed to every upsert
        # (mark + view group); None = the stores' fallback rule (assigned to the identity user)
        self.involved_fn = None
        self._involved_failed_logged = False  # involved_fn raised: logged once per run
        self.received = None  # (compiled received definition, its hash) or None
        self.ctx = None  # the run-start condition context (its catalog is reused at the end)
        self.ctx_value_lists = False  # its catalog has the Discipline/Category value lists
        self.rederive_limit = rederive_limit
        self._truncations0 = _truncations(acc)  # the client's page-cap cuts before this run
        self._truncations_noted = False

    @property
    def scoped(self) -> bool:
        """A usable scope: the detail backlog and the crawl order use it (else the fallback)."""
        return self.scope_fn is not None

    def load_scope(self) -> None:
        """Compile the project scope (materialised on every upsert, every mode), the received
        rule on current data (`involved_fn`: the NYA mark and view group of every upsert, every
        mode) and the received-by definition, from one condition context. A scope that can't
        be used -> the fallback rule + warning; a received rule that can't be used -> the
        stores' fallback involvement (assigned to the identity user) + warning, and no v2 dates from the
        crawl (the sync-end re-derivation logs it). The value lists (a read of every stored
        RFI) are built only when the scope or the definition uses Discipline / Category."""
        ctx = None
        try:
            project = self.store.get_project(self.pid)
            conds = self._conditions(project)
            self.ctx_value_lists = cproject.needs_value_lists(conds)
            ctx = cproject.context(self.store, self.pid, only_for=conds)
            self.ctx = ctx
            cproject.effective_mode(project)  # a retired-mode row: ERROR once, synced as is
            got = cproject.scope_predicate(self.store, self.pid, ctx)
            if isinstance(got, CompileError):
                raise ValueError("; ".join(got.messages))
            self.scope_fn = got[0]
        except Exception as e:  # noqa: BLE001 - never fails the run
            logger.warning("sync %s %s: scope not evaluated: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.scope_fn = None
            self.warn("scope could not be evaluated")
        try:
            got = cproject.involvement_predicate(self.store, self.pid, ctx)
            if isinstance(got, CompileError):
                raise ValueError("; ".join(got.messages))
            self.involved_fn = got[0]
        except Exception as e:  # noqa: BLE001 - never fails the run
            logger.warning("sync %s %s: received rule not evaluated: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.involved_fn = None
            self.warn("received rule could not be evaluated")
        if ctx is None:
            return
        try:
            defn = cproject.received_definition(self.store, self.pid)
            compiled = chistory.compile_received(defn, ctx)
            if not isinstance(compiled, CompileError):
                self.received = (compiled, cproject.received_hash_for(defn, ctx))
        except Exception:  # noqa: BLE001 - the sync-end re-derivation retries
            logger.exception("sync %s %s: received definition not loaded", self.pid, self.kind)

    def _conditions(self, project) -> list:
        """The scope and the received-by condition (what the sync compiles)."""
        defn = cproject.received_definition(self.store, self.pid)
        return [cproject.scope_condition(project),
                defn.get("condition") if isinstance(defn, dict) else None]

    def end_context(self):
        """The sync-end context: tag sets, identity and people re-read; the run-start catalog
        (whose value lists cost a read of every stored RFI) kept when the catalog version did
        not change during the run and it has the value lists if they are needed now, else
        rebuilt (value lists only when needed)."""
        start = self.ctx
        conds = self._conditions(self.store.get_project(self.pid))
        if start is not None and load_catalog(self.store, self.pid).version ==                 start.catalog.version and (self.ctx_value_lists
                                           or not cproject.needs_value_lists(conds)):
            return cproject.context(self.store, self.pid, catalog=start.catalog)
        return cproject.context(self.store, self.pid, only_for=conds)

    def refresh_scope(self) -> None:
        """Sync end (lock held): the rule pipeline (`cproject.apply_rules`, R7): received
        dates re-derived from stored history (every one after a received-rule change, else at
        most `rederive_limit`), then the NYA marks / view groups on a changed received rule,
        then re-scope on a changed scope hash; one context. Fenced first; any other failure is
        one warning and the run goes on (the next sync retries)."""
        self.guard()
        t = time.monotonic()
        try:
            ctx = self.end_context()
        except Exception:  # noqa: BLE001 - apply_rules builds its own
            logger.exception("sync %s %s: condition context not built", self.pid, self.kind)
            ctx = None
        try:
            got = cproject.apply_rules(self.store, self.pid, ctx,
                                       rederive_limit=self.rederive_limit)
            for key in ("rescoped", "received_rederived", "marked", "regrouped"):
                self.counts[key] = int(got.get(key) or 0)
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - next sync retries
            logger.warning("sync %s %s: rules not applied: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.warn("scope, NYA marks and received dates not refreshed")
        self.timed("scope", t)

    def plan_rounds(self, since: datetime | None, ids: Iterable[str] = ()) -> None:
        """Review rounds (migration 30, `rounds_pass`): DB only, lock held. The RFIs with stored
        rounds whose row this run wrote (`since`: the run start; None = none), the RFIs whose
        activity log it stored, and `ids`. A rule pass that re-derived received dates or
        regrouped re-plans every RFI with rounds. Fenced first; any other failure is one
        warning (the next sync retries)."""
        self.guard()
        t = time.monotonic()
        try:
            # RFIs whose rounds are still unsettled (a round only the sync saw, or one without
            # its NYA mark) are re-planned every run, so a failed pass is retried
            want = set(ids) | set(self.logs_saved) | set(
                self.store.rfi_round_ids(self.pid, pending=True))
            if since is not None:
                want |= set(self.store.rfi_round_ids(self.pid, since))
            if any(self.counts.get(k) for k in ("received_rederived", "marked", "regrouped")):
                want |= set(self.store.rfi_round_ids(self.pid))
            if not want:
                return
            user_id = (self.store.get_acc_identity(self.pid) or {}).get("user_id")
            rule = None
            if self.received is not None:
                compiled = self.received[0]
                rule = lambda entries: chistory.received_at(entries, compiled)  # noqa: E731
            got = rounds_pass.plan_rfis(self.store, self.pid, want, received_rule=rule,
                                        involved=self.involved_fn, user_id=user_id,
                                        now=self.now())
            for k, v in got.counts().items():
                if v:
                    self.add(k, v)
            for line in got.warning_lines():
                self.warn(line)
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - next sync retries
            logger.warning("sync %s %s: review rounds not planned: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.warn("review rounds not refreshed (retried next run)")
        finally:
            self.timed("rounds", t)

    def autofill(self) -> None:
        """Auto-filled NYA columns (`backend.autofill.run_pass`): DB only, lock held, after the
        rounds pass. Fenced first; any other failure is one warning (the next sync retries)."""
        from backend import autofill

        self.guard()
        t = time.monotonic()
        try:
            got = autofill.run_pass(self.store, self.pid, guard=self.guard,
                                    run={"trigger": "sync", "runId": obs.sync_run.get()})
            for key in ("filled", "updated"):
                if got.get(key):
                    self.add(f"autofill_{key}", got[key])
            if got.get("refused"):
                self.warn(f"auto-filled NYA columns: {got['refused']} column(s) refused a value"
                          " (read whole next run)")
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - next sync retries
            logger.warning("sync %s %s: auto-fill not run: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.warn("auto-filled NYA columns not refreshed (retried next run)")
        finally:
            self.timed("autofill", t)

    # ------------------------------------------------------------ helpers

    def add(self, key: str, n: int) -> None:
        with self._mu:
            self.counts[key] = self.counts.get(key, 0) + n

    def changed(self) -> int:
        return (self.counts.get("upserted", 0) + self.counts.get("detail_changed", 0)
                + self.counts.get("deleted", 0) + self.counts.get("attributes_changed", 0))

    def note_truncations(self) -> None:
        """Once per run: if ACC paged reads of this client were cut at their page cap during the
        run (C4; what was read is kept, the rest is missing), say so as a run warning in plain
        words with a count per kind of list (no ACC paths or ids)."""
        if self._truncations_noted:
            return
        self._truncations_noted = True
        now = _truncations(self.acc)
        if now is None or self._truncations0 is None:
            return
        grown: dict[str, int] = {}
        for tmpl, n in now.items():
            d = n - self._truncations0.get(tmpl, 0)
            if d > 0:
                word = _TRUNCATED_WORDS.get(tmpl.rsplit("/", 1)[-1], "other lists")
                grown[word] = grown.get(word, 0) + d
        if not grown:
            return
        self.add("acc_truncated", sum(grown.values()))
        parts = ", ".join(f"{w} {n}" for w, n in sorted(grown.items()))
        self.warn(f"some ACC lists were cut at the page limit (the rest was not read): {parts}")

    def warn(self, message: str) -> None:
        logger.warning("sync %s %s: %s", self.pid, self.kind, message)
        self.warnings.append(message)

    def guard(self) -> None:
        """Before each batch: heartbeat, then fence on lock loss or a connection change.
        `credentials_version()` raises AccAuthExpired when ACC was disconnected."""
        self.store.heartbeat(self.pid, self.kind)
        if not self.lock.alive():
            raise Fenced("sync lock lost")
        if self.store.get_project(self.pid) is None:
            raise ProjectGone("project deleted")
        if self.acc.credentials_version() != self.gen:
            raise Fenced("ACC connection changed")

    def timed(self, name: str, started: float) -> None:
        ms = int((time.monotonic() - started) * 1000)
        with self._mu:
            self.durations[name] = self.durations.get(name, 0) + ms

    def snapshot_pre(self, rows: list[dict]) -> None:
        """Remember the stored detail state of open rows before this run first upserts them, so
        the detail step can skip rows whose stored detail is already current. The first record
        wins; each search thread records a page before upserting it, so a record never reflects
        this run's own search upsert."""
        for r in rows:
            rid = r["id"]
            if not _is_open(r):
                continue
            with self._mu:
                if rid in self.pre:
                    continue
            stored = self.store.get_rfi(self.pid, rid)
            state = ((stored.has_detail and stored.deleted_at is None, stored.acc_updated_at)
                     if stored is not None else (False, None))
            with self._mu:
                self.pre.setdefault(rid, state)

    def detail_current(self, row: dict) -> bool:
        """The stored detail exists and has the same `updatedAt` as this search row."""
        with self._mu:
            has_detail, updated = self.pre.get(row["id"], (False, None))
        return bool(has_detail) and updated is not None and updated == parse_ts(row.get("updatedAt"))

    def note_changes(self, rows: list[dict]) -> list[dict]:
        """Before a non-window search page is upserted (under the page lock): remember the
        pre-run detail state of its non-terminal rows (as `snapshot_pre`) and which ones
        differ from what is stored although ACC kept `updatedAt` (assignedTo, coReviewers,
        responses...; answered / draft / unknown codes too, not only open). Lists of objects
        compare by id whatever their order, volatile keys are ignored, and a key the stored
        row lacks is written but is no change. Returns the rows to upsert: non-terminal rows
        equal to what is stored are left alone (no rewrite of a mere re-ordering), and so are
        changed rows with a stored detail (their detail re-read decides, `silent_deferred`)
        and rows whose search row was proven to show the stored detail (`_SAME_SHAPE`)."""
        with self._mu:
            todo = [r for r in rows
                    if not is_terminal(r.get("status")) and r["id"] not in self._checked]
            self._checked.update(r["id"] for r in todo)
            suppressed = set(self._suppressed)
        if not todo:
            return [r for r in rows if r["id"] not in suppressed]
        stored_rows = self.store.get_rfis(self.pid, [r["id"] for r in todo])
        same: set[str] = set()
        for r in todo:
            rid = r["id"]
            stored = stored_rows.get(rid)
            if stored is None:
                continue  # new to us: the search upsert stores it, the detail step fetches it
            with self._mu:
                self.pre.setdefault(rid, (stored.has_detail and stored.deleted_at is None,
                                          stored.acc_updated_at))
            old = stored.data
            row = {k: v for k, v in r.items() if k not in VOLATILE_KEYS}
            if stored.deleted_at is not None or any(
                    k in old and _norm(old[k]) != _norm(v) for k, v in row.items()):
                live_detail = stored.deleted_at is None and stored.has_detail
                if live_detail:
                    with _SAME_SHAPE_MU:
                        proven = _SAME_SHAPE.get((self.pid, rid))
                    if proven == (_fingerprint(row), _fingerprint(old)):
                        same.add(rid)  # this search row was proven to be this detail
                        continue
                attach = stored.deleted_at is not None or any(
                    k in row and k in old and _norm(old[k]) != _norm(row[k])
                    for k in ATTACHMENT_KEYS)
                with self._mu:
                    self.silent_changes[rid] = r
                    if attach:
                        self.silent_attachment_changes.add(rid)
                    if live_detail:
                        self.silent_deferred[rid] = (old, row)
                if live_detail:
                    same.add(rid)  # not rewritten with the search shape: see settle_silent_changes
            elif all(k in old for k in row):
                same.add(rid)
        with self._mu:
            self._suppressed |= same
            suppressed = set(self._suppressed)
        return [r for r in rows if r["id"] not in suppressed]

    def full_changes(self, rows: list[dict]) -> list[dict]:
        """A full sync search page (under the page lock): the rows to upsert. A row whose
        every key equals the stored row (volatile keys ignored, member lists in any order) is
        left alone: ACC moves `hash` of every RFI without any change (live: all 6,300 rows
        rewritten by each daily full sync). An open row with a stored detail that differs is
        not rewritten with the search shape either (live: draft responses): its detail is
        re-read this run (`full`), which decides; a failed read stores the search row then."""
        stored_rows = self.store.get_rfis(self.pid, [r["id"] for r in rows])
        todo = []
        for r in rows:
            stored = stored_rows.get(r["id"])
            if (stored is None or stored.deleted_at is not None or stored.view_group is None
                    or not isinstance(stored.data, dict)):
                todo.append(r)  # new, revived, or a row from before migration 12 (no group)
                continue
            old = stored.data
            if all(k in old and _norm(old[k]) == _norm(v)
                   for k, v in r.items() if k not in VOLATILE_KEYS):
                continue
            if stored.has_detail and _is_open(r):
                row = {k: v for k, v in r.items() if k not in VOLATILE_KEYS}
                with self._mu:  # settled after the detail reads, as the incremental's
                    self.silent_changes[r["id"]] = r
                    self.silent_deferred[r["id"]] = (old, row)
                    if any(k in row and k in old and _norm(old[k]) != _norm(row[k])
                           for k in ATTACHMENT_KEYS):
                        self.silent_attachment_changes.add(r["id"])
                continue
            todo.append(r)
        return todo

    def note_written(self, rows: list[dict]) -> None:
        """Before a search upsert: the stored `updatedAt` of rows this run had not written
        yet, so a later detail read compares with the pre-run value (`fetch_details`: a
        detail that differs under an unchanged updatedAt is a silent change)."""
        with self._mu:
            ids = [r["id"] for r in rows if r["id"] not in self.pre_updated]
        if not ids:
            return
        stored = self.store.get_rfis(self.pid, ids)
        with self._mu:
            for rid in ids:
                s = stored.get(rid)
                self.pre_updated.setdefault(rid, s.acc_updated_at if s is not None else None)

    # ------------------------------------------------------------ search

    def page_all(self, flt: dict, sort_field: str, snapshot: bool = False, upsert: bool = True,
                 on_page: Callable[[list[dict]], list[dict]] | None = None
                 ) -> tuple[dict[str, dict], bool]:
        """One paging pass; each page is upserted as it arrives (`upsert=False`: read only).
        Returns (rows by id, verified), where verified means every page reported the same total
        and it equals the unique count. `snapshot` records the pre-upsert detail state of open
        rows (see `snapshot_pre`); `on_page` sees each page before it is upserted and returns
        the rows to upsert. The concurrent passes compare and upsert a page under one lock, so a
        comparison never sees another pass's write of the same row."""
        rows: dict[str, dict] = {}
        totals: set = set()
        offset = 0
        while True:
            self.guard()
            page = self.acc.search_rfis({
                "limit": PAGE_LIMIT,
                "offset": offset,
                "sort": [{"field": sort_field, "order": "ASC"}],
                "filter": {**flt, "includeHidden": True},
            })
            results = [r for r in (page.get("results") or []) if r.get("id")]
            total = (page.get("pagination") or {}).get("totalResults")
            totals.add(total)
            self.add("searched", len(results))
            if results and upsert:
                with self._page_mu:
                    if snapshot:
                        self.snapshot_pre(results)
                    todo = on_page(results) if on_page is not None else results
                    if todo:
                        self.note_written(todo)
                        self.add("upserted", self.store.upsert_search_rows(
                            self.pid, [strip_per_user(r) for r in todo], scope=self.scope_fn,
                            involved=self.involved_fn))
            if upsert:
                self.discovery.add_all(results)
            for r in results:
                rows[r["id"]] = r
            offset += len(page.get("results") or [])
            if not results or total is None or offset >= int(total):
                break
        verified = (len(totals) == 1 and None not in totals
                    and len(rows) == int(next(iter(totals))))
        return rows, verified

    def page_verified(self, flt: dict, sort_field: str, label: str, snapshot: bool = False,
                      upsert: bool = True,
                      on_page: Callable[[list[dict]], list[dict]] | None = None
                      ) -> tuple[dict[str, dict], bool]:
        """Page with count verification, retrying up to `max_attempts` passes. Returns the union
        of rows seen in every pass and whether any pass verified."""
        seen: dict[str, dict] = {}
        for attempt in range(1, self.max_attempts + 1):
            rows, verified = self.page_all(flt, sort_field, snapshot, upsert, on_page)
            seen.update(rows)
            with self._mu:
                self.counts[f"{label}_attempts"] = attempt
            if verified:
                return seen, True
            logger.info("sync %s %s: %s pass %d count mismatch", self.pid, self.kind, label,
                        attempt)
        self.warn(f"{label} row count did not match totalResults after "
                  f"{self.max_attempts} attempts")
        return seen, False

    # ------------------------------------------------------------ details

    def _detail(self, rfi_id: str):
        try:
            return rfi_id, "ok", self.acc.rfi_detail(rfi_id)
        except AccAuthExpired:
            raise  # aborts the run as acc_disconnected
        except AccError as e:
            if e.status == 404:
                return rfi_id, "gone", None
            if _no_view_permission(e):
                return rfi_id, "inaccessible", None
            return rfi_id, "failed", str(e)
        except Exception as e:  # noqa: BLE001 - one bad RFI must not stop the sync
            return rfi_id, "failed", error_text(e)

    def fetch_details(self, ids) -> None:
        """Fetch details on the run's pool. Success -> upsert_detail_rows; 404 -> mark_deleted;
        403 "no view permission on rfi" -> history-inaccessible (ignored, like the activity
        crawl's refusal; a later successful history read clears it); any other failure -> one
        warning naming the ids (the search row is kept)."""
        ids = sorted(set(ids))
        failed: list[str] = []
        for i in range(0, len(ids), DETAIL_CHUNK):
            self.guard()
            chunk = ids[i:i + DETAIL_CHUNK]
            outcomes = list(self.executor.map(self._detail, chunk))
            good = [data for _, kind, data in outcomes if kind == "ok"]
            gone = {rid for rid, kind, _ in outcomes if kind == "gone"}
            for rid, kind, err in outcomes:
                if kind == "failed":
                    logger.warning("sync %s: detail %s failed: %s", self.pid, rid, err)
                    failed.append(rid)
            if good:
                good = [strip_per_user(d) for d in good]
                before = self.store.get_rfis(self.pid, [d["id"] for d in good])
                moved = {d["id"] for d in good if d["id"] not in before
                         or _norm(before[d["id"]].data) != _norm(d)}
                # an unchanged detail (volatile keys / member order aside: ACC moves `hash`
                # daily) is written as stored, so the store's no-change guard skips the row
                # (its detail_stale flag is still cleared)
                good = [before[d["id"]].data if d["id"] not in moved
                        and before[d["id"]].has_detail and before[d["id"]].deleted_at is None
                        else d for d in good]
                # a stored detail that changed while ACC kept updatedAt (any detail read:
                # open refresh, rotating slice, reconcile, full sync): history re-read, and
                # attachments when ATTACHMENT_KEYS changed
                with self._mu:
                    pre = {d["id"]: self.pre_updated.get(d["id"], before[d["id"]].acc_updated_at)
                           for d in good if d["id"] in before}
                silent = [d["id"] for d in good if d["id"] in moved and d["id"] in before
                          and before[d["id"]].has_detail and before[d["id"]].deleted_at is None
                          and pre[d["id"]] is not None
                          and pre[d["id"]] == parse_ts(d.get("updatedAt"))
                          and _norm({k: v for k, v in before[d["id"]].data.items()
                                     if k not in HISTORY_NEUTRAL_KEYS})
                          != _norm({k: v for k, v in d.items() if k not in HISTORY_NEUTRAL_KEYS})]
                news = {d["id"]: d for d in good}
                with self._mu:
                    self.detail_ok.update(d["id"] for d in good)
                    self.detail_moved |= moved
                    self.silent_attachment_changes.update(
                        rid for rid in silent if any(
                            _norm(before[rid].data.get(k)) != _norm(news[rid].get(k))
                            for k in ATTACHMENT_KEYS))
                self.discovery.add_all(good)
                self.add("detail_changed", self.store.upsert_detail_rows(
                    self.pid, good, scope=self.scope_fn, involved=self.involved_fn))
                self.add("details", len(good))
                self.mark_stale(silent)
            if gone:
                self.add("deleted", self.store.mark_deleted(self.pid, gone))
            hidden = {rid for rid, kind, _ in outcomes if kind == "inaccessible"}
            if hidden:
                self.store.set_history_inaccessible(self.pid, hidden)
                self.inaccessible |= hidden
                self.counts["history_inaccessible"] = len(self.inaccessible)
        if failed:
            self.add("detail_failed", len(failed))
            self.warn(f"detail fetch failed for {len(failed)} RFI(s): {_ids_text(failed)}")

    # ------------------------------------------------------------ custom attributes

    def custom_attributes(self, flt: dict, sort_field: str, known) -> None:
        """Second paging pass with explicit `fields` so closed RFIs get customAttributes too.
        Merged into stored rows (search-upsert semantics: other keys are kept) for ids this run
        already stored. Never fails the run: one warning instead."""
        known = set(known)
        if not known:
            return
        t = time.monotonic()
        offset = seen = 0
        try:
            while True:
                self.guard()
                page = self.acc.search_rfis({
                    "limit": PAGE_LIMIT,
                    "offset": offset,
                    "sort": [{"field": sort_field, "order": "ASC"}],
                    "filter": {**flt, "includeHidden": True},
                    "fields": list(ATTRIBUTE_FIELDS),
                })
                raw = page.get("results") or []
                rows = [{k: r[k] for k in ATTRIBUTE_FIELDS if k in r}
                        for r in raw if isinstance(r, dict) and r.get("id") in known
                        and "customAttributes" in r]
                seen += len(rows)
                if rows:
                    self.discovery.add_all(rows)
                    self.add("attributes_changed", self.store.upsert_search_rows(
                        self.pid, rows, scope=self.scope_fn,
                        involved=self.involved_fn))
                total = (page.get("pagination") or {}).get("totalResults")
                offset += len(raw)
                if not raw or total is None or offset >= int(total):
                    break
        except (Fenced, AccAuthExpired):
            raise
        except Exception as e:  # noqa: BLE001 - attributes are best-effort
            logger.warning("sync %s %s: custom attributes pass failed: %s", self.pid, self.kind, e)
            self.warn(f"custom attributes not refreshed: {error_text(e, limit=200)}")
        self.add("attribute_rows", seen)
        self.timed("attributes", t)

    # ------------------------------------------------------------ steps

    def snapshot_types(self) -> None:
        """Re-read the RFI type map on every full sync; otherwise at most once per
        TYPES_MAX_AGE, always when missing."""
        taken = parse_ts(self.store.get_config(self.pid, "rfi_types_at"))
        have = self.store.get_config(self.pid, "rfi_types")
        if (self.kind != "full" and have and taken is not None
                and self.now() - taken < TYPES_MAX_AGE):
            return
        self.guard()
        try:
            types = self.acc.rfi_types()
        except AccError as e:
            self.warn(f"rfi types not refreshed: {e}")
            return
        if types:
            self.store.set_config(self.pid, "rfi_types", types)
            self.store.set_config(self.pid, "rfi_types_at", self.now().isoformat())
            self.counts["rfi_types"] = len(types)

    def _window(self, watermark: datetime) -> tuple[dict[str, dict], bool]:
        t = time.monotonic()
        window, verified = self.page_verified(
            {"updatedAt": closed_range(watermark - WINDOW_OVERLAP)}, "updatedAt", "window",
            snapshot=True)
        self.add("window", len(window))
        self.timed("window", t)
        return window, verified

    def _reconcile_filter(self, user_id: str | None) -> dict:
        """Always narrow (R4): open + assigned to the connected ACC user, whatever the view
        scope (the scope never widens an ACC search)."""
        return {"status": list(OPEN_STATUSES), "assignedTo": [user_id]}

    def _reconcile(self, user_id: str | None) -> set[str]:
        t = time.monotonic()
        flt = self._reconcile_filter(user_id)
        current, _ = self.page_all(flt, "createdAt", snapshot=True, on_page=self.note_changes)
        self.add("candidates", len(current))
        # stored candidates ACC no longer lists: closed, reassigned or deleted without
        # (or ahead of) an updatedAt the window could see. A detail call decides.
        stored = self.store.candidate_ids(self.pid, user_id)
        reconciled = stored - set(current)
        self.add("candidates_dropped", len(reconciled))
        self.fetch_details(reconciled)
        self.timed("reconcile", t)
        return reconciled

    def refresh_statuses(self) -> list[str]:
        """The open refresh's status filter: every known non-terminal code ACC's search
        accepts (`REFRESH_STATUSES`) plus any other non-terminal code stored for a live row
        (an unknown ACC code: one warning naming it, refreshed as not closed), less the codes
        ACC's search refused earlier in this process."""
        known = set(NON_TERMINAL_STATUSES)
        unknown = {s for s in self.store.list_live_statuses(self.pid)
                   if isinstance(s, str) and s and not is_terminal(s) and s not in known}
        if unknown:
            self.warn(f"unknown RFI status code(s) {', '.join(sorted(unknown))}: refreshed as"
                      " not closed")
        with _SEARCH_REJECTED_MU:
            refused = set(_SEARCH_REJECTED)
        return sorted((set(REFRESH_STATUSES) | unknown) - refused)

    def _open_search(self, statuses: list[str]) -> dict[str, dict]:
        """One open-refresh pass; on ACC's 400 ENUM_MISMATCH the refused codes are dropped
        (remembered for this process, one warning naming them) and the pass retried once.
        Rows with such statuses are still covered by the updatedAt window."""
        try:
            rows, _ = self.page_all({"status": statuses}, "createdAt", on_page=self.note_changes)
            return rows
        except AccError as e:
            bad = enum_rejected(e.body, statuses) if e.status == 400 else set()
            rest = [s for s in statuses if s not in bad]
            if not bad or not rest:
                raise
        with _SEARCH_REJECTED_MU:
            _SEARCH_REJECTED.update(bad)
        logger.warning("sync %s %s: ACC search refused status code(s) %s; open refresh retried"
                       " without them", self.pid, self.kind, ", ".join(sorted(bad)))
        rows, _ = self.page_all({"status": rest}, "createdAt", on_page=self.note_changes)
        return rows

    def _open_refresh(self) -> None:
        """Re-read every non-terminal RFI (search rows; R4): ACC changes some fields
        (assignedTo, coReviewers, responses) without moving `updatedAt`, on answered / draft
        rows too. Changed rows are upserted and noted (`note_changes`)."""
        t = time.monotonic()
        try:
            rows = self._open_search(self.refresh_statuses())
        except (Fenced, AccAuthExpired):
            raise
        except Exception as e:  # noqa: BLE001 - best effort: the window decides the run
            logger.warning("sync %s %s: open refresh failed: %s", self.pid, self.kind, e)
            self.warn(f"open RFIs not refreshed: {error_text(e, limit=200)}")
            rows = {}
        self.note_open(rows)
        self.timed("open_refresh", t)

    def note_open(self, rows: dict[str, dict]) -> None:
        """The open RFIs the open refresh listed (the rotating detail slice's ids)."""
        ids = {rid for rid, r in rows.items() if _is_open(r)}
        with self._mu:
            self.open_seen |= ids
        self.add("open_refreshed", len(ids))

    def _open_detail_slice(self, skip: set[str]) -> set[str]:
        """The next OPEN_DETAIL_SLICE stored open RFIs after the config cursor (wrapping),
        not in `skip` (fetched anyway); the cursor moves to the last one."""
        if not self.background or OPEN_DETAIL_SLICE <= 0:
            return set()
        ids = sorted(self.open_seen - skip)
        if not ids:
            return set()
        cursor = self.store.get_config(self.pid, OPEN_DETAIL_CURSOR)
        cursor = cursor if isinstance(cursor, str) else ""
        ordered = [i for i in ids if i > cursor] + [i for i in ids if i <= cursor]
        pick = ordered[:OPEN_DETAIL_SLICE]
        self.store.set_config(self.pid, OPEN_DETAIL_CURSOR, pick[-1])
        return set(pick)

    def detail_queue(self, skip: set[str]) -> set[str]:
        """The store's detail queue (R6, `detail_due`): rows whose status crossed terminal /
        non-terminal (stale detail) first, then NYA-marked closed rows never read in detail,
        oldest first, at most `DETAIL_DUE_MAX` per run beside the ids fetched anyway (`skip`).
        A failed fetch leaves the row queued (the next run retries)."""
        if DETAIL_DUE_MAX <= 0:
            return set()
        due = [rid for rid in self.store.detail_due(self.pid, DETAIL_DUE_MAX + len(skip))
               if rid not in skip][:DETAIL_DUE_MAX]
        self.counts["detail_due"] = len(due)
        return set(due)

    def mark_stale(self, ids) -> bool:
        """Changed without a new updatedAt: their activity log (e.g. an assignment, "received
        by NYA") is re-read by the next background crawls, retried until read (a durable
        mark, also from the on-open refresh); their attachment folder too, but only when
        responses or attachmentsCount changed (`silent_attachment_changes`)."""
        with self._mu:  # each id once per run (once more when attachments are added)
            attach = [i for i in dict.fromkeys(ids) if i in self.silent_attachment_changes
                      and self._staled.get(i) is not True]
            other = [i for i in dict.fromkeys(ids) if i not in self.silent_attachment_changes
                     and i not in self._staled]
            self._staled.update({i: True for i in attach})
            self._staled.update({i: False for i in other})
        if not attach and not other:
            return True
        self.guard()
        try:
            if attach:
                self.store.mark_history_stale(self.pid, attach)
            if other:
                self.store.mark_history_stale(self.pid, other, attachments=False)
        except Exception as e:  # noqa: BLE001 - the rows themselves are stored
            logger.warning("sync %s %s: history not marked stale: %s", self.pid, self.kind, e)
            self.warn("history of changed RFIs not marked for a re-read")
            with self._mu:
                for i in attach + other:
                    self._staled.pop(i, None)
            return False
        return True

    def stale_rows(self) -> list[dict]:
        """Stored live rows whose history is marked stale (lookups input). Stale attachment
        marks of rows without a folder to read are cleared (nothing to crawl)."""
        ids = self.store.stale_history_ids(self.pid)
        if not ids:
            return []
        rows = [s.data for s in self.store.get_rfis(self.pid, ids).values()
                if s.deleted_at is None and isinstance(s.data, dict) and s.data.get("id")]
        crawl = self.store.get_crawl_signatures(self.pid, ids=list(ids))
        nothing = {r["id"]: "" for r in rows
                   if crawl.get(r["id"]) == STALE_SIGNATURE and crawl_signature(r) is None}
        if nothing:
            self.store.set_crawl_signatures(self.pid, nothing)
        self.counts["history_stale"] = len(rows)
        return rows

    def incremental(self, watermark: datetime) -> bool:
        ident = self.store.get_acc_identity(self.pid) or {}
        user_id = ident.get("user_id")
        reconciled: set[str] = set()
        if user_id:
            # Pre-run detail state of the stored candidates in one query; the searches then
            # look up (one by one) only open rows outside this set.
            for rfi in self.store.open_candidates(self.pid, user_id):
                rid = rfi.data.get("id")
                if rid:
                    self.pre[rid] = (rfi.has_detail, rfi.acc_updated_at)
            # the window, candidate and open searches run concurrently (guard() before every
            # page); the reconcile is narrow (open + assigned), so it never covers the open
            # refresh (every non-terminal RFI)
            open_pass = self.background
            with ThreadPoolExecutor(3, thread_name_prefix="acc-search") as pool:
                win_f = pool.submit(self._window, watermark)
                rec_f = pool.submit(self._reconcile, user_id)
                open_f = pool.submit(self._open_refresh) if open_pass else None
                window, verified = win_f.result()
                reconciled = rec_f.result()
                if open_f is not None:
                    open_f.result()
        else:
            self.warn("no ACC identity; candidate reconciliation skipped")
            with ThreadPoolExecutor(2, thread_name_prefix="acc-search") as pool:
                win_f = pool.submit(self._window, watermark)
                open_f = pool.submit(self._open_refresh) if self.background else None
                window, verified = win_f.result()
                if open_f is not None:
                    open_f.result()
        changed = sorted(rid for rid in self.silent_changes if rid not in window)
        self.counts["open_changed"] = len(changed)
        # rows with a stored detail wait for their detail re-read (settle_silent_changes); the
        # others (and deferred ones over the cap) are stored as searched and marked stale now
        # (a cheap DB write; the crawls limit themselves and retry), so ids over the detail cap
        # are never lost: the next run sees them unchanged
        deferred = [rid for rid in changed[:OPEN_CHANGED_MAX] if rid in self.silent_deferred]
        self.store_searched([rid for rid in changed[OPEN_CHANGED_MAX:]
                             if rid in self.silent_deferred])
        self.mark_stale([rid for rid in changed if rid not in deferred])
        if len(changed) > OPEN_CHANGED_MAX:
            self.warn(f"{len(changed)} open RFIs changed without a new updatedAt; details re-read"
                      f" for {OPEN_CHANGED_MAX} this run, history and attachments queued for all")
            changed = changed[:OPEN_CHANGED_MAX]

        self.custom_attributes({"updatedAt": closed_range(watermark - WINDOW_OVERLAP)},
                               "updatedAt", window)

        t = time.monotonic()
        current = {rid for rid, row in window.items() if _is_open(row) and self.detail_current(row)}
        self.counts["details_current"] = len(current)
        wanted = {rid for rid, row in window.items() if _is_open(row)} - current
        wanted |= set(self.store.open_without_detail(self.pid))
        # backlogs (in-scope rows never detailed, the detail queue): background runs only, so
        # the on-open refresh stays light (window + reconcile + changed rows)
        if self.scoped and self.background:
            wanted |= set(self.store.nonterminal_without_detail(self.pid))
        wanted |= set(changed)  # changed without a new updatedAt: the detail may differ too
        if self.background:
            wanted |= self.detail_queue(wanted | reconciled)
        wanted -= reconciled
        rotating = self._open_detail_slice(wanted | reconciled)
        self.counts["open_details"] = len(rotating)
        self.fetch_details(wanted | rotating)
        self.settle_silent_changes(deferred)
        self.timed("details", t)
        self.rows_seen = window
        return verified

    def store_searched(self, ids) -> None:
        """Deferred silent changes not settled by a detail read this run: stored as searched
        (search-upsert merge, as rows without a detail), marked stale by the caller."""
        rows = [self.silent_changes[rid] for rid in ids]
        if rows:
            self.add("upserted", self.store.upsert_search_rows(
                self.pid, [strip_per_user(r) for r in rows], scope=self.scope_fn,
                involved=self.involved_fn))

    def settle_silent_changes(self, ids) -> None:
        """Deferred silent changes (a stored detail whose search row differs, same updatedAt)
        after this run's detail reads. Detail read and equal to the stored data (also when
        another pass of this run read it first: `detail_moved`): the search row
        merely shows the RFI differently (live: `responses` of RFIs with draft responses):
        nothing written, nothing re-read, the pair remembered (`_SAME_SHAPE`) so later runs
        skip it. Detail read and different: a real change, its history marked stale (and its
        attachments when ATTACHMENT_KEYS changed, in the detail or the search row). Not read (failed / over the cap): stored as
        searched and marked stale, as before. 404 / ACC-private: their own paths handled it."""
        if not ids:
            return
        stored = self.store.get_rfis(self.pid, list(ids))
        changed: list[str] = []
        fallback: list[str] = []
        proven: dict[str, tuple[str, str]] = {}
        same = 0
        for rid in ids:
            old, row = self.silent_deferred[rid]
            now = stored.get(rid)
            if rid not in self.detail_ok:
                if now is not None and now.deleted_at is None and rid not in self.inaccessible:
                    fallback.append(rid)
                continue
            if now is None:
                continue
            if rid not in self.detail_moved and _norm(now.data) == _norm(old):
                # the next runs leave this search row alone (`_SAME_SHAPE`), remembered only
                # once any stale mark it needs is stored
                pair = (_fingerprint(row), _fingerprint(now.data))
                diff = {k for k, v in row.items() if k in old and _norm(old[k]) != _norm(v)}
                if diff - SEARCH_SHAPE_KEYS - HISTORY_NEUTRAL_KEYS:
                    # the search shows a change the detail does not (yet): the stored detail
                    # stays, but the crawls re-read history (attachments when a count or
                    # response differs, `responses` included) once for this search row
                    with self._mu:
                        if diff & set(ATTACHMENT_KEYS):
                            self.silent_attachment_changes.add(rid)
                        else:
                            self.silent_attachment_changes.discard(rid)
                    changed.append(rid)
                    proven[rid] = pair
                    continue
                with self._mu:
                    self.silent_attachment_changes.discard(rid)
                self._remember_shape(rid, pair)
                same += 1
                continue
            moved_keys = {k for k in (set(old) | set(now.data) | set(row)) - VOLATILE_KEYS
                          if _norm(old.get(k)) != _norm(now.data.get(k))
                          or (k in row and k in old and _norm(old[k]) != _norm(row[k]))}
            if moved_keys <= HISTORY_NEUTRAL_KEYS:
                continue  # new comments only: re-read by the comments signature
            if any(_norm(old.get(k)) != _norm(now.data.get(k)) for k in ATTACHMENT_KEYS):
                with self._mu:  # kept when only the search row showed it (another pass read)
                    self.silent_attachment_changes.add(rid)
            changed.append(rid)
        self.counts["open_same_shape"] = same
        self.store_searched(fallback)
        if self.mark_stale(changed + fallback):
            for rid, pair in proven.items():
                self._remember_shape(rid, pair)

    def _remember_shape(self, rid: str, pair: tuple[str, str]) -> None:
        with _SAME_SHAPE_MU:
            if len(_SAME_SHAPE) >= SAME_SHAPE_MAX:
                _SAME_SHAPE.clear()
            _SAME_SHAPE[(self.pid, rid)] = pair

    def full(self) -> bool:
        t = time.monotonic()
        before = self.store.all_ids(self.pid)
        seen, verified = self.page_verified({}, "createdAt", "full", on_page=self.full_changes)
        self.counts["total"] = len(seen)
        self.timed("paging", t)
        self.custom_attributes({}, "createdAt", seen)

        t = time.monotonic()
        missing = self.store.all_ids(self.pid) - set(seen)
        self.counts["missing"] = len(missing)
        limit = max(QUARANTINE_MIN, int(QUARANTINE_FRACTION * max(len(before), len(seen))))
        if len(missing) > limit:
            self.warn(f"reconciliation quarantined: {len(missing)} missing")
            checked: set[str] = set()
        else:
            # offset paging can skip a row while totals still match: confirm before deleting
            self.fetch_details(missing)
            checked = missing
        self.timed("reconcile", t)

        # The full sync is the safety net: it re-fetches the detail of every open row, even
        # when updatedAt is unchanged (the incremental skips those).
        t = time.monotonic()
        wanted = {rid for rid, row in seen.items() if _is_open(row)}
        wanted |= set(self.store.open_without_detail(self.pid))
        if self.scoped:
            wanted |= set(self.store.nonterminal_without_detail(self.pid))
        wanted |= self.detail_queue(wanted | checked)
        self.fetch_details(wanted - checked)
        # deferred open rows (`full_changes`): the detail read decides, as in the incremental
        # (unchanged: search-only changes marked stale; failed: stored as searched + stale)
        self.settle_silent_changes(sorted(self.silent_deferred))
        self.timed("details", t)
        self.rows_seen = seen
        return verified

    # ------------------------------------------------------------ field discovery

    def record_fields(self, seen_at: datetime) -> None:
        """Record the custom fields/options this run saw, once, as seen at `seen_at` (the run's
        start). A full sync rescans every stored RFI instead (its search rows carry no
        customAttributes; stored details and the attributes pass do). Fenced first, so a fenced
        run records nothing. Never fails the run: any error is one warning."""
        t = time.monotonic()
        self.guard()
        try:
            if self.kind == "full":
                n = rescan(self.store, self.pid, seen_at)
            else:
                n = self.store.record_discovered(self.pid, ITEM_KIND, self.discovery.result(),
                                                 seen_at)
            self.counts["fields_changed"] = int(n or 0)
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - the field list is best-effort
            logger.warning("sync %s %s: field discovery not recorded: %s", self.pid, self.kind,
                           error_text(e, limit=200))
            self.warn("field list not updated")
        self.timed("fields", t)

    def record_history_names(self) -> None:
        """Name custom fields/options from the activity logs this run read (`history_names`;
        also when the field list changed: a name remembered earlier may now have its row).
        Fenced first. Never fails the run: any error is one warning."""
        if not (self.history_fields or self.history_options or self.history_parties
                or self.counts.get("fields_changed")):
            return
        t = time.monotonic()
        self.guard()
        self.record_party_names()
        if not (self.history_fields or self.history_options
                or self.counts.get("fields_changed")):
            self.timed("history_names", t)
            return
        try:
            out = history_names.apply(self.store, self.pid, self.history_fields,
                                      self.history_options)
            named = out["fieldsNamed"] + out["optionsNamed"]
            if named:
                self.add("names_from_history", named)
            if out["cleared"]:
                self.add("names_cleared_from_history", out["cleared"])
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - names are best-effort
            logger.warning("sync %s %s: names from activity history not recorded: %s",
                           self.pid, self.kind, error_text(e, limit=200))
            self.warn("field names from activity history not updated")
        self.timed("history_names", t)

    def record_party_names(self) -> None:
        """Company / role names from the activity logs this run read, into
        `submittal_lookups` as source "history" (`store.set_party_names`: an unchanged name
        writes nothing). Never fails the run: any error is one warning."""
        if not self.history_parties:
            return
        try:
            n = history_names.store_party_names(self.store, self.pid, self.history_parties)
            if n:
                self.add("party_names_from_history", n)
            self.history_parties = {}
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - names are best-effort
            logger.warning("sync %s %s: company / role names not recorded: %s", self.pid,
                           self.kind, error_text(e, limit=200))
            self.warn("company and role names from activity history not updated")

    # ------------------------------------------------------------ lookups

    def lookups(self) -> None:
        """People and locations lookups. Never fails the run: any error is one warning.
        Fencing (lock lost / connection changed) still aborts."""
        t = time.monotonic()
        stale: dict[str, dict] = {}
        try:
            stale = {r["id"]: r for r in self.stale_rows()}
            if self.kind != "full":
                for rid in self.recently_refused(set(stale)):
                    del stale[rid]  # private + stale: retried like the others, every 6 h
        except Exception as e:  # noqa: BLE001 - the next run retries
            logger.warning("sync %s %s: stale history not read: %s", self.pid, self.kind, e)
            self.warn("history of changed RFIs not re-read")
        rows = list({**stale, **self.rows_seen}.values())
        try:
            self.refresh_locations()
            self.crawl_attachments(rows)
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - lookups are best-effort
            logger.exception("sync %s %s: lookups failed", self.pid, self.kind)
            self.warn(f"lookups not updated: {error_text(e, limit=200)}")
        self.timed("lookups", t)
        t = time.monotonic()
        try:
            if self.kind == "full":  # the search covered all of ACC: read the unread rest by id
                try:
                    rows = rows + self.unread_rows_by_id({r["id"] for r in rows})
                except Exception as e:  # noqa: BLE001 - the next full sync retries
                    logger.warning("sync %s %s: unread history by id not listed: %s",
                                   self.pid, self.kind, e)
                    self.warn("history of RFIs ACC's search omits not read")
            elif self.background:  # scheduled incremental (never the on-open refresh): retry
                # a few RFIs ACC refused as not visible (maybe transient)
                try:
                    rows = rows + self.inaccessible_rows({r["id"] for r in rows})
                except Exception as e:  # noqa: BLE001 - the next run retries
                    logger.warning("sync %s %s: inaccessible history not listed: %s",
                                   self.pid, self.kind, e)
                    self.warn("history of RFIs ACC refused as not visible not re-read")
            self.crawl_activities(rows, first=set(stale))
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - best-effort
            logger.exception("sync %s %s: activity crawl failed", self.pid, self.kind)
            self.warn(f"activity log not read: {error_text(e, limit=200)}")
        self.timed("activities", t)

    def refresh_locations(self) -> None:
        """Full: re-read the locations tree. Incremental: only if it was never read."""
        if self.kind != "full" and self.store.get_config(self.pid, "locations_at"):
            return
        self.guard()
        try:
            nodes = self.acc.location_nodes()
        except Fenced:
            raise
        except Exception as e:  # noqa: BLE001 - keep the previous map
            self.warn(f"locations not refreshed: {error_text(e, limit=200)}")
            return
        paths = location_paths(nodes)
        self.store.set_locations(self.pid, paths)
        self.store.set_config(self.pid, "locations_at", self.now().isoformat())
        self.counts["locations"] = len(paths)

    def _folder(self, job):
        """(rid, sig, kind, folder items | error text, records, records state). The attachment
        records (real file names) are read after a folder read: state "ok", "refused" (ACC
        said 400/404: not retried until the signature moves) or "failed" (anything else, incl.
        401/403 and a lost connection: retried next run)."""
        row, sig = job
        try:
            items = self.acc.folder_contents(row["virtualFolderUrn"])
        except AccError as e:
            if e.status == 404:
                return row["id"], sig, "gone", None, [], "ok"
            return row["id"], sig, "failed", str(e), None, None
        except Exception as e:  # noqa: BLE001 - incl. AccAuthExpired: one warning, run goes on
            return row["id"], sig, "failed", error_text(e), None, None
        try:
            return row["id"], sig, "ok", items, self.acc.rfi_attachments(row["id"]), "ok"
        except AccError as e:
            state = "refused" if e.status in (400, 404) else "failed"
            logger.warning("sync %s: attachment records of %s not read: %s", self.pid,
                           row["id"], e)
            return row["id"], sig, "ok", items, None, state
        except Exception as e:  # noqa: BLE001 - best effort: the folder names are kept
            logger.warning("sync %s: attachment records of %s not read: %s", self.pid,
                           row["id"], error_text(e))
            return row["id"], sig, "ok", items, None, "failed"

    def crawl_attachments(self, rows: list[dict], *, cap: int | None = None,
                          budget: float | None = None) -> None:
        """Read the attachment folders (and attachment records) of `rows` whose crawl
        signature changed since the last successful read, newest first, within the per-run
        cap and time budget (defaults by run kind). Each folder's creator/modifier names are
        merged as source "attachment"; per RFI the folder file names and their records
        (`backend.attachments.file_entries`: real name, response) are stored. A failed
        records read keeps the folder names and the real names stored before (one warning)
        and is retried next run. Returns the ids it tried (read or failed)."""
        sigs: dict[str, str] = {}
        by_id: dict[str, dict] = {}
        for r in rows:
            sig = crawl_signature(r) if r.get("id") else None
            if sig:
                sigs[r["id"]] = sig
                by_id[r["id"]] = r
        if not sigs:
            return []
        stored = self.store.get_crawl_signatures(self.pid, ids=list(sigs))
        due = [(by_id[rid], sig) for rid, sig in sigs.items() if stored.get(rid) != sig]
        if not due:
            return []
        due.sort(key=lambda j: (str(j[0].get("updatedAt") or ""), j[0]["id"]), reverse=True)
        full = self.kind == "full"
        if cap is None:
            cap = FULL_CRAWL_MAX_FOLDERS if full else INCREMENTAL_CRAWL_MAX_FOLDERS
        if budget is None:
            budget = FULL_CRAWL_BUDGET_SECONDS if full else INCREMENTAL_CRAWL_BUDGET_SECONDS
        deadline = time.monotonic() + budget
        limit = min(cap, len(due))
        done = failed = unnamed = retry = 0
        tried: list[str] = []
        i = 0
        while i < limit and time.monotonic() < deadline:
            self.guard()
            chunk = due[i:min(i + CRAWL_CHUNK, limit)]
            i += len(chunk)
            people: dict[str, str] = {}
            crawled: dict[str, str] = {}
            names: dict[str, list[str]] = {}
            files: dict[str, list[dict]] = {}
            results = list(self.executor.map(self._folder, chunk))
            missing = [rid for rid, _, kind, _, recs, _ in results if kind == "ok" and recs is None]
            known = self.store.get_rfi_derived(self.pid, missing) if missing else {}
            for rid, sig, kind, data, records, rec_state in results:
                tried.append(rid)
                if kind == "failed":
                    logger.warning("sync %s: attachment folder of %s failed: %s", self.pid, rid,
                                   data)
                    failed += 1
                    continue
                if kind == "ok":
                    people.update(people_from_items(data))
                names[rid] = item_names(data) if kind == "ok" else []
                files[rid] = file_entries(names[rid], records,
                                          known=(known.get(rid) or {}).get("attachmentFiles"))
                if rec_state != "ok":
                    unnamed += 1
                if rec_state != "failed":
                    crawled[rid] = sig
                else:
                    retry += 1
                done += 1
            if people:
                self.add("people_changed",
                         self.store.merge_people(self.pid, people, "attachment"))
            self.store.set_attachment_names(self.pid, names, files=files)
            self.store.set_crawl_signatures(self.pid, crawled)
        self.add("attachment_folders", done)
        self.add("attachments_pending", len(due) - done - failed)
        if failed:
            self.add("attachment_failed", failed)
            self.warn(f"attachment folders: {failed} could not be read (retried next run)")
        if retry:
            self.add("attachment_records_retry", retry)
        if unnamed:
            self.add("attachment_records_failed", unnamed)
            self.warn(f"attachment names: the file records of {unnamed} RFIs could not be read "
                      "(folder names kept)")
        return tried


    # ------------------------------------------------------------ activity log

    def unread_rows_by_id(self, seen: set[str]) -> list[dict]:
        """Stored live non-void/non-draft rows missing from search, with unread or
        inaccessible history. Oldest attempts lead the combined queue, capped per run."""
        candidates = [i for i in self.store.history_unread_ids(self.pid, inaccessible=None)
                      if i not in seen]
        pick = candidates[:HISTORY_BY_ID_MAX]
        readable = set(self.store.history_unread_ids(self.pid))
        rows = [s.data for s in self.store.get_rfis(self.pid, pick).values()
                if s.deleted_at is None and isinstance(s.data, dict) and s.data.get("id")]
        self.counts["history_by_id"] = len(rows)
        self.counts["history_by_id_left"] = len((set(candidates) - set(pick)) & readable)
        return rows

    def recently_refused(self, ids: set[str]) -> set[str]:
        """Of `ids`, those marked history-inaccessible whose last history attempt is younger
        than INCREMENTAL_INACCESSIBLE_RETRY_EVERY: a stale mark must not bring a private RFI
        back into every incremental crawl (ACC refuses it again, the mark stays)."""
        if not ids:
            return set()
        marked = [i for i in self.store.history_unread_ids(self.pid, inaccessible=True)
                  if i in ids]
        if not marked:
            return set()
        tried = self.store.history_attempted(self.pid, marked)
        due_before = self.now() - INCREMENTAL_INACCESSIBLE_RETRY_EVERY
        return {i for i in marked if tried.get(i) is not None and tried[i] > due_before}

    def inaccessible_rows(self, seen: set[str]) -> list[dict]:
        """Stored live rows marked history-inaccessible and not in `seen` whose last history
        attempt is at least INCREMENTAL_INACCESSIBLE_RETRY_EVERY old (or never made), oldest
        attempt first, at most INCREMENTAL_INACCESSIBLE_RETRY_MAX (incremental crawl input)."""
        marked = [i for i in self.store.history_unread_ids(self.pid, inaccessible=True)
                  if i not in seen]
        if not marked:
            return []
        tried = self.store.history_attempted(self.pid, marked)
        due_before = self.now() - INCREMENTAL_INACCESSIBLE_RETRY_EVERY
        due = [i for i in marked if tried.get(i) is None or tried[i] <= due_before]
        ids = due[:INCREMENTAL_INACCESSIBLE_RETRY_MAX]
        if not ids:
            return []
        return [s.data for s in self.store.get_rfis(self.pid, ids).values()
                if s.deleted_at is None and isinstance(s.data, dict) and s.data.get("id")]

    def _fetch(self, call, rid: str):
        """(kind, data): "ok" + result, "gone" (ACC 404), "inaccessible" (ACC 403 "no view
        permission on rfi": the connected account can't see the RFI), or "failed" + error
        text."""
        try:
            return "ok", call(rid)
        except AccError as e:
            if e.status == 404:
                return "gone", None
            if _no_view_permission(e):
                return "inaccessible", None
            return "failed", str(e)
        except Exception as e:  # noqa: BLE001 - incl. AccAuthExpired: one warning, run goes on
            return "failed", error_text(e)

    def _comments(self, rid: str):
        """`_fetch` of one RFI's comments behind a per-run breaker: after
        COMMENTS_BREAKER_STRIKES consecutive refusals (a non-404 4xx, or auth expired) the
        comments part is skipped ("skipped") for the rest of the run, so a wrong path or a
        missing permission costs a few calls, not one per RFI."""
        with self._mu:
            if self._comments_off:
                return "skipped", None
        try:
            result, refused = ("ok", self.acc.rfi_comments(rid)), False
        except AccError as e:
            if e.status == 404:
                result, refused = ("gone", None), False
            else:
                result, refused = ("failed", str(e)), 400 <= e.status < 500
        except AccAuthExpired as e:
            result, refused = ("failed", error_text(e)), True
        except Exception as e:  # noqa: BLE001 - one warning, run goes on
            result, refused = ("failed", error_text(e)), False
        with self._mu:
            self._comments_strikes = self._comments_strikes + 1 if refused else 0
            if self._comments_strikes >= COMMENTS_BREAKER_STRIKES:
                self._comments_off = True
        return result

    def _history(self, job):
        """One RFI's activity log and/or comments (only the parts that are due)."""
        row, act_sig, com_sig = job
        rid = row["id"]
        act = self._fetch(self.acc.rfi_activities, rid) if act_sig else None
        if not com_sig or (act is not None and act[0] == "inaccessible"):
            com = None
        elif has_no_comments(row):
            com = ("ok", [])  # ACC says there are none: no call
        else:
            com = self._comments(rid)
        return rid, act_sig, act, com_sig, com

    def _save_history(self, people, companies, results, comments) -> bool:
        """One chunk's writes. A batch the database refuses skips only itself (warning)."""
        try:
            if people:
                self.add("people_changed", self.store.merge_people(
                    self.pid, people, "activity", companies=companies))
            self.store.set_activity_log(self.pid, results)
            self.store.set_rfi_comments(self.pid, comments)
            return True
        except Fenced:
            raise
        except Exception:  # noqa: BLE001 - retried next run
            logger.exception("sync %s %s: saving activity/comments failed", self.pid, self.kind)
            return False

    def _harvest_names(self, rid: str, entries: list) -> None:
        try:
            fields, options = history_names.harvest(entries)
        except Exception:  # noqa: BLE001 - names are best-effort
            logger.exception("sync %s: names in the activity log of %s skipped", self.pid, rid)
            return
        self.history_fields = history_names.merge_latest(self.history_fields, fields)
        self.history_options = history_names.merge_latest(self.history_options, options)
        try:
            parties = history_names.party_names(entries)
        except Exception:  # noqa: BLE001 - names are best-effort
            logger.exception("sync %s: company / role names in the activity log of %s skipped",
                             self.pid, rid)
            return
        if any(parties.values()):
            self.history_parties = history_names.merge_party_names(self.history_parties,
                                                                   parties)

    def _with_nya_now(self, row: dict, user_id: str | None) -> bool:
        """Group 1 on current data: open and NYA involved now (`involved_fn`, else the fallback
        rule: assigned to the connected ACC user). A rule that raises counts as not (crawl order
        only); the first failure of a run is logged with its traceback, so a broken rule is seen."""
        if not _is_open(row):
            return False
        if self.involved_fn is None:
            return is_candidate(extract_columns(row), False, user_id)
        try:
            return bool(self.involved_fn(row))
        except Exception:  # noqa: BLE001 - ordering only
            if not self._involved_failed_logged:
                self._involved_failed_logged = True
                logger.warning("sync %s/%s: received rule failed on an RFI (crawl order only; "
                               "logged once per run)", self.pid, self.kind, exc_info=True)
            return False

    def crawl_activities(self, rows: list[dict], first=(), *, cap: int | None = None,
                         budget: float | None = None,
                         stop: Callable[[list[str]], bool] | None = None) -> list[str]:
        """Read the activity logs and comments of `rows` whose `updatedAt` (comments: also
        `commentsCount`) changed since the last read, or that were never stored in full (a
        gradual backfill): with NYA now (group 1) first, then in scope, then newest first,
        within the per-run cap and time budget. Activity entries and comments are stored per
        RFI (replaced when re-read); names (and companies) are merged as source "activity"; the
        earliest assignment to the connected ACC user is stored as the RFI's "received by NYA"
        time; custom field/option names are harvested (`record_history_names`; the stored,
        trimmed entries keep them too, which `catalog_cli names-from-history` reads). A failed
        part is retried next run and costs only a warning. Ids in `first` (marked stale: changed
        without a new `updatedAt`) lead the order. Incremental crawls: up to half the cap keeps
        that order for stale and with-NYA-now RFIs (a changed with-NYA RFI is not pushed out by
        never-tried ones); the rest goes oldest `history_attempted_at` first (never tried
        first; an RFI is stamped when a read of it starts, read or failed). Full crawls and
        history backfills go strictly oldest attempt first (no reserved slots: persistent
        priority failures would fill the first chunk and trip `stop` every run), so persistent
        failures rotate behind the rest instead of filling each run. `cap` / `budget` override the run kind's
        defaults; `stop(ids tried so far)`, asked after each chunk, ends the crawl early.
        Returns the ids it tried (read, failed or unsaved)."""
        user_id = (self.store.get_acc_identity(self.pid) or {}).get("user_id")
        due = history_due(self.store, self.pid, rows)
        if not due:
            return []
        full = self.kind == "full"
        if cap is None:
            cap = FULL_ACTIVITY_MAX_RFIS if full else INCREMENTAL_ACTIVITY_MAX_RFIS
        due.sort(key=lambda j: (str(j[0].get("updatedAt") or ""), j[0]["id"]), reverse=True)
        # with NYA now (group 1: open + the received rule on current data) first, then the
        # project scope (usable scope), then the rest, newest first within each
        nya = {j[0]["id"] for j in due if self._with_nya_now(j[0], user_id)}
        due.sort(key=lambda j: (0 if j[0]["id"] in nya else 1,
                                0 if self.scoped and self.scope_fn(j[0]) else 1))
        if first:
            due.sort(key=lambda j: 0 if j[0]["id"] in first else 1)  # stale history first
        # incremental: half the cap keeps that order for stale / with-NYA RFIs; the rest (all
        # of it for full crawls / backfills) goes oldest attempt first (never tried first), the
        # order above among equal attempts: an RFI that keeps failing moves behind every RFI
        # not tried since, so neither the cap / budget nor a failure stop (`stop`) keeps
        # retrying the same few
        # incremental: reopened RFIs whose current round only the sync saw lead the reserved
        # slots (until their log confirms the round they are kept with NYA, not answered);
        # never in full crawls / backfills (a failing one would trip `stop` every run)
        unconfirmed = set() if full else set(self.store.unconfirmed_round_ids(self.pid))
        if unconfirmed:
            due.sort(key=lambda j: 0 if j[0]["id"] in unconfirmed else 1)
        lead = [] if full else [
            j for j in due if j[0]["id"] in first or j[0]["id"] in nya
            or j[0]["id"] in unconfirmed][:cap // 2]
        lead_ids = {j[0]["id"] for j in lead}
        rest = [j for j in due if j[0]["id"] not in lead_ids]
        tried_at = self.store.history_attempted(self.pid, [j[0]["id"] for j in rest])
        rest.sort(key=lambda j: (1, tried_at[j[0]["id"]]) if j[0]["id"] in tried_at else (0,))
        due = lead + rest
        if budget is None:
            budget = FULL_ACTIVITY_BUDGET_SECONDS if full else INCREMENTAL_ACTIVITY_BUDGET_SECONDS
        deadline = time.monotonic() + budget
        limit = min(cap, len(due))
        done = failed = com_done = com_failed = unsaved = found = found_v2 = unparseable = 0
        tried: list[str] = []
        i = 0
        while i < limit and time.monotonic() < deadline:
            self.guard()
            chunk = due[i:min(i + CRAWL_CHUNK, limit)]
            i += len(chunk)
            people: dict[str, str] = {}
            companies: dict[str, str] = {}
            results: dict[str, tuple[str, datetime | None, list[dict]]] = {}
            comments: dict[str, tuple[str, list[dict]]] = {}
            received_v2: dict[str, tuple[datetime | None, str]] = {}
            hidden: set[str] = set()
            outcomes = list(self.executor.map(self._history, chunk))
            numbers = {j[0]["id"]: _rfi_label(j[0]) for j in chunk}  # log text: no ACC ids
            # an attempt = a read that started (not a comments part the breaker skipped)
            started = [rid for rid, _, act, _, com in outcomes
                       if act is not None or (com is not None and com[0] != "skipped")]
            if started:
                self.store.set_history_attempted(self.pid, started)
            for rid, act_sig, act, com_sig, com in outcomes:
                tried.append(rid)
                if act is not None:
                    kind, data = act
                    if kind == "inaccessible":
                        hidden.add(rid)
                    elif kind == "failed":
                        logger.warning("sync %s: activity log of %s failed: %s", self.pid, rid,
                                       data)
                        failed += 1
                    else:
                        entries = data if kind == "ok" else []
                        names, comps = harvest_people(entries)  # full snapshots: more names
                        people.update(names)
                        companies.update(comps)
                        self._harvest_names(rid, entries)  # field/option names
                        trimmed, bad = trim_activity_checked(entries, where=numbers[rid])
                        unparseable += bad
                        kept = json_safe(trimmed)
                        results[rid] = (act_sig, received_at(entries, user_id), kept)
                        if self.received is not None:  # v2 from what is stored, as re-derived
                            compiled, def_hash = self.received
                            received_v2[rid] = (chistory.received_at(kept, compiled), def_hash)
                if com is not None:
                    kind, data = com
                    if kind == "failed":
                        logger.warning("sync %s: comments of %s failed: %s", self.pid, rid, data)
                        com_failed += 1
                    elif kind != "skipped":
                        comments[rid] = (com_sig, json_safe(data) if kind == "ok" else [])
            if self._save_history(people, companies, results, comments):
                with self._mu:
                    self.logs_saved.update(results)
                done += len(results)
                com_done += len(comments)
                found += sum(1 for _, at, _ in results.values() if at is not None)
                found_v2 += sum(1 for at, _ in received_v2.values() if at is not None)
                if received_v2:
                    try:
                        self.store.set_received_v2(self.pid, received_v2)
                    except Exception:  # noqa: BLE001 - the sync-end re-derivation retries
                        logger.exception("sync %s %s: received v2 not saved", self.pid,
                                         self.kind)
            else:
                unsaved += len(set(results) | set(comments))
            if hidden:
                try:
                    self.store.set_history_inaccessible(self.pid, hidden)
                    self.inaccessible |= hidden
                except Fenced:
                    raise
                except Exception:  # noqa: BLE001 - retried next run (still unread)
                    logger.exception("sync %s %s: history-inaccessible marks not saved",
                                     self.pid, self.kind)
                    unsaved += len(hidden)
            if stop is not None and stop(tried):
                break
        self.add("activity_rfis", done)
        self.add("comment_rfis", com_done)
        self.add("activities_pending", len(due) - i)
        if found:
            self.add("received_found", found)
        if found_v2:
            self.add("received_v2_found", found_v2)
        if self.inaccessible:
            self.counts["history_inaccessible"] = len(self.inaccessible)
        if failed:
            self.add("activity_failed", failed)
            self.warn(f"activity log: {failed} RFI(s) could not be read (retried next run)")
        if unparseable:
            self.add("activity_unparseable", unparseable)
            self.warn(f"activity log: {unparseable} entr{'y' if unparseable == 1 else 'ies'} "
                      "could not be read (unexpected format) and were left out")
        if com_failed:
            self.add("comment_failed", com_failed)
            self.warn(f"comments: {com_failed} RFI(s) could not be read (retried next run)")
        if self._comments_off:
            self.warn(f"comments: ACC refused {COMMENTS_BREAKER_STRIKES} requests in a row;"
                      " not read for the rest of this run")
        if unsaved:
            self.add("history_unsaved", unsaved)
            self.warn(f"activity/comments: {unsaved} RFI(s) could not be saved"
                      " (retried next run)")
        return tried


# last path segment of a truncated ACC list (client.truncations key) -> plain words
_TRUNCATED_WORDS = {"activities": "activity logs", "comments": "comments",
                    "attachments": "attachment records", "contents": "attachment folders",
                    "projects": "project lists"}


def _truncations(acc) -> dict[str, int] | None:
    """A copy of the client's page-cap cuts per path template (`AccClient.truncations`), or None
    for a client without them (fakes, wrappers)."""
    counter = getattr(acc, "truncations", None)
    if counter is None:
        return None
    return dict(counter)  # one C-level copy (no Python iteration racing the client's threads)


def _rfi_label(row: dict) -> str:
    """An RFI for log text: its number, never its ACC id."""
    number = row.get("customIdentifier")
    return f"RFI {number}" if number else "an RFI"


def _no_view_permission(e: AccError) -> bool:
    """ACC's 403 for an RFI the connected account can't see (body title NO_VIEW_PERMISSION)."""
    if e.status != 403:
        return False
    try:
        body = json.loads(e.body or "")
    except ValueError:
        return False
    title = body.get("title") if isinstance(body, dict) else None
    return isinstance(title, str) and title.strip().lower() == NO_VIEW_PERMISSION


def history_due(store: Store, project_id: str, rows: list[dict]
                ) -> list[tuple[dict, str | None, str | None]]:
    """(row, activity signature or None, comments signature or None) of the `rows` whose
    activity log and/or comments are due: never stored in full, or stored under another
    signature (incl. STALE_SIGNATURE). Inaccessible history is always retried; draft/void
    rows are excluded. None = that part is current (or has no signature)."""
    wanted: dict[str, tuple[dict, str | None, str | None]] = {}
    for r in rows:
        if r.get("id") and r.get("status") not in IGNORED_STATUSES:
            wanted[r["id"]] = (r, activity_signature(r), comments_signature(r))
    if not wanted:
        return []
    stored = store.get_history_signatures(project_id, list(wanted))
    hidden = set(store.history_unread_ids(project_id, inaccessible=True))
    due = []
    for rid, (r, act_sig, com_sig) in wanted.items():
        have_act, have_com = stored.get(rid, (None, None))
        # Even a stored row without updatedAt must retry an explicit permission refusal.
        activity = (act_sig or STALE_SIGNATURE) if rid in hidden else (
            act_sig if act_sig and act_sig != have_act else None)
        job = (r, activity,
               com_sig if com_sig and com_sig != have_com else None)
        if job[1] or job[2]:
            due.append(job)
    return due


def _effective_kind(store: Store, project_id: str, mode: str) -> tuple[str, datetime | None]:
    if mode == "full":
        return "full", None
    full = store.get_sync_state(project_id, "full") or {}
    inc = store.get_sync_state(project_id, "incremental") or {}
    watermark = inc.get("watermark")
    if not full.get("last_success_at") or watermark is None:
        return "full", None  # no successful full yet (or no watermark): run full instead
    return "incremental", watermark


KIND_NOT_ENABLED = "kind_not_enabled"  # a public error code (`api_deps.PUBLIC_ERROR_CODES`)
RFIS_OFF_TEXT = "RFIs are turned off for this project"


def _rfis_off(store: Store, project_id: str) -> bool:
    """The project has RFIs switched off (a deleted project is left to the other checks)."""
    project = store.get_project(project_id)
    return project is not None and item_kinds.RFI not in item_kinds.enabled_kinds(project)


def _pick_still_valid(store: Store, project_id: str, expect_platform) -> bool:
    """Under the sync lock (a changed pick is refused while it is held): the project is still
    syncable and its stored platform project is the one the client was built for."""
    project = store.get_project(project_id)
    if not is_syncable(project, store.get_acc_identity(project_id)):
        return False
    stored = (project.get("connector_settings") or {}).get("project_id")
    return normalize_platform_project_id(stored) == normalize_platform_project_id(
        expect_platform)


def _run_locked(acc: AccLike, store: Store, project_id: str, mode: str, lock: SyncLock,
                now: Callable[[], datetime], max_attempts: int,
                allow_full_fallback: bool = True, lookups: bool = True, *,
                expect_platform, trigger: str = "cli") -> dict:
    if _rfis_off(store, project_id):
        # RFIs switched off after the job was queued: nothing read, nothing written
        logger.info("sync %s %s skipped: RFIs are turned off", project_id, mode)
        return _result("skipped", mode, error=KIND_NOT_ENABLED)
    if expect_platform is not NO_PICK_CHECK and not _pick_still_valid(
            store, project_id, expect_platform):
        # the pick or identity changed after the gate passed: write nothing (no sync_state,
        # which would lock an unverified pick); "skipped" leaves the back-off unchanged
        logger.info("sync %s %s skipped: platform project or account changed", project_id,
                    mode)
        return _result("skipped", mode, error=PLATFORM_PICK_CHANGED)
    kind, watermark = _effective_kind(store, project_id, mode)
    if kind != mode and not allow_full_fallback:
        logger.info("sync %s incremental skipped: no successful full sync yet", project_id)
        return _result("skipped", mode, error=FULL_SYNC_REQUIRED)
    run_start = now()
    t0 = time.monotonic()
    store.start_sync(project_id, kind)
    run_id = _safe_history("begin", store.begin_sync_run, project_id, kind, trigger,
                           APP_VERSION)
    token = obs.sync_run.set(run_id)  # this thread's log lines join the run row
    try:
        return _run_body(acc, store, project_id, kind, lock, now, max_attempts, lookups,
                         watermark, run_start, t0, run_id)
    finally:
        obs.sync_run.reset(token)


def _run_body(acc: AccLike, store: Store, project_id: str, kind: str, lock: SyncLock,
              now: Callable[[], datetime], max_attempts: int, lookups: bool, watermark,
              run_start: datetime, t0: float, run_id: int | None) -> dict:
    executor = ThreadPoolExecutor(DETAIL_WORKERS, thread_name_prefix="acc-detail")
    # the on-open refresh (no lookups) re-derives fewer received dates: it is awaited by a page
    run = _Run(acc, store, project_id, kind, lock, max_attempts, executor, now,
               REDERIVE_LIMIT if lookups else ON_OPEN_REDERIVE_LIMIT,
               background=lookups)
    error: str | None = None
    verified = False
    try:
        run.gen = acc.credentials_version()
        run.load_scope()  # DB only: the scope every upsert materialises (all modes)
        run.snapshot_types()
        verified = run.full() if kind == "full" else run.incremental(watermark)
        if lookups:  # off for the on-open refresh: names/folders/activities come from background syncs
            run.lookups()
        run.record_fields(run_start)  # DB only and cheap: also on the on-open refresh
        run.record_history_names()  # after the fields: names land on rows recorded just now
        run.refresh_scope()  # re-scope on a changed scope hash, then received v2 re-derivation
        run.plan_rounds(run_start)  # review rounds of the RFIs this run wrote (DB only)
        run.autofill()  # auto-filled NYA columns (DB only, after the rounds)
        run.guard()  # still the same connection before publishing a watermark
    except ProjectGone:
        logger.info("sync %s %s stopped: project deleted", project_id, kind)
        error = PROJECT_DELETED
    except Fenced as e:
        logger.error("sync %s %s fenced: %s", project_id, kind, e)
        error = "fenced"
    except AccAuthExpired:
        logger.warning("sync %s %s: ACC disconnected (an admin must connect ACC)", project_id, kind)
        error = "acc_disconnected"
    except Exception as e:  # noqa: BLE001 - recorded in sync_state, never crashes the caller
        logger.exception("sync %s %s failed", project_id, kind)
        error = error_text(e, limit=MAX_ERROR_LEN)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    run.note_truncations()
    run.counts["changed"] = run.changed()
    status = "error" if error else ("warning" if run.warnings else "ok")
    new_watermark = run_start if (verified and not error) else None
    run.durations["total"] = int((time.monotonic() - t0) * 1000)
    store.finish_sync(project_id, kind, status, run.counts, run.warnings, error, new_watermark)
    if kind == "full" and new_watermark is not None:
        # a verified full sync also restarts the incremental window from its start
        store.finish_sync(project_id, "incremental", status, run.counts, run.warnings, None,
                          new_watermark)
    if run_id is not None:
        _safe_history("finish", store.finish_sync_run, run_id,
                      "interrupted" if error == PROJECT_DELETED else status,
                      run.counts["changed"], run.counts, run.warnings, error, run.durations)
    if error == PROJECT_DELETED:
        status = "skipped"  # leaves the back-off as it is; nothing lists the project again
    return _result(status, kind, run.counts, run.warnings, run.durations, error, run_id)


def run_sync(acc: AccLike, store: Store, project_id: str, mode: str, *,
             lock: SyncLock | None = None, now: Callable[[], datetime] | None = None,
             max_attempts: int = DEFAULT_MAX_ATTEMPTS, allow_full_fallback: bool = True,
             lookups: bool = True, expect_platform, trigger: str = "cli") -> dict:
    """Run one sync. Returns `{"status": "ok"|"warning"|"error"|"skipped", "mode", "counts",
    "warnings", "durations_ms", "error", "changed"}`. `mode` "incremental" runs a full sync
    when no full sync has succeeded yet; the result's `mode` is the kind actually run. With
    `allow_full_fallback=False` it returns `"skipped"` with error `"full_sync_required"`
    instead (the on-open refresh never runs a full sync). `lookups=False` skips the people /
    locations / attachment-folder / activity-log reads so the on-open refresh stays fast, and
    re-derives at most `ON_OPEN_REDERIVE_LIMIT` received dates (else `REDERIVE_LIMIT`).
    `expect_platform` (the platform project id `acc` was built for): once the lock is held,
    a project no longer syncable or whose stored platform project differs returns `"skipped"`
    with error `"platform_project_changed"` and writes nothing. Required: `NO_PICK_CHECK`
    skips the re-check (tests only). A run that got past those checks is recorded in
    `sync_runs` (`trigger`: what started it); the result's `runId` is its row id (None when
    skipped or the history write failed)."""
    if mode not in SYNC_KINDS:
        raise ValueError(f"invalid sync mode {mode!r}")
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    clock = now or _utcnow
    if lock is not None:
        return _run_locked(acc, store, project_id, mode, lock, clock, max_attempts,
                           allow_full_fallback, lookups, expect_platform=expect_platform,
                           trigger=trigger)
    with store.try_sync_lock(project_id) as held:
        if held is None:
            logger.info("sync %s %s skipped: another sync holds the lock", project_id, mode)
            return _result("skipped", mode)
        return _run_locked(acc, store, project_id, mode, held, clock, max_attempts,
                           allow_full_fallback, lookups, expect_platform=expect_platform,
                           trigger=trigger)


# ====================================================================== attachment backfill

BACKFILL_BATCH = 200  # folders per lock hold (~1 min): scheduled syncs run in between
BACKFILL_BATCH_BUDGET_SECONDS = 300.0
BACKFILL_MAX_BATCHES = 1000
BACKFILL_LOCK_WAIT_SECONDS = 300.0  # per acquisition: a scheduled sync may hold the lock
BACKFILL_LOCK_RETRY_SECONDS = 10.0
BACKFILL_ABORT_MIN_FOLDERS = 4  # abort when > half of a batch's records reads fail (>= this)
# pause with the lock released between batches: the scheduler and the on-open refresh try the
# lock once (a busy lock = skipped), so they need a real gap to keep the views fresh
BACKFILL_YIELD_SECONDS = 90.0
SEARCH_COUNT_MISMATCH = "search_count_mismatch"


def _due_count(store: Store, project_id: str, rows: list[dict]) -> int:
    sigs = {r["id"]: crawl_signature(r) for r in rows if r.get("id")}
    sigs = {k: v for k, v in sigs.items() if v}
    stored = store.get_crawl_signatures(project_id, ids=list(sigs)) if sigs else {}
    return sum(1 for rid, sig in sigs.items() if stored.get(rid) != sig)


def acquire_sync_lock(store: Store, project_id: str, sleep: Callable[[float], None],
                      wait: float, retry: float, *, checkout_timeout: float | None = None):
    """(context manager, held lock) of the project's sync lock, polling every `retry` seconds
    for up to `wait` seconds while another sync / backfill / rule save holds it; (None, None)
    if it never came free. `checkout_timeout`: passed to `try_sync_lock` (a lock connection
    not available in time counts as busy). The caller exits the context manager to release
    it."""
    waited = 0.0
    while True:
        cm = store.try_sync_lock(project_id, timeout=checkout_timeout)
        held = cm.__enter__()
        if held is not None:
            return cm, held
        cm.__exit__(None, None, None)
        if waited >= wait:
            return None, None
        logger.info("project %s: another session holds the sync lock; waiting", project_id)
        sleep(retry)
        waited += retry


@contextmanager
def waiting_sync_lock(store: Store, project_id: str, sleep: Callable[[float], None],
                      wait: float, retry: float, *, checkout_timeout: float | None = None):
    """`acquire_sync_lock` as a `with` block: yields the held lock, or None if it never came
    free; released on exit."""
    cm, held = acquire_sync_lock(store, project_id, sleep, wait, retry,
                                 checkout_timeout=checkout_timeout)
    if held is None:
        yield None
        return
    try:
        yield held
    finally:
        cm.__exit__(None, None, None)


def backfill_attachments(acc: AccLike, store: Store, project_id: str, *, expect_platform,
                         batch: int = BACKFILL_BATCH, now: Callable[[], datetime] | None = None,
                         sleep: Callable[[float], None] = time.sleep,
                         yield_seconds: float = BACKFILL_YIELD_SECONDS) -> dict:
    """One-off: read the attachment folders + records of every RFI whose crawl signature is
    not current (e.g. after `CRAWL_SIGNATURE_VERSION` changed), `batch` at a time.

    Signatures are computed from ACC search rows (one read-only paging pass, the same rows a
    full sync hashes), never from stored rows, so the next syncs agree on what is current.
    Each batch takes the project's sync lock, waiting up to BACKFILL_LOCK_WAIT_SECONDS for a
    running sync, re-checks the platform pick like `run_sync`, is fenced like a sync and
    releases the lock. Each RFI is tried at most once per call. When more than half of a
    batch's records reads fail, it stops (`records_failing`): nothing is marked read.
    Between batches the lock is released for `yield_seconds`. A search pass whose row count
    never matched ACC's total ends `incomplete` (`search_count_mismatch`). Writes no
    sync_state. Returns {"status": ok|warning|incomplete|skipped|error, "batches",
    "counts" (attachments_pending = RFIs still due, None when unknown), "warnings", "error"};
    `incomplete` = RFIs still due (or the lock never came free)."""
    clock = now or _utcnow
    counts: dict = {"attachments_pending": None}
    warnings: list[str] = []
    tried: set[str] = set()
    rows: list[dict] | None = None
    verified = True
    batches = 0

    def result(status: str, error: str | None = None) -> dict:
        if rows is not None:
            counts["attachments_pending"] = _due_count(store, project_id, rows)
            if status in ("ok", "warning") and counts["attachments_pending"]:
                status = "incomplete"
        if status in ("ok", "warning") and not verified:
            status, error = "incomplete", SEARCH_COUNT_MISMATCH
        return {"status": status, "batches": batches, "counts": counts, "warnings": warnings,
                "error": error}

    while batches < BACKFILL_MAX_BATCHES:
        if batches and yield_seconds > 0:
            sleep(yield_seconds)
        with waiting_sync_lock(store, project_id, sleep, BACKFILL_LOCK_WAIT_SECONDS,
                               BACKFILL_LOCK_RETRY_SECONDS) as held:
            if held is None:
                return result("incomplete", "locked")
            executor = ThreadPoolExecutor(DETAIL_WORKERS, thread_name_prefix="acc-backfill")
            run = _Run(acc, store, project_id, "full", held, executor=executor, now=clock,
                       max_attempts=DEFAULT_MAX_ATTEMPTS)
            error = None
            try:
                if _rfis_off(store, project_id):  # turned off since the last batch
                    return result("skipped", KIND_NOT_ENABLED)
                if expect_platform is not NO_PICK_CHECK and not _pick_still_valid(
                        store, project_id, expect_platform):
                    return result("skipped", PLATFORM_PICK_CHANGED)
                run.gen = acc.credentials_version()
                if rows is None:
                    seen, verified = run.page_verified({}, "createdAt", "backfill",
                                                          upsert=False)
                    rows = list(seen.values())
                tried.update(run.crawl_attachments(
                    [r for r in rows if r.get("id") not in tried], cap=batch,
                    budget=BACKFILL_BATCH_BUDGET_SECONDS))
            except Fenced as e:
                error = "fenced"
                logger.error("backfill %s fenced: %s", project_id, e)
            except AccAuthExpired:
                error = "acc_disconnected"
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
        batches += 1
        run.note_truncations()  # before the counts are summed (acc_truncated)
        for k, v in run.counts.items():
            if (k.startswith("attachment") and k != "attachments_pending") \
                    or k in ("people_changed", "acc_truncated"):
                counts[k] = counts.get(k, 0) + int(v or 0)
        warnings.extend(run.warnings)
        if error:
            return result("error", error)
        done = int(run.counts.get("attachment_folders", 0))
        retry = int(run.counts.get("attachment_records_retry", 0))
        logger.info("backfill %s: batch %d read %d folders", project_id, batches, done)
        if done >= BACKFILL_ABORT_MIN_FOLDERS and retry * 2 > done:
            warnings.append(f"attachment records could not be read for {retry} of {done} RFIs "
                            "in the last batch: stopped")
            return result("error", "records_failing")
        if not done or not run.counts.get("attachments_pending"):
            break
    return result("warning" if warnings else "ok")


# ====================================================================== history backfill

HISTORY_BACKFILL_BATCH = 200  # RFIs per lock hold (~1 min at 8 concurrent ACC calls)
HISTORY_BACKFILL_BATCH_BUDGET_SECONDS = 600.0
# another backfill may hold the lock batch after batch (it re-takes it within milliseconds)
HISTORY_BACKFILL_LOCK_WAIT_SECONDS = 1800.0
HISTORY_BACKFILL_LOCK_RETRY_SECONDS = 2.0
HISTORY_BACKFILL_ABORT_MIN = 4  # abort when > half of a batch (>= this many RFIs) fails
_HISTORY_COUNTS = ("activity_rfis", "comment_rfis", "activity_failed", "comment_failed",
                   "history_unsaved", "people_changed", "names_from_history",
                   "names_cleared_from_history", "received_found", "received_v2_found",
                   "activity_unparseable", "acc_truncated")


def backfill_history(acc: AccLike, store: Store, project_id: str, *, expect_platform,
                     batch: int = HISTORY_BACKFILL_BATCH,
                     now: Callable[[], datetime] | None = None,
                     sleep: Callable[[float], None] = time.sleep,
                     yield_seconds: float = BACKFILL_YIELD_SECONDS) -> dict:
    """One-off: read the activity log and comments of every RFI whose stored history is not
    current (never read, read under another `updatedAt` / `commentsCount`, or marked stale),
    `batch` at a time, doing per RFI exactly what the sync's activity crawl does
    (`_Run.crawl_activities`: trimmed log + comments stored, names merged as "activity",
    received-by-NYA dates (v1 and v2) derived, custom field/option names harvested and
    recorded per batch, stale marks cleared by the new signatures; stale RFIs first).

    Signatures come from ACC search rows (one read-only paging pass, as a full sync hashes
    them), so the next syncs find nothing due; stored unread live RFIs the search omits
    (never draft/void ones: ignored) are added by id (`_Run.unread_rows_by_id`, at most
    HISTORY_BY_ID_MAX per call; the rest count as pending). An RFI ACC refuses with "no view
    permission on rfi" is marked
    history-inaccessible (`history_inaccessible`), never pending nor failed. Each batch takes
    the project's sync lock (polling up to HISTORY_BACKFILL_LOCK_WAIT_SECONDS while a sync or
    another backfill holds it), re-checks the platform pick like `run_sync`, is fenced like a sync and releases the
    lock, pausing `yield_seconds` before the next. Each RFI is tried at most once per call;
    one still due after its batch failed (5xx, timeout, 401/403, refused comments, not saved)
    and is retried by the next call. When more than half of the RFIs tried in a batch so far
    fail (checked after every chunk) it stops (`history_failing`). A search pass whose row
    count never matched ACC's total ends `incomplete` (`search_count_mismatch`). Writes no
    sync_state. Returns {"status":
    ok|warning|incomplete|skipped|error, "batches", "counts" (history_pending = RFIs still
    due, None when unknown; history_failed; the crawl's counts), "warnings", "error"}."""
    clock = now or _utcnow
    counts: dict = {"history_pending": None, "history_failed": 0}
    warnings: list[str] = []
    tried: set[str] = set()
    hidden: set[str] = set()  # ACC: no view permission (marked inaccessible, not pending)
    left = 0  # unread RFIs the search omits over the by-id cap (the next call reads them)
    rows: list[dict] | None = None
    verified = True
    batches = 0

    def due(subset) -> int:
        """How many of `subset` (rows) are still due, leaving out the inaccessible ones."""
        return sum(1 for r, _, _ in history_due(store, project_id, list(subset))
                   if r["id"] not in hidden)

    def result(status: str, error: str | None = None) -> dict:
        if hidden:
            counts["history_inaccessible"] = len(hidden)
        if rows is not None:
            counts["history_pending"] = due(rows) + left
            if status in ("ok", "warning") and counts["history_pending"]:
                status = "incomplete"
        if status in ("ok", "warning") and not verified:
            status, error = "incomplete", SEARCH_COUNT_MISMATCH
        return {"status": status, "batches": batches, "counts": counts, "warnings": warnings,
                "error": error}

    def failing(ids) -> int:
        """How many of `ids` (tried) are still due; 0 when too few to judge or most read."""
        if len(ids) < HISTORY_BACKFILL_ABORT_MIN:
            return 0
        want = set(ids) - hidden
        if len(want) < HISTORY_BACKFILL_ABORT_MIN:
            return 0
        failed = due(r for r in rows if r["id"] in want)
        return failed if failed * 2 > len(want) else 0

    while batches < BACKFILL_MAX_BATCHES:
        if batches and yield_seconds > 0:
            sleep(yield_seconds)
        with waiting_sync_lock(store, project_id, sleep, HISTORY_BACKFILL_LOCK_WAIT_SECONDS,
                               HISTORY_BACKFILL_LOCK_RETRY_SECONDS) as held:
            if held is None:
                return result("incomplete", "locked")
            executor = ThreadPoolExecutor(DETAIL_WORKERS, thread_name_prefix="acc-history")
            run = _Run(acc, store, project_id, "full", held, executor=executor, now=clock,
                       max_attempts=DEFAULT_MAX_ATTEMPTS)
            error = None
            read: list[str] = []
            try:
                if _rfis_off(store, project_id):  # turned off since the last batch
                    return result("skipped", KIND_NOT_ENABLED)
                if expect_platform is not NO_PICK_CHECK and not _pick_still_valid(
                        store, project_id, expect_platform):
                    return result("skipped", PLATFORM_PICK_CHANGED)
                run.gen = acc.credentials_version()
                run.load_scope()  # DB only: crawl order + the received-by definition (v2 dates)
                if rows is None:
                    seen, verified = run.page_verified({}, "createdAt", "backfill",
                                                          upsert=False)
                    # stored unread RFIs the search omits (never draft/void): read by id, capped
                    rows = list(seen.values()) + run.unread_rows_by_id(set(seen))
                    counts["history_by_id"] = run.counts["history_by_id"]
                    left = run.counts["history_by_id_left"]
                read = run.crawl_activities(
                    [r for r in rows if r.get("id") not in tried],
                    first=store.stale_history_ids(project_id), cap=batch,
                    budget=HISTORY_BACKFILL_BATCH_BUDGET_SECONDS,
                    stop=lambda ids: failing(ids) > 0)
                tried.update(read)
                hidden |= run.inaccessible
                run.record_history_names()
                run.plan_rounds(None)  # review rounds from the logs this batch stored
            except Fenced as e:
                error = "fenced"
                logger.error("history backfill %s fenced: %s", project_id, e)
            except AccAuthExpired:
                error = "acc_disconnected"
            except Exception as e:  # noqa: BLE001 - reported with the counts so far
                logger.exception("history backfill %s failed", project_id)
                error = error_text(e, limit=MAX_ERROR_LEN)
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
        batches += 1
        run.note_truncations()  # before the counts are summed (acc_truncated)
        for k in _HISTORY_COUNTS:
            if run.counts.get(k):
                counts[k] = counts.get(k, 0) + int(run.counts[k])
        warnings.extend(run.warnings)
        hidden |= run.inaccessible
        ids = set(read) - hidden
        failed = due(r for r in rows or () if r["id"] in ids)
        counts["history_failed"] += failed
        if error:
            return result("error", error)
        logger.info("history backfill %s: batch %d read %d RFIs (%d failed)", project_id,
                    batches, len(read), failed)
        if len(ids) >= HISTORY_BACKFILL_ABORT_MIN and failed * 2 > len(ids):
            warnings.append(f"activity log / comments could not be read for {failed} of "
                            f"{len(ids)} RFIs in the last batch: stopped")
            return result("error", "history_failing")
        if not read or not run.counts.get("activities_pending"):
            break
    return result("warning" if warnings else "ok")


# ====================================================================== CLI

class RfisOff(Exception):
    """The CLI's project has RFIs switched off (the CLI reads RFIs only): exit 2."""


def _build(project_id: str):
    """Settings, migrated pool (max_size=2), Postgres store and the project's ACC client.
    Returns (acc, store, pool, platform_id) - the platform project the client was built
    for, re-checked by every sync under the lock. RFIs switched off -> RfisOff (pool
    closed, no client built, nothing read from ACC)."""
    from backend.acc.client import AccClient
    from backend.pg_store import open_store
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    store, pool = open_store(settings)
    try:
        project = store.get_project(project_id)
        if project is None:
            raise ValueError(f"project {project_id!r} not found")
        if item_kinds.RFI not in item_kinds.enabled_kinds(project):
            raise RfisOff(project_id)
        platform = (project.get("connector_settings") or {}).get("project_id")
        return AccClient(settings, store, project_id, platform), store, pool, platform
    except BaseException:
        pool.close()
        raise


def _say_rfis_off() -> int:
    print(f"{RFIS_OFF_TEXT}: nothing read (turn RFIs on in Project setup -> Document types)",
          file=sys.stderr, flush=True)
    return 2


def _backfill_history_cli(project_id: str, opts: dict) -> int:
    try:
        acc, store, pool, platform = _build(project_id)
    except RfisOff:
        return _say_rfis_off()
    try:
        result = backfill_history(acc, store, project_id, expect_platform=platform, **opts)
    finally:
        pool.close()
    print(json.dumps(result, default=str), flush=True)
    if result.get("error") == KIND_NOT_ENABLED:  # RFIs turned off between batches
        return _say_rfis_off()
    c = result.get("counts") or {}
    pending = c.get("history_pending")
    print(f"history backfill {result['status']}: read {c.get('activity_rfis', 0)} "
          f"(comments {c.get('comment_rfis', 0)}), failed {c.get('history_failed', 0)}, "
          f"pending {'unknown' if pending is None else pending}, "
          f"not visible to the ACC account {c.get('history_inaccessible', 0)}, "
          f"names learned {c.get('names_from_history', 0)}, "
          f"received dates {c.get('received_found', 0)} (v2 {c.get('received_v2_found', 0)}), "
          f"batches {result.get('batches', 0)}", flush=True)
    if result["status"] in ("ok", "warning"):
        return 0
    print(f"history backfill {result['status']} ({result.get('error') or 'not finished'}): "
          f"{'an unknown number of' if pending is None else pending} RFIs still pending; "
          "run it again later", file=sys.stderr, flush=True)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.sync",
                                     description="Sync ACC RFIs into Postgres.")
    parser.add_argument("--project", required=True, help="the project id")
    parser.add_argument("--mode", choices=SYNC_KINDS)
    parser.add_argument("--backfill-attachments", action="store_true",
                        help="one-off: read every RFI's attachment folder and records whose "
                             "crawl is not current, in batches under the sync lock")
    parser.add_argument("--backfill-history", action="store_true",
                        help="one-off: read every RFI's activity log and comments whose stored "
                             "copy is not current, in batches under the sync lock")
    parser.add_argument("--batch", type=int, default=None, metavar="N",
                        help=f"backfills: RFIs per lock hold (default {BACKFILL_BATCH})")
    parser.add_argument("--yield-seconds", type=float, default=None, metavar="SECONDS",
                        help="backfills: pause with the lock released between batches, so "
                             "scheduled syncs and on-open refreshes run "
                             f"(default {BACKFILL_YIELD_SECONDS:g})")
    parser.add_argument("--every", type=float, default=None, metavar="SECONDS",
                        help="repeat forever with this pause; errors are logged, never fatal")
    parser.epilog = ("A backfill that exits 1 (RFIs still pending, e.g. failed reads or RFIs "
                     "a sync changed meanwhile) is safe to run again: it resumes.")
    args = parser.parse_args(argv)
    backfill = args.backfill_history or args.backfill_attachments
    if (args.batch is not None or args.yield_seconds is not None) and not backfill:
        parser.error("--batch / --yield-seconds only with a backfill")
    if args.batch is not None and args.batch < 1:
        parser.error("--batch must be >= 1")
    if args.yield_seconds is not None and args.yield_seconds < 0:
        parser.error("--yield-seconds must be >= 0")
    opts = {"batch": BACKFILL_BATCH if args.batch is None else args.batch,
            "yield_seconds": (BACKFILL_YIELD_SECONDS if args.yield_seconds is None
                              else args.yield_seconds)}
    if args.backfill_history:
        if args.backfill_attachments or args.mode or args.every is not None:
            parser.error("--backfill-history takes no --backfill-attachments / --mode / --every")
        return _backfill_history_cli(args.project, opts)
    if args.backfill_attachments:
        if args.mode or args.every is not None:
            parser.error("--backfill-attachments takes no --mode / --every")
        try:
            acc, store, pool, platform = _build(args.project)
        except RfisOff:
            return _say_rfis_off()
        try:
            result = backfill_attachments(acc, store, args.project, expect_platform=platform,
                                          **opts)
        finally:
            pool.close()
        print(json.dumps(result, default=str), flush=True)
        if result.get("error") == KIND_NOT_ENABLED:  # RFIs turned off between batches
            return _say_rfis_off()
        if result["status"] in ("ok", "warning"):
            return 0
        pending = (result.get("counts") or {}).get("attachments_pending")
        print(f"backfill {result['status']} ({result.get('error') or 'not finished'}): "
              f"{'an unknown number of' if pending is None else pending} RFIs still pending; "
              "run it again later", file=sys.stderr, flush=True)
        return 1
    if not args.mode:
        parser.error("--mode is required")
    if args.every is not None and args.every <= 0:
        parser.error("--every must be > 0")

    deps = None
    try:
        while True:
            try:
                if deps is None:
                    deps = _build(args.project)
                acc, store, _pool, platform = deps
                acc_before = acc_stats.calls_by_project(args.project)
                result = run_sync(acc, store, args.project, args.mode,
                                  expect_platform=platform, trigger="cli")
                record_run_extras(store, args.project, result,
                                  acc_stats.diff(acc_before,
                                                 acc_stats.calls_by_project(args.project)),
                                  _utcnow)
            except RfisOff:  # never a loop error: nothing to sync until RFIs are on again
                return _say_rfis_off()
            except Exception as e:  # noqa: BLE001 - e.g. DB unreachable; the loop survives
                logger.exception("sync %s failed", args.mode)
                result = _result("error", args.mode, error=error_text(e, limit=MAX_ERROR_LEN))
            print(json.dumps(result, default=str), flush=True)
            if result.get("error") == KIND_NOT_ENABLED:
                # RFIs turned off after the start (e.g. mid `--every` loop): nothing to sync
                # until they are on again
                return _say_rfis_off()
            if result.get("error") == PLATFORM_PICK_CHANGED and deps is not None:
                # the pick changed (or is not verified yet): rebuild the client next time
                if deps[2] is not None:
                    deps[2].close()
                deps = None
            if args.every is None:
                return 1 if result.get("status") == "error" else 0
            time.sleep(args.every)
    finally:
        if deps is not None and deps[2] is not None:
            deps[2].close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
