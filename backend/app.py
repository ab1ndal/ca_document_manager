"""FastAPI (ASGI) application: Entra-authenticated API over the Postgres store.

Views read Postgres only. ACC is touched by: the OAuth connect flow, the zip download, and the
sync job, which runs (one at a time per project, under its advisory sync lock, on a separate
sync pool) from

- `POST /api/projects/{pid}/views/refresh` - an incremental delta fired by the UI after showing DB data
  ("show, then refresh"), capped at 12 s wall time, never raises;
- the in-process `Scheduler` - per syncable project and enabled document kind, without
  waiting (per kind at most `SYNC_SLOTS[kind]` at once, RFI = `MAX_CONCURRENT_SYNCS`; failing
  (project, kind) jobs back off), an incremental every
  `SYNC_EVERY_SECONDS` (default 600, 0 disables) between 06 and 20 PT only (outside, only a
  user's Sync now / on-open refresh syncs) and a full sync once per Pacific night in the
  01-05 PT window (never outside it, except a project's first ever; a missed window catches
  up in the next), every `FULL_SYNC_EVERY_SECONDS` / 86400 nights (default 86400 = nightly);
- `POST /api/projects/{pid}/sync` and an ACC (re)connect to a different account (full sync).

Each project has a runtime (client, views, sync coordinator) in `app.state.registry`. Every
`/api/projects/{pid}/...` route checks access server-side (`project_access(action)`): unknown
project, or archived for a non-admin -> 404; known but not allowed -> 403. `/api/me`,
`POST /api/projects` (admins), `/api/health` (unauthenticated, aggregate only),
`/api/acc/connect/start` and `/callback` are global. Every member, connection, project and
platform-project change is audited (`by` = the acting user's upn). A person marked "Left NYA"
on the firm list is refused everywhere but the public three (403 `left_company`; project
routes 404). The people routes (project directory, NYA list) live in `backend.app_people`.

The condition-builder routes (saved views, Try it, the editor schema, scope / received /
tag-set settings) live in `backend.app_conditions` and are added by `_add_routes`.

Routes are plain `def` (run in the threadpool). Request-path DB access fails fast (3 s pool
checkout, 5 s statement timeout) and maps to 503 `{"error": "db_unavailable"}`.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from urllib.parse import quote, urlencode

import anyio.to_thread
from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from pydantic import BaseModel, Field

from backend import attachments, db, item_kinds, live
from backend.access import allowed, permissions, resolve_access
from backend import firm_refresh, obs, review_time, rfi_rounds
from backend.entra_directory import GraphDirectory
from backend.acc.client import authorize_url, safe_filename
from backend.app_conditions import VIEW_DECISION_ERRORS, add_condition_routes, stored_view
from backend.app_dashboard import add_dashboard_routes
from backend.app_fields import (  # noqa: F401 - IMPORT_* re-exported
    IMPORT_MAX_BYTES,
    IMPORT_MAX_CELLS,
    IMPORT_MAX_MB,
    IMPORT_MAX_ROWS,
    add_field_routes,
)
from backend.app_highlights import add_highlight_routes
from backend.app_internal import add_internal_routes
from backend.app_people import (
    add_people_exception_handlers,
    add_people_routes,
    conflict_response,
    member_is_caller,
)
from backend.app_live import add_live_routes
from backend.app_submittals import add_submittal_routes
from backend.api_deps import (  # noqa: F401 - re-exported: backend.app.X keeps working
    DB_ERRORS,
    KindRefused,
    check_kind,
    PUBLIC_ERROR_CODES,
    ProjectCtx,
    _OrjsonResponse,
    iso as _iso,
    json_response,
    project_access,
    public_error,
    require_admin,
    require_user,
    syncable_health,
)
from backend.app_admin import add_admin_routes
from backend.client_events import add_client_event_routes
from backend.auth import TokenValidator, User
from backend.errors import (
    AccAuthExpired,
    AccError,
    AuthRequired,
    AuthUnavailable,
    BadSession,
    Busy,
    Conflict,
    DownloadTooLarge,
    Forbidden,
    LeftCompany,
    LiveBusy,
    LiveOff,
    NotFound,
    TooManyLocks,
    TooManyStreams,
    ViewsExist,
)
from backend.initials import INITIALS_TAKEN
from backend.log_layouts import CONFIG_KEY as LOG_LAYOUTS_KEY
from backend.lookups import build_lookups
from backend.pg_store import PostgresStore
from backend.projects import ProjectRegistry
from backend.secrets_box import SecretBox
from backend.settings import Settings
from backend.store import (
    CONNECTION_CHANGED,
    LEGACY_CONNECTION_ID,
    NO_KIND_ON,
    PLATFORM_PROJECT_LOCKED,
    PROJECT_CONNECTORS,
    KindsChanged,
    PersonConflict,
    SYNCABLE_STATUSES,
    check_project_name,
    kind_sync_health,
    primary_sync_health,
    error_text,
    is_syncable,
)
from backend.runtime import (  # noqa: F401 - re-exported: backend.app.X keeps working
    FIRST_CRAWL_SLOTS_N,
    MAX_CONCURRENT_SYNCS,
    SYNC_POOL_SIZE_ALL_KINDS,
    SYNC_SLOTS,
    MIGRATE_RETRY_SECONDS,
    RECONNECT_SYNC_ATTEMPTS,
    RECONNECT_SYNC_DELAY,
    REFRESH_DEBOUNCE_SECONDS,
    REFRESH_MAX_WAIT,
    REFRESH_POLL_SECONDS,
    SYNC_LOCK_CHECKOUT_TIMEOUT,
    CompressResponses,
    DbState,
    PrewarmOnWrite,
    RefreshCoordinator,
    SyncJob,
    _utcnow,
)
from backend.scheduler import (  # noqa: F401 - re-exported
    DEFAULT_FULL_SYNC_EVERY,
    DEFAULT_FULL_SYNC_HOURS,
    DEFAULT_INCREMENTAL_SYNC_HOURS,
    DEFAULT_SYNC_EVERY,
    FULL_SYNC_TZ,
    Scheduler,
)
from backend.version import _BUILD_FILE, _SHA_RE, APP_VERSION, _app_version  # noqa: F401

logger = logging.getLogger(__name__)
STARTER_VIEW_FAILED = ("The \"All RFIs\" view couldn't be created. Create it in Project setup "
                       "→ Views.")
STARTER_SUBMITTALS_VIEW_FAILED = ("The \"All submittals\" view couldn't be created. Create it in "
                                  "Project setup → Views.")

UTC = timezone.utc

NONCE_COOKIE = "acc_oauth_nonce"
NONCE_MAX_AGE = 600

REQUEST_CHECKOUT_TIMEOUT = 3.0  # seconds; request-path pool checkout
# the view pre-warm's own pool: one build at a time process-wide (`views.PREWARM_BUILD_SLOT`)
PREWARM_POOL_SIZE = 2
# Seconds an idle connection above min_size stays open in the sync / pre-warm / live pools.
IDLE_POOL_MAX_IDLE = 120.0
REQUEST_STATEMENT_TIMEOUT_MS = 5000  # request pool: statement_timeout of each connection
# live updates (backend/live.py): the hub's own pool (enrichment, catch-ups, hello snapshots,
# sweeps, access rechecks), so a reconnect wave never takes request connections
LIVE_POOL_SIZE = 2
LIVE_STATEMENT_TIMEOUT_MS = 5000
# a live read that can't get one of those 2 connections soon gives up (a recheck is skipped
# and tried again later, an enrichment becomes a resync) instead of queueing for 10 s
LIVE_CHECKOUT_TIMEOUT = 2.0
# the LISTEN thread's pass (a `SELECT 1` keepalive after each); also bounds how long a
# shutdown waits for that thread (it stops at the end of its pass)
LIVE_LISTENER_PASS_SECONDS = 2.0

# Request worker threads (anyio's default is 40). One vCPU and little memory: fewer heavy
# requests at once keep peak memory down; a burst queues instead.
REQUEST_THREADS = 16

_DB_ERRORS = DB_ERRORS


def _env_seconds(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(0, int(float(raw)))
    except ValueError:
        logger.warning("ignoring invalid %s=%r; using %s", name, raw, default)
        return default


class RedactOAuthQuery(logging.Filter):
    """uvicorn's access log prints the full path. OAuth codes, states and nonces in
    /callback and /api/acc/connect/start are one-time secrets, and a live stream's tab
    `session` names a lock holder: mask their values."""

    _RE = re.compile(r"\b(code|state|nonce|session)=[^&\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            args[2] = self._RE.sub(r"\1=***", str(args[2]))
            record.args = tuple(args)
        return True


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


class SeenUndoBody(BaseModel):
    cutoff: str
    previous: str | None


class FileBody(BaseModel):
    ref: str


class ExportAuditBody(BaseModel):
    """A client-side export (built in the browser from a view) reported for the audit log."""
    kind: Literal["excel", "inc3_log", "dashboard", "submittal_log"]
    view: str = Field("", max_length=200)
    group: str | None = Field(None, max_length=40)
    rows: int = Field(0, ge=0, le=1_000_000)
    # the document kind exported (must be switched on); recorded only when not "rfi"
    itemKind: Literal["rfi", "submittal"] = "rfi"


class SyncBody(BaseModel):
    mode: Literal["incremental", "full"] = "incremental"


class ItemKindsBody(BaseModel):
    kinds: list[str] = Field(default_factory=list)


class CreateProjectBody(BaseModel):
    id: str = ""
    name: str = ""
    # where the project's documents come from (`projects.connector`); only "acc" today, any
    # other value -> 400 `source_not_available`. Never changeable after creation.
    source: str | None = None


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


def _prewarm_at_startup(app: FastAPI) -> threading.Thread | None:
    """Once migrations ran: pre-warm every syncable project's entry point on a daemon thread
    (never blocks startup or requests; `VIEW_PREWARM=0` or a database not migrated: nothing,
    the first sync after it kicks the pre-warm anyway). The thread, for tests."""
    registry = getattr(app.state, "registry", None)
    if registry is None or registry.prewarm is None or not app.state.db.ready:
        return None

    def run() -> None:
        try:
            n = registry.prewarm_all()
            logger.info("view pre-warm at startup: %d projects", n)
        except Exception:  # noqa: BLE001 - a pre-warm never fails anything else
            logger.exception("view pre-warm at startup failed")

    t = threading.Thread(target=run, daemon=True, name="view-prewarm-startup")
    t.start()
    app.state.startup_prewarm = t
    return t


def _grow_pool(pool) -> Callable[[], None]:
    """The registry's `grow_sync_pool`: the sync pool to `SYNC_POOL_SIZE_ALL_KINDS` (an RFI
    run, a submittal run and the first crawl at once), done once the first project reading
    submittals gets its runtime. Until then the pool keeps the RFI-only size."""
    def grow() -> None:
        if pool.max_size < SYNC_POOL_SIZE_ALL_KINDS:
            pool.resize(pool.min_size, SYNC_POOL_SIZE_ALL_KINDS)
            logger.info("sync pool grown to %d connections (submittal syncs)",
                        SYNC_POOL_SIZE_ALL_KINDS)
    return grow


def _wire(app: FastAPI, store, sync_store, client_factory, now, prewarm_store=None,
          grow_sync_pool=None) -> None:
    app.state.store = store
    app.state.sync_store = sync_store
    # one set of sync slots per app and kind, shared by every project's coordinator of that
    # kind: scheduled and user-triggered syncs of a kind together never exceed its
    # SYNC_SLOTS (RFI: MAX_CONCURRENT_SYNCS); a submittal run never takes the RFI slot
    app.state.sync_slots = threading.BoundedSemaphore(MAX_CONCURRENT_SYNCS)
    app.state.sync_slots_by_kind = {
        "rfi": app.state.sync_slots,
        **{k: threading.BoundedSemaphore(n) for k, n in SYNC_SLOTS.items() if k != "rfi"}}
    app.state.registry = ProjectRegistry(app.state.settings, store, sync_store, now=now,
                                         client_factory=client_factory,
                                         sync_slots=app.state.sync_slots,
                                         sync_slots_by_kind=app.state.sync_slots_by_kind,
                                         prewarm_store=prewarm_store,
                                         grow_sync_pool=grow_sync_pool)
    # the NYA list's Entra / CSV refresh: on the sync store (its own pool, never a request
    # connection); Graph is read only with FIRM_DIRECTORY_SOURCE=graph (or the CLI)
    app.state.firm_refresher = firm_refresh.FirmDirectoryRefresher(
        sync_store, GraphDirectory, app.state.settings, now=now)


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
    # the review-rounds kill switch (RFI_ROUNDS): process-wide, read by the view paths
    rfi_rounds.ENABLED = bool(getattr(settings, "rfi_rounds", True))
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
        pool = sync_pool = prewarm_pool = live_pool = None
        if app.state.store is None:
            # 2 warm connections: opening one from cold (Entra token + TLS) can exceed the 3 s request
            # checkout timeout during a sync, which would show users a needless 503.
            # Its connections carry the request statement timeout from connect (no SET LOCAL
            # round trip per transaction); migrations lift it for their own run.
            pool = db.make_pool(settings, min_size=2,
                                statement_timeout_ms=REQUEST_STATEMENT_TIMEOUT_MS)
            # Syncs get their own pool so they never starve requests: each running sync holds 2
            # connections (its sync lock + work), plus one spare. Sized for RFI syncs; grown
            # to SYNC_POOL_SIZE_ALL_KINDS (max 5) once a project reads submittals (`_grow_pool`).
            # Idle connections above the minimum close after 2 min (sync, pre-warm, live).
            sync_pool = db.make_pool(settings, max_size=db.sync_pool_size(MAX_CONCURRENT_SYNCS),
                                     min_size=1, max_idle=IDLE_POOL_MAX_IDLE)
            # The view pre-warm (one build at a time, process-wide) gets its own pool too, so
            # it never takes one of the request connections.
            prewarm_pool = db.make_pool(settings, max_size=PREWARM_POOL_SIZE, min_size=0,
                                        max_idle=IDLE_POOL_MAX_IDLE)
            app.state.pools = {"request": pool, "sync": sync_pool, "prewarm": prewarm_pool}
            pool.open()  # wait=False: an unreachable DB does not block startup here
            sync_pool.open()
            prewarm_pool.open()
            app.state.db = DbState(pool, sleep=sleep, retry_seconds=migrate_retry_seconds)
            app.state.db.migrate_at_startup()
            request_store = PostgresStore(pool, checkout_timeout=REQUEST_CHECKOUT_TIMEOUT,
                                          box=box)
            _wire(app, request_store, PostgresStore(sync_pool, box=box), client_factory, now,
                  prewarm_store=PostgresStore(prewarm_pool, box=box),
                  grow_sync_pool=_grow_pool(sync_pool))
            if settings.live_updates:
                live_pool = db.make_pool(settings, max_size=LIVE_POOL_SIZE, min_size=0,
                                         statement_timeout_ms=LIVE_STATEMENT_TIMEOUT_MS,
                                         max_idle=IDLE_POOL_MAX_IDLE)
                app.state.pools["live"] = live_pool
                live_pool.open()
        hub, listener = _start_live(app, settings, live_pool, box, now)
        scheduler = None
        if every > 0:
            scheduler = Scheduler(app.state.registry.syncable, app.state.sync_store,
                                  every=every, full_every=full_every,
                                  now=now or getattr(app.state.sync_store, "now", None),
                                  on_tick=app.state.db.ensure,
                                  max_concurrent=MAX_CONCURRENT_SYNCS, caps=SYNC_SLOTS)
            scheduler.start()
        app.state.scheduler = scheduler
        # the daily NYA list refresh from Entra (FIRM_DIRECTORY_SOURCE=graph only; independent
        # of SYNC_EVERY_SECONDS); each tick waits for the migrations
        firm_loop = firm_refresh.start_loop(app.state.firm_refresher, app.state.sync_store,
                                            settings, ready=lambda: app.state.db.ready)
        app.state.firm_refresh_loop = firm_loop
        _prewarm_at_startup(app)
        stop_snapshot = obs.start_snapshot_logger()
        try:
            yield
        finally:
            stop_snapshot()
            if scheduler is not None:
                scheduler.stop()
            if firm_loop is not None:
                firm_loop.stop()
            _stop_live(hub, listener)  # streams end, listener + worker stop: before the pools
            for p in (live_pool, prewarm_pool, sync_pool, pool):
                if p is not None:
                    p.close()

    app = FastAPI(title="CA Document Manager", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.validator = validator
    app.state.store = None
    app.state.scheduler = None
    app.state.firm_refresher = None
    app.state.firm_refresh_loop = None
    app.state.db = DbState(None)
    app.state.pools = {}
    # live updates: a disabled hub (answers live_off) until the lifespan starts the real one
    app.state.live = live.LiveHub(None, enabled=False)
    app.state.live_listener = None
    if store is not None:
        _wire(app, store, sync_store if sync_store is not None else store, client_factory, now)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.frontend_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        # the browser reads view timings (view-load reports) and the id it quotes in errors
        expose_headers=["Server-Timing", "X-Request-Id"],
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


def _start_live(app: FastAPI, settings: Settings, live_pool, box, now):
    """The live hub and its listener (LIVE_UPDATES on): on Postgres a hub on the `live` pool
    fed by a `PgListener` (its own LISTEN connection); with an injected store a hub on that
    store fed by its `add_live_listener` (`MemoryListener`). Off: the disabled hub stays,
    nothing is started. Registers the SIGTERM hook (`main._Server`). -> (hub, listener)."""
    if not settings.live_updates:
        return app.state.live, None
    if live_pool is not None:
        # streams are refused until the listener LISTENs (and while it is down); cursors
        # never run past its last proven-alive pass
        held: dict = {}
        hub = live.LiveHub(
            PostgresStore(live_pool, box=box, checkout_timeout=LIVE_CHECKOUT_TIMEOUT),
            listening=False, listener_ok_at=lambda: held["listener"].last_ok_at,
            publish=_pg_publisher(app.state.pools["request"]),
            publish_leave=_pg_publisher(app.state.pools["request"],
                                        timeout=live.cl.PRESENCE_LEAVE_PUBLISH_TIMEOUT))
        listener = live.PgListener(settings, hub.on_notify, hub.on_reconnect,
                                   pass_seconds=LIVE_LISTENER_PASS_SECONDS,
                                   on_down=hub.on_listener_down)
        held["listener"] = listener
    else:
        store = app.state.store
        clock = now or getattr(store, "now", None)
        hub = live.LiveHub(store, clock=clock)
        listener = (live.MemoryListener(store, hub.on_notify, clock=hub.now)
                    if hasattr(store, "add_live_listener") else None)
    if listener is not None:
        listener.start()
    app.state.live = hub
    app.state.live_listener = listener
    loop = asyncio.get_running_loop()
    live.set_shutdown_hook(lambda: loop.call_soon_threadsafe(hub.begin_shutdown))
    return hub, listener


def _pg_publisher(pool, timeout: float = REQUEST_CHECKOUT_TIMEOUT) -> Callable[[str], None]:
    """The hub's NOTIFY sender (presence): `pg_notify` on a request-pool connection, delivered
    at its commit. Never the `live` pool: its 2 connections serve the stream reads."""
    def publish(text: str) -> None:
        with pool.connection(timeout=timeout) as conn:
            conn.execute("SELECT pg_notify(%s, %s)", (live.cl.CHANNEL, text))
    return publish


def _stop_live(hub, listener) -> None:
    """Shutdown order: open streams end (`bye{shutdown}`), the listener stops (bounded join),
    the hub's worker stops (bounded); the caller closes the pools after this."""
    live.set_shutdown_hook(None)
    if not hub.enabled:
        return
    try:
        hub.begin_shutdown()
        if listener is not None:
            listener.stop()
        hub.close()
    except Exception:  # noqa: BLE001 - shutdown goes on (the pools still close)
        logger.exception("live: stopping the hub failed")


