"""FastAPI (ASGI) application: Entra-authenticated API over the Postgres store.

Views read Postgres only. ACC is touched by: the OAuth connect flow, the zip download, and the
sync job, which runs (one at a time per project, under its advisory sync lock, on a separate
sync pool) from

- `POST /api/views/refresh` - an incremental delta fired by the UI after showing DB data
  ("show, then refresh"), capped at 12 s wall time, never raises;
- the in-process `Scheduler` - per syncable project, without waiting (at most
  `MAX_CONCURRENT_SYNCS` at once, failing projects back off), an incremental every
  `SYNC_EVERY_SECONDS` (default 600, 0 disables) and a full sync (01-05 PT only) when the last
  full success is older than `FULL_SYNC_EVERY_SECONDS` (default 86400);
- `POST /api/sync` and an ACC (re)connect to a different account (full sync).

Routes are plain `def` (run in the threadpool). Request-path DB access fails fast (3 s pool
checkout, 5 s statement timeout) and maps to 503 `{"error": "db_unavailable"}`.
"""
from __future__ import annotations

import html
import io
import logging
import math
import os
import re
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import psycopg
import psycopg_pool
from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from backend import db
from backend.acc.client import AccClient, safe_filename
from backend.auth import TokenValidator, User, current_user
from backend.errors import (
    AccAuthExpired,
    AccError,
    AuthRequired,
    Conflict,
    Forbidden,
    NotFound,
    ServiceUnavailable,
)
from backend.fields import field_catalog, load_field_list
from backend.lookups import build_lookups
from backend.pg_store import PostgresStore
from backend.settings import Settings
from backend.store import RUNNING_HEARTBEAT_SECONDS, SYNC_KINDS, InterimConnectionStore
from backend.sync import run_sync
from backend.views import ViewService

logger = logging.getLogger(__name__)

UTC = timezone.utc
APP_VERSION = os.environ.get("APP_VERSION", "2.0.0-dev")
NONCE_COOKIE = "acc_oauth_nonce"
NONCE_MAX_AGE = 600

REQUEST_CHECKOUT_TIMEOUT = 3.0  # seconds; request-path pool checkout
REQUEST_STATEMENT_TIMEOUT_MS = 5000  # request-path SET LOCAL statement_timeout
MIGRATE_ATTEMPTS = 3
MIGRATE_DELAYS = (2, 4, 8)  # sleep after failed attempt i (the last one is not slept)
MIGRATE_RETRY_SECONDS = 30.0  # later background re-attempts while the schema is not ready

REFRESH_MAX_WAIT = 12.0
REFRESH_DEBOUNCE_SECONDS = 20.0
REFRESH_POLL_SECONDS = 0.5
DEFAULT_SYNC_EVERY = 600
DEFAULT_FULL_SYNC_EVERY = 86400
# The daily full sync holds the sync lock for minutes, during which on-open refreshes cannot run
# a delta. Keep it out of the working day: only between these Pacific hours, unless it never ran
# or is more than 2x overdue (window missed, e.g. host asleep).
FULL_SYNC_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_FULL_SYNC_HOURS = (1, 5)  # [start, end) local hour
RECONNECT_SYNC_ATTEMPTS = 30
# Wait at most this long for the sync lock's own pooled connection: a full sync pool means
# "cannot start now" (skip), never a long stall of the scheduler tick or a refresh.
SYNC_LOCK_CHECKOUT_TIMEOUT = 1.0
MAX_CONCURRENT_SYNCS = 2
RECONNECT_SYNC_DELAY = 2.0

_DB_ERRORS = (ServiceUnavailable, psycopg.OperationalError, psycopg_pool.PoolTimeout)


