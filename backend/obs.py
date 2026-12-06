"""Request logging and process metrics, cheap enough for a small App Service plan.

- `RequestLogMiddleware` (pure ASGI): one log line per request with a request id (taken from a
  sane `X-Request-Id` header or made up, echoed back), method, route *template* (never the raw
  path: ids would leak and explode cardinality), status and milliseconds. Requests slower than
  SLOW_REQUEST_MS log at WARNING (the frontend gives up on views after 8 s).
- Per-route counters (count, errors, total and max ms), GC pause totals per generation, and the
  process RSS, returned by `metrics()` for an admin-only endpoint.

No query strings, headers, user names or bodies are recorded.
"""
from __future__ import annotations

import contextvars
import gc
import logging
import re
import threading
import time
import uuid
from collections import defaultdict

from backend import logfmt
from backend.store import PROJECT_ID_RE

logger = logging.getLogger("backend.request")

SLOW_REQUEST_MS = 8000.0
_RID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
SKIP_LOG_ROUTES = frozenset({"/api/health"})  # polled by the availability test; still counted
# Streamed file downloads are timed to the last byte: long by nature, never "slow".
SLOW_EXEMPT_MARK = "/attachments"
# Methods counted under their own name; any other token (the server accepts any) counts as
# "OTHER", so made-up methods can't grow the per-route counters without bound.
KNOWN_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id",
                                                                       default=None)
# the `sync_runs.id` of the sync run this thread works for (log lines join the run row)
sync_run: contextvars.ContextVar[int | None] = contextvars.ContextVar("sync_run", default=None)

logfmt.install_record_factory()  # every record carries rid / run (also under pytest's caplog)

_lock = threading.Lock()
_routes: dict[tuple[str, str], dict[str, float]] = defaultdict(
    lambda: {"n": 0, "errors": 0, "total_ms": 0.0, "max_ms": 0.0, "slow": 0})
_gc: dict[str, float] = defaultdict(float)
_gc_started: dict[int, float] = {}
_started_at = time.time()


def _route_template(scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


def _incoming_rid(scope) -> str | None:
    for name, value in scope.get("headers") or []:
        if name == b"x-request-id":
            rid = value.decode("latin-1", "replace")
            return rid if _RID_RE.match(rid) else None
    return None


class RequestLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        rid = _incoming_rid(scope) or uuid.uuid4().hex[:16]
        token = request_id.set(rid)
        status = {"code": 500}
        started = time.perf_counter()

        async def send_wrapper(message):
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status") or 0)
                headers = list(message.get("headers") or [])
                headers.append((b"x-request-id", rid.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            ms = (time.perf_counter() - started) * 1000
            try:
                _finish(scope.get("method") or "", _route_template(scope), status["code"], ms,
                        rid, _project_of(scope))
            finally:
                request_id.reset(token)


def _project_of(scope) -> str | None:
    """The `{pid}` path parameter (Starlette's router fills the shared scope in place), only
    when it has the shape of a project id."""
    pid = (scope.get("path_params") or {}).get("pid")
    return pid if isinstance(pid, str) and PROJECT_ID_RE.match(pid) else None


def _finish(method: str, route: str, status: int, ms: float, rid: str,
            project: str | None = None) -> None:
    if method not in KNOWN_METHODS:
        method = "OTHER"
    slow = ms >= SLOW_REQUEST_MS and SLOW_EXEMPT_MARK not in route
    with _lock:
        r = _routes[(method, route)]
        r["n"] += 1
        r["total_ms"] += ms
        r["max_ms"] = max(r["max_ms"], ms)
        if status >= 500:
            r["errors"] += 1
        if slow:
            r["slow"] += 1
    if route in SKIP_LOG_ROUTES and not slow and status < 500:
        return
    data = {"rid": rid, "method": method, "route": route, "status": status, "ms": round(ms, 1)}
    if project is not None:
        data["project"] = project
    logger.log(logging.WARNING if slow or status >= 500 else logging.INFO, "request",
               extra={"data": data})


# ------------------------------------------------------------------ GC pauses

def _gc_callback(phase: str, info: dict) -> None:
    gen = int(info.get("generation", -1))
    if phase == "start":
        _gc_started[gen] = time.perf_counter()
        return
    began = _gc_started.pop(gen, None)
    if began is None:
        return
    ms = (time.perf_counter() - began) * 1000
    # No lock here: a collection can start inside any allocation, including one made while
    # `_lock` is held on this thread, and `_lock` is not re-entrant (deadlock). The callback
    # runs under the GIL with collection serialized, so these dict updates do not interleave.
    _gc[f"gen{gen}_count"] += 1
    _gc[f"gen{gen}_ms"] += ms
    if ms > _gc[f"gen{gen}_max_ms"]:
        _gc[f"gen{gen}_max_ms"] = ms


def install_gc_timing() -> None:
    """Idempotent; costs two perf_counter calls per collection."""
    if _gc_callback not in gc.callbacks:
        gc.callbacks.append(_gc_callback)


# ------------------------------------------------------------------ snapshot

def rss_mb() -> float | None:
    """Resident memory from /proc (Linux, the App Service container); None elsewhere."""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        return None
    return None


def metrics() -> dict:
    with _lock:
        routes = [{"method": m, "route": r, "n": int(v["n"]), "errors": int(v["errors"]),
                   "slow": int(v["slow"]), "avg_ms": round(v["total_ms"] / v["n"], 1),
                   "max_ms": round(v["max_ms"], 1)}
                  for (m, r), v in sorted(_routes.items()) if v["n"]]
    gc_stats = {k: round(v, 1) for k, v in list(_gc.items())}  # see _gc_callback: no lock
    return {"uptime_s": round(time.time() - _started_at), "rss_mb": rss_mb(),
            "threads": threading.active_count(), "routes": routes, "gc": gc_stats}


def reset() -> None:
    """Tests only."""
    with _lock:
        _routes.clear()
    _gc.clear()
