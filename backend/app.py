"""FastAPI (ASGI) application: Entra-authenticated API over the Postgres store.

Views read Postgres only. ACC is touched by: the OAuth connect flow, the zip download, and the
sync job, which runs (one at a time per project, under its advisory sync lock, on a separate
sync pool) from

- `POST /api/projects/{pid}/views/refresh` - an incremental delta fired by the UI after showing DB data
  ("show, then refresh"), capped at 12 s wall time, never raises;
- the in-process `Scheduler` - per syncable project, without waiting (at most
  `MAX_CONCURRENT_SYNCS` at once, failing projects back off), an incremental every
  `SYNC_EVERY_SECONDS` (default 600, 0 disables) between 06 and 20 PT only (outside, only a
  user's Sync now / on-open refresh syncs) and a full sync (01-05 PT only) when the last
  full success is older than `FULL_SYNC_EVERY_SECONDS` (default 86400);
- `POST /api/projects/{pid}/sync` and an ACC (re)connect to a different account (full sync).

Each project has a runtime (client, views, sync coordinator) in `app.state.registry`. Every
`/api/projects/{pid}/...` route checks access server-side (`project_access(action)`): unknown
project, or archived for a non-admin -> 404; known but not allowed -> 403. `/api/me`,
`POST /api/projects` (admins), `/api/health` (unauthenticated, aggregate only),
`/api/acc/connect/start` and `/callback` are global. Every member, connection, project and
platform-project change is audited (`by` = the acting user's upn).

The condition-builder routes (saved views, Try it, the editor schema, scope / received /
tag-set settings) live in `backend.app_conditions` and are added by `_add_routes`.

Routes are plain `def` (run in the threadpool). Request-path DB access fails fast (3 s pool
checkout, 5 s statement timeout) and maps to 503 `{"error": "db_unavailable"}`.
"""
from __future__ import annotations

import html
import json
import logging
import math
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import anyio.to_thread
import orjson
import psycopg
import psycopg_pool
from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from backend import attachments, db, highlights
from backend.access import ACTIONS, Access, allowed, permissions, resolve_access
from backend import obs
from backend.acc import stats as acc_stats
from backend.acc.client import authorize_url, safe_filename
from backend.auth import TokenValidator, User, current_user
from backend.errors import (
    AccAuthExpired,
    AccError,
    AuthRequired,
    AuthUnavailable,
    Busy,
    Conflict,
    DownloadTooLarge,
    Forbidden,
    NotFound,
    ServiceUnavailable,
)
from backend.initials import INITIALS_TAKEN
from backend.lookups import build_lookups
from backend.pg_store import PostgresStore
from backend.secrets_box import SecretBox
from backend.settings import Settings
from backend.store import (
    INCREMENTAL_SYNC_HOURS,
    CONNECTION_CHANGED,
    LEGACY_CONNECTION_ID,
    PLATFORM_PROJECT_LOCKED,
    RUNNING_HEARTBEAT_SECONDS,
    SYNC_KINDS,
    check_project_name,
)
from backend.sync import run_sync
from backend.views import forget_generation

logger = logging.getLogger(__name__)

UTC = timezone.utc
_BUILD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BUILD")
_SHA_RE = re.compile(r"[0-9a-f]{7,40}")


def _app_version(build_file=_BUILD_FILE) -> str:
    """`APP_VERSION` (default 2.0.0-dev) plus `+<commit[:12]>` when the deploy package carries
    `backend/BUILD` (written by CI): /api/health then tells which build is serving."""
    base = os.environ.get("APP_VERSION", "2.0.0-dev")
    try:
        with open(build_file, encoding="utf-8") as f:
            sha = f.read().strip().lower()
    except OSError:
        return base
    return f"{base}+{sha[:12]}" if _SHA_RE.fullmatch(sha) else base


APP_VERSION = _app_version()
NONCE_COOKIE = "acc_oauth_nonce"
NONCE_MAX_AGE = 600

REQUEST_CHECKOUT_TIMEOUT = 3.0  # seconds; request-path pool checkout
# the view pre-warm's own pool: one build at a time process-wide (`views.PREWARM_BUILD_SLOT`)
PREWARM_POOL_SIZE = 2
REQUEST_STATEMENT_TIMEOUT_MS = 5000  # request pool: statement_timeout of each connection
MIGRATE_ATTEMPTS = 3
MIGRATE_DELAYS = (2, 4, 8)  # sleep after failed attempt i (the last one is not slept)
MIGRATE_RETRY_SECONDS = 30.0  # later background re-attempts while the schema is not ready

REFRESH_MAX_WAIT = 12.0
# Request worker threads (anyio's default is 40). One vCPU and little memory: fewer heavy
# requests at once keep peak memory down; a burst queues instead.
REQUEST_THREADS = 16
REFRESH_DEBOUNCE_SECONDS = 90.0  # on-open refreshes this close to the last start reuse its result
REFRESH_POLL_SECONDS = 0.5
DEFAULT_SYNC_EVERY = 600
DEFAULT_FULL_SYNC_EVERY = 86400
# The daily full sync holds the sync lock for minutes, during which on-open refreshes cannot run
# a delta. Keep it out of the working day: only between these Pacific hours, unless it never ran
# or is more than 2x overdue (window missed, e.g. host asleep).
FULL_SYNC_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_FULL_SYNC_HOURS = (1, 5)  # [start, end) local hour
# Scheduled incremental syncs run only in working hours (Pacific). Outside them only a user's
# Sync now or on-open refresh syncs; the daily full sync keeps its own night window.
DEFAULT_INCREMENTAL_SYNC_HOURS = INCREMENTAL_SYNC_HOURS  # [start, end) local hour, store.py
RECONNECT_SYNC_ATTEMPTS = 30
# Wait at most this long for the sync lock's own pooled connection: a full sync pool means
# "cannot start now" (skip), never a long stall of the scheduler tick or a refresh.
SYNC_LOCK_CHECKOUT_TIMEOUT = 1.0
MAX_CONCURRENT_SYNCS = 2
RECONNECT_SYNC_DELAY = 2.0