def _add_exception_handlers(app: FastAPI) -> None:
    def handler(status: int, body: Callable[[Exception], dict], headers: dict | None = None):
        def handle(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(jsonable_encoder(body(exc)), status_code=status, headers=headers)
        return handle

    app.add_exception_handler(AuthRequired, handler(401, lambda e: {"error": "unauthenticated"},
                                                    {"WWW-Authenticate": "Bearer"}))
    app.add_exception_handler(Forbidden, handler(403, lambda e: {"error": "forbidden"}))
    app.add_exception_handler(LeftCompany, handler(403, lambda e: {"error": "left_company"}))
    add_people_exception_handlers(app)  # PersonConflict, InitialsTaken, StalePerson, ...
    app.add_exception_handler(NotFound, handler(404, lambda e: {"error": "not_found"}))
    app.add_exception_handler(KindRefused, lambda request, e: JSONResponse(
        {"error": e.code}, status_code=e.status))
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
        # seconds in the body too: Retry-After is not readable cross-origin (CORS)
        {"error": "busy", "retryAfter": e.retry_after}, status_code=503,
        headers={"Retry-After": str(e.retry_after)}))
    app.add_exception_handler(IntegrationRequired,
                              handler(409, lambda e: {"error": "integration_required"}))
    # live updates and cell locks (backend/app_live.py)
    app.add_exception_handler(LiveOff, handler(503, lambda e: {"error": "live_off"}))
    app.add_exception_handler(LiveBusy, handler(503, lambda e: {"error": "live_busy"}))
    app.add_exception_handler(TooManyStreams,
                              handler(429, lambda e: {"error": "too_many_streams"}))
    app.add_exception_handler(TooManyLocks, handler(429, lambda e: {"error": "too_many_locks"}))
    app.add_exception_handler(BadSession, handler(400, lambda e: {"error": "bad_session"}))
    app.add_exception_handler(Conflict, handler(409, lambda e: {
        "error": "conflict", "row": e.row, "bucket": e.bucket,
        "internalPeople": getattr(e, "people", None) or {}}))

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