class ProjectNotRegistered(Exception):
    """503 {"error": "project_not_registered"}: no project configured (interim until Task 8:
    `ACC_PROJECT_ID` unset). The app still starts; the data routes answer this."""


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
    """One per process. Runs syncs under the store's sync lock on daemon threads, lets callers
    join a running one, and serves the near-real-time `/api/views/refresh`."""

    def __init__(self, store, client, project_id: str, *,
                 now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic,
                 debounce_seconds: float = REFRESH_DEBOUNCE_SECONDS,
                 poll_seconds: float = REFRESH_POLL_SECONDS,
                 slots: threading.Semaphore | None = None):
        self.store = store
        # Process-wide sync slots shared by every project's coordinator (None: unbounded). A
        # start - scheduled or user-triggered - that finds no free slot is skipped.
        self.slots = slots
        self.client = client
        self.pid = project_id
        self.now = now or _utcnow
        self.sleep = sleep
        self.monotonic = monotonic
        self.debounce = timedelta(seconds=debounce_seconds)
        self.poll_seconds = poll_seconds
        self._mu = threading.Lock()
        self._job: SyncJob | None = None
        self.last_job: SyncJob | None = None  # most recently launched (diagnostics / tests)

    def is_running(self) -> bool:
        with self._mu:
            return self._job is not None

    def replace_client_if_idle(self, client) -> bool:
        """Swap the client only when no job is running; True if swapped."""
        with self._mu:
            if self._job is not None:
                return False
            self.client = client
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

        def work():
            try:
                job.result = run_sync(self.client, self.store, self.pid, mode, lock=lock,
                                      now=self.now, allow_full_fallback=allow_full_fallback,
                                      lookups=allow_full_fallback)
            except BaseException as e:  # noqa: BLE001 - e.g. DB down in start/finish_sync
                logger.exception("sync %s crashed", mode)
                job.result = {"status": "error", "mode": mode, "changed": 0,
                              "error": _error_text(e)}
            finally:
                try:
                    cm.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    logger.exception("sync lock release failed")
                self._release_slot()
                with self._mu:
                    if self._job is job:
                        self._job = None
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
        (e.g. a sync fenced by the reconnect is still unwinding)."""
        job = self.start(mode)
        if job is not None:
            return job

        def retry():
            for _ in range(attempts):
                self.sleep(delay)
                try:
                    if self.start(mode) is not None:
                        return
                except Exception:  # noqa: BLE001
                    logger.exception("background %s sync could not start", mode)
            logger.warning("background %s sync never got the lock", mode)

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
        except Exception:  # noqa: BLE001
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
    `"capped"` (already `max_concurrent` projects running), `"started"`, or `"error"` (could
    not start). `run()` survives any exception from a tick.

    Back-off: the consecutive-failure count comes from the result of the last job this
    scheduler started for the project (status `"error"`, or a start that raised, is a
    failure; `"ok"`/`"warning"` resets it; `"skipped"` leaves it unchanged). After 1, 2, 3, 4+
    consecutive failures the project sits out 1, 2, 4, 8 ticks (capped at 8). Errors are logged;
    the loop never exits on its own."""

    def __init__(self, projects: Callable[[], list], store, *,
                 every: int, full_every: int, now: Callable[[], datetime] | None = None,
                 full_hours: tuple[int, int] = DEFAULT_FULL_SYNC_HOURS,
                 wait: Callable[[float], bool] | None = None,
                 on_tick: Callable[[], None] | None = None,
                 max_concurrent: int = MAX_CONCURRENT_SYNCS):
        self.projects = projects
        self.store = store
        self.every = every
        self.full_every = full_every
        self.full_hours = full_hours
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
                mode = "full" if self.full_due(pid) else "incremental"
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
        while not self._wait(self.every):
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


class ZipBody(BaseModel):
    storageUrn: str
    customIdentifier: str = ""


class SyncBody(BaseModel):
    mode: Literal["incremental", "full"] = "incremental"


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


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse({"error": "bad_request", "detail": message}, status_code=400)


def _html_error(message: str, status: int = 400) -> HTMLResponse:
    body = ("<!doctype html><meta charset='utf-8'><title>CA Document Manager</title>"
            f"<p>{html.escape(message)}</p>")
    return HTMLResponse(body, status_code=status)


# ====================================================================== app factory

def connect_and_identify(store, client, project_id: str, code: str, by: str) -> None:
    """Exchange the code, then identify the platform account. `connect_with_code` blanks the
    connection's user, so if identifying fails the prior identity (if any) is restored and the
    error re-raised: a failed reconnect never leaves the project unidentified."""
    prior = store.get_acc_identity(project_id)
    client.connect_with_code(code, by=by)
    try:
        who = client.identify()
        store.set_connection_user(project_id, who["user_id"], who["name"], who["email"], by)
    except Exception:
        if prior is not None:
            try:
                store.set_connection_user(project_id, prior["user_id"], prior["name"],
                                          prior.get("email") or "", by)
            except Exception:
                logger.exception("could not restore the prior ACC identity")
        raise