_DB_ERRORS = (ServiceUnavailable, psycopg.OperationalError, psycopg_pool.PoolTimeout)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _env_seconds(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(0, int(float(raw)))
    except ValueError:
        logger.warning("ignoring invalid %s=%r; using %s", name, raw, default)
        return default


# ====================================================================== sync coordination

class SyncJob:
    """One sync run on a daemon thread; `done` is set when it finished (result filled in)."""

    def __init__(self, mode: str):
        self.mode = mode
        self.done = threading.Event()
        self.result: dict | None = None
        self.thread: threading.Thread | None = None


class RefreshCoordinator:
    """One per project (kept by the registry across client rebuilds). Runs that project's syncs
    under its sync lock on daemon threads, lets callers join a running one, and serves the
    near-real-time `POST /api/projects/{pid}/views/refresh`."""

    def __init__(self, store, client, project_id: str, *,
                 now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic,
                 debounce_seconds: float = REFRESH_DEBOUNCE_SECONDS,
                 poll_seconds: float = REFRESH_POLL_SECONDS,
                 slots: threading.Semaphore | None = None,
                 platform_id: Any,
                 on_finished: Callable[[], None] | None = None):
        self.store = store
        # called (never raising) after every sync run, once its lock is released: the view
        # pre-warm (`GroupPrewarmer.kick`) rebuilds recently requested groups in the background
        self.on_finished = on_finished
        # Process-wide sync slots shared by every project's coordinator (None: unbounded). A
        # start - scheduled or user-triggered - that finds no free slot is skipped.
        self.slots = slots
        self.client = client
        # the platform project `client` was built for: every sync re-checks it (and that the
        # project is still syncable) under the sync lock. NO_PICK_CHECK: no check (tests only)
        self.platform_id = platform_id
        self.pid = project_id
        self.now = now or _utcnow
        self.sleep = sleep
        self.monotonic = monotonic
        self.debounce = timedelta(seconds=debounce_seconds)
        self.poll_seconds = poll_seconds
        self._mu = threading.Lock()
        self._job: SyncJob | None = None
        self.last_job: SyncJob | None = None  # most recently launched (diagnostics / tests)
        self._retrying: set[str] = set()  # modes with a `start_soon` retry thread waiting

    def is_running(self) -> bool:
        with self._mu:
            return self._job is not None

    def replace_client_if_idle(self, client, platform_id: Any) -> bool:
        """Swap the client (and the platform project it was built for) only when no job is
        running; True if swapped."""
        with self._mu:
            if self._job is not None:
                return False
            self.client, self.platform_id = client, platform_id
            return True

    # ------------------------------------------------------------ running syncs

    def _launch(self, mode: str, allow_full_fallback: bool) -> SyncJob | None:
        """Caller holds `_mu`. Takes a sync slot and the sync lock here and hands them to a
        daemon thread, which releases them in `finally`. None when no slot is free, another
        process holds the lock, or the lock's connection is not available within
        `SYNC_LOCK_CHECKOUT_TIMEOUT`."""
        if self.slots is not None and not self.slots.acquire(blocking=False):
            logger.info("sync %s %s not started: all sync slots busy", self.pid, mode)
            return None
        try:
            cm = self.store.try_sync_lock(self.pid, timeout=SYNC_LOCK_CHECKOUT_TIMEOUT)
            lock = cm.__enter__()
        except BaseException:
            self._release_slot()
            raise
        if lock is None:
            cm.__exit__(None, None, None)
            self._release_slot()
            return None
        job = SyncJob(mode)
        client, platform_id = self.client, self.platform_id  # one pair for the whole run

        def work():
            acc_before = acc_stats.calls_by_project(self.pid)
            try:
                job.result = run_sync(client, self.store, self.pid, mode, lock=lock,
                                      now=self.now, allow_full_fallback=allow_full_fallback,
                                      lookups=allow_full_fallback,
                                      expect_platform=platform_id)
            except BaseException as e:  # noqa: BLE001 - e.g. DB down in start/finish_sync
                logger.exception("sync %s crashed", mode)
                job.result = {"status": "error", "mode": mode, "changed": 0,
                              "error": _error_text(e)}
            finally:
                _log_sync_done(self.pid, mode, job.result or {},
                               acc_stats.diff(acc_before, acc_stats.calls_by_project(self.pid)))
                try:
                    cm.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    logger.exception("sync lock release failed")
                self._release_slot()
                with self._mu:
                    if self._job is job:
                        self._job = None
                if self.on_finished is not None:
                    try:
                        self.on_finished()
                    except Exception:  # noqa: BLE001
                        logger.exception("sync %s: after-sync hook failed", mode)
                job.done.set()

        job.thread = threading.Thread(target=work, daemon=True, name=f"sync-{mode}")
        self._job = self.last_job = job
        job.thread.start()
        return job

    def _release_slot(self) -> None:
        if self.slots is not None:
            self.slots.release()

    def start(self, mode: str, *, allow_full_fallback: bool = True) -> SyncJob | None:
        """Start a sync in the background. None when one is already running (here or in
        another process)."""
        with self._mu:
            if self._job is not None:
                return None
            return self._launch(mode, allow_full_fallback)

    def start_unless_recent(self) -> tuple[SyncJob | None, bool]:
        """An incremental start, debounced like `refresh`: `(None, True)` when one started
        within the debounce window (nothing launched; its result stands), else
        `(start(...), False)`."""
        with self._mu:
            if self._job is not None:
                return None, False
            if self._debounced() is not None:
                return None, True
            return self._launch("incremental", True), False

    def run(self, mode: str, *, allow_full_fallback: bool = True) -> dict | None:
        """Start a sync and wait for it. None when skipped because one is already running."""
        job = self.start(mode, allow_full_fallback=allow_full_fallback)
        if job is None:
            return None
        job.done.wait()
        return job.result

    def start_soon(self, mode: str, *, attempts: int = RECONNECT_SYNC_ATTEMPTS,
                   delay: float = RECONNECT_SYNC_DELAY) -> SyncJob | None:
        """Start now, or keep retrying in the background while another sync holds the lock
        (e.g. a sync fenced by the reconnect is still unwinding). A retry already waiting for
        `mode` is reused (it starts after this call, so its run sees what the caller saved)."""
        job = self.start(mode)
        if job is not None:
            return job
        with self._mu:
            if mode in self._retrying:
                return None
            self._retrying.add(mode)

        def retry():
            owned = True  # this thread holds the `_retrying` mark
            try:
                for _ in range(attempts):
                    self.sleep(delay)
                    with self._mu:  # from here a new caller queues its own follow-up
                        self._retrying.discard(mode)
                        owned = False
                    try:
                        if self.start(mode) is not None:
                            return
                    except Exception:  # noqa: BLE001
                        logger.exception("background %s sync could not start", mode)
                    with self._mu:
                        if mode in self._retrying:  # another caller's retry took over
                            return
                        self._retrying.add(mode)
                        owned = True
                logger.warning("background %s sync never got the lock", mode)
            finally:
                if owned:
                    with self._mu:
                        self._retrying.discard(mode)

        threading.Thread(target=retry, daemon=True, name=f"sync-{mode}-retry").start()
        return None

    # ------------------------------------------------------------ refresh

    def refresh(self, max_wait: float = REFRESH_MAX_WAIT) -> dict:
        """`{"done": bool, "changed": int, "syncedAt": iso|null[, "error": str]}`. Runs (or
        joins, or waits for another process's) incremental delta; never a full sync. Returns
        within `max_wait` seconds of wall time and never raises."""
        box: dict[str, dict] = {}
        finished = threading.Event()

        def body():
            try:
                box["r"] = self._refresh(max_wait)
            except Exception as e:  # noqa: BLE001 - never raises to the route
                logger.warning("refresh failed: %s", e)
                box["r"] = {"done": True, "changed": 0, "syncedAt": None,
                            "error": _error_text(e)}
            finally:
                finished.set()

        threading.Thread(target=body, daemon=True, name="refresh").start()
        if not finished.wait(max_wait):
            logger.info("refresh %s: not done within %.0f s (the sync goes on)", self.pid,
                        max_wait)
            return {"done": False, "changed": 0, "syncedAt": None}
        return box["r"]

    def _refresh(self, max_wait: float) -> dict:
        deadline = self.monotonic() + max_wait
        with self._mu:
            job = self._job
            if job is None:
                cached = self._debounced()
                if cached is not None:
                    return cached
                job = self._launch("incremental", allow_full_fallback=False)
        if job is None:  # another process holds the lock
            return self._poll(deadline)
        if not job.done.wait(max(0.0, deadline - self.monotonic())):
            logger.info("refresh %s: sync still running at the deadline", self.pid)
            return {"done": False, "changed": 0, "syncedAt": self._synced_at()}
        return self._from_result(job.result or {})

    def _debounced(self) -> dict | None:
        st = self.store.get_sync_state(self.pid, "incremental")
        if not st or st.get("last_started_at") is None or st.get("status") == "running":
            return None
        if self.now() - st["last_started_at"] >= self.debounce:
            return None
        return self._from_state(st)

    def _running(self, st: dict | None) -> bool:
        if not st or st.get("status") != "running":
            return False
        beat = st.get("heartbeat_at") or st.get("last_started_at")
        return beat is not None and self.now() - beat <= timedelta(seconds=RUNNING_HEARTBEAT_SECONDS)

    def _poll(self, deadline: float) -> dict:
        while True:
            states = [self.store.get_sync_state(self.pid, k) for k in SYNC_KINDS]
            if not any(self._running(st) for st in states):
                done = [st for st in states if st and st.get("last_finished_at")]
                if not done:
                    return {"done": True, "changed": 0, "syncedAt": None}
                return self._from_state(max(done, key=lambda st: st["last_finished_at"]))
            left = deadline - self.monotonic()
            if left <= 0:
                return {"done": False, "changed": 0, "syncedAt": self._synced_at()}
            self.sleep(min(self.poll_seconds, left))

    def _synced_at(self) -> str | None:
        try:
            st = self.store.get_sync_state(self.pid, "incremental") or {}
        except Exception as e:  # noqa: BLE001 - the reply goes out without a sync time
            logger.warning("refresh %s: last sync time not read: %s", self.pid,
                           type(e).__name__)
            return None
        return _iso(st.get("last_success_at"))

    def _from_state(self, st: dict) -> dict:
        out = {"done": True, "changed": int((st.get("counts") or {}).get("changed") or 0),
               "syncedAt": self._synced_at()}
        if st.get("status") == "error":
            out["error"] = st.get("error") or "sync_failed"
        return out

    def _from_result(self, res: dict) -> dict:
        out = {"done": True, "changed": int(res.get("changed") or 0),
               "syncedAt": self._synced_at()}
        if res.get("status") == "error" or res.get("error"):
            out["error"] = res.get("error") or "sync_failed"
        return out


def _error_text(e: BaseException) -> str:
    if isinstance(e, _DB_ERRORS):
        return "db_unavailable"
    if isinstance(e, AccAuthExpired):
        return "acc_disconnected"
    return (str(e) or type(e).__name__)[:200]


class RedactOAuthQuery(logging.Filter):
    """uvicorn's access log prints the full path. OAuth codes, states and nonces in
    /callback and /api/acc/connect/start are one-time secrets: mask their values."""

    _RE = re.compile(r"\b(code|state|nonce)=[^&\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            args[2] = self._RE.sub(r"\1=***", str(args[2]))
            record.args = tuple(args)
        return True


BACKOFF_MAX_TICKS = 8


class _ProjectSchedule:
    """Scheduler bookkeeping for one project."""

    def __init__(self):
        self.job: SyncJob | None = None  # the last job this scheduler started, until harvested
        self.failures = 0  # consecutive failed scheduled syncs
        self.skip = 0  # ticks still to sit out (back-off)
        self.last_start = -1  # tick number of the last start (fair ordering under the cap)


FIRST_TICK_SECONDS = 60  # scheduler: first tick this long after start


def _log_sync_done(pid: str, mode: str, res: dict, acc_calls: dict[str, int]) -> None:
    """One structured line per sync run: status, changes, step timings and ACC calls by path
    template (no ids, no error text: that can carry ACC's response body)."""
    line = {"project": pid, "mode": res.get("mode") or mode, "status": res.get("status"),
            "changed": res.get("changed"), "durations_ms": res.get("durations_ms") or {},
            "acc_calls": sum(acc_calls.values()), "acc": acc_calls}
    logger.info("sync done %s", json.dumps(line, separators=(",", ":"), sort_keys=True,
                                           default=str))


class Scheduler:
    """Fixed-interval, non-blocking sync scheduler over projects. Every `every` seconds each
    project returned by `projects()` gets an incremental, or a full sync when its last full
    success is missing, or older than `full_every` and the Pacific hour is in `full_hours`, or
    older than 2x `full_every`. Syncs are started with `runtime.sync.start(mode)` and never
    waited for, so one slow or failing project never delays another's start.

    Per tick and project: `"running"` (its coordinator already has a job - scheduled or a user
    refresh) or it could not start now (`start` returned None: another process holds its sync
    lock, no free sync slot, or the lock's connection was not free within
    `SYNC_LOCK_CHECKOUT_TIMEOUT` - so a tick never waits long on one project), `"backoff"`,
    `"capped"` (already `max_concurrent` projects running), `"off_hours"` (no full sync due and
    the Pacific hour is outside `incremental_hours`), `"started"`, or `"error"` (could not
    start). `run()` survives any exception from a tick.

    Back-off: the consecutive-failure count comes from the result of the last job this
    scheduler started for the project (status `"error"`, or a start that raised, is a
    failure; `"ok"`/`"warning"` resets it; `"skipped"` leaves it unchanged). After 1, 2, 3, 4+
    consecutive failures the project sits out 1, 2, 4, 8 ticks (capped at 8). Errors are logged;
    the loop never exits on its own."""

    def __init__(self, projects: Callable[[], list], store, *,
                 every: int, full_every: int, now: Callable[[], datetime] | None = None,
                 full_hours: tuple[int, int] = DEFAULT_FULL_SYNC_HOURS,
                 incremental_hours: tuple[int, int] | None = DEFAULT_INCREMENTAL_SYNC_HOURS,
                 wait: Callable[[float], bool] | None = None,
                 on_tick: Callable[[], None] | None = None,
                 max_concurrent: int = MAX_CONCURRENT_SYNCS):
        self.projects = projects
        self.store = store
        self.every = every
        self.full_every = full_every
        self.full_hours = full_hours
        self.incremental_hours = incremental_hours
        self.max_concurrent = max(1, int(max_concurrent))
        self.now = now or _utcnow
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait
        self._on_tick = on_tick
        self._state: dict[str, _ProjectSchedule] = {}
        self._ticks = 0
        self.thread: threading.Thread | None = None

    def full_due(self, project_id: str) -> bool:
        st = self.store.get_sync_state(project_id, "full") or {}
        last = st.get("last_success_at")
        if last is None:
            return True
        age = self.now() - last
        if age >= timedelta(seconds=2 * self.full_every):
            return True
        start, end = self.full_hours
        return (age >= timedelta(seconds=self.full_every)
                and start <= self.now().astimezone(FULL_SYNC_TZ).hour < end)

    def incremental_due(self) -> bool:
        """Scheduled incrementals only inside `incremental_hours` (Pacific; None = always)."""
        if self.incremental_hours is None:
            return True
        start, end = self.incremental_hours
        return start <= self.now().astimezone(FULL_SYNC_TZ).hour < end

    def _failed(self, ps: _ProjectSchedule) -> None:
        ps.failures += 1
        ps.skip = min(2 ** (ps.failures - 1), BACKOFF_MAX_TICKS)

    def _harvest(self, pid: str, ps: _ProjectSchedule) -> None:
        """Fold the result of a finished scheduled job into the failure count."""
        job = ps.job
        if job is None or not job.done.is_set():
            return
        ps.job = None
        res = job.result or {}
        status = res.get("status")
        logger.info("scheduled %s sync for %s: %s, changed=%s", res.get("mode"), pid, status,
                    res.get("changed"))
        if status == "error":
            self._failed(ps)
        elif status in ("ok", "warning"):
            ps.failures = ps.skip = 0

    def tick(self) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            if self._on_tick is not None:
                self._on_tick()
            runtimes = list(self.projects())
        except Exception:  # noqa: BLE001 - never kills the loop
            logger.exception("scheduled sync tick failed")
            return out
        self._ticks += 1
        pids = [rt.project["id"] for rt in runtimes]
        for pid in list(self._state):
            if pid not in pids:
                del self._state[pid]  # no longer syncable
        running = 0
        for rt in runtimes:
            try:
                if rt.sync.is_running():
                    running += 1
            except Exception:  # noqa: BLE001
                logger.exception("project %s: could not read sync state", rt.project.get("id"))
        # the project that started longest ago goes first, so the cap never starves one
        order = sorted(runtimes,
                       key=lambda rt: self._state.get(rt.project["id"],
                                                      _ProjectSchedule()).last_start)
        for rt in order:
            pid = rt.project["id"]
            ps = self._state.setdefault(pid, _ProjectSchedule())
            try:
                self._harvest(pid, ps)
                if rt.sync.is_running():
                    out[pid] = "running"
                    continue
                if ps.skip > 0:
                    ps.skip -= 1
                    out[pid] = "backoff"
                    continue
                if running >= self.max_concurrent:
                    out[pid] = "capped"
                    continue
                if self.full_due(pid):
                    mode = "full"
                elif self.incremental_due():
                    mode = "incremental"
                else:
                    out[pid] = "off_hours"  # only a user's Sync now / on-open refresh syncs
                    continue
                job = rt.sync.start(mode)
                if job is None:  # lock held elsewhere / no free slot / lock checkout timed out
                    logger.info("scheduled %s sync for %s not started now", mode, pid)
                    out[pid] = "running"
                    continue
                ps.job, ps.last_start = job, self._ticks
                running += 1
                out[pid] = "started"
            except Exception:  # noqa: BLE001 - one project never blocks the others
                logger.exception("scheduled sync for %s could not start", pid)
                self._failed(ps)
                out[pid] = "error"
        return {rt.project["id"]: out[rt.project["id"]]
                for rt in runtimes if rt.project["id"] in out}

    def run(self) -> None:
        # First tick soon after start: every deploy/restart would otherwise postpone sync by a
        # whole interval (or forever, with restarts closer together than `every`).
        delay = min(self.every, FIRST_TICK_SECONDS)
        while not self._wait(delay):
            delay = self.every
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop never exits on its own
                logger.exception("scheduled sync tick crashed")

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, daemon=True, name="sync-scheduler")
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout)