def _attachment_rfi(rfi_id: str) -> str:
    """The RFI id of an attachment request: a review round's row key (`rfi_rounds.row_key`)
    names its RFI (files are per RFI); anything unparsable is left as it is (-> 404)."""
    try:
        return rfi_rounds.parse_row_key(rfi_id)[0] if rfi_id else rfi_id
    except ValueError:
        return rfi_id


def _rfi_folder(store, pid: str, rfi_id: str) -> tuple[dict, str]:
    """(RFI data, attachment folder urn) of a stored, non-deleted RFI of `pid` (the store reads
    by project, so the folder is that RFI's own); anything else -> NotFound (no cross-project
    reach, and no folder id ever comes from the client). A review round's row key reads its
    RFI's folder."""
    rfi_id = _attachment_rfi(rfi_id)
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
    rfi_id = _attachment_rfi(rfi_id)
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


class _SlotStreamingResponse(StreamingResponse):
    """A streamed download that gives back its download slot and closes its temporary file
    once the response is over: body sent, client gone (Starlette then skips the background
    task) or failed."""

    def __init__(self, *args, fileobj, release: Callable[[], None], **kwargs):
        super().__init__(*args, **kwargs)
        self._fileobj = fileobj
        self._release = release

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                self._fileobj.close()
            finally:
                self._release()


