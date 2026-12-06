"""Firm Admin API (`/api/admin/...`, Admins only): health per project, process metrics and
the sync run history (`sync_runs`). Created by the instrumentation plan; the admin portal
extends this module (it does not re-declare these routes).

Every route here is a bounded read: no writes, nothing a view reads, never on a project's
own path (so `PrewarmOnWrite` never sees them)."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import anyio.to_thread
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from backend import obs
from backend.acc import stats as acc_stats
from backend.api_deps import iso, require_admin, syncable_health
from backend.auth import User
from backend.errors import NotFound
from backend.store import SYNC_KINDS, SYNC_TZ_NAME, sync_run_limit
from backend.version import APP_VERSION

SYNC_TZ = ZoneInfo(SYNC_TZ_NAME)
SUMMARY_MAX_DAYS = 30
EARLIER_PLATFORM_PROJECT = "Earlier platform project"


def _platform_name(project: dict | None, platform_id: str | None) -> str | None:
    """The platform project's name when the run synced the project's current pick, else a
    neutral label (never the raw id)."""
    if not platform_id:
        return None
    cs = (project or {}).get("connector_settings") or {}
    if cs.get("project_id") == platform_id and cs.get("name"):
        return cs["name"]
    return EARLIER_PLATFORM_PROJECT


def _duration_ms(row: dict) -> int | None:
    if row.get("finished_at") is None or row.get("started_at") is None:
        return None
    return int((row["finished_at"] - row["started_at"]).total_seconds() * 1000)


def _run_json(row: dict, projects: dict[str, dict]) -> dict:
    p = projects.get(row["project_id"])
    return {"id": row["id"], "projectId": row["project_id"],
            "projectName": (p or {}).get("name"),
            "platformProjectName": _platform_name(p, row.get("platform_project_id")),
            "kind": row["kind"], "trigger": row["trigger"], "status": row["status"],
            "startedAt": iso(row["started_at"]), "finishedAt": iso(row.get("finished_at")),
            "durationMs": _duration_ms(row), "changed": row.get("changed"),
            "error": row.get("error"), "accCalls": row.get("acc_calls"),
            "appVersion": row.get("app_version"), "warningCount": row.get("warning_count", 0),
            "stopped": bool(row.get("stopped"))}


def _projects(store) -> dict[str, dict]:
    return {p["id"]: p for p in store.list_projects()}


def add_admin_routes(app: FastAPI) -> None:
    @app.get("/api/admin/health")
    def admin_health(request: Request, user: User = Depends(require_admin)):
        store = request.app.state.store
        projects = [{"id": p["id"], "name": p["name"], "status": p["status"],
                     "syncable": syncable, "connected": bool((ident or {}).get("connected")),
                     "sync": store.sync_health(p["id"]),
                     # a row still on a retired mode / highlight source stays visible
                     # here (served as conditions / rules; fix: projects_cli
                     # set-conditions-mode, highlights_cli set-source rules)
                     "conditionsMode": p.get("conditions_mode") or "legacy",
                     "highlightSource": p.get("highlight_source") or "legacy"}
                    for p, ident, syncable in syncable_health(store)]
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

    @app.get("/api/admin/sync-runs")
    def sync_runs(request: Request, project: str | None = None, kind: str | None = None,
                  limit: int = 50, before: int | None = None,
                  user: User = Depends(require_admin)):
        """Newest first, display columns only (the detail route has counts, warnings,
        durations and ACC calls). `next`: the `before` of the next page, null at the end."""
        if kind is not None and kind not in SYNC_KINDS:
            return JSONResponse({"error": "invalid_kind"}, status_code=400)
        store = request.app.state.store
        projects = _projects(store)
        if project is not None and project not in projects:
            raise NotFound()
        rows = store.list_sync_runs([project] if project is not None else None, kind, limit,
                                    before)
        return {"runs": [_run_json(r, projects) for r in rows],
                "next": rows[-1]["id"] if rows and len(rows) == sync_run_limit(limit) else None}

    @app.get("/api/admin/sync-runs/summary")  # declared before /{run_id}
    def sync_runs_summary(request: Request,
                          days: int = Query(14, ge=1, le=SUMMARY_MAX_DAYS),
                          user: User = Depends(require_admin)):
        """Per project per Pacific day of the last `days` days: runs, errors, the full runs'
        `changed` and the p95 duration, per kind (one SQL aggregate). A day without a run of
        a kind has no row for it."""
        store = request.app.state.store
        today = store.now().astimezone(SYNC_TZ).date()
        since = datetime.combine(today - timedelta(days=days - 1), time(0), tzinfo=SYNC_TZ)
        projects = _projects(store)
        rows = store.sync_run_summary(None, since, SYNC_TZ_NAME)
        return {"days": days, "since": since.isoformat(), "tz": SYNC_TZ_NAME,
                "rows": [{"projectId": r["project_id"],
                          "projectName": (projects.get(r["project_id"]) or {}).get("name"),
                          "day": r["day"].isoformat(), "kind": r["kind"], "runs": r["runs"],
                          "errors": r["errors"], "changed": r["changed"],
                          "p95Ms": r["p95_ms"]} for r in rows]}

    @app.get("/api/admin/sync-runs/{run_id}")
    def sync_run(request: Request, run_id: int, user: User = Depends(require_admin)):
        store = request.app.state.store
        row = store.get_sync_run(run_id)
        if row is None:
            raise NotFound()
        projects = _projects(store)
        return {**_run_json(row, projects), "counts": row.get("counts") or {},
                "warnings": row.get("warnings") or [],
                "durationsMs": row.get("durations_ms") or {}, "acc": row.get("acc")}