# ====================================================================== view pre-warm

_PROJECT_WRITE = re.compile(r"^/api/projects/([^/]+)/(.+)$")
# project POSTs that write nothing views read (or whose sync kicks the pre-warm itself)
_NO_PREWARM = re.compile(r"^(views/refresh|sync|views/[^/]+/seen|conditions/try"
                         r"|conditions/tags/parse|audit/export)$")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class PrewarmOnWrite:
    """ASGI middleware: after a successful (< 400) write to `/api/projects/{pid}/...` (a
    decision, a view or settings change, ...), `kick(pid)` - the registry's view pre-warm,
    which rebuilds that project's recently requested groups in the background. The response
    is never delayed or changed; a failing kick is logged."""

    def __init__(self, app, kick: Callable[[str], None]):
        self.app = app
        self.kick = kick

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in _WRITE_METHODS:
            return await self.app(scope, receive, send)
        m = _PROJECT_WRITE.match(scope.get("path") or "")
        if m is None or _NO_PREWARM.match(m.group(2)):
            return await self.app(scope, receive, send)
        status: list[int] = []

        async def capture(message):
            if message.get("type") == "http.response.start":
                status.append(int(message.get("status") or 500))
                if status[0] < 400:
                    # before the client sees the answer: its next view request must read
                    # the new generation (not one cached for GENERATION_TTL_SECONDS)
                    forget_generation(m.group(1))
            await send(message)

        await self.app(scope, receive, capture)
        if status and status[0] < 400:
            try:
                self.kick(m.group(1))
            except Exception:  # noqa: BLE001
                logger.exception("view pre-warm kick failed")


_FILE_DOWNLOAD = re.compile(r"^/api/projects/[^/]+/rfis/[^/]+/attachments/(?:zip|file)$")


class CompressResponses:
    """ASGI middleware: gzip responses of at least `minimum_size` bytes for clients that
    accept it (the JSON views shrink several-fold), except the attachment downloads: a zip
    or an arbitrary file is streamed as is, keeping its Content-Length and costing no CPU.
    Headers such as Server-Timing pass through unchanged."""

    def __init__(self, app, minimum_size: int = 1024):
        self.app = app
        # level 6: ~half the CPU of the default 9 for ~10% more bytes (3 MB view: 24 vs 40 ms)
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=6)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or _FILE_DOWNLOAD.match(scope.get("path") or ""):
            return await self.app(scope, receive, send)
        return await self.gzip(scope, receive, send)


# ====================================================================== database state

class DbState:
    """Whether migrations ran. With an owned pool, failed startup migrations are re-attempted
    in the background (throttled) so the API recovers when the database returns."""

    def __init__(self, pool=None, *, sleep: Callable[[float], None] = time.sleep,
                 retry_seconds: float = MIGRATE_RETRY_SECONDS):
        self.pool = pool
        self.ready = pool is None
        self.sleep = sleep
        self.retry_seconds = retry_seconds
        self._last_try = -math.inf
        self._busy = threading.Lock()

    def migrate_at_startup(self) -> None:
        for attempt in range(MIGRATE_ATTEMPTS):
            try:
                db.migrate(self.pool)
                self.ready = True
                return
            except Exception as e:  # noqa: BLE001 - start anyway; /api/health reports db:false
                logger.error("migrate attempt %d/%d failed: %s", attempt + 1, MIGRATE_ATTEMPTS, e)
                if attempt < MIGRATE_ATTEMPTS - 1:
                    self.sleep(MIGRATE_DELAYS[attempt])
        self._last_try = time.monotonic()
        logger.error("starting without migrations; will retry in the background")

    def ensure(self) -> bool:
        """Never blocks: returns the current state, kicking off a background attempt if due."""
        if self.ready:
            return True
        if time.monotonic() - self._last_try < self.retry_seconds:
            return False
        if not self._busy.acquire(blocking=False):
            return False
        self._last_try = time.monotonic()

        def attempt():
            try:
                db.migrate(self.pool)
                self.ready = True
                logger.info("database reachable again; migrations applied")
            except Exception as e:  # noqa: BLE001
                logger.warning("background migrate failed: %s", e)
            finally:
                self._busy.release()

        threading.Thread(target=attempt, daemon=True, name="migrate-retry").start()
        return False


class IntegrationRequired(Exception):
    """409 {"error": "integration_required"}: the ACC account has not added the app's
    integration (ACC 403, or no hub visible)."""


# ====================================================================== request models

class DecisionBody(BaseModel):
    rfiId: str
    decision: Literal["accepted", "rejected"] | None
    expectedVersion: int | None = None
    signature: str


class SeenBody(BaseModel):
    cutoff: str


class IncrementsBody(BaseModel):
    configs: dict[str, Any]


class FileBody(BaseModel):
    ref: str


class ExportAuditBody(BaseModel):
    """A client-side export (built in the browser from a view) reported for the audit log."""
    kind: Literal["excel", "inc3_log"]
    view: str = Field("", max_length=200)
    group: str | None = Field(None, max_length=40)
    rows: int = Field(0, ge=0, le=1_000_000)


class SyncBody(BaseModel):
    mode: Literal["incremental", "full"] = "incremental"


class CreateProjectBody(BaseModel):
    id: str = ""
    name: str = ""


class PatchProjectBody(BaseModel):
    name: str | None = None
    status: str | None = None


class PlatformProjectBody(BaseModel):
    hubId: str = ""
    projectId: str = ""
    name: str = ""
    region: str = ""


class MemberBody(BaseModel):
    email: str = ""
    role: str = ""
    name: str = ""  # optional: lets initials be derived before the first sign-in


class MemberInitialsBody(BaseModel):
    initials: str = ""


# ====================================================================== dependencies

def require_user(request: Request) -> User:
    user = current_user(request)
    if not request.app.state.db.ensure():
        raise ServiceUnavailable()
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if not user.is_admin:
        raise Forbidden()
    return user


_ORJSON_OPTIONS = (orjson.OPT_NON_STR_KEYS | orjson.OPT_PASSTHROUGH_DATETIME
                   | orjson.OPT_PASSTHROUGH_DATACLASS)


def _orjson_default(value: Any) -> Any:
    """Dates as `jsonable_encoder` writes them (`isoformat()`); anything else is not plain
    JSON -> TypeError, and `json_response` takes the encoder path."""
    if hasattr(value, "isoformat") and not isinstance(value, type):
        return value.isoformat()
    raise TypeError


class _OrjsonResponse(JSONResponse):
    """JSONResponse rendered by orjson (several times faster on a multi-MB view payload)."""

    def render(self, content: Any) -> bytes:
        return orjson.dumps(content, default=_orjson_default, option=_ORJSON_OPTIONS)


def json_response(body: Any, status: int = 200,
                  headers: dict | None = None) -> JSONResponse:
    """`JSONResponse(jsonable_encoder(body))`, the same JSON, rendered by orjson (the stdlib
    dump of a 7 MB view payload costs ~120 ms per request) and without the encoder walk.
    Anything orjson refuses (a set, a model, an int past 64 bits) takes the previous path:
    the stdlib dump, else the encoder first."""
    try:
        return _OrjsonResponse(body, status_code=status, headers=headers)
    except TypeError:
        pass
    try:
        return JSONResponse(body, status_code=status, headers=headers)
    except (TypeError, ValueError):
        return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse({"error": "bad_request", "detail": message}, status_code=400)


