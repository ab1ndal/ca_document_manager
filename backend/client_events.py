"""`POST /api/client-events`: browser error and view-load reports (any signed-in user).

In memory only: errors are scrubbed, logged (WARNING `client error`, at most
LOG_CLIENT_ERRORS_PER_MIN lines a minute) and kept in obs's 50-entry ring; view loads only
update obs's histograms (a load over 8 s also logs one INFO line). No database writes, not
under `/api/projects/{pid}/` (so no pre-warm kick, no generation forget). Always 204, also when
rate-limited (the browser never retries); bodies over 16 KB are refused (413) before parsing.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Literal

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from backend import obs
from backend.access import resolve_access
from backend.api_deps import require_user
from backend.auth import User
from backend.rfi_rules import GROUP_KEYS
from backend.store import PROJECT_ID_RE

logger = logging.getLogger("backend.client")

MAX_BODY = 16384
MAX_EVENTS = 20
PER_USER_PER_MIN = 30
GLOBAL_PER_MIN = 600
LOG_CLIENT_ERRORS_PER_MIN = 60
IDLE_EVICT_SECONDS = 600
VIEWABLE_TTL_SECONDS = 60
SLOW_VIEW_LOAD_MS = 8000
PAGES = ("main", "setup", "highlights", "admin", "dashboard", "login", "other")
ERROR_KINDS = ("error", "rejection", "render")
MAX_MS = 600_000

_REDACT = "<redacted>"
_SCRUBS = (
    (re.compile(r"\b(code|state|nonce|token)=[^&\s\"'<>]+", re.I), r"\1=" + _REDACT),
    (re.compile(r"eyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]+){0,2}"), _REDACT),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"), _REDACT),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                r"[0-9a-fA-F]{12}\b"), _REDACT),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), _REDACT),
)


def scrub(text: str | None) -> str | None:
    """Emails, JWTs, UUIDs, long hex and OAuth query values replaced with `<redacted>`."""
    if text is None:
        return None
    for pattern, repl in _SCRUBS:
        text = pattern.sub(repl, text)
    return text


class Event(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: Literal["error", "rejection", "render", "view_load"]
    message: str | None = Field(None, max_length=300)
    source: str | None = Field(None, max_length=80)
    line: int | None = Field(None, ge=0, le=10_000_000)
    col: int | None = Field(None, ge=0, le=10_000_000)
    stack: str | None = Field(None, max_length=1500)
    projectId: str | None = Field(None, max_length=64)
    requestId: str | None = Field(None, max_length=64)
    ms: float | None = Field(None, ge=0, le=MAX_MS)
    serverMs: float | None = Field(None, ge=0, le=MAX_MS)
    totalMs: float | None = Field(None, ge=0, le=MAX_MS)
    outcome: Literal["ok", "timeout", "error", "offline"] | None = None
    retried: bool | None = None
    cachedFirst: bool | None = None
    group: Literal[GROUP_KEYS] | None = None  # the view-group keys useView sends


class ClientEvents(BaseModel):
    model_config = ConfigDict(extra="ignore")

    events: list[Event] = Field(default_factory=list, max_length=MAX_EVENTS)
    build: str = Field("", max_length=40)
    page: Literal[PAGES] = "other"


class _Bucket:
    __slots__ = ("tokens", "at")

    def __init__(self, tokens: float, at: float):
        self.tokens, self.at = tokens, at


class RateLimiter:
    """Token buckets: per user and global, refilled continuously per minute. Idle user
    buckets (and the viewable-project cache) are evicted after `idle_evict_s`."""

    def __init__(self, per_user_per_min: int = PER_USER_PER_MIN,
                 global_per_min: int = GLOBAL_PER_MIN, idle_evict_s: float = IDLE_EVICT_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self.per_user, self.per_global = per_user_per_min, global_per_min
        self.idle = idle_evict_s
        self.clock = clock
        self._lock = threading.Lock()
        self._users: dict[str, _Bucket] = {}
        self._global = _Bucket(float(global_per_min), clock())
        self._swept = clock()

    @staticmethod
    def _refill(b: _Bucket, cap: int, now: float) -> None:
        b.tokens = min(float(cap), b.tokens + (now - b.at) * cap / 60.0)
        b.at = now

    def allow(self, user_key: str, n: int) -> int:
        """How many of `n` are accepted now (taken from both buckets)."""
        if n <= 0:
            return 0
        with self._lock:
            now = self.clock()
            if now - self._swept >= 60:
                self._sweep(now)
            b = self._users.get(user_key)
            if b is None:
                b = self._users[user_key] = _Bucket(float(self.per_user), now)
            self._refill(b, self.per_user, now)
            self._refill(self._global, self.per_global, now)
            ok = int(min(n, b.tokens, self._global.tokens))
            b.tokens -= ok
            self._global.tokens -= ok
            return ok

    def _sweep(self, now: float) -> None:
        self._swept = now
        for k in [k for k, b in self._users.items() if now - b.at >= self.idle]:
            del self._users[k]

    def __len__(self) -> int:
        with self._lock:
            return len(self._users)


class BodyTooLarge(Exception):
    pass


async def read_bounded(request: Request, limit: int = MAX_BODY) -> bytes:
    """The body, refused (BodyTooLarge) when Content-Length says more than `limit` (nothing
    read) or as soon as the streamed total passes it (chunked bodies too)."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > limit:
                raise BodyTooLarge()
        except ValueError:
            raise BodyTooLarge() from None
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise BodyTooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