def _wire(app: FastAPI, store, sync_store, client, now) -> None:
    settings: Settings = app.state.settings
    pid = settings.project_id
    # interim until Task 8: one project, `ACC_PROJECT_ID` (== its ACC project id). Before
    # `register-existing` its connection is still the legacy 'global' row; the wrapper switches
    # to the project's own row once the project is registered (same tokens).
    if pid is not None:
        store = InterimConnectionStore(store, pid)
        sync_store = InterimConnectionStore(sync_store, pid)
    app.state.store = store
    app.state.sync_store = sync_store
    app.state.client = (client if client is not None
                        else AccClient(settings, sync_store, pid, pid))
    app.state.views = ViewService(store, pid, now=now)
    # one set of sync slots per app: scheduled and user-triggered syncs together never exceed
    # MAX_CONCURRENT_SYNCS, which is what the sync pool is sized for
    app.state.sync_slots = threading.BoundedSemaphore(MAX_CONCURRENT_SYNCS)
    app.state.sync = RefreshCoordinator(sync_store, app.state.client, pid,
                                        now=now or getattr(sync_store, "now", None),
                                        slots=app.state.sync_slots)


def create_app(settings: Settings | None = None, store=None, client=None, validator=None, *,
               sync_store=None, sync_every: int | None = None,
               full_sync_every: int | None = None,
               now: Callable[[], datetime] | None = None,
               sleep: Callable[[float], None] = time.sleep,
               migrate_retry_seconds: float = MIGRATE_RETRY_SECONDS) -> FastAPI:
    """Build the app. With `store=None` the lifespan builds the Postgres pool, migrates (3
    attempts; starts anyway on failure) and closes the pool on shutdown. `sync_every` /
    `full_sync_every` default to env `SYNC_EVERY_SECONDS` (600; 0 disables the scheduler) /
    `FULL_SYNC_EVERY_SECONDS` (86400)."""
    settings = settings or Settings.from_env()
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
        access = logging.getLogger("uvicorn.access")
        if not any(isinstance(f, RedactOAuthQuery) for f in access.filters):
            access.addFilter(RedactOAuthQuery())
        pool = sync_pool = None
        if app.state.store is None:
            # 3 warm connections: opening one from cold (Entra token + TLS) can exceed the 3 s request
            # checkout timeout during a sync, which would show users a needless 503.
            pool = db.make_pool(settings, min_size=3)
            # Syncs get their own pool so they never starve requests: each running sync holds 2
            # connections (its sync lock + work), plus one spare.
            sync_pool = db.make_pool(settings, max_size=db.sync_pool_size(MAX_CONCURRENT_SYNCS),
                                     min_size=1)
            pool.open()  # wait=False: an unreachable DB does not block startup here
            sync_pool.open()
            app.state.db = DbState(pool, sleep=sleep, retry_seconds=migrate_retry_seconds)
            app.state.db.migrate_at_startup()
            request_store = PostgresStore(pool, checkout_timeout=REQUEST_CHECKOUT_TIMEOUT,
                                          statement_timeout_ms=REQUEST_STATEMENT_TIMEOUT_MS)
            _wire(app, request_store, PostgresStore(sync_pool), client, now)
        scheduler = None
        if every > 0 and settings.project_id is not None:  # interim until Task 8
            from backend.projects import ProjectRuntime  # backend.projects imports this module

            # interim until Task 8: the single configured project as one runtime
            interim = ProjectRuntime({"id": settings.project_id,
                                      "connector_settings": {"project_id": settings.project_id}},
                                     app.state.client, app.state.views, app.state.sync)
            scheduler = Scheduler(lambda: [interim], app.state.sync_store,
                                  every=every, full_every=full_every, now=app.state.sync.now,
                                  on_tick=app.state.db.ensure,
                                  max_concurrent=MAX_CONCURRENT_SYNCS)
            scheduler.start()
        app.state.scheduler = scheduler
        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.stop()
            for p in (sync_pool, pool):
                if p is not None:
                    p.close()

    app = FastAPI(title="CA Document Manager", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.validator = validator
    app.state.store = None
    app.state.scheduler = None
    app.state.db = DbState(None)
    if store is not None:
        _wire(app, store, sync_store if sync_store is not None else store, client, now)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.frontend_origins),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )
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
    app.add_exception_handler(ProjectNotRegistered,
                              handler(503, lambda e: {"error": "project_not_registered"}))
    app.add_exception_handler(NotFound, handler(404, lambda e: {"error": "not_found"}))
    app.add_exception_handler(AccAuthExpired, handler(409, lambda e: {"error": "acc_disconnected"}))
    app.add_exception_handler(AccError, handler(502, lambda e: {"error": "acc_error",
                                                                "status": e.status}))
    app.add_exception_handler(Conflict, handler(409, lambda e: {"error": "conflict",
                                                                "row": e.row,
                                                                "bucket": e.bucket}))

    def db_down(request: Request, exc: Exception) -> JSONResponse:
        logger.warning("database unavailable on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    for exc_type in _DB_ERRORS:
        app.add_exception_handler(exc_type, db_down)


def _add_routes(app: FastAPI) -> None:
    def pid(request: Request) -> str:
        """The single configured project (interim until Task 8)."""
        project_id = request.app.state.settings.project_id
        if project_id is None:
            raise ProjectNotRegistered()
        return project_id

    # ------------------------------------------------------------ identity / ACC connection

    @app.get("/api/me")
    def me(user: User = Depends(require_user)):
        return {"oid": user.oid, "upn": user.upn, "name": user.name, "isAdmin": user.is_admin}

    @app.get("/api/acc/status")
    def acc_status(request: Request, user: User = Depends(require_user)):
        project_id = pid(request)
        store = request.app.state.store
        ident = store.get_acc_identity(project_id) or {}
        return {"connected": bool(ident.get("connected")), "accountName": ident.get("name"),
                "sync": store.sync_health(project_id)}

    @app.post("/api/acc/connect")
    def acc_connect(request: Request, user: User = Depends(require_admin)):
        state, nonce = request.app.state.store.create_oauth_state(pid(request), user.oid,
                                                                  user.upn)
        return {"startUrl": "/api/acc/connect/start?" + urlencode({"state": state,
                                                                   "nonce": nonce})}

    @app.get("/api/acc/connect/start")
    def acc_connect_start(request: Request, state: str = "", nonce: str = ""):
        if not state or not nonce:
            return _html_error("This connect link is incomplete. Start again from the app.")
        settings: Settings = request.app.state.settings
        resp = RedirectResponse(request.app.state.client.authorize_url(state), status_code=302)
        secure = (request.url.scheme == "https"
                  or settings.aps_redirect_uri.lower().startswith("https://"))
        resp.set_cookie(NONCE_COOKIE, nonce, max_age=NONCE_MAX_AGE, path="/callback",
                        httponly=True, secure=secure, samesite="lax")
        return resp

    @app.get("/callback")
    def callback(request: Request, code: str | None = None, state: str | None = None,
                 error: str | None = None):
        st = request.app.state
        project_id = st.settings.project_id
        if project_id is None:  # interim until Task 8
            return _html_error("No project is set up yet.", 503)
        nonce = request.cookies.get(NONCE_COOKIE) or ""
        consumed = st.store.consume_oauth_state(state, nonce) if state and nonce else None
        if consumed is None:
            return _html_error("This ACC sign-in link is invalid or has expired. "
                               "Start again from the app.")
        # interim until Task 8: the state's project is the configured one (or, before
        # register-existing, the legacy 'global' row standing in for it)
        _state_project, _admin_oid, admin_upn = consumed
        front = st.settings.frontend_url
        if error or not code:
            logger.info("ACC connect not completed: %s", error or "no code")
            resp = RedirectResponse(f"{front}/?acc=denied", status_code=302)
        else:
            before = (st.store.get_acc_identity(project_id) or {}).get("user_id")
            try:
                # interim until Task 8: the configured project's platform project is known, so
                # finish identifying now (UCSF reconnect keeps working)
                connect_and_identify(st.store, st.client, project_id, code, admin_upn)
            except (AccError, AccAuthExpired) as e:
                logger.error("ACC connect failed: %s", e)
                resp = RedirectResponse(f"{front}/?acc=error", status_code=302)
            else:
                after = (st.store.get_acc_identity(project_id) or {}).get("user_id")
                if after and after != before:
                    logger.info("ACC identity changed; starting a full sync")
                    st.sync.start_soon("full")
                resp = RedirectResponse(f"{front}/?acc=connected", status_code=302)
        resp.delete_cookie(NONCE_COOKIE, path="/callback")
        return resp

    @app.post("/api/acc/disconnect")
    def acc_disconnect(request: Request, user: User = Depends(require_admin)):
        request.app.state.store.clear_connection(pid(request), by=user.upn)
        return {"connected": False}

    # ------------------------------------------------------------ views

    @app.post("/api/views/refresh")
    def views_refresh(request: Request, user: User = Depends(require_user)):
        pid(request)
        return request.app.state.sync.refresh(REFRESH_MAX_WAIT)

    @app.get("/api/views/{view}")
    def get_view(request: Request, view: str, q: str = "", fields: str | None = None,
                 user: User = Depends(require_user)):
        pid(request)
        data = request.app.state.views.get_view(view, user, q=q, fields=fields)
        dur = float(data.pop("durationMs", 0.0) or 0.0)
        return JSONResponse(jsonable_encoder(data), headers={"Server-Timing": f"view;dur={dur:.1f}"})

    @app.post("/api/views/{view}/decisions")
    def decide(request: Request, view: str, body: DecisionBody,
               user: User = Depends(require_user)):
        pid(request)
        try:
            return jsonable_encoder(request.app.state.views.decide(
                view, body.rfiId, body.decision, body.expectedVersion, body.signature, user))
        except ValueError as e:
            return _bad_request(str(e))

    @app.post("/api/views/{view}/seen")
    def seen(request: Request, view: str, body: SeenBody, user: User = Depends(require_user)):
        pid(request)
        try:
            request.app.state.views.mark_seen(view, user, body.cutoff)
        except ValueError as e:
            return _bad_request(str(e))
        return {"ok": True}

    # ------------------------------------------------------------ sync / health

    @app.post("/api/sync")
    def sync_now(request: Request, body: SyncBody | None = None,
                 user: User = Depends(require_user)):
        pid(request)
        mode = body.mode if body is not None else "incremental"
        if mode == "full" and not user.is_admin:
            raise Forbidden()
        return {"started": request.app.state.sync.start(mode) is not None}

    @app.get("/api/health")
    def health(request: Request):
        st = request.app.state
        ok = st.db.ensure()
        out: dict[str, Any] = {}
        if ok and st.settings.project_id is not None:  # interim until Task 8
            try:
                out = dict(st.store.sync_health(pid(request)))
            except Exception as e:  # noqa: BLE001 - health never errors
                logger.warning("health: database check failed: %s", e)
                ok = False
        return {**out, "version": APP_VERSION, "db": ok}

    # ------------------------------------------------------------ config / fields

    @app.get("/api/rfis/attributes")
    def rfi_attributes(request: Request, user: User = Depends(require_user)):
        """Selectable fields: the field list plus custom attributes named by an imported ACC
        export. Falls back to the field list alone when the database is unavailable."""
        project_id = pid(request)
        try:
            learned = request.app.state.store.get_attribute_labels(project_id)
        except _DB_ERRORS as e:
            logger.warning("attributes: learned labels unavailable: %s", e)
            return {"attributes": load_field_list().get("groups", [])}
        return {"attributes": field_catalog(learned)}

    @app.get("/api/lookups")
    def lookups(request: Request, user: User = Depends(require_user)):
        """People, locations and custom-attribute labels; database + field list only."""
        return build_lookups(request.app.state.store, pid(request))

    @app.get("/api/config/increments")
    def get_increments(request: Request, user: User = Depends(require_user)):
        return request.app.state.store.get_config(pid(request), "increments") or {}

    @app.post("/api/config/increments")
    def save_increments(request: Request, body: IncrementsBody,
                        user: User = Depends(require_user)):
        request.app.state.store.set_config(pid(request), "increments", body.configs)
        return {"status": "success"}

    # ------------------------------------------------------------ files

    @app.post("/api/acc/download-zip")
    def download_zip(request: Request, body: ZipBody, user: User = Depends(require_user)):
        pid(request)
        urn = body.storageUrn.strip()
        if not urn:
            return _bad_request("storageUrn required")
        content, filename = request.app.state.client.download_first_file(urn)
        ident = body.customIdentifier.strip()
        folder = safe_filename(ident) if ident else "rfi"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{folder}/{safe_filename(filename)}", content)
        return Response(buf.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{folder}.zip"'})