def _error(code: str, status: int = 409) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def _html_error(message: str, status: int = 400) -> HTMLResponse:
    body = ("<!doctype html><meta charset='utf-8'><title>CA Document Manager</title>"
            f"<p>{html.escape(message)}</p>")
    return HTMLResponse(body, status_code=status)


# ====================================================================== app factory

def connect_and_identify(store, client, project_id: str, code: str, by: str, *,
                         expect_platform: str) -> None:
    """Exchange the code and prove the new account against `expect_platform` (the platform
    project `client` was built for) with the new, not yet stored token; then store tokens
    and identity in one compare-and-set write (the pick and the connection generation must
    still be what they were before verifying). Any failure stores nothing: the prior
    connection (tokens, identity, generation) is left exactly as it was."""
    generation = store.connection_generation(project_id)
    tok = client.exchange_code(code)
    who = client.identify(access_token=tok["access_token"])
    store.replace_connection(project_id, tok["access_token"], tok["refresh_token"],
                             int(tok["expires_in"]), who["user_id"], who["name"],
                             email=who.get("email") or "", by=by,
                             expect_platform=expect_platform, expect_generation=generation)


def _connect_failure(e: Exception) -> dict:
    """Audit detail of a failed connect: a stable reason (never ACC text)."""
    if isinstance(e, ValueError):
        return {"reason": CONNECTION_CHANGED}
    if isinstance(e, AccAuthExpired):
        return {"reason": "acc_disconnected"}
    return {"reason": "acc_error", "status": getattr(e, "status", None)}


def _wire(app: FastAPI, store, sync_store, client_factory, now, prewarm_store=None) -> None:
    from backend.projects import ProjectRegistry  # backend.projects imports this module

    app.state.store = store
    app.state.sync_store = sync_store
    # one set of sync slots per app, shared by every project's coordinator: scheduled and
    # user-triggered syncs together never exceed MAX_CONCURRENT_SYNCS (the sync pool's size)
    app.state.sync_slots = threading.BoundedSemaphore(MAX_CONCURRENT_SYNCS)
    app.state.registry = ProjectRegistry(app.state.settings, store, sync_store, now=now,
                                         client_factory=client_factory,
                                         sync_slots=app.state.sync_slots,
                                         prewarm_store=prewarm_store)


def create_app(settings: Settings | None = None, store=None, client_factory=None,
               validator=None, *, sync_store=None, sync_every: int | None = None,
               full_sync_every: int | None = None,
               now: Callable[[], datetime] | None = None,
               sleep: Callable[[float], None] = time.sleep,
               migrate_retry_seconds: float = MIGRATE_RETRY_SECONDS) -> FastAPI:
    """Build the app. With `store=None` the lifespan builds the Postgres pool, migrates (3
    attempts; starts anyway on failure) and closes the pool on shutdown. `client_factory(
    settings, sync_store, project_id, platform_project_id)` builds each project's ACC client
    (default `AccClient`). `sync_every` / `full_sync_every` default to env `SYNC_EVERY_SECONDS`
    (600; 0 disables the scheduler) / `FULL_SYNC_EVERY_SECONDS` (86400)."""
    settings = settings or Settings.from_env()
    # ACC tokens are sealed at rest; built up front so a missing key fails startup, not a
    # later connect or refresh (only needed when the lifespan builds the Postgres stores)
    box = SecretBox.from_settings(settings) if store is None else None
    if validator is None and settings.auth_mode == "entra":
        validator = TokenValidator(settings.entra_tenant_id, settings.entra_api_audience,
                                   firm_admins=settings.firm_admins,
                                   firm_principals=settings.firm_principals)
    every = _env_seconds("SYNC_EVERY_SECONDS", DEFAULT_SYNC_EVERY) if sync_every is None \
        else max(0, int(sync_every))
    full_every = (_env_seconds("FULL_SYNC_EVERY_SECONDS", DEFAULT_FULL_SYNC_EVERY)
                  if full_sync_every is None else max(1, int(full_sync_every)))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        anyio.to_thread.current_default_thread_limiter().total_tokens = REQUEST_THREADS
        obs.install_gc_timing()
        access = logging.getLogger("uvicorn.access")
        if not any(isinstance(f, RedactOAuthQuery) for f in access.filters):
            access.addFilter(RedactOAuthQuery())
        pool = sync_pool = prewarm_pool = None
        if app.state.store is None:
            # 3 warm connections: opening one from cold (Entra token + TLS) can exceed the 3 s request
            # checkout timeout during a sync, which would show users a needless 503.
            # Its connections carry the request statement timeout from connect (no SET LOCAL
            # round trip per transaction); migrations lift it for their own run.
            pool = db.make_pool(settings, min_size=3,
                                statement_timeout_ms=REQUEST_STATEMENT_TIMEOUT_MS)
            # Syncs get their own pool so they never starve requests: each running sync holds 2
            # connections (its sync lock + work), plus one spare.
            sync_pool = db.make_pool(settings, max_size=db.sync_pool_size(MAX_CONCURRENT_SYNCS),
                                     min_size=1)
            # The view pre-warm (one build at a time, process-wide) gets its own pool too, so
            # it never takes one of the request connections.
            prewarm_pool = db.make_pool(settings, max_size=PREWARM_POOL_SIZE, min_size=1)
            app.state.pools = {"request": pool, "sync": sync_pool, "prewarm": prewarm_pool}
            pool.open()  # wait=False: an unreachable DB does not block startup here
            sync_pool.open()
            prewarm_pool.open()
            app.state.db = DbState(pool, sleep=sleep, retry_seconds=migrate_retry_seconds)
            app.state.db.migrate_at_startup()
            request_store = PostgresStore(pool, checkout_timeout=REQUEST_CHECKOUT_TIMEOUT,
                                          box=box)
            _wire(app, request_store, PostgresStore(sync_pool, box=box), client_factory, now,
                  prewarm_store=PostgresStore(prewarm_pool, box=box))
        scheduler = None
        if every > 0:
            scheduler = Scheduler(app.state.registry.syncable, app.state.sync_store,
                                  every=every, full_every=full_every,
                                  now=now or getattr(app.state.sync_store, "now", None),
                                  on_tick=app.state.db.ensure,
                                  max_concurrent=MAX_CONCURRENT_SYNCS)
            scheduler.start()
        app.state.scheduler = scheduler
        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.stop()
            for p in (prewarm_pool, sync_pool, pool):
                if p is not None:
                    p.close()

    app = FastAPI(title="CA Document Manager", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.validator = validator
    app.state.store = None
    app.state.scheduler = None
    app.state.db = DbState(None)
    app.state.pools = {}
    if store is not None:
        _wire(app, store, sync_store if sync_store is not None else store, client_factory, now)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.frontend_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
        max_age=7200,  # browsers cache a preflight for 2 h (Chrome caps it there)
    )
    app.add_middleware(CompressResponses, minimum_size=1024)

    def kick_prewarm(pid: str) -> None:
        registry = getattr(app.state, "registry", None)
        if registry is not None:
            registry.kick_prewarm(pid, write=True)

    app.add_middleware(PrewarmOnWrite, kick=kick_prewarm)
    app.add_middleware(obs.RequestLogMiddleware)  # outermost: times everything below
    _add_exception_handlers(app)
    _add_routes(app)
    return app


