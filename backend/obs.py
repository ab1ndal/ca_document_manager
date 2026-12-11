"""Request logging and process metrics, cheap enough for a small App Service plan.

- `RequestLogMiddleware` (pure ASGI): one log line per request with a request id (taken from a
  sane `X-Request-Id` header or made up, echoed back), method, route *template* (never the raw
  path: ids would leak and explode cardinality), the project id (`{pid}`), status and
  milliseconds. Requests slower than SLOW_REQUEST_MS log at WARNING (the frontend gives up on
  views after 8 s). Every response gets `Server-Timing: total;dur=<ms to headers>` (appended to
  a route's own `view;dur=` entry).
- Per-route counters (count, errors, slow, total and max ms) with fixed-bucket latency
  histograms (all-time and a rolling hour of 12 five-minute slots), per-project counts (capped),
  view-build counters by cache outcome (`record_view_build`: the only view-build counter),
  browser report aggregates (`record_client_*`, a 50-entry ring of scrubbed errors), GC pause
  totals per generation and the process RSS, returned by `metrics()` for admin-only endpoints;
  an hourly `metrics snapshot` log line keeps the numbers across restarts.

No query strings, headers, user names or bodies are recorded.
"""
from __future__ import annotations

import bisect
import collections
import contextvars
import gc
import logging
import math
import re
import sys
import threading
import time
import uuid
from collections import defaultdict
from typing import Callable

from backend import logfmt
from backend.store import PROJECT_ID_RE

logger = logging.getLogger("backend.request")
snapshot_logger = logging.getLogger("backend.metrics")

SLOW_REQUEST_MS = 8000.0
_RID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
# polled by the availability test / sent by every browser / an editor's lock heartbeat (one
# per 7 s) / a tab's live presence (up to 4 a second): still counted, never a line unless slow
# or failing (status >= 400)
SKIP_LOG_ROUTES = frozenset({"/api/health", "/api/client-events",
                             "/api/projects/{pid}/views/{view}/cell-locks/renew",
                             "/api/projects/{pid}/views/{view}/presence"})
# Live streams (SSE) last minutes by design: kept out of the latency histograms, hour buckets
# and slow counts; counted as `streams` (closed, total seconds) instead.
STREAM_ROUTES = frozenset({"/api/projects/{pid}/views/{view}/live"})
# Streamed file downloads are timed to the last byte: long by nature, never "slow".
SLOW_EXEMPT_MARK = "/attachments"
# Methods counted under their own name; any other token (the server accepts any) counts as
# "OTHER", so made-up methods can't grow the per-route counters without bound.
KNOWN_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})

# latency histogram bounds (ms); the last bucket is everything above 60 s
BUCKETS_MS: tuple[float, ...] = (5, 10, 25, 50, 75, 100, 150, 250, 400, 600, 1000, 1500, 2500,
                                 4000, 6000, 8000, 12000, 20000, 30000, 60000, math.inf)
SLOT_SECONDS = 300  # rolling hour = 12 slots of 5 min
HOUR_SLOTS = 12
MAX_PROJECTS = 200
VIEW_BUILD_KINDS = ("hit", "incremental", "full")
CLIENT_OUTCOMES = ("ok", "timeout", "error", "offline")
CLIENT_ERROR_RING = 50
SNAPSHOT_ROUTES = 30

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id",
                                                                       default=None)
# the `sync_runs.id` of the sync run this thread works for (log lines join the run row)
sync_run: contextvars.ContextVar[int | None] = contextvars.ContextVar("sync_run", default=None)

logfmt.install_record_factory()  # every record carries rid / run (also under pytest's caplog)


# ------------------------------------------------------------------ histograms

class Histogram:
    """Fixed log-scale buckets (`BUCKETS_MS`). Percentiles are reported as the upper bound of
    the bucket holding the rank (exact to the bucket); the overflow bucket reports the max."""

    __slots__ = ("counts", "n", "max_ms")

    def __init__(self):
        self.counts = [0] * len(BUCKETS_MS)
        self.n = 0
        self.max_ms = 0.0

    def add(self, ms: float) -> None:
        self.counts[bisect.bisect_left(BUCKETS_MS, ms)] += 1
        self.n += 1
        if ms > self.max_ms:
            self.max_ms = ms

    def merge(self, other: "Histogram") -> None:
        for i, c in enumerate(other.counts):
            self.counts[i] += c
        self.n += other.n
        self.max_ms = max(self.max_ms, other.max_ms)

    def percentile(self, q: float) -> float | None:
        if not self.n:
            return None
        rank = max(1, math.ceil(q * self.n))
        seen = 0
        for i, c in enumerate(self.counts):
            seen += c
            if seen >= rank:
                bound = BUCKETS_MS[i]
                return round(self.max_ms, 1) if math.isinf(bound) else float(bound)
        return round(self.max_ms, 1)  # pragma: no cover - counts always sum to n

    def to_list(self) -> list[int]:
        return list(self.counts)


