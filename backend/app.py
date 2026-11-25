"""FastAPI (ASGI) application: Entra-authenticated API over the Postgres store.

Views read Postgres only. ACC is touched by: the OAuth connect flow, the zip download, and the
sync job, which runs (one at a time, under the advisory sync lock) from `POST /api/sync` and
after an ACC (re)connect to a different account (full sync).

Routes are plain `def` (run in the threadpool). Request-path DB access fails fast (3 s pool
checkout, 5 s statement timeout) and maps to 503 `{"error": "db_unavailable"}`.
"""
from __future__ import annotations

import html
import io
import logging
import math
import os
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from urllib.parse import urlencode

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
from backend.fields import load_field_list
from backend.pg_store import PostgresStore
from backend.settings import Settings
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

RECONNECT_SYNC_ATTEMPTS = 30
RECONNECT_SYNC_DELAY = 2.0

_DB_ERRORS = (ServiceUnavailable, psycopg.OperationalError, psycopg_pool.PoolTimeout)


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ====================================================================== sync coordination

class SyncJob:
    """One sync run on a daemon thread; `done` is set when it finished (result filled in)."""

    def __init__(self, mode: str):
        self.mode = mode
        self.done = threading.Event()
        self.result: dict | None = None
        self.thread: threading.Thread | None = None