def user_key(user: User) -> str:
    """Never logged: only keys the rate limit and the viewable-project cache."""
    return hashlib.sha256((user.oid or "").encode("utf-8")).hexdigest()[:16]


def _viewable(user: User, store) -> frozenset[str]:
    """The project ids `GET /api/projects` lists for this user."""
    roles = store.memberships(user.oid, user.emails)
    out = set()
    for p in store.list_projects():
        access = resolve_access(user, roles.get(p["id"]), p["status"])
        if access is not None and access.role is not None:
            out.add(p["id"])
    return frozenset(out)


class ViewableCache:
    def __init__(self, ttl: float = VIEWABLE_TTL_SECONDS, max_users: int = 5000,
                 clock: Callable[[], float] = time.monotonic):
        self.ttl, self.max_users, self.clock = ttl, max_users, clock
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[float, frozenset[str]]] = {}

    def get(self, key: str, user: User, store) -> frozenset[str]:
        now = self.clock()
        with self._lock:
            hit = self._rows.get(key)
            if hit is not None and now - hit[0] < self.ttl:
                return hit[1]
        ids = _viewable(user, store)
        with self._lock:
            if len(self._rows) >= self.max_users:
                for k in [k for k, (at, _) in self._rows.items() if now - at >= self.ttl]:
                    del self._rows[k]
                if len(self._rows) >= self.max_users:
                    self._rows.clear()
            self._rows[key] = (now, ids)
        return ids


def viewable_ids(user: User, store, cache: ViewableCache | None = None) -> frozenset[str]:
    return (cache or _VIEWABLE).get(user_key(user), user, store)


_LIMITER = RateLimiter()
_ERROR_LINES = RateLimiter(per_user_per_min=LOG_CLIENT_ERRORS_PER_MIN,
                           global_per_min=LOG_CLIENT_ERRORS_PER_MIN)
_VIEWABLE = ViewableCache()


def _basename(source: str | None) -> str | None:
    if not source:
        return None
    return scrub(source.split("?")[0].rstrip("/").rsplit("/", 1)[-1])[:80]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _account(batch: ClientEvents, events: list[Event], project_ok: Callable[[str | None],
             str | None]) -> None:
    for ev in events:
        project = project_ok(ev.projectId)
        rid = ev.requestId if ev.requestId and obs._RID_RE.match(ev.requestId) else None
        if ev.kind in ERROR_KINDS:
            entry = {"ts": _now_iso(), "page": batch.page, "kind": ev.kind,
                     "message": scrub(ev.message), "source": _basename(ev.source),
                     "line": ev.line, "col": ev.col, "build": scrub(batch.build) or None,
                     "project": project, "requestId": rid}
            obs.record_client_error(entry)
            if _ERROR_LINES.allow("errors", 1):
                logger.warning("client error", extra={"data": {
                    **{k: v for k, v in entry.items() if k != "ts"},
                    "stack": scrub(ev.stack)}})
        else:
            obs.record_client_view_load(project, ev.outcome or "ok", ev.ms, bool(ev.retried),
                                        ev.serverMs, ev.totalMs)
            if ev.ms is not None and ev.ms > SLOW_VIEW_LOAD_MS:
                logger.info("client slow view load", extra={"data": {
                    "page": batch.page, "project": project, "group": ev.group,
                    "ms": round(ev.ms, 1), "outcome": ev.outcome, "retried": bool(ev.retried),
                    "requestId": rid}})


def add_client_event_routes(app: FastAPI) -> None:
    @app.post("/api/client-events", status_code=204)
    async def client_events(request: Request, user: User = Depends(require_user)):
        key = user_key(user)
        # the limiter runs first: a limited user costs no body read and no parse
        if not _LIMITER.allow(key, 1):
            obs.record_client_dropped(1)
            return Response(status_code=204)
        try:
            body = await read_bounded(request)
        except BodyTooLarge:
            return JSONResponse({"error": "too_large"}, status_code=413)
        try:
            batch = ClientEvents.model_validate_json(body or b"{}")
        except ValidationError as e:
            raise RequestValidationError(e.errors()) from None
        events = batch.events
        if len(events) > 1:
            ok = 1 + _LIMITER.allow(key, len(events) - 1)
            if ok < len(events):
                obs.record_client_dropped(len(events) - ok)
                events = events[:ok]
        viewable: frozenset[str] | None = None
        if any(ev.projectId and PROJECT_ID_RE.match(ev.projectId) for ev in events):
            viewable = await run_in_threadpool(viewable_ids, user, request.app.state.store)

        def project_ok(pid: str | None) -> str | None:
            return pid if pid and viewable is not None and pid in viewable else None

        _account(batch, events, project_ok)
        return Response(status_code=204)


def reset() -> None:
    """Tests only."""
    global _LIMITER, _ERROR_LINES, _VIEWABLE
    _LIMITER = RateLimiter()
    _ERROR_LINES = RateLimiter(per_user_per_min=LOG_CLIENT_ERRORS_PER_MIN,
                               global_per_min=LOG_CLIENT_ERRORS_PER_MIN)
    _VIEWABLE = ViewableCache()