def _now_slot() -> int:
    return int(time.time() // SLOT_SECONDS)


class _Rolling:
    """The last hour: 12 slot histograms, each tagged with its slot number and cleared when a
    write finds an older tag."""

    __slots__ = ("tags", "hists", "errors")

    def __init__(self):
        self.tags = [-1] * HOUR_SLOTS
        self.hists = [Histogram() for _ in range(HOUR_SLOTS)]
        self.errors = [0] * HOUR_SLOTS

    def add(self, ms: float | None, error: bool, slot: int) -> None:
        i = slot % HOUR_SLOTS
        if self.tags[i] != slot:
            self.tags[i] = slot
            self.hists[i] = Histogram()
            self.errors[i] = 0
        if ms is not None:
            self.hists[i].add(ms)
        if error:
            self.errors[i] += 1

    def summary(self, slot: int) -> tuple[Histogram, int]:
        out, errors = Histogram(), 0
        for i in range(HOUR_SLOTS):
            if slot - HOUR_SLOTS < self.tags[i] <= slot:
                out.merge(self.hists[i])
                errors += self.errors[i]
        return out, errors


class _RouteStats:
    __slots__ = ("n", "errors", "slow", "total_ms", "max_ms", "hist", "hour")

    def __init__(self):
        self.n = self.errors = self.slow = 0
        self.total_ms = self.max_ms = 0.0
        self.hist = Histogram()
        self.hour = _Rolling()


def _pcts(h: Histogram) -> dict:
    return {"p50_ms": h.percentile(0.5), "p95_ms": h.percentile(0.95),
            "p99_ms": h.percentile(0.99)}


_lock = threading.Lock()
_routes: dict[tuple[str, str], _RouteStats] = {}
_projects: dict[str, dict[str, int]] = {}
_views: dict[str, Histogram] = {}
_client: dict = {}
_client_errors: collections.deque = collections.deque(maxlen=CLIENT_ERROR_RING)
_gc: dict[str, float] = defaultdict(float)
_gc_started: dict[int, float] = {}
_streams: dict[str, float] = {"closed": 0, "seconds": 0.0, "errors": 0}
_started_at = time.time()


def _client_reset() -> None:
    _client.clear()
    _client.update({"errors": 0, "dropped": 0, "errors_hour": _Rolling(),
                    "view_load": Histogram(), "view_server": Histogram(),
                    "view_total": Histogram(), "retried": 0,
                    "outcomes": {k: 0 for k in CLIENT_OUTCOMES}, "projects": {}})
    _client_errors.clear()


_client_reset()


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


def _with_total_timing(headers: list, ms: float) -> list:
    """Append `total;dur=` to the response's Server-Timing header (one header either way)."""
    entry = f"total;dur={ms:.1f}"
    for i, (name, value) in enumerate(headers):
        if name.lower() == b"server-timing":
            headers[i] = (name, value + b", " + entry.encode("ascii"))
            return headers
    headers.append((b"server-timing", entry.encode("ascii")))
    return headers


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
                _with_total_timing(headers, (time.perf_counter() - started) * 1000)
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
    if route in STREAM_ROUTES:
        _finish_stream(method, route, status, ms, rid, project)
        return
    slow = ms >= SLOW_REQUEST_MS and SLOW_EXEMPT_MARK not in route
    error = status >= 500
    slot = _now_slot()
    with _lock:
        r = _routes.get((method, route))
        if r is None:
            r = _routes[(method, route)] = _RouteStats()
        r.n += 1
        r.total_ms += ms
        if ms > r.max_ms:
            r.max_ms = ms
        if error:
            r.errors += 1
        if slow:
            r.slow += 1
        r.hist.add(ms)
        r.hour.add(ms, error, slot)
        # a made-up pid answers 403/404: never counted, so it can't take a slot
        if project is not None and (status < 400 or error):
            p = _projects.get(project)
            if p is None and len(_projects) < MAX_PROJECTS:
                p = _projects[project] = {"n": 0, "errors": 0, "slow": 0}
            if p is not None:
                p["n"] += 1
                p["errors"] += int(error)
                p["slow"] += int(slow)
    if route in SKIP_LOG_ROUTES and not slow and status < 400:
        return
    data = {"rid": rid, "method": method, "route": route, "status": status, "ms": round(ms, 1)}
    if project is not None:
        data["project"] = project
    logger.log(logging.WARNING if slow or error else logging.INFO, "request",
               extra={"data": data})


def _finish_stream(method: str, route: str, status: int, ms: float, rid: str,
                   project: str | None) -> None:
    """A live stream ended (or was refused): no histogram, hour bucket or slow count; the
    stream counters, and one INFO line (WARNING on a 5xx)."""
    error = status >= 500
    with _lock:
        _streams["closed"] += 1
        _streams["seconds"] += ms / 1000.0
        _streams["errors"] += int(error)
    data = {"rid": rid, "method": method, "route": route, "status": status,
            "ms": round(ms, 1), "stream": True}
    if project is not None:
        data["project"] = project
    logger.log(logging.WARNING if error else logging.INFO, "request", extra={"data": data})


def stream_metrics() -> dict:
    """{closed, seconds, errors} of the live streams since start."""
    with _lock:
        return {"closed": int(_streams["closed"]), "seconds": round(_streams["seconds"], 1),
                "errors": int(_streams["errors"])}


# ------------------------------------------------------------------ view builds, browser

def record_view_build(how: str, ms: float) -> None:
    """One view group build (`hit|incremental|full`; anything else counts as `other`)."""
    key = how if how in VIEW_BUILD_KINDS else "other"
    with _lock:
        h = _views.get(key)
        if h is None:
            h = _views[key] = Histogram()
        h.add(ms)


def record_client_view_load(project: str | None, outcome: str, ms: float | None,
                            retried: bool, server_ms: float | None = None,
                            total_ms: float | None = None) -> None:
    """A browser's view load (Task 7 ingest). `project` only when the user can view it."""
    with _lock:
        c = _client
        if ms is not None:
            c["view_load"].add(ms)
        if server_ms is not None:
            c["view_server"].add(server_ms)
        if total_ms is not None:
            c["view_total"].add(total_ms)
        c["outcomes"][outcome if outcome in CLIENT_OUTCOMES else "error"] += 1
        c["retried"] += int(bool(retried))
        if project is not None:
            p = c["projects"].get(project)
            if p is None and len(c["projects"]) < MAX_PROJECTS:
                p = c["projects"][project] = Histogram()
            if p is not None and ms is not None:
                p.add(ms)


def record_client_error(entry: dict | None = None) -> None:
    """A browser error; `entry` (already scrubbed) goes into the 50-entry ring, a repeat of the
    same message + source + page bumps the earlier entry's count instead."""
    slot = _now_slot()
    with _lock:
        _client["errors"] += 1
        _client["errors_hour"].add(None, True, slot)
        if entry is None:
            return
        key = (entry.get("message"), entry.get("source"), entry.get("page"), entry.get("kind"))
        for old in _client_errors:
            if (old.get("message"), old.get("source"), old.get("page"), old.get("kind")) == key:
                old["count"] += 1
                old["ts"] = entry.get("ts")
                return
        _client_errors.append({**entry, "count": 1})


def record_client_dropped(n: int) -> None:
    if n > 0:
        with _lock:
            _client["dropped"] += n


def recent_client_errors() -> list[dict]:
    """Newest first."""
    with _lock:
        return [dict(e) for e in reversed(_client_errors)]


def _client_metrics(slot: int) -> dict:
    c = _client
    vl = c["view_load"]
    n = sum(c["outcomes"].values())
    return {"errors": c["errors"], "errors_hour": c["errors_hour"].summary(slot)[1],
            "dropped": c["dropped"],
            "view_load": {"n": n, **_pcts(vl),
                          "server": _pcts(c["view_server"]), "total": _pcts(c["view_total"]),
                          "retried": c["retried"], "outcomes": dict(c["outcomes"])},
            "projects": [{"project": p, "n": h.n, "p50_ms": h.percentile(0.5),
                          "p95_ms": h.percentile(0.95)}
                         for p, h in sorted(c["projects"].items())]}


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
    slot = _now_slot()
    with _lock:
        routes = []
        for (m, r), v in sorted(_routes.items()):
            if not v.n:
                continue
            hour, hour_errors = v.hour.summary(slot)
            routes.append({"method": m, "route": r, "n": v.n, "errors": v.errors,
                           "slow": v.slow, "avg_ms": round(v.total_ms / v.n, 1),
                           "max_ms": round(v.max_ms, 1), **_pcts(v.hist),
                           "hour": {"n": hour.n, "errors": hour_errors, **_pcts(hour)}})
        projects = [{"project": p, **c} for p, c in sorted(_projects.items())]
        views = {k: {"n": h.n, "p50_ms": h.percentile(0.5), "p95_ms": h.percentile(0.95)}
                 for k, h in sorted(_views.items())}
        client = _client_metrics(slot)
    gc_stats = {k: round(v, 1) for k, v in list(_gc.items())}  # see _gc_callback: no lock
    return {"uptime_s": round(time.time() - _started_at), "rss_mb": rss_mb(),
            "threads": threading.active_count(), "routes": routes, "gc": gc_stats,
            "projects": projects, "views": views, "client": client,
            "streams": stream_metrics()}


# Process caches counted in the hourly snapshot: (module, attribute) of objects with an
# `_items` mapping (the view / dashboard caches), plain dicts, or `functools.lru_cache`
# functions. Read from `sys.modules` only (a module not imported yet is skipped, never imported
# here), entry counts by `len()` without locks: approximate, cheap, never raises.
SNAPSHOT_CACHES = (
    ("backend.views", ("LIVE_ROWS", "ROW_SNAPSHOTS", "PARTY_FACTS", "ROW_MEMOS", "GROUP_CACHE",
                       "HEALTH_CACHE", "UNLISTED_CACHE", "UNLISTED_MEMOS", "GENERATIONS",
                       "INTERNAL_STAMPS")),
    ("backend.dashboard", ("DASHBOARD_MEMOS", "DASHBOARD_FACTS")),
    ("backend.sync", ("_SAME_SHAPE",)),
    ("backend.conditions.tags", ("_normalize_text", "_find_cached")),
    ("backend.business_days", ("business_days", "add_business_days")),
    ("backend.dashboard_metrics", ("_pt_day_of",)),
    ("backend.submittal_rows", ("nya_review_due",)),
)


def _entries(obj) -> int | None:
    info = getattr(obj, "cache_info", None)
    if callable(info):
        return info().currsize
    items = getattr(obj, "_items", None)
    if items is not None:
        return len(items)
    return len(obj)


def cache_sizes() -> dict:
    """`{"<module tail>.<name>": entries}` of `SNAPSHOT_CACHES`; an unreadable one is left out."""
    out: dict[str, int] = {}
    for mod_name, names in SNAPSHOT_CACHES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        tail = mod_name.rsplit(".", 1)[-1]
        for name in names:
            try:
                n = _entries(getattr(mod, name))
            except Exception:  # noqa: BLE001 - a count never breaks the snapshot
                continue
            if n is not None:
                out[f"{tail}.{name}"] = n
    return out


def snapshot_line() -> dict:
    """The hourly `metrics snapshot` payload: top routes by count with their percentiles,
    view-build and browser counts and the process caches' entry counts (a few KB)."""
    m = metrics()
    top = sorted(m["routes"], key=lambda r: -r["n"])[:SNAPSHOT_ROUTES]
    c = m["client"]
    return {"uptime_s": m["uptime_s"], "rss_mb": m["rss_mb"], "threads": m["threads"],
            "routes": [{"m": r["method"], "r": r["route"], "n": r["n"], "e": r["errors"],
                        "slow": r["slow"], "p50": r["p50_ms"], "p95": r["p95_ms"]} for r in top],
            "views": m["views"],
            "client": {"errors": c["errors"], "dropped": c["dropped"],
                       "view_load": {k: c["view_load"][k] for k in ("n", "p50_ms", "p95_ms")}},
            "caches": _safe_cache_sizes()}


def _safe_cache_sizes() -> dict:
    try:
        return cache_sizes()
    except Exception:  # noqa: BLE001 - the snapshot goes on without the counts
        return {}


def start_snapshot_logger(every_s: float = 3600) -> Callable[[], None]:
    """Daemon thread logging `metrics snapshot` every `every_s` seconds; returns `stop`."""
    stop = threading.Event()

    def run():
        while not stop.wait(every_s):
            try:
                snapshot_logger.info("metrics snapshot", extra={"data": snapshot_line()})
            except Exception:  # noqa: BLE001 - the loop goes on
                snapshot_logger.exception("metrics snapshot failed")

    t = threading.Thread(target=run, daemon=True, name="metrics-snapshot")
    t.start()

    def halt() -> None:
        stop.set()

    return halt


def reset() -> None:
    """Tests only."""
    with _lock:
        _routes.clear()
        _projects.clear()
        _views.clear()
        _client_reset()
        _streams.update({"closed": 0, "seconds": 0.0, "errors": 0})
    _gc.clear()