def _file_response(fileobj, media_type: str, filename: str,
                   release: Callable[[], None]) -> StreamingResponse:
    """Stream a temporary file (rewound) to the client; it is closed (and its disk spill
    deleted) and the download slot released (`release`) when the response is over."""
    fileobj.seek(0, os.SEEK_END)
    size = fileobj.tell()
    fileobj.seek(0)
    return _SlotStreamingResponse(
        attachments.iter_file(fileobj), media_type=media_type,
        headers={"Content-Disposition": _content_disposition(filename),
                 "Content-Length": str(size)},
        fileobj=fileobj, release=release)


def _audit_download(store, pid: str, by: str, rfi_id: str, kind: str,
                    names: list[str], failed: int | None = None, *,
                    item_kind: str = "rfi") -> None:
    """Audit `attachments_downloaded` (RFI id, zip/file, count and shown names of the files
    actually delivered, and for a zip the count of listed files left out (`failed`: not
    fetched or not in time); never a URL or storage id). Another document kind
    (`item_kind`) writes `{"itemKind", "itemId"}` instead of `rfiId` (RFI rows unchanged).
    Best effort: the file is already built, a DB error is only logged."""
    detail = ({"rfiId": rfi_id} if item_kind == "rfi"
              else {"itemKind": item_kind, "itemId": rfi_id})
    detail.update({"kind": kind, "files": len(names), "names": names})
    if failed is not None:
        detail["failed"] = failed
    try:
        store.add_audit(pid, by, "attachments_downloaded", detail)
    except _DB_ERRORS as e:
        logger.warning("attachments: download of %s not audited: %s", rfi_id, e)


def _content_disposition(name: str) -> str:
    """attachment; an ASCII fallback name plus the UTF-8 name (RFC 6266 / 5987)."""
    safe = attachments.unique_names([name])[0]
    ascii_name = safe.encode("ascii", "replace").decode("ascii").replace("?", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe, safe='')}"


def _views_of(ctx: ProjectCtx, kind: str | None):
    """The ViewService of `kind` (None / "rfi": the project's RFI service, as before; another
    kind: its own). KindRefused 400 when unknown, 404 `kind_not_enabled` when not switched on
    (RFIs too: a route called without `?kind=` answers 404 while RFIs are off)."""
    return ctx.kind_runtime(kind).views


def _reconnect_syncs(rt) -> None:
    """A reconnect changed the ACC account: a full RFI sync, only while RFIs are on."""
    if rt.rfi_enabled:
        logger.info("ACC identity changed; starting a full sync")
        rt.sync.start_soon("full")