def _add_exception_handlers(app: FastAPI) -> None:
    def handler(status: int, body: Callable[[Exception], dict], headers: dict | None = None):
        def handle(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(jsonable_encoder(body(exc)), status_code=status, headers=headers)
        return handle

    app.add_exception_handler(AuthRequired, handler(401, lambda e: {"error": "unauthenticated"},
                                                    {"WWW-Authenticate": "Bearer"}))
    app.add_exception_handler(Forbidden, handler(403, lambda e: {"error": "forbidden"}))
    app.add_exception_handler(NotFound, handler(404, lambda e: {"error": "not_found"}))
    def logged(status: int, body: Callable[[Exception], dict]):
        inner = handler(status, body)

        def handle(request: Request, exc: Exception) -> JSONResponse:
            # never the exception text: AccError carries ACC's response body
            route = getattr(request.scope.get("route"), "path", "unmatched")
            acc = f" (ACC {exc.status})" if isinstance(exc, AccError) else ""
            logger.warning("%s %s -> %d: %s%s", request.method, route, status,
                           type(exc).__name__, acc)
            return inner(request, exc)
        return handle

    app.add_exception_handler(AccAuthExpired,
                              logged(409, lambda e: {"error": "acc_disconnected"}))
    app.add_exception_handler(AccError, logged(502, lambda e: {"error": "acc_error",
                                                               "status": e.status}))
    app.add_exception_handler(DownloadTooLarge, handler(413, lambda e: {
        "error": "too_large", "maxFiles": e.max_files, "maxMb": e.max_bytes // (1024 * 1024)}))
    app.add_exception_handler(Busy, lambda request, e: JSONResponse(
        {"error": "busy"}, status_code=503, headers={"Retry-After": str(e.retry_after)}))
    app.add_exception_handler(IntegrationRequired,
                              handler(409, lambda e: {"error": "integration_required"}))
    app.add_exception_handler(Conflict, handler(409, lambda e: {"error": "conflict",
                                                                "row": e.row,
                                                                "bucket": e.bucket}))

    def db_down(request: Request, exc: Exception) -> JSONResponse:
        logger.warning("database unavailable on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    for exc_type in _DB_ERRORS:
        app.add_exception_handler(exc_type, db_down)

    def auth_down(request: Request, exc: Exception) -> JSONResponse:
        logger.warning("sign-in keys unavailable on %s %s", request.method, request.url.path)
        return JSONResponse({"error": "auth_unavailable"}, status_code=503,
                            headers={"Retry-After": "30"})

    app.add_exception_handler(AuthUnavailable, auth_down)


def _rfi_folder(store, pid: str, rfi_id: str) -> tuple[dict, str]:
    """(RFI data, attachment folder urn) of a stored, non-deleted RFI of `pid` (the store reads
    by project, so the folder is that RFI's own); anything else -> NotFound (no cross-project
    reach, and no folder id ever comes from the client)."""
    rfi = store.get_rfi(pid, rfi_id) if rfi_id else None
    if rfi is None or rfi.deleted_at is not None:
        raise NotFound()
    urn = str(rfi.data.get("virtualFolderUrn") or "").strip()
    if not urn:
        raise NotFound()
    return rfi.data, urn


def _known_files(store, pid: str, rfi_id: str) -> list[dict] | None:
    """The stored attachment records of an RFI (real names), or None; a DB error -> None
    (the folder names are shown instead, never an id-only one)."""
    try:
        return (store.get_rfi_derived(pid, [rfi_id]).get(rfi_id) or {}).get("attachmentFiles")
    except _DB_ERRORS as e:
        logger.warning("attachments: stored names not read: %s", e)
        return None


def _shown_files(store, pid: str, rfi_id: str, files: list[dict]) -> list[dict]:
    """A fresh folder listing with each file's shown name (stored real name, else the folder
    name, never an id-only name) in "name"; "file" keeps the folder name."""
    shown = attachments.shown_for_listing(files, _known_files(store, pid, rfi_id))
    return [{**f, "file": f.get("name"), "name": n} for f, n in zip(files, shown)]


def _file_response(fileobj, media_type: str, filename: str) -> StreamingResponse:
    """Stream a temporary file (rewound) to the client; it is closed (and its disk spill
    deleted) when the body ends, and again by a background task if the client went away."""
    fileobj.seek(0, os.SEEK_END)
    size = fileobj.tell()
    fileobj.seek(0)
    return StreamingResponse(
        attachments.iter_file(fileobj), media_type=media_type,
        headers={"Content-Disposition": _content_disposition(filename),
                 "Content-Length": str(size)},
        background=BackgroundTask(fileobj.close))


def _audit_download(store, pid: str, by: str, rfi_id: str, kind: str,
                    names: list[str]) -> None:
    """Audit `attachments_downloaded` (RFI id, zip/file, file count and shown names; never a
    URL or storage id). Best effort: the file is already built, a DB error is only logged."""
    try:
        store.add_audit(pid, by, "attachments_downloaded",
                        {"rfiId": rfi_id, "kind": kind, "files": len(names), "names": names})
    except _DB_ERRORS as e:
        logger.warning("attachments: download of %s not audited: %s", rfi_id, e)


def _content_disposition(name: str) -> str:
    """attachment; an ASCII fallback name plus the UTF-8 name (RFC 6266 / 5987)."""
    safe = attachments.unique_names([name])[0]
    ascii_name = safe.encode("ascii", "replace").decode("ascii").replace("?", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe, safe='')}"


# ====================================================================== project access

@dataclass(frozen=True)
class ProjectCtx:
    runtime: Any  # backend.projects.ProjectRuntime
    access: Access
    user: User
    # the project row read by `project_access` for this request (reuse it: no second read)
    project: dict | None = None

    @property
    def pid(self) -> str:
        return self.runtime.project["id"]


def project_access(action: str) -> Callable[..., ProjectCtx]:
    """Dependency for `/api/projects/{pid}/...`: unknown project, or archived for a non-admin
    -> 404; known but `action` not allowed -> 403."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action!r}")

    def dependency(request: Request, pid: str, user: User = Depends(require_user)) -> ProjectCtx:
        st = request.app.state
        project = st.store.get_project(pid)
        if project is None:
            raise NotFound()
        role = st.store.member_role(pid, user.oid, user.emails, user.name)
        access = resolve_access(user, role, project["status"])
        if access is None:
            raise NotFound()
        if not allowed(access, action):
            raise Forbidden()
        return ProjectCtx(st.registry.get(pid, project=project), access, user, project)

    return dependency


def _project_json(p: dict) -> dict:
    """The stored project (snake_case, datetimes) as API JSON (camelCase; no platform ids)."""
    cs = p.get("connector_settings") or {}
    return {
        "id": p["id"], "name": p["name"], "status": p["status"],
        "connector": p.get("connector"),
        "platformProject": {"name": cs.get("name")} if cs.get("project_id") else None,
        "scope": p.get("scope"),
        "createdAt": _iso(p.get("created_at")), "updatedAt": _iso(p.get("updated_at")),
    }


_EMPTY_HEALTH = {"running": False, "lastIncrementalSuccessAt": None, "lastFullSuccessAt": None,
                 "lastError": None, "stale": False}


def _oldest(values: list[str | None]) -> str | None:
    """The oldest timestamp, or None when any project has none."""
    if not values or any(v is None for v in values):
        return None
    return min(values, key=datetime.fromisoformat)


def aggregate_health(healths: list[dict]) -> dict:
    """Worst-of across projects, keeping the single-project keys. `lastError` is only a marker
    (per-project error text is at the admin health route)."""
    if not healths:
        return dict(_EMPTY_HEALTH)
    return {
        "running": any(h.get("running") for h in healths),
        "lastIncrementalSuccessAt": _oldest([h.get("lastIncrementalSuccessAt") for h in healths]),
        "lastFullSuccessAt": _oldest([h.get("lastFullSuccessAt") for h in healths]),
        "lastError": "sync_failed" if any(h.get("lastError") for h in healths) else None,
        "stale": any(h.get("stale") for h in healths),
    }


# Sync/refresh error values that are stable codes (the frontend words them): safe for anyone.
PUBLIC_ERROR_CODES = frozenset({"acc_disconnected", "fenced", "full_sync_required",
                                "platform_project_changed", "db_unavailable", "sync_failed"})


def public_error(access: Access, error: str | None) -> str | None:
    """The one place sync/ACC error text is released: raw text (may hold ACC URLs or ids) only
    for Admins (`connect`); everyone else gets a stable code (`sync_failed` for raw text)."""
    if not error or allowed(access, "connect"):
        return error
    return error if error in PUBLIC_ERROR_CODES else "sync_failed"


def _still_admin(settings: Settings, upn: str | None, emails=()) -> bool:
    """Whether the admin who started an OAuth connect is still a firm admin, by either
    verified claim kept with the state (preferred_username or upn, as the token validator
    matches) or the audit upn (states stored without the claims)."""
    if settings.auth_mode == "dev":
        return True  # the dev-mode user is always an admin
    claims = {e.strip().lower() for e in (upn, *emails) if e and e.strip()}
    return bool(claims & settings.firm_admins)


# Rows that pin the platform project: the store refuses a different pick once any exist (a held
# sync lock refuses it too, but only for the length of a sync).
_PLATFORM_PINNING_TABLES = ("rfis", "sync_state")


def _platform_of(project: dict) -> str | None:
    """The platform project id a runtime (and its client) was built for."""
    return (project.get("connector_settings") or {}).get("project_id")


def _platform_project_locked(store, pid: str) -> bool:
    """Whether the project's platform project can no longer be changed (synced data exists)."""
    counts = store.project_row_counts(pid)
    return any(counts.get(t, 0) for t in _PLATFORM_PINNING_TABLES)


def _connection_json(store, pid: str, *, details: bool) -> dict:
    """The project's ACC connection; account details only when `details`."""
    ident = store.get_acc_identity(pid)
    connected = (bool(ident.get("connected")) if ident
                 else store.get_credentials(pid) is not None)
    out: dict[str, Any] = {"connected": connected}
    if details:
        out["accountName"] = (ident or {}).get("name")
        out["accountEmail"] = (ident or {}).get("email") or None
    return out


def _latest(*values: str | None) -> str | None:
    present = [v for v in values if v]
    return max(present, key=datetime.fromisoformat) if present else None


def _landing(settings: Settings, pid: str, acc: str) -> str:
    """Where the OAuth callback sends the browser: the project's setup page."""
    return f"{settings.frontend_url}/?" + urlencode({"project": pid, "page": "setup",
                                                     "acc": acc})


# ====================================================================== field catalog routes
# Self-contained: the project's field catalog for consumers and the setup page editor, the ACC
# export upload, and the legacy-shaped `/rfis/attributes` alias. Error bodies carry the code
# both as `error` (the app-wide key) and `code`.

import contextlib  # noqa: E402
import csv  # noqa: E402
import tempfile  # noqa: E402
import zipfile  # noqa: E402

from fastapi import Body  # noqa: E402
from openpyxl.utils.exceptions import InvalidFileException  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402

from backend.acc.fields import BUILTIN_RFI_FIELDS  # noqa: E402
from backend.catalog import catalog_json, catalog_usage, load_catalog  # noqa: E402
from backend.errors import DuplicateName, StaleCatalog  # noqa: E402
from backend.import_acc_export import (  # noqa: E402
    MAX_CELLS as IMPORT_MAX_CELLS,
    MAX_ROWS as IMPORT_MAX_ROWS,
    ExportTooLarge,
    import_export,
)

IMPORT_SUFFIXES = (".xlsx", ".xlsm", ".csv")
IMPORT_MAX_MB = 10
IMPORT_MAX_BYTES = IMPORT_MAX_MB * 1024 * 1024
_IMPORT_CHUNK = 1024 * 1024
_MULTIPART_SLACK = 64 * 1024  # multipart framing + the dryRun field, on top of the file
_XLSX_MAGIC = b"PK\x03\x04"
_TRUTHY = frozenset({"1", "true", "yes", "on"})
# What a malformed upload raises while being read (never shown: the client gets a code).
_UNREADABLE = (ValueError, KeyError, zipfile.BadZipFile, csv.Error, InvalidFileException)


def _coded(code: str, status: int, **extra) -> JSONResponse:
    return JSONResponse(jsonable_encoder({"error": code, "code": code, **extra}),
                        status_code=status)


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in _TRUTHY


def _editor_catalog(store, pid: str, kind: str) -> dict:
    """The catalog source (the data the editor changes), every field and option, with usage."""
    return catalog_json(load_catalog(store, pid, kind, source="catalog"), all_=True,
                        usage=catalog_usage(store, pid, kind))


def _patch_changes(body: Any) -> tuple[int, dict] | JSONResponse:
    """`{name?: str|null, hidden?: bool, version: int}` -> (version, store kwargs). A blank
    name clears the manual name (like null)."""
    if not isinstance(body, dict):
        return _coded("bad_request", 400, detail="expected a JSON object")
    version = body.get("version")
    if type(version) is not int:  # noqa: E721 - bool is not a version
        return _coded("bad_request", 400, detail="version is required")
    changes: dict[str, Any] = {}
    if "name" in body:
        name = body["name"]
        if name is not None and not isinstance(name, str):
            return _coded("invalid_name", 400)
        changes["name"] = name if name is not None and name.strip() else None
    if "hidden" in body:
        if not isinstance(body["hidden"], bool):
            return _coded("bad_request", 400, detail="hidden must be true or false")
        changes["hidden"] = body["hidden"]
    if not changes:
        return _coded("bad_request", 400, detail="nothing to change")
    return version, changes


def _catalog_update(store, pid: str, kind: str, write: Callable[[], Any]) -> Any:
    """Run one editor write and map its refusals; on success the fresh editor catalog."""
    try:
        write()
    except StaleCatalog:
        return JSONResponse(jsonable_encoder({"error": "stale_catalog", "code": "stale_catalog",
                                              "catalog": _editor_catalog(store, pid, kind)}),
                            status_code=409)
    except DuplicateName as e:
        return _coded("duplicate_name", 409, what=e.what, name=e.name)
    except KeyError:
        return _coded("not_found", 404)
    except ValueError:
        return _coded("invalid_name", 400)
    return _editor_catalog(store, pid, kind)


def _legacy_attribute(f) -> dict:
    """A visible catalog field in the old `/rfis/attributes` shape (options: custom fields'
    non-hidden ones; unnamed fields and options under their neutral "Unnamed ..." label)."""
    out = {"key": f.key, "label": f.label, "type": f.type, "category": f.category}
    if f.origin == "custom":
        options = [{"key": o.id, "label": o.label} for o in f.options if not o.hidden]
        if options:
            out["options"] = options
    return out


async def _save_upload(upload) -> tuple[str | None, JSONResponse | None]:
    """Copy the upload to a temp file with its suffix, at most IMPORT_MAX_BYTES (stops reading
    early). (path, None) or (None, error response)."""
    suffix = os.path.splitext(str(getattr(upload, "filename", "") or ""))[1].lower()
    if suffix not in IMPORT_SUFFIXES:
        return None, _coded("unsupported_file", 400)
    fd, path = tempfile.mkstemp(prefix="acc-export-", suffix=suffix)
    size, head = 0, b""
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await upload.read(_IMPORT_CHUNK):
                size += len(chunk)
                if size > IMPORT_MAX_BYTES:
                    raise OverflowError
                if len(head) < len(_XLSX_MAGIC):
                    head += chunk[:len(_XLSX_MAGIC)]
                out.write(chunk)
    except OverflowError:
        os.unlink(path)
        return None, _coded("file_too_large", 413, maxMb=IMPORT_MAX_MB)
    if suffix != ".csv" and not head.startswith(_XLSX_MAGIC):
        os.unlink(path)
        return None, _coded("unreadable_file", 400)
    return path, None


def _add_field_routes(app: FastAPI) -> None:
    @app.get("/api/projects/{pid}/fields")
    def get_fields(request: Request, kind: str = "rfi",
                   all_: str | None = Query(None, alias="all"),
                   ctx: ProjectCtx = Depends(project_access("view"))):
        """The project's field catalog: visible fields and named options for consumers;
        `all=1` (edit_settings) every field and option with usage, for the setup page."""
        if kind != "rfi":
            return _coded("bad_request", 400, detail="unknown item kind")
        store = request.app.state.store
        if not _truthy(all_):
            return catalog_json(load_catalog(store, ctx.pid, kind, source="catalog"))
        if not allowed(ctx.access, "edit_settings"):
            raise Forbidden()
        return _editor_catalog(store, ctx.pid, kind)

    @app.patch("/api/projects/{pid}/fields/{key}")
    def patch_field(request: Request, key: str, body: Any = Body(None), kind: str = "rfi",
                    ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Name (null/blank clears the manual name) or hide one field; version-checked,
        audited `field_updated` by the store."""
        if kind != "rfi":
            return _coded("bad_request", 400, detail="unknown item kind")
        parsed = _patch_changes(body)
        if isinstance(parsed, JSONResponse):
            return parsed
        version, changes = parsed
        store = request.app.state.store
        return _catalog_update(store, ctx.pid, kind, lambda: store.update_catalog_field(
            ctx.pid, kind, key, expected_version=version, by=ctx.user.upn, **changes))

    @app.patch("/api/projects/{pid}/fields/{key}/options/{option_id}")
    def patch_option(request: Request, key: str, option_id: str, body: Any = Body(None),
                     kind: str = "rfi",
                     ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """As PATCH /fields/{key} for one option of a custom field (built-in -> 404);
        audited `option_updated`."""
        if kind != "rfi":
            return _coded("bad_request", 400, detail="unknown item kind")
        parsed = _patch_changes(body)
        if isinstance(parsed, JSONResponse):
            return parsed
        version, changes = parsed
        store = request.app.state.store
        return _catalog_update(store, ctx.pid, kind, lambda: store.update_catalog_option(
            ctx.pid, kind, key, option_id, expected_version=version, by=ctx.user.upn,
            **changes))

    @app.post("/api/projects/{pid}/fields/import")
    async def import_fields(request: Request,
                            ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Upload an ACC RFI log export (multipart `file`: .xlsx/.xlsm/.csv, at most 10 MB;
        `dryRun` form field or query: preview, nothing written). Returns the import's id-free
        summary; an applied import is audited `fields_imported`. The body is read only after
        the access check."""
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > IMPORT_MAX_BYTES + _MULTIPART_SLACK:
            return _coded("file_too_large", 413, maxMb=IMPORT_MAX_MB)
        try:
            form = await request.form(max_files=1, max_fields=5)
        except Exception as e:  # malformed multipart (starlette raises HTTPException/others)
            logger.info("fields import: bad form: %s", e)
            return _coded("unsupported_file", 400)
        try:
            upload = form.get("file")
            if upload is None or isinstance(upload, str):
                return _coded("unsupported_file", 400)
            dry_run = _truthy(form.get("dryRun") or request.query_params.get("dryRun"))
            path, error = await _save_upload(upload)
        finally:
            await form.close()
        if error is not None:
            return error
        store = request.app.state.store
        try:
            summary = await run_in_threadpool(import_export, path, store, ctx.pid,
                                              dry_run, ctx.user.upn)
        except ExportTooLarge:  # a valid file, just too big to read: its own code
            logger.warning("fields import: export over the row/cell limits")
            return _coded("export_too_large", 413, maxRows=IMPORT_MAX_ROWS,
                          maxCells=IMPORT_MAX_CELLS)
        except _UNREADABLE as e:
            logger.warning("fields import: unreadable file: %s: %s", type(e).__name__, e)
            return _coded("unreadable_file", 400)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)
        ui = summary["ui"]
        if not dry_run:
            await run_in_threadpool(store.add_audit, ctx.pid, ctx.user.upn, "fields_imported", {
                k: ui[k] for k in ("rows", "joined", "fieldsNamed", "optionsNamed",
                                   "peopleNamed")} | {"conflicts": len(ui["conflicts"])})
        return ui

    @app.get("/api/projects/{pid}/rfis/attributes")
    def rfi_attributes(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """Legacy alias (until the frontend reads /fields): the visible catalog fields in the
        old shape, from the default catalog source. Database unavailable -> built-ins only
        (never raw custom keys)."""
        try:
            catalog = load_catalog(request.app.state.store, ctx.pid)
        except _DB_ERRORS as e:
            logger.warning("attributes: catalog unavailable: %s", e)
            return {"attributes": [{"key": f["key"], "label": f["name"], "type": f["type"],
                                    "category": f["category"]} for f in BUILTIN_RFI_FIELDS]}
        return {"attributes": [_legacy_attribute(f) for f in catalog.visible_fields()]}


# ====================================================================== routes

def _mirror_into_views(store, pid: str, configs: dict, by: str) -> None:
    """`config:increments` -> the `inc-N` views' query / columns (only what changed; on a
    concurrent edit re-read and retry once). Best effort: the legacy write stands."""
    from backend.classify import parse_view_increment
    from backend.conditions_legacy import legacy_columns, legacy_view_query
    from backend.errors import StaleView

    catalog = None
    try:
        catalog = load_catalog(store, pid)
    except Exception:  # noqa: BLE001 - labels then come from the field list
        logger.warning("project %s: catalog unavailable for the view mirror", pid, exc_info=True)
    for name, cfg in configs.items():
        n = parse_view_increment(name)
        if n is None or not isinstance(cfg, dict):
            continue
        try:
            want = {"query": legacy_view_query(cfg.get("searchTerm") or "", n),
                    "columns": legacy_columns(cfg.get("fields"), catalog)}
            for attempt in range(2):
                view = store.get_view_def(pid, f"inc-{n}")
                if view is None:
                    break
                changes = {k: v for k, v in want.items() if view.get(k) != v}
                if not changes:
                    break
                try:
                    store.update_view(pid, view["id"], changes, view["version"], by)
                    break
                except StaleView:
                    if attempt:
                        raise
        except Exception:  # noqa: BLE001 - the config write stands; logged for follow-up
            logger.warning("project %s: INC %s config not mirrored into its view", pid, n,
                           exc_info=True)


def _add_routes(app: FastAPI) -> None:
    from backend.projects import is_syncable  # backend.projects imports this module
    from backend.app_conditions import (  # imports this module
        VIEW_DECISION_ERRORS, add_condition_routes, stored_view)
    from backend.app_highlights import add_highlight_routes  # imports this module

    # ------------------------------------------------------------ identity / projects

    @app.get("/api/me")
    def me(user: User = Depends(require_user)):
        return {"oid": user.oid, "upn": user.upn, "name": user.name, "isAdmin": user.is_admin,
                "isPrincipal": user.is_principal}

    @app.get("/api/projects")
    def list_projects(request: Request, user: User = Depends(require_user)):
        store = request.app.state.store
        roles = store.memberships(user.oid, user.emails)
        out = []
        for p in store.list_projects():
            access = resolve_access(user, roles.get(p["id"]), p["status"])
            if access is None or access.role is None:
                continue
            out.append({"id": p["id"], "name": p["name"], "status": p["status"],
                        "role": access.role, "permissions": permissions(access)})
        return {"projects": out}

    @app.get("/api/projects/{pid}")
    def project_detail(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        store = request.app.state.store
        connection = _connection_json(store, ctx.pid,
                                      details=allowed(ctx.access, "manage_members"))
        sync = store.sync_health(ctx.pid)
        sync["lastError"] = public_error(ctx.access, sync.get("lastError"))
        out = {**_project_json(ctx.runtime.project), "role": ctx.access.role,
               "permissions": permissions(ctx.access), "connection": connection,
               "sync": sync}
        if allowed(ctx.access, "connect"):  # only those who can change the platform project
            out["platformProjectLocked"] = _platform_project_locked(store, ctx.pid)
        return out

    @app.post("/api/projects", status_code=201)
    def create_project(request: Request, body: CreateProjectBody,
                       user: User = Depends(require_admin)):  # create_project: Admin only
        store = request.app.state.store
        pid = body.id.strip()
        try:
            name = check_project_name(body.name)
            if store.get_project(pid) is not None:
                return _error("project_exists")
            project = store.create_project(pid, name, "acc", user.upn)
        except ValueError as e:
            if "already exists" in str(e):
                return _error("project_exists")
            return _bad_request(str(e))
        return _project_json(project)

    @app.patch("/api/projects/{pid}")
    def patch_project(request: Request, body: PatchProjectBody,
                      ctx: ProjectCtx = Depends(project_access("manage_project"))):
        changes = {k: v for k, v in (("name", body.name), ("status", body.status))
                   if v is not None}
        try:
            if "name" in changes:
                changes["name"] = check_project_name(changes["name"])
            project = request.app.state.store.update_project(ctx.pid, changes, ctx.user.upn)
        except ValueError as e:
            return _bad_request(str(e))
        return _project_json(project)

    # ------------------------------------------------------------ ACC connection

    @app.get("/api/projects/{pid}/connection")
    def connection_detail(request: Request,
                          ctx: ProjectCtx = Depends(project_access("manage_members"))):
        store = request.app.state.store
        ident = store.get_acc_identity(ctx.pid) or {}
        health = store.sync_health(ctx.pid)
        return {**_connection_json(store, ctx.pid, details=True),
                "connectedAt": ident.get("connected_at"),
                "connectedBy": ident.get("connected_by"),
                "lastSyncAt": _latest(health.get("lastIncrementalSuccessAt"),
                                      health.get("lastFullSuccessAt")),
                "lastError": public_error(ctx.access, health.get("lastError"))}

    @app.post("/api/projects/{pid}/connection/connect")
    def connect(request: Request, ctx: ProjectCtx = Depends(project_access("connect"))):
        state, nonce = request.app.state.store.create_oauth_state(
            ctx.pid, ctx.user.oid, ctx.user.upn, sorted(ctx.user.emails))
        return {"startUrl": "/api/acc/connect/start?" + urlencode({"state": state,
                                                                   "nonce": nonce})}

    @app.post("/api/projects/{pid}/connection/disconnect")
    def disconnect(request: Request, ctx: ProjectCtx = Depends(project_access("connect"))):
        request.app.state.store.clear_connection(ctx.pid, by=ctx.user.upn)
        return {"connected": False}

    @app.get("/api/acc/connect/start")
    def acc_connect_start(request: Request, state: str = "", nonce: str = ""):
        if not state or not nonce:
            return _html_error("This connect link is incomplete. Start again from the app.")
        settings: Settings = request.app.state.settings
        resp = RedirectResponse(authorize_url(settings, state), status_code=302)
        secure = (request.url.scheme == "https"
                  or settings.aps_redirect_uri.lower().startswith("https://"))
        resp.set_cookie(NONCE_COOKIE, nonce, max_age=NONCE_MAX_AGE, path="/callback",
                        httponly=True, secure=secure, samesite="lax")
        return resp

    @app.get("/callback")
    def callback(request: Request, code: str | None = None, state: str | None = None,
                 error: str | None = None):
        st = request.app.state
        nonce = request.cookies.get(NONCE_COOKIE) or ""
        consumed = st.store.consume_oauth_state(state, nonce) if state and nonce else None
        project_id, _admin_oid, admin_upn, admin_emails = consumed or (None, None, None, ())
        # the state's project is the only target; a state without a registered project (e.g.
        # one made for the legacy 'global' connection) is invalid
        project = (st.store.get_project(project_id)
                   if project_id and project_id != LEGACY_CONNECTION_ID else None)
        # re-checked now: the initiating admin must still be an admin, the project not archived
        if (project is None or project["status"] == "archived"
                or not _still_admin(st.settings, admin_upn, admin_emails)):
            return _html_error("This ACC sign-in link is invalid or has expired. "
                               "Start again from the app.")

        def land(acc: str) -> RedirectResponse:
            return RedirectResponse(_landing(st.settings, project_id, acc), status_code=302)

        if error or not code:
            logger.info("ACC connect not completed: %s", error or "no code")
            resp = land("denied")
        else:
            rt = st.registry.get(project_id)
            platform = _platform_of(rt.project)
            before = (st.store.get_acc_identity(project_id) or {}).get("user_id")
            try:
                if platform:
                    connect_and_identify(st.store, rt.client, project_id, code, admin_upn,
                                         expect_platform=platform)
                else:  # identified once its platform project is chosen
                    rt.client.connect_with_code(code, by=admin_upn)
            except (AccError, AccAuthExpired, ValueError) as e:
                # nothing was stored: the prior connection is untouched
                logger.error("ACC connect failed: %s", e)
                try:
                    st.store.add_audit(project_id, admin_upn, "connect_failed",
                                       _connect_failure(e))
                except Exception:  # noqa: BLE001 - the browser still lands on setup
                    logger.exception("could not audit the failed connect")
                resp = land("error")
            else:
                after = (st.store.get_acc_identity(project_id) or {}).get("user_id")
                if platform and after and after != before:
                    logger.info("ACC identity changed; starting a full sync")
                    rt.sync.start_soon("full")
                resp = land("connected")
        resp.delete_cookie(NONCE_COOKIE, path="/callback")
        return resp

    # ------------------------------------------------------------ platform project

    def _platform_call(fn: Callable[[], Any]) -> Any:
        """ACC 403 on hubs/projects/identify means the firm's ACC account has not added the
        app's integration -> IntegrationRequired (409 `integration_required`)."""
        try:
            return fn()
        except AccError as e:
            if e.status == 403:
                raise IntegrationRequired() from None
            raise

    @app.get("/api/projects/{pid}/platform/hubs")
    def platform_hubs(ctx: ProjectCtx = Depends(project_access("connect"))):
        hubs = _platform_call(ctx.runtime.client.list_hubs)
        if not hubs:  # ACC answers an empty list when no hub has provisioned the app
            raise IntegrationRequired()
        return {"hubs": hubs}

    @app.get("/api/projects/{pid}/platform/hubs/{hub_id}/projects")
    def platform_projects(hub_id: str, ctx: ProjectCtx = Depends(project_access("connect"))):
        return {"projects": _platform_call(lambda: ctx.runtime.client.list_projects(hub_id))}

    @app.put("/api/projects/{pid}/platform-project")
    def set_platform_project(request: Request, body: PlatformProjectBody,
                             ctx: ProjectCtx = Depends(project_access("connect"))):
        st = request.app.state
        try:
            # a changed pick clears the identity in the same transaction: an unverified pick
            # is never syncable (a failing sync would write sync_state and lock it in)
            st.store.set_platform_project(ctx.pid, body.hubId, body.projectId, body.name,
                                          body.region, ctx.user.upn)
        except ValueError as e:
            if str(e) == PLATFORM_PROJECT_LOCKED:
                return _error(PLATFORM_PROJECT_LOCKED)
            return _bad_request(str(e))
        st.registry.invalidate(ctx.pid)  # a client for the new platform project
        rt = st.registry.get(ctx.pid)
        if st.store.get_credentials(ctx.pid) is not None:
            # prove the account against the chosen project (not connected: the callback
            # does); on failure the settings are kept and the account stays unidentified.
            # Published only if the pick and connection are still what was verified.
            generation = st.store.connection_generation(ctx.pid)
            who = _platform_call(rt.client.identify)
            try:
                st.store.set_connection_user(
                    ctx.pid, who["user_id"], who["name"], who.get("email") or "",
                    ctx.user.upn, expect_platform=_platform_of(rt.project),
                    expect_generation=generation)
            except (ValueError, KeyError):
                logger.info("platform project %s: changed while verifying", ctx.pid)
                return _error(CONNECTION_CHANGED)
        return {**_project_json(rt.project),
                "connection": _connection_json(st.store, ctx.pid, details=True),
                "platformProjectLocked": _platform_project_locked(st.store, ctx.pid)}

    # ------------------------------------------------------------ members / audit

    @app.get("/api/projects/{pid}/members")
    def list_members(request: Request,
                     ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return {"members": request.app.state.store.list_members(ctx.pid)}

    @app.post("/api/projects/{pid}/members")
    def add_member(request: Request, body: MemberBody,
                   ctx: ProjectCtx = Depends(project_access("manage_members"))):
        try:
            return request.app.state.store.upsert_member(ctx.pid, body.email, body.role,
                                                         ctx.user.upn, name=body.name)
        except ValueError as e:
            return _bad_request(str(e))

    @app.patch("/api/projects/{pid}/members/{email}")
    def set_member_initials(request: Request, email: str, body: MemberInitialsBody,
                            ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """Initials typed by a PM/Admin: 1-4 letters A-Z, unique in the project (409
        `initials_taken`); audited `member_initials_set`."""
        try:
            return request.app.state.store.set_member_initials(ctx.pid, email, body.initials,
                                                               ctx.user.upn)
        except KeyError:
            raise NotFound() from None
        except ValueError as e:
            if str(e) == INITIALS_TAKEN:
                return _error(INITIALS_TAKEN)
            return _bad_request(str(e))

    @app.delete("/api/projects/{pid}/members/{email}")
    def remove_member(request: Request, email: str,
                      ctx: ProjectCtx = Depends(project_access("manage_members"))):
        if not request.app.state.store.remove_member(ctx.pid, email, ctx.user.upn):
            raise NotFound()
        return {"removed": True}

    @app.get("/api/projects/{pid}/audit")
    def audit(request: Request, limit: int = Query(100, ge=1, le=500),
              ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return {"entries": request.app.state.store.list_audit(ctx.pid, limit)}

    @app.post("/api/projects/{pid}/audit/export")
    def audit_export(request: Request, body: ExportAuditBody,
                     ctx: ProjectCtx = Depends(project_access("export"))):
        """The browser built an export from a view (Excel workbook or INC 3 log): audited
        `rfis_exported` (kind, view, group, row count). Nothing else is written."""
        request.app.state.store.add_audit(ctx.pid, ctx.user.upn, "rfis_exported",
                                          body.model_dump())
        return {"ok": True}

    # ------------------------------------------------------------ views

    @app.post("/api/projects/{pid}/views/refresh")
    def views_refresh(ctx: ProjectCtx = Depends(project_access("view"))):
        out = ctx.runtime.sync.refresh(REFRESH_MAX_WAIT)
        if out.get("error"):
            out = {**out, "error": public_error(ctx.access, out["error"])}
        return out

    @app.get("/api/projects/{pid}/views/{view}")
    def get_view(view: str, q: str = "", fields: str | None = None, group: str = "with_nya",
                 ctx: ProjectCtx = Depends(project_access("view"))):
        """`group` as the saved-view rows route (conditions mode alias; else ignored)."""
        try:
            data = ctx.runtime.views.get_view(view, ctx.user, q=q, fields=fields, group=group,
                                              notices=allowed(ctx.access, "manage_members"))
        except ValueError as e:
            if str(e) == "invalid_group":
                return _error("invalid_group", 400)
            raise
        if isinstance(data.get("sync"), dict):
            data["sync"] = {**data["sync"],
                            "lastError": public_error(ctx.access, data["sync"].get("lastError"))}
        dur = float(data.pop("durationMs", 0.0) or 0.0)
        return json_response(data, headers={"Server-Timing": f"view;dur={dur:.1f}"})

    @app.post("/api/projects/{pid}/views/{view}/decisions")
    def decide(request: Request, view: str, body: DecisionBody,
               ctx: ProjectCtx = Depends(project_access("decide"))):
        """A saved view's id first (`conditions` mode only, else 409 conditions_not_enabled);
        anything else is today's by-name route (which aliases in `conditions` mode)."""
        views = ctx.runtime.views
        args = (body.rfiId, body.decision, body.expectedVersion, body.signature, ctx.user)
        try:
            saved = stored_view(request.app.state.store, ctx.pid, view, ctx.user)
            if saved is not None:  # read and checked once: handed on
                return jsonable_encoder(views.decide_view(view, *args, project=ctx.project,
                                                          view=saved))
            return jsonable_encoder(views.decide(view, *args, project=ctx.project))
        except ValueError as e:
            if str(e) in VIEW_DECISION_ERRORS:
                return _error(str(e), 409)
            return _bad_request(str(e))

    @app.post("/api/projects/{pid}/views/{view}/seen")
    def seen(request: Request, view: str, body: SeenBody,
             ctx: ProjectCtx = Depends(project_access("view"))):
        """A saved view's id first (any mode, keyed by the id); else by name as today."""
        views = ctx.runtime.views
        try:
            saved = stored_view(request.app.state.store, ctx.pid, view, ctx.user)
            if saved is not None:  # read and checked once: handed on
                views.mark_seen_view(view, ctx.user, body.cutoff, view=saved)
            else:
                views.mark_seen(view, ctx.user, body.cutoff, project=ctx.project)
        except ValueError as e:
            return _bad_request(str(e))
        return {"ok": True}

    add_condition_routes(app)  # saved views, Try it, schema, settings (/views/order first)
    add_highlight_routes(app)  # /highlight-rules (/highlight-rules/order first)

    # ------------------------------------------------------------ sync / health

    @app.post("/api/projects/{pid}/sync")
    def sync_now(body: SyncBody | None = None,
                 ctx: ProjectCtx = Depends(project_access("view"))):
        """Admins (`connect`) start any sync now. Everyone else may start an incremental one,
        debounced like views/refresh: within REFRESH_DEBOUNCE_SECONDS of the last start nothing
        new runs (`{"started": false, "recent": true}`) and views/refresh serves that result."""
        mode = body.mode if body is not None else "incremental"
        if allowed(ctx.access, "connect"):
            return {"started": ctx.runtime.sync.start(mode) is not None}
        if mode == "full":
            raise Forbidden()
        job, recent = ctx.runtime.sync.start_unless_recent()
        return {"started": job is not None, **({"recent": True} if recent else {})}

    def _syncable_health(store) -> list[tuple[dict, dict | None, bool]]:
        """(project, identity, syncable) for every project."""
        out = []
        for p in store.list_projects():
            ident = store.get_acc_identity(p["id"])
            out.append((p, ident, is_syncable(p, ident)))
        return out

    @app.get("/api/health")
    def health(request: Request):
        """Unauthenticated, so aggregate only: no project ids, names or accounts."""
        st = request.app.state
        ok = st.db.ensure()
        out = dict(_EMPTY_HEALTH)
        if ok:
            try:
                out = aggregate_health([st.store.sync_health(p["id"])
                                        for p, _, syncable in _syncable_health(st.store)
                                        if syncable])
            except Exception as e:  # noqa: BLE001 - health never errors
                logger.warning("health: database check failed: %s", e)
                ok = False
        return {**out, "version": APP_VERSION, "db": ok}

    @app.get("/api/admin/health")
    def admin_health(request: Request, user: User = Depends(require_admin)):
        store = request.app.state.store
        shadow = highlights.SHADOW.counts()  # per process (reset on restart)
        projects = [{"id": p["id"], "name": p["name"], "status": p["status"],
                     "syncable": syncable, "connected": bool((ident or {}).get("connected")),
                     "sync": store.sync_health(p["id"]),
                     "conditionsMode": p.get("conditions_mode") or "legacy",
                     "conditionsShadow": store.get_shadow(p["id"]),
                     "highlightSource": p.get("highlight_source") or highlights.DEFAULT_SOURCE,
                     "highlightShadowChecked": shadow.get(p["id"], {}).get("checked", 0),
                     "highlightShadowMismatches": shadow.get(p["id"], {}).get("mismatches", 0)}
                    for p, ident, syncable in _syncable_health(store)]
        return {"version": APP_VERSION, "db": True, "projects": projects}

    @app.get("/api/admin/metrics")
    async def admin_metrics(request: Request, user: User = Depends(require_admin)):
        """Counters since process start (no ids, no user names): requests per route, ACC
        calls per project and path template, DB pool stats, request threads, GC, memory."""
        limiter = anyio.to_thread.current_default_thread_limiter()
        pools = {}
        for name, pool in (getattr(request.app.state, "pools", None) or {}).items():
            try:
                pools[name] = pool.get_stats()
            except Exception as e:  # noqa: BLE001 - metrics never fail the call
                pools[name] = {"error": type(e).__name__}
        return {"version": APP_VERSION, "process": obs.metrics(), "acc": acc_stats.snapshot(),
                "pools": pools,
                "threads": {"limit": limiter.total_tokens, "busy": limiter.borrowed_tokens}}

    # ------------------------------------------------------------ config / fields

    _add_field_routes(app)  # /fields... and /rfis/attributes (before /rfis/{rfi_id})

    # declared before /rfis/{rfi_id}, which would take "find" for an RFI id
    @app.get("/api/projects/{pid}/rfis/find")
    def find_rfi(number: str = "", ctx: ProjectCtx = Depends(project_access("view"))):
        """Stored, non-deleted RFIs of this project by typed number, open or closed (database
        only): `{"rfis": [{id, number, title, status, match}]}`, see ViewService.find_rfis.
        Empty, too long or odd text -> 400 bad_number."""
        try:
            return {"rfis": ctx.runtime.views.find_rfis(number)}
        except ValueError:
            return _error("bad_number", 400)

    # declared after /rfis/attributes so that path keeps matching the field catalog
    @app.get("/api/projects/{pid}/rfis/{rfi_id}")
    def rfi_detail(rfi_id: str, ctx: ProjectCtx = Depends(project_access("view"))):
        """One stored RFI of this project for the detail panel (database only, never ACC);
        unknown, other-project or deleted RFIs -> 404."""
        return json_response(ctx.runtime.views.rfi_detail(rfi_id, project=ctx.project))

    @app.get("/api/projects/{pid}/lookups")
    def lookups(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """People, locations and custom-attribute labels; database + field list only."""
        return json_response(build_lookups(request.app.state.store, ctx.pid))

    @app.get("/api/projects/{pid}/config/increments")
    def get_increments(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        return request.app.state.store.get_config(ctx.pid, "increments") or {}

    @app.post("/api/projects/{pid}/config/increments")
    def save_increments(request: Request, body: IncrementsBody,
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Today's INC config write; in `conditions` mode the views own it (410). Otherwise the
        same search and columns also go into the `inc-N` views that exist (so a later switch
        to `conditions` shows what was saved last)."""
        store = request.app.state.store
        if (ctx.project or {}).get("conditions_mode") == "conditions":
            return _error("moved_to_views", 410)
        store.set_config(ctx.pid, "increments", body.configs)
        _mirror_into_views(store, ctx.pid, body.configs, ctx.user.upn)
        return {"status": "success"}

    # ------------------------------------------------------------ files

    @app.get("/api/projects/{pid}/rfis/{rfi_id}/attachments")
    def rfi_attachments(request: Request, rfi_id: str,
                        ctx: ProjectCtx = Depends(project_access("export"))):
        """The RFI's files read from ACC now (user-triggered, for when a sync has not stored the
        names yet): shown name, opaque ref, size, modified time. The attachment records (real
        names of files stored under ACC's internal names) are read too, best effort: a failed
        read keeps the stored real names, else the folder names (never an id-only one). Names
        and records are written through when there are any (an empty list would read as
        "synced" yet hide the files ACC counts)."""
        store = request.app.state.store
        _, urn = _rfi_folder(store, ctx.pid, rfi_id)
        client = ctx.runtime.client
        files = client.folder_files(urn)
        try:
            records = client.rfi_attachments(rfi_id)
        except AccAuthExpired:
            raise
        except Exception as e:  # noqa: BLE001 - best effort: folder / stored names instead
            logger.warning("attachments: records of %s not read: %s", rfi_id,
                           str(e) or type(e).__name__)
            records = None
        names = [f["name"] for f in files]
        entries = attachments.file_entries(
            names, records, known=_known_files(store, ctx.pid, rfi_id) if records is None else None)
        if any(names):
            try:
                store.set_attachment_names(ctx.pid, {rfi_id: names}, files={rfi_id: entries})
            except _DB_ERRORS as e:
                logger.warning("attachments: names not stored: %s", e)
        shown = attachments.shown_names(entries)
        return {"files": attachments.listing([{**f, "shown": n} for f, n in zip(files, shown)])}

    @app.post("/api/projects/{pid}/rfis/{rfi_id}/attachments/zip")
    def rfi_attachments_zip(request: Request, rfi_id: str,
                            ctx: ProjectCtx = Depends(project_access("export"))):
        """Every file of the RFI's attachment folder as `<RFI number>/<file name>` (see
        backend.attachments for limits, de-duplication, deadline and partial failure)."""
        data, urn = _rfi_folder(request.app.state.store, ctx.pid, rfi_id)
        ident = str(data.get("customIdentifier") or "").strip()
        folder = safe_filename(ident) if ident else "rfi"
        client = ctx.runtime.client
        with attachments.download_slot():  # full, or ACC paused: 503 busy at once
            files = _shown_files(request.app.state.store, ctx.pid, rfi_id,
                                 client.folder_files(urn))
            out, _ = attachments.build_zip(client, files, folder)
        _audit_download(request.app.state.store, ctx.pid, ctx.user.upn, rfi_id, "zip",
                        [f["name"] for f in files])
        return _file_response(out, "application/zip", f"{folder}.zip")

    @app.post("/api/projects/{pid}/rfis/{rfi_id}/attachments/file")
    def rfi_attachment_file(request: Request, rfi_id: str, body: FileBody,
                            ctx: ProjectCtx = Depends(project_access("export"))):
        """One file by its opaque ref, resolved against a fresh listing of this RFI's own
        folder; a ref that matches nothing there -> 404."""
        store = request.app.state.store
        _, urn = _rfi_folder(store, ctx.pid, rfi_id)
        client = ctx.runtime.client
        with attachments.download_slot():  # full, or ACC paused: 503 busy at once
            files = client.folder_files(urn)
            file = attachments.find_file(files, body.ref.strip())
            if file is None:
                raise NotFound()
            shown = _shown_files(store, ctx.pid, rfi_id, files)[files.index(file)]["name"]
            out = attachments.download_one(client, file)
        _audit_download(store, ctx.pid, ctx.user.upn, rfi_id, "file", [shown])
        return _file_response(out, "application/octet-stream", shown)