class RefreshCoordinator:
    """One per process. Runs syncs under the store's sync lock on daemon threads."""

    def __init__(self, store, client, project_id: str, *,
                 now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.store = store
        self.client = client
        self.pid = project_id
        self.now = now or _utcnow
        self.sleep = sleep
        self._mu = threading.Lock()
        self._job: SyncJob | None = None
        self.last_job: SyncJob | None = None  # most recently launched (diagnostics / tests)

    # ------------------------------------------------------------ running syncs

    def _launch(self, mode: str) -> SyncJob | None:
        """Caller holds `_mu`. Takes the sync lock here and hands it to a daemon thread, which
        releases it in `finally`. None when another process holds the lock."""
        cm = self.store.try_sync_lock(self.pid)
        lock = cm.__enter__()
        if lock is None:
            cm.__exit__(None, None, None)
            return None
        job = SyncJob(mode)

        def work():
            try:
                job.result = run_sync(self.client, self.store, self.pid, mode, lock=lock,
                                      now=self.now)
            except BaseException as e:  # noqa: BLE001 - e.g. DB down in start/finish_sync
                logger.exception("sync %s crashed", mode)
                job.result = {"status": "error", "mode": mode, "changed": 0,
                              "error": _error_text(e)}
            finally:
                try:
                    cm.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    logger.exception("sync lock release failed")
                with self._mu:
                    if self._job is job:
                        self._job = None
                job.done.set()

        job.thread = threading.Thread(target=work, daemon=True, name=f"sync-{mode}")
        self._job = self.last_job = job
        job.thread.start()
        return job

    def start(self, mode: str) -> SyncJob | None:
        """Start a sync in the background. None when one is already running (here or in
        another process)."""
        with self._mu:
            if self._job is not None:
                return None
            return self._launch(mode)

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


def _error_text(e: BaseException) -> str:
    if isinstance(e, _DB_ERRORS):
        return "db_unavailable"
    if isinstance(e, AccAuthExpired):
        return "acc_disconnected"
    return (str(e) or type(e).__name__)[:200]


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

def _wire(app: FastAPI, store, sync_store, client, now) -> None:
    settings: Settings = app.state.settings
    app.state.store = store
    app.state.sync_store = sync_store
    app.state.client = client if client is not None else AccClient(settings, sync_store)
    app.state.views = ViewService(store, settings.project_id, now=now)
    app.state.sync = RefreshCoordinator(sync_store, app.state.client, settings.project_id,
                                        now=now or getattr(sync_store, "now", None))


def create_app(settings: Settings | None = None, store=None, client=None, validator=None, *,
               sync_store=None,
               now: Callable[[], datetime] | None = None,
               sleep: Callable[[float], None] = time.sleep,
               migrate_retry_seconds: float = MIGRATE_RETRY_SECONDS) -> FastAPI:
    """Build the app. With `store=None` the lifespan builds the Postgres pool, migrates (3
    attempts; starts anyway on failure) and closes the pool on shutdown."""
    settings = settings or Settings.from_env()
    if validator is None and settings.auth_mode == "entra":
        validator = TokenValidator(settings.entra_tenant_id, settings.entra_api_audience)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = None
        if app.state.store is None:
            pool = db.make_pool(settings)
            pool.open()  # wait=False: an unreachable DB does not block startup here
            app.state.db = DbState(pool, sleep=sleep, retry_seconds=migrate_retry_seconds)
            app.state.db.migrate_at_startup()
            request_store = PostgresStore(pool, checkout_timeout=REQUEST_CHECKOUT_TIMEOUT,
                                          statement_timeout_ms=REQUEST_STATEMENT_TIMEOUT_MS)
            _wire(app, request_store, PostgresStore(pool), client, now)
        try:
            yield
        finally:
            if pool is not None:
                pool.close()

    app = FastAPI(title="CA Document Manager", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.validator = validator
    app.state.store = None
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
    app.add_exception_handler(NotFound, handler(404, lambda e: {"error": "not_found"}))
    app.add_exception_handler(AccAuthExpired, handler(409, lambda e: {"error": "acc_disconnected"}))
    app.add_exception_handler(AccError, handler(502, lambda e: {"error": "acc_error",
                                                                "status": e.status}))
    app.add_exception_handler(Conflict, handler(409, lambda e: {"error": "conflict",
                                                                "row": e.row}))

    def db_down(request: Request, exc: Exception) -> JSONResponse:
        logger.warning("database unavailable on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    for exc_type in _DB_ERRORS:
        app.add_exception_handler(exc_type, db_down)


def _add_routes(app: FastAPI) -> None:
    def pid(request: Request) -> str:
        return request.app.state.settings.project_id

    # ------------------------------------------------------------ identity / ACC connection

    @app.get("/api/me")
    def me(user: User = Depends(require_user)):
        return {"oid": user.oid, "upn": user.upn, "name": user.name, "isAdmin": user.is_admin}

    @app.get("/api/acc/status")
    def acc_status(request: Request, user: User = Depends(require_user)):
        store = request.app.state.store
        ident = store.get_acc_identity() or {}
        return {"connected": bool(ident.get("connected")), "accountName": ident.get("name"),
                "sync": store.sync_health(pid(request))}

    @app.post("/api/acc/connect")
    def acc_connect(request: Request, user: User = Depends(require_admin)):
        state, nonce = request.app.state.store.create_oauth_state(user.oid)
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
        nonce = request.cookies.get(NONCE_COOKIE) or ""
        if not state or not nonce or st.store.consume_oauth_state(state, nonce) is None:
            return _html_error("This ACC sign-in link is invalid or has expired. "
                               "Start again from the app.")
        front = st.settings.frontend_url
        if error or not code:
            logger.info("ACC connect not completed: %s", error or "no code")
            resp = RedirectResponse(f"{front}/?acc=denied", status_code=302)
        else:
            before = (st.store.get_acc_identity() or {}).get("user_id")
            try:
                st.client.connect_with_code(code)
            except (AccError, AccAuthExpired) as e:
                logger.error("ACC connect failed: %s", e)
                resp = RedirectResponse(f"{front}/?acc=error", status_code=302)
            else:
                after = (st.store.get_acc_identity() or {}).get("user_id")
                if after and after != before:
                    logger.info("ACC identity changed; starting a full sync")
                    st.sync.start_soon("full")
                resp = RedirectResponse(f"{front}/?acc=connected", status_code=302)
        resp.delete_cookie(NONCE_COOKIE, path="/callback")
        return resp

    @app.post("/api/acc/disconnect")
    def acc_disconnect(request: Request, user: User = Depends(require_admin)):
        request.app.state.store.clear_connection()
        return {"connected": False}

    # ------------------------------------------------------------ views

    @app.get("/api/views/{view}")
    def get_view(request: Request, view: str, q: str = "", fields: str | None = None,
                 user: User = Depends(require_user)):
        data = request.app.state.views.get_view(view, user, q=q, fields=fields)
        dur = float(data.pop("durationMs", 0.0) or 0.0)
        return JSONResponse(jsonable_encoder(data), headers={"Server-Timing": f"view;dur={dur:.1f}"})

    @app.post("/api/views/{view}/decisions")
    def decide(request: Request, view: str, body: DecisionBody,
               user: User = Depends(require_user)):
        try:
            return jsonable_encoder(request.app.state.views.decide(
                view, body.rfiId, body.decision, body.expectedVersion, body.signature, user))
        except ValueError as e:
            return _bad_request(str(e))

    @app.post("/api/views/{view}/seen")
    def seen(request: Request, view: str, body: SeenBody, user: User = Depends(require_user)):
        try:
            request.app.state.views.mark_seen(view, user, body.cutoff)
        except ValueError as e:
            return _bad_request(str(e))
        return {"ok": True}

    # ------------------------------------------------------------ sync / health

    @app.post("/api/sync")
    def sync_now(request: Request, body: SyncBody | None = None,
                 user: User = Depends(require_user)):
        mode = body.mode if body is not None else "incremental"
        if mode == "full" and not user.is_admin:
            raise Forbidden()
        return {"started": request.app.state.sync.start(mode) is not None}

    @app.get("/api/health")
    def health(request: Request):
        st = request.app.state
        ok = st.db.ensure()
        out: dict[str, Any] = {}
        if ok:
            try:
                out = dict(st.store.sync_health(pid(request)))
            except Exception as e:  # noqa: BLE001 - health never errors
                logger.warning("health: database check failed: %s", e)
                ok = False
        return {**out, "version": APP_VERSION, "db": ok}

    # ------------------------------------------------------------ config / fields

    @app.get("/api/rfis/attributes")
    def rfi_attributes(user: User = Depends(require_user)):
        return {"attributes": load_field_list().get("groups", [])}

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