def _project_json(p: dict) -> dict:
    """The stored project (snake_case, datetimes) as API JSON (camelCase; no platform ids)."""
    cs = p.get("connector_settings") or {}
    return {
        "id": p["id"], "name": p["name"], "status": p["status"],
        "connector": p.get("connector"),
        "source": p.get("connector"),  # the same value; the setup UI reads `source`
        "platformProject": {"name": cs.get("name")} if cs.get("project_id") else None,
        "scope": p.get("scope"),
        "createdAt": _iso(p.get("created_at")), "updatedAt": _iso(p.get("updated_at")),
        # kind names only (safe for every role): the header switch reads it
        "itemKinds": list(item_kinds.enabled_kinds(p)),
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


def _synced_before(store, project: dict) -> bool:
    """A sync state of any enabled kind exists (the project synced before)."""
    for kind in item_kinds.enabled_kinds(project):
        kw = {} if kind == item_kinds.RFI else {"item_kind": kind}
        if (store.get_sync_state(project["id"], "incremental", **kw)
                or store.get_sync_state(project["id"], "full", **kw)):
            return True
    return False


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
_PLATFORM_PINNING_TABLES = ("rfis", "sync_state", "submittals", "submittal_sync_state")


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


# ====================================================================== document kinds

# words a source refusal becomes in the enable route (409; nothing stored)
_SOURCE_REFUSALS = {"not_supported": "submittals_unavailable",
                    "forbidden": "submittals_forbidden"}
SOURCE_DISPLAY_NAMES = {"acc": "ACC"}


def _kinds_json(store, ctx: ProjectCtx) -> dict:
    """Per enabled non-RFI kind: `{detailCompleteAt, sourceName, running, firstReadRunning,
    lastError, lastIncrementalSuccessAt, lastFullSuccessAt, stale}` from the kind's sync health, its coordinator and its source; {} when only
    RFIs are on. `lastError` through `public_error` (a code word for non-Admins)."""
    out = {}
    for kind, kr in (ctx.runtime.kinds or {}).items():
        if kind == "rfi":
            continue
        health = store.sync_health(ctx.pid, item_kind=kind)
        coord = kr.sync
        name = getattr(kr.source, "name", None) or getattr(coord.source, "name", None)
        out[kind] = {
            "detailCompleteAt": health.get("detailCompleteAt"),
            "sourceName": SOURCE_DISPLAY_NAMES.get(name, name),
            "running": bool(health.get("running") or coord.is_running()),
            "firstReadRunning": coord.crawl_state() is not None,
            "lastError": public_error(ctx.access, health.get("lastError")),
            # the setup page's sync status line (as the RFI `sync`)
            "lastIncrementalSuccessAt": health.get("lastIncrementalSuccessAt"),
            "lastFullSuccessAt": health.get("lastFullSuccessAt"),
            "stale": bool(health.get("stale")),
        }
    return out


def _persons_only(page) -> bool:
    """The read check's first page holds no company / role in a ball-in-court or manager slot:
    matching the connected person is enough, so an unknown NYA company is no reason for the
    setup note (the sync settles it over every item, `sync_submittals._Run.company_check`)."""
    for rec in getattr(page, "items", None) or ():
        for p in (*rec.ball_in_court, rec.manager):
            if p is not None and p.kind in ("company", "role"):
                return False
    return True


def _ensure_all_submittals(store, pid: str, by: str) -> bool:
    """The "All submittals" view, created when the project has no shared submittal view
    (a shared one already there counts as present). False (logged) when it could not be
    created: the setup UI says so."""
    from backend import submittal_fields
    from backend.conditions import presets
    view = {**presets.all_submittals_view(submittal_fields.default_columns()),
            "owner_key": None}
    try:
        store.create_views_atomic(pid, "submittal", [view], by, require_no_shared=True)
        return True
    except ViewsExist:
        return True
    except Exception:  # noqa: BLE001 - loud in the log and the response
        logger.exception("project %s: the All submittals view could not be created", pid)
        return False


# the RFI read check's ACC refusals (403 / 404) as codes; anything else is a transient failure
_RFI_REFUSALS = {403: "rfis_forbidden", 404: "rfis_unavailable"}
# a kind's read check got no usable answer (502, nothing stored)
_CHECK_FAILED = {"rfi": "rfis_check_failed", "submittal": "submittals_check_failed"}


def item_kind_check_key(kind: str) -> str:
    """The app_config key of a kind's last read-check answer `{ok, code, at, platformProjectId,
    accountId}` (`at` = since when this answer holds: a repeat with the same answer for the
    same platform project and ACC account writes nothing)."""
    return f"item_kind_check:{kind}"


def _check_subject(project: dict | None, identity: dict | None) -> dict:
    """What a read-check answer was about: the platform project and the identified ACC
    account (an answer for another pick or account is no answer)."""
    return {"platformProjectId": (((project or {}).get("connector_settings") or {})
                                  .get("project_id") or None),
            "accountId": (identity or {}).get("user_id") or None}


def _current_check(store, pid: str, project: dict, kind: str,
                   identity: dict | None) -> dict | None:
    """A kind's stored read-check answer `{ok, code, at}` when it was given for the current
    platform project and ACC account; None = never checked (or checked for another pick /
    account, or stored before the subject was kept)."""
    v = store.get_config(pid, item_kind_check_key(kind))
    if not isinstance(v, dict):
        return None
    subject = _check_subject(project, identity)
    if (subject["platformProjectId"] is None or subject["accountId"] is None
            or any(v.get(k) != subject[k] for k in subject)):
        return None
    return {"ok": v.get("ok"), "code": v.get("code"), "at": v.get("at")}


class _CheckUnavailable(Exception):
    """The read check got no usable answer (transient ACC failure, expired sign-in): carries
    the response to send; nothing stored."""

    def __init__(self, response: JSONResponse):
        super().__init__(response.status_code)
        self.response = response


def _read_check(st, ctx: ProjectCtx, kind: str) -> dict:
    """One kind's read check against the project's ACC connection (the project must be
    syncable): RFI = the account + one search page (`identify`); submittal = the account + the
    first list page (+ `companyKnown`). Returns `{ok, code}` (a refusal: ok False with its
    code); a transient failure -> `_CheckUnavailable`."""
    from backend.sources.submittals import SourceError

    if kind == item_kinds.RFI:
        try:
            ctx.runtime.client.identify()
        except AccAuthExpired:
            raise _CheckUnavailable(_error("acc_disconnected", 409)) from None
        except AccError as e:
            code = _RFI_REFUSALS.get(e.status)
            if code is None:
                logger.warning("project %s: RFI read check failed: ACC %s", ctx.pid, e.status)
                raise _CheckUnavailable(_error(_CHECK_FAILED[kind], 502)) from None
            return {"ok": False, "code": code}
        return {"ok": True, "code": None}
    source = st.registry.source_factory(ctx.runtime.client)
    try:  # the account and the first list page, nothing stored
        account = source.account()
        first = source.list_items(updated_from=None, offset=0)
    except SourceError as e:
        code = _SOURCE_REFUSALS.get(e.code)
        if code is None:
            logger.warning("project %s: submittals read check failed: %s", ctx.pid, e)
            raise _CheckUnavailable(_error(_CHECK_FAILED[kind], 502)) from None
        return {"ok": False, "code": code}
    return {"ok": True, "code": None,
            "companyKnown": bool(account.company_role_known) or _persons_only(first)}


def _keep_check(store, pid: str, project: dict, kind: str, result: dict, by: str,
                now) -> dict:
    """Stores a check answer with its subject (platform project + ACC account) and audits it
    (`item_kind_checked`), both only when it is the first answer for that subject or ok /
    code changed: a repeat writes nothing (the view generation stays, no audit row). Returns
    `{ok, code, at}`."""
    identity = store.get_acc_identity(pid)
    prev = _current_check(store, pid, project, kind, identity)
    if (prev is not None and prev["ok"] is result["ok"]
            and prev["code"] == result["code"]):
        return prev
    kept = {"ok": result["ok"], "code": result["code"], "at": now().isoformat()}
    store.set_config(pid, item_kind_check_key(kind),
                     {**kept, **_check_subject(project, identity)})
    store.add_audit(pid, by, "item_kind_checked",
                    {"itemKind": kind, "ok": result["ok"], "code": result["code"]})
    return kept


def _item_kind_checks(store, pid: str, project: dict) -> dict:
    """Per enabled kind its last stored read-check answer `{ok, code, at}` (None = never
    checked for the current platform project and ACC account)."""
    identity = store.get_acc_identity(pid)
    return {kind: _current_check(store, pid, project, kind, identity)
            for kind in item_kinds.enabled_kinds(project)}


def _health_sync_healths(store, project: dict) -> list[dict]:
    """The sync healths `/api/health` takes worst-of over: every enabled kind, except a
    non-RFI kind the ACC account was refused (its stored read check for the current pick /
    account is ok False) or that never had a successful sync (no incremental and no full
    success: a new project's first read still running, or never possible). RFIs always
    count, as before kinds."""
    identity = None
    out = []
    for kind in item_kinds.enabled_kinds(project):
        health = kind_sync_health(store, project["id"], kind)
        if kind != item_kinds.RFI:
            if identity is None:
                identity = store.get_acc_identity(project["id"]) or {}
            check = _current_check(store, project["id"], project, kind, identity)
            if check is not None and check["ok"] is False:
                continue
            if not (health.get("lastIncrementalSuccessAt") or health.get("lastFullSuccessAt")):
                continue
        out.append(health)
    return out


def _check_item_kind(st, ctx: ProjectCtx, kind: str | None):
    """`POST /item-kinds/check` (see the route)."""
    if kind not in item_kinds.ALL_KINDS:
        return _error("invalid_kind", 400)
    store = st.store
    project = ctx.project or ctx.runtime.project
    if not is_syncable(project, store.get_acc_identity(ctx.pid)):
        return _error("not_syncable", 409)
    try:
        result = _read_check(st, ctx, kind)
    except _CheckUnavailable as e:
        return e.response
    kept = _keep_check(store, ctx.pid, project, kind, result, ctx.user.upn, store.now)
    enabled = item_kinds.enabled_kinds(project)
    out = {"kind": kind, "ok": kept["ok"], "code": kept["code"], "at": kept["at"],
           "enabled": kind in enabled,
           # a refusal's prompt offers "Turn off ..." only while another kind stays on
           "canTurnOff": kind in enabled and len(enabled) > 1}
    if "companyKnown" in result:
        out["companyKnown"] = result["companyKnown"]
    return out


def _set_item_kinds(st, ctx: ProjectCtx, kinds: list[str]):
    """`PUT /item-kinds` (see the route)."""
    if any(k not in item_kinds.ALL_KINDS for k in kinds):
        return _error("invalid_kind", 400)
    wanted = [k for k in item_kinds.ALL_KINDS if k in kinds]
    if not wanted:
        return _error(NO_KIND_ON, 400)
    store, registry = st.store, st.registry
    project = ctx.project or ctx.runtime.project
    before = item_kinds.enabled_kinds(project)
    added = [k for k in wanted if k not in before]
    if not added:  # only switching off (or nothing): every stored item is kept
        try:
            stored = store.set_item_kinds(ctx.pid, wanted, ctx.user.upn, expect=before)
        except KindsChanged:
            return _error("kinds_changed", 409)
        registry.invalidate(ctx.pid)
        return {"kinds": list(item_kinds.enabled_kinds(stored)), "syncStarted": False}
    out: dict[str, Any] = {}
    syncable = is_syncable(project, store.get_acc_identity(ctx.pid))
    if syncable:  # a read check per kind switched on; a refusal switches nothing on
        for kind in added:
            try:
                result = _read_check(st, ctx, kind)
            except _CheckUnavailable as e:
                return e.response
            _keep_check(store, ctx.pid, project, kind, result, ctx.user.upn, store.now)
            if not result["ok"]:
                return _error(result["code"], 409)
            if "companyKnown" in result:
                out["companyKnown"] = result["companyKnown"]
    try:  # compare-and-set: another admin's change since this request read the row -> 409
        stored = store.set_item_kinds(ctx.pid, wanted, ctx.user.upn, expect=before)
    except KindsChanged:
        return _error("kinds_changed", 409)
    if item_kinds.SUBMITTAL in added:
        out["presetCreated"] = _ensure_all_submittals(store, ctx.pid, ctx.user.upn)
    registry.invalidate(ctx.pid)
    after = list(item_kinds.enabled_kinds(stored))
    if not syncable:  # checked and first synced once the project can sync
        return {"kinds": after, "syncStarted": False, "checkPending": True, **out}
    rt = registry.get(ctx.pid)
    started = queued = False
    for kind in added:  # a full read: after a long off period it is the honest catch-up
        kind_rt = rt.kinds.get(kind)
        if kind_rt is None:  # the rebuilt runtime has no such kind (switched off meanwhile)
            continue
        coord = kind_rt.sync
        job = coord.start_soon("full", trigger="manual")
        coord.store.add_audit(ctx.pid, ctx.user.upn, "sync_requested",
                              {"mode": "full", "started": job is not None, "itemKind": kind})
        started = started or job is not None
        queued = queued or job is None
    return {"kinds": after, "syncStarted": started, "syncQueued": queued, **out}


# ====================================================================== routes

def _add_routes(app: FastAPI) -> None:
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
                        "role": access.role, "permissions": permissions(access),
                        # kind names only, as the project detail: the first visit's landing kind
                        "itemKinds": list(item_kinds.enabled_kinds(p))})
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
        kinds = _kinds_json(store, ctx)
        if kinds:  # absent when only RFIs are on
            out["kinds"] = kinds
        if allowed(ctx.access, "connect"):  # only those who can change the platform project
            out["platformProjectLocked"] = _platform_project_locked(store, ctx.pid)
        if allowed(ctx.access, "manage_members"):  # the setup page's Document types step
            out["itemKindChecks"] = _item_kind_checks(store, ctx.pid, ctx.runtime.project)
        return out

    @app.put("/api/projects/{pid}/item-kinds")
    def put_item_kinds(request: Request, body: ItemKindsBody,
                       ctx: ProjectCtx = Depends(project_access("manage_project"))):
        """Switch document kinds on / off (Admins; any kind, at least one stays on: an empty
        list -> 400 `no_kind_on`). A kind switched on in a syncable project is read-checked
        first (RFI: account + one search page; submittal: account + first list page; a
        refusal -> 409 with its code, nothing switched on; the answer is kept like
        `POST /item-kinds/check`), then the kinds are stored (audited `item_kinds_set`), the
        "All submittals" view ensured and a full sync of each kind switched on queued. In a
        project that can't sync yet the kinds are stored unchecked (`checkPending`). Switching
        off keeps every stored item; the sync and the switch stop."""
        return _set_item_kinds(request.app.state, ctx, body.kinds)

    @app.post("/api/projects/{pid}/item-kinds/check")
    def check_item_kind(request: Request, kind: str | None = None,
                        ctx: ProjectCtx = Depends(project_access("manage_project"))):
        """One kind's ACC read check (Admins; the project must be syncable, else 409
        `not_syncable`): `{kind, ok, code, at, enabled, canTurnOff[, companyKnown]}`; a
        refusal is ok False with `rfis_forbidden|rfis_unavailable|submittals_forbidden|
        submittals_unavailable` (the kind stays on; the UI offers "Turn off" when
        `canTurnOff`). The answer is kept in app_config `item_kind_check:<kind>` (written only
        when it changed) and audited `item_kind_checked`. No usable answer: 502
        `<kind>s_check_failed` / 409 `acc_disconnected`, nothing kept."""
        return _check_item_kind(request.app.state, ctx, kind)

    def _starter_all_view(store, pid: str, by: str) -> bool:
        """A new project's one shared view, "All RFIs" (every RFI NYA took part in; no
        increment views: an admin adds those in setup). False (logged) when it could not be
        created: the project stands, setup offers the starter again."""
        from backend.conditions import presets
        view = {**presets.all_rfis_view(presets.starter_columns()), "owner_key": None}
        try:
            store.create_views_atomic(pid, "rfi", [view], by,
                                      starter={"preset": "all", "count": 1, "tagSet": None})
            return True
        except Exception:  # noqa: BLE001 - loud in the log and the response, project kept
            logger.exception("project %s: the All RFIs view could not be created", pid)
            return False

    @app.post("/api/projects", status_code=201)
    def create_project(request: Request, body: CreateProjectBody,
                       user: User = Depends(require_admin)):  # create_project: Admin only
        store = request.app.state.store
        pid = body.id.strip()
        source = "acc" if body.source is None else body.source
        if source not in PROJECT_CONNECTORS:  # only ACC can be picked today
            return _error("source_not_available", 400)
        try:
            name = check_project_name(body.name)
            if store.get_project(pid) is not None:
                return _error("project_exists")
            # RFIs and submittals are equal: both on for a new project (each can be turned
            # off in setup; a refused submittal read check prompts to turn them off)
            project = store.create_project(pid, name, source, user.upn,
                                           item_kinds=list(item_kinds.NEW_PROJECT_KINDS))
            # a new project offers no log layout until a PM turns one on (setup page);
            # projects without the setting keep the INC 3 log (`log_layouts.project_layouts`)
            store.set_config(pid, LOG_LAYOUTS_KEY, [])
            # a new project counts "overdue" against "NYA due (calculated)"; projects
            # without the setting keep ACC's due date (`review_time.overdue_by`)
            store.set_config(pid, review_time.OVERDUE_BY_KEY, review_time.NEW_PROJECT_OVERDUE_BY)
        except ValueError as e:
            if "already exists" in str(e):
                return _error("project_exists")
            return _bad_request(str(e))
        out = _project_json(project)
        notices = []
        if not _starter_all_view(store, pid, user.upn):
            notices.append(STARTER_VIEW_FAILED)
        if (item_kinds.SUBMITTAL in item_kinds.enabled_kinds(project)
                and not _ensure_all_submittals(store, pid, user.upn)):
            notices.append(STARTER_SUBMITTALS_VIEW_FAILED)
        if notices:
            out["notices"] = notices
        return out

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

    @app.delete("/api/projects/{pid}")
    def delete_project(request: Request,
                       ctx: ProjectCtx = Depends(project_access("manage_project", runtime=False))):
        """Soft delete (Admins; docs/runbooks/delete-project.md): the row and every data row
        stay, the project reads as unknown from now on (404 on its routes, left out of every
        list, the scheduler, the pre-warm and the health checks). Audited `project_deleted`.
        Restore and purge are by hand."""
        try:
            request.app.state.store.delete_project(ctx.pid, ctx.user.upn)
        except KeyError:
            raise NotFound() from None
        request.app.state.registry.forget(ctx.pid)
        return {"deleted": True}

    # ------------------------------------------------------------ ACC connection

    @app.get("/api/projects/{pid}/connection")
    def connection_detail(request: Request,
                          ctx: ProjectCtx = Depends(project_access("manage_members"))):
        store = request.app.state.store
        ident = store.get_acc_identity(ctx.pid) or {}
        health = primary_sync_health(store, ctx.project or ctx.runtime.project)
        return {**_connection_json(store, ctx.pid, details=True),
                "connectedAt": ident.get("connected_at"),
                "connectedBy": ident.get("connected_by"),
                "lastSyncAt": _latest(health.get("lastIncrementalSuccessAt"),
                                      health.get("lastFullSuccessAt")),
                "lastError": public_error(ctx.access, health.get("lastError")),
                # the one id shown in the UI: the owner's ACC admin allows this app (public:
                # it is in every ACC sign-in URL)
                "apsClientId": request.app.state.settings.aps_client_id}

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
        project_id, admin_oid, admin_upn, admin_emails = consumed or (None, None, None, ())
        # the state's project is the only target; a state without a registered project (e.g.
        # one made for the legacy 'global' connection) is invalid
        project = (st.store.get_project(project_id)
                   if project_id and project_id != LEGACY_CONNECTION_ID else None)
        # re-checked now: the initiating admin must still be an admin and not marked "Left
        # NYA" on the firm list, the project not archived
        if (project is None or project["status"] == "archived"
                or not _still_admin(st.settings, admin_upn, admin_emails)
                or st.store.firm_left(admin_oid or "", {admin_upn or "", *admin_emails})):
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
                    _reconnect_syncs(rt)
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
        """Kept for the old bundle (the new one uses `/people`): assigns someone on the NYA
        list by email: not on the list -> 409 `not_in_firm_list`, unless an Admin adds them (a
        manual firm person); left out / inactive NYA-wide / former / inactive here -> 409 with
        that code and `person: {label, status}`."""
        try:
            return request.app.state.store.upsert_member(
                ctx.pid, body.email, body.role, ctx.user.upn, name=body.name,
                create_firm_person=ctx.user.is_admin)
        except PersonConflict as e:
            return conflict_response(e)
        except ValueError as e:
            return _bad_request(str(e))

    @app.patch("/api/projects/{pid}/members/{email}")
    def set_member_initials(request: Request, email: str, body: MemberInitialsBody,
                            ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """Project-only initials typed by a PM/Admin: 1-4 letters A-Z, free in the project and
        not another NYA person's (409 `initials_taken`); audited `person_initials_override`."""
        try:
            return request.app.state.store.set_member_initials(ctx.pid, email, body.initials,
                                                               ctx.user.upn)
        except KeyError:
            raise NotFound() from None
        except PersonConflict as e:
            return conflict_response(e)
        except ValueError as e:
            if str(e) == INITIALS_TAKEN:
                return _error(INITIALS_TAKEN)
            return _bad_request(str(e))

    @app.delete("/api/projects/{pid}/members/{email}")
    def remove_member(request: Request, email: str,
                      ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """Kept for the old bundle ("Remove member"): marks the person inactive on the project
        (row, initials and history kept); never yourself unless an Admin (400
        `cannot_mark_self`)."""
        store = request.app.state.store
        if not ctx.user.is_admin and member_is_caller(store, ctx.user, ctx.pid, email):
            return _error("cannot_mark_self", 400)
        if not store.remove_member(ctx.pid, email, ctx.user.upn):
            raise NotFound()
        return {"removed": True, "inactive": True}

    @app.get("/api/projects/{pid}/audit")
    def audit(request: Request, limit: int = Query(100, ge=1, le=500),
              ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return {"entries": request.app.state.store.list_audit(ctx.pid, limit)}

    @app.post("/api/projects/{pid}/audit/export")
    def audit_export(request: Request, body: ExportAuditBody,
                     ctx: ProjectCtx = Depends(project_access("export"))):
        """The browser built an export from a view (Excel workbook or INC 3 log): audited
        `rfis_exported` (kind, view, group, row count; `itemKind` when not RFI, a kind the
        project has switched on). Nothing else is written."""
        check_kind(body.itemKind, ctx.project)
        detail = body.model_dump()
        if detail["itemKind"] == "rfi":
            del detail["itemKind"]  # the RFI detail as before kinds
        request.app.state.store.add_audit(ctx.pid, ctx.user.upn, "rfis_exported", detail)
        return {"ok": True}

    # ------------------------------------------------------------ views

    @app.post("/api/projects/{pid}/views/refresh")
    def views_refresh(request: Request, kind: str | None = None,
                      ctx: ProjectCtx = Depends(project_access("view"))):
        """`?kind=` (default rfi; unknown 400 `invalid_kind`, not enabled 404
        `kind_not_enabled`): the kind's on-open delta."""
        kr = ctx.kind_runtime(kind)
        out = kr.sync.refresh(REFRESH_MAX_WAIT)
        if out.get("error"):
            out = {**out, "error": public_error(ctx.access, out["error"])}
        views = ctx.runtime.views if kr.kind == "rfi" else kr.views
        try:  # NYA column values: open tabs reload when a teammate's edit moved it
            out = {**out, "internalStamp": views.internal_stamp()}
        except Exception:  # noqa: BLE001 - the refresh answer never fails for it
            logger.warning("internal stamp read failed for %s", ctx.pid, exc_info=True)
        try:  # people: open tabs re-read the people list when a name / status moved (C19)
            out = {**out, "peopleStamp": request.app.state.store.people_stamp(ctx.pid)}
        except Exception:  # noqa: BLE001 - the refresh answer never fails for it
            logger.warning("people stamp read failed for %s", ctx.pid, exc_info=True)
        return out

    @app.get("/api/projects/{pid}/views/{view}")
    def get_view(view: str, q: str = "", fields: str | None = None, group: str = "with_nya",
                 kind: str | None = None,
                 ctx: ProjectCtx = Depends(project_access("view"))):
        """`group` as the saved-view rows route (conditions mode alias; else ignored).
        `kind` (default rfi; unknown 400, not enabled 404): the shared views of that kind."""
        views = _views_of(ctx, kind)
        try:
            data = views.get_view(view, ctx.user, q=q, fields=fields, group=group,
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
    def decide(request: Request, view: str, body: DecisionBody, kind: str | None = None,
               ctx: ProjectCtx = Depends(project_access("decide"))):
        """A saved view's id first (decided by the service of the view's own kind;
        `rfiId` is the item id); anything else is the by-name route (aliased to the shared
        view of that id or name, of `kind`, default rfi)."""
        args = (body.rfiId, body.decision, body.expectedVersion, body.signature, ctx.user)
        try:
            saved = stored_view(request.app.state.store, ctx.pid, view, ctx.user,
                                project=ctx.project)
            views = _views_of(ctx, saved.get("item_kind", "rfi") if saved is not None
                              else kind)
            if saved is not None:  # read and checked once: handed on
                return jsonable_encoder(views.decide_view(view, *args, project=ctx.project,
                                                          view=saved))
            return jsonable_encoder(views.decide(view, *args, project=ctx.project))
        except ValueError as e:
            if str(e) in VIEW_DECISION_ERRORS:
                return _error(str(e), 409)
            return _bad_request(str(e))

    @app.post("/api/projects/{pid}/views/{view}/seen")
    def seen(request: Request, view: str, body: SeenBody, kind: str | None = None,
             ctx: ProjectCtx = Depends(project_access("view"))):
        """A saved view's id first (keyed by the id); else by name (the aliased view's id;
        shared views of `kind`, default rfi)."""
        try:
            saved = stored_view(request.app.state.store, ctx.pid, view, ctx.user,
                                project=ctx.project)
            views = _views_of(ctx, saved.get("item_kind", "rfi") if saved is not None
                              else kind)
            if saved is not None:  # read and checked once: handed on
                out = views.mark_seen_view(view, ctx.user, body.cutoff, view=saved)
            else:
                out = views.mark_seen(view, ctx.user, body.cutoff, project=ctx.project)
        except ValueError as e:
            return _bad_request(str(e))
        # `cutoff` is the stored mark (Undo echoes it exactly); `undoable`: this call moved it
        return {"ok": True, **out}

    @app.post("/api/projects/{pid}/views/{view}/seen/undo")
    def seen_undo(request: Request, view: str, body: SeenUndoBody, kind: str | None = None,
                  ctx: ProjectCtx = Depends(project_access("view"))):
        """Undo of "mark all seen" (compare-and-set): 409 seen_moved when the mark changed since
        (another tab, a second click; nothing written). Same key resolution as `seen`."""
        try:
            saved = stored_view(request.app.state.store, ctx.pid, view, ctx.user,
                                project=ctx.project)
            views = _views_of(ctx, saved.get("item_kind", "rfi") if saved is not None
                              else kind)
            restored = views.undo_seen(view, ctx.user, body.cutoff, body.previous,
                                       project=ctx.project, saved=saved)
        except ValueError as e:
            return _bad_request(str(e))
        if not restored:
            return _error("seen_moved", 409)
        return {"ok": True}

    add_dashboard_routes(app)  # GET /api/projects/{pid}/dashboard
    add_condition_routes(app)  # saved views, Try it, schema, settings (/views/order first)
    add_highlight_routes(app)  # /highlight-rules (/highlight-rules/order first)
    add_internal_routes(app)  # NYA internal columns, values, log layouts
    add_live_routes(app)  # NYA cell edit locks, the live stream of a view
    add_people_routes(app)  # /people (project directory), /api/firm/people (the NYA list)

    # ------------------------------------------------------------ sync / health

    @app.post("/api/projects/{pid}/sync")
    def sync_now(body: SyncBody | None = None, kind: str | None = None,
                 ctx: ProjectCtx = Depends(project_access("view"))):
        """Admins (`connect`) start any sync now. Everyone else may start an incremental one,
        debounced like views/refresh: within REFRESH_DEBOUNCE_SECONDS of the last start nothing
        new runs (`{"started": false, "recent": true}`) and views/refresh serves that result.
        `?kind=` as views/refresh (default rfi)."""
        mode = body.mode if body is not None else "incremental"
        coord = ctx.kind_runtime(kind).sync
        if allowed(ctx.access, "connect"):
            started = coord.start(mode) is not None
            if mode == "full":  # holds the sync lock for minutes: audited (incremental not)
                detail = {"mode": "full", "started": started}
                if coord.kind != "rfi":
                    detail["itemKind"] = coord.kind
                coord.store.add_audit(ctx.pid, ctx.user.upn, "sync_requested", detail)
            return {"started": started}
        if mode == "full":
            raise Forbidden()
        job, recent = coord.start_unless_recent()
        return {"started": job is not None, **({"recent": True} if recent else {})}

    @app.get("/api/health")
    def health(request: Request):
        """Unauthenticated, so aggregate only: no project ids, names or accounts. `stale` is
        true when the database is unreachable (freshness cannot be proven) or a project that
        synced before is no longer syncable (`disconnected`: a dead ACC token, the
        integration removed, ...); always 200 (the platform health check must not restart
        the instance for a problem a restart cannot fix)."""
        st = request.app.state
        ok = st.db.ensure()
        out = dict(_EMPTY_HEALTH)
        disconnected = 0
        if ok:
            try:
                rows = syncable_health(st.store)
                # worst-of over every enabled kind of each syncable project (a kind switched
                # off never goes stale or alerts; its sync state is kept)
                # (a non-RFI kind refused to the account or never synced yet left out)
                out = aggregate_health([h for p, _, syncable in rows if syncable
                                        for h in _health_sync_healths(st.store, p)])
                disconnected = sum(
                    1 for p, _, syncable in rows
                    if not syncable and p.get("status") in SYNCABLE_STATUSES
                    and _synced_before(st.store, p))
            except Exception as e:  # noqa: BLE001 - health never errors
                logger.warning("health: database check failed: %s", e)
                ok = False
                out, disconnected = dict(_EMPTY_HEALTH), 0
        if not ok or disconnected:
            out = {**out, "stale": True}
        return {**out, "disconnected": disconnected, "version": APP_VERSION, "db": ok,
                "ok": ok and not out["stale"]}

    add_admin_routes(app)  # /api/admin/... (health, metrics, sync runs)
    add_client_event_routes(app)  # /api/client-events (browser errors, view-load timings)

    # ------------------------------------------------------------ config / fields

    add_field_routes(app)  # /fields... and /rfis/attributes (before /rfis/{rfi_id})
    # /submittals/find, /submittals/{sid} and its files (find declared before /{sid})
    add_submittal_routes(app, audit_download=_audit_download, file_response=_file_response)

    # declared before /rfis/{rfi_id}, which would take "find" for an RFI id
    @app.get("/api/projects/{pid}/rfis/find")
    def find_rfi(number: str = "", ctx: ProjectCtx = Depends(project_access("view"))):
        """Stored, non-deleted RFIs of this project by typed number, open or closed (database
        only): `{"rfis": [{id, number, title, status, match}]}`, see ViewService.find_rfis.
        Empty, too long or odd text -> 400 bad_number."""
        views = ctx.rfi_views()  # 404 kind_not_enabled while RFIs are off
        try:
            return {"rfis": views.find_rfis(number)}
        except ValueError:
            return _error("bad_number", 400)

    # declared after /rfis/attributes so that path keeps matching the field catalog
    @app.get("/api/projects/{pid}/rfis/{rfi_id}")
    def rfi_detail(rfi_id: str, ctx: ProjectCtx = Depends(project_access("view"))):
        """One stored RFI of this project for the detail panel (database only, never ACC);
        unknown, other-project or deleted RFIs -> 404."""
        return json_response(ctx.rfi_views().rfi_detail(rfi_id, project=ctx.project))

    @app.get("/api/projects/{pid}/lookups")
    def lookups(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """People, locations and custom-attribute labels; database + field catalog only."""
        return json_response(build_lookups(request.app.state.store, ctx.pid))

    # The retired increments config (legacy mode): stubs for stale browser tabs, removed in
    # the next release. GET returns the stored document unchanged; POST is always refused.
    @app.get("/api/projects/{pid}/config/increments")
    def get_increments(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        return request.app.state.store.get_config(ctx.pid, "increments") or {}

    @app.post("/api/projects/{pid}/config/increments")
    def save_increments(ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Retired with the legacy mode (the views own search and columns): always 410 for a
        caller who could save settings (others still 403). Removed in the next release."""
        return _error("retired", 410)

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
        ctx.require_rfis()
        store = request.app.state.store
        rfi_id = _attachment_rfi(rfi_id)  # a review round row: its RFI's files
        _, urn = _rfi_folder(store, ctx.pid, rfi_id)
        client = ctx.runtime.client
        files = client.folder_files(urn)
        try:
            records = client.rfi_attachments(rfi_id)
        except AccAuthExpired:
            raise
        except Exception as e:  # noqa: BLE001 - best effort: folder / stored names instead
            logger.warning("attachments: records of %s not read: %s", rfi_id,
                           error_text(e))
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
        ctx.require_rfis()
        rfi_id = _attachment_rfi(rfi_id)
        data, urn = _rfi_folder(request.app.state.store, ctx.pid, rfi_id)
        ident = str(data.get("customIdentifier") or "").strip()
        folder = safe_filename(ident) if ident else "rfi"
        client = ctx.runtime.client
        # full, or ACC paused: 503 busy at once; held until the body is sent
        release = attachments.take_download_slot()
        # the zip's time limit counts from here: the listing can sit out a 429 pause too
        deadline = time.monotonic() + attachments.DEADLINE_SECONDS
        try:
            files = _shown_files(request.app.state.store, ctx.pid, rfi_id,
                                 client.folder_files(urn, deadline=deadline))
            report: dict = {}
            out, _ = attachments.build_zip(client, files, folder, report=report,
                                           deadline=deadline)
            _audit_download(request.app.state.store, ctx.pid, ctx.user.upn, rfi_id, "zip",
                            [files[i]["name"] for i in report["included"]],
                            failed=len(report["failed"]) + len(report["late"]))
            return _file_response(out, "application/zip", f"{folder}.zip", release)
        except BaseException:
            release()
            raise

    @app.post("/api/projects/{pid}/rfis/{rfi_id}/attachments/file")
    def rfi_attachment_file(request: Request, rfi_id: str, body: FileBody,
                            ctx: ProjectCtx = Depends(project_access("export"))):
        """One file by its opaque ref, resolved against a fresh listing of this RFI's own
        folder; a ref that matches nothing there -> 404."""
        ctx.require_rfis()
        store = request.app.state.store
        rfi_id = _attachment_rfi(rfi_id)
        _, urn = _rfi_folder(store, ctx.pid, rfi_id)
        client = ctx.runtime.client
        # full, or ACC paused: 503 busy at once; held until the body is sent
        release = attachments.take_download_slot()
        # as the zip's: the time limit counts from here and bounds every ACC call (listing,
        # permit and 429 waits, retries) and each S3 read; out of time -> 502 acc_error 0
        deadline = time.monotonic() + attachments.FILE_DEADLINE_SECONDS
        try:
            files = client.folder_files(urn, deadline=deadline)
            file = attachments.find_file(files, body.ref.strip())
            if file is None:
                raise NotFound()
            shown = _shown_files(store, ctx.pid, rfi_id, files)[files.index(file)]["name"]
            out = attachments.download_one(client, file, deadline=deadline)
            _audit_download(store, ctx.pid, ctx.user.upn, rfi_id, "file", [shown])
            return _file_response(out, "application/octet-stream", shown, release)
        except BaseException:
            release()
            raise
