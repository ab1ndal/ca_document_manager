"""Firm Admin API (`/api/admin/...`; Admins, the overview also Principals): health per project, process metrics and
the sync run history (`sync_runs`). Created by the instrumentation plan; the admin portal
extends this module (it does not re-declare these routes).

Every route here is a bounded read: no writes, nothing a view reads, never on a project's
own path (so `PrewarmOnWrite` never sees them)."""
from __future__ import annotations

import base64
import csv
import io
import logging
import os
import threading
import time as _time
from collections import OrderedDict
from dataclasses import replace
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import anyio
import anyio.to_thread
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend import admin_portal as ap
from backend import firm_refresh, item_kinds, obs
from backend import views as views_mod
from backend.acc import stats as acc_stats
from backend.access import Access
from backend.api_deps import (ProjectCtx, iso, json_response, project_access, public_error,
                              require_admin, require_user, syncable_health)
from backend.auth import User
from backend.catalog import load_catalog
from backend.errors import Forbidden, NotFound
from backend.settings import RETIRED_CATALOG_SOURCE
from backend.store import (SYNC_KINDS, SYNC_TZ_NAME, AuditQuery, is_syncable,
                           primary_sync_health, split_generation, sync_run_limit)
from backend.version import APP_VERSION

log = logging.getLogger(__name__)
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


def _project_run_json(row: dict, access: Access, item_kind: str = "rfi") -> dict:
    """One run of the project's own sync history: what happened and when, the error through
    `public_error` (raw ACC text for Admins only), no ACC call detail. A run of another
    document kind than RFI names it (`itemKind`)."""
    out = {"id": row["id"], "kind": row["kind"], "trigger": row["trigger"],
           "status": row["status"], "startedAt": iso(row["started_at"]),
           "finishedAt": iso(row.get("finished_at")), "durationMs": _duration_ms(row),
           "changed": row.get("changed"), "warningCount": row.get("warning_count", 0),
           "stopped": bool(row.get("stopped")),
           "error": public_error(access, row.get("error"))}
    if item_kind != "rfi":
        out["itemKind"] = item_kind
    return out


def _run_filter(kind: str | None) -> tuple[str | None, str]:
    """`?kind=` of the run lists: a sync mode (`incremental` / `full`, RFI runs) or a
    document kind (`rfi` / `submittal`: that kind's runs, every mode); None = RFI runs.
    Returns (mode, item kind); anything else -> ValueError."""
    if kind is None:
        return None, "rfi"
    if kind in SYNC_KINDS:
        return kind, "rfi"
    if kind in item_kinds.ALL_KINDS:
        return None, kind
    raise ValueError(kind)


def _projects(store) -> dict[str, dict]:
    return {p["id"]: p for p in store.list_projects()}


def live_health(app) -> dict:
    """The live updates part of admin health (docs/runbooks/live-updates.md): this process's
    hub and listener, plus the lock rows and the NOTIFY queue of the database. A failing read
    leaves its keys None (logged), never the whole answer."""
    settings = app.state.settings
    hub = getattr(app.state, "live", None)
    listener = getattr(app.state, "live_listener", None)
    stats = hub.stats() if hub is not None else None
    status = (listener.status() if listener is not None else None) or {}
    last = status.get("lastNotifyAt")
    ago = None
    if last and hub is not None:
        ago = round(max(0.0, (hub.now() - datetime.fromisoformat(last)).total_seconds()), 1)
    try:
        db = app.state.store.cell_lock_health()
    except Exception:  # noqa: BLE001 - one part never fails the health answer
        log.exception("admin health: cell lock counts unavailable")
        db = {}
    return {"enabled": bool(getattr(settings, "live_updates", True)
                            and stats is not None and stats.enabled),
            "listener": status.get("state") or "stopped",
            "lastNotifyAgoS": ago,
            "subscribers": stats.subscribers if stats else 0,
            "perProject": dict(stats.per_project) if stats else {},
            "events1h": stats.events_1h if stats else 0,
            "resyncs1h": stats.resyncs_1h if stats else 0,
            "overflow1h": stats.overflows_1h if stats else 0,
            "enrichFailures1h": stats.enrich_failures_1h if stats else 0,
            "presenceEntries": stats.presence_entries if stats else 0,
            "presenceIn1h": stats.presence_in_1h if stats else 0,
            "presenceOut1h": stats.presence_out_1h if stats else 0,
            "presenceDropped1h": stats.presence_dropped_1h if stats else 0,
            "locksActive": db.get("locksActive"),
            "notifyQueueUsage": db.get("notifyQueueUsage")}


def firm_directory_health(app) -> dict:
    """`firmDirectory` of admin health: the NYA list's Entra refresh (codes and numbers only;
    `stale` = Graph on and no success for 36 h). A failing read -> `{source, error}`."""
    source = getattr(app.state.settings, "firm_directory_source", "off")
    store = app.state.store
    try:
        state = store.firm_refresh_state()
    except Exception:  # noqa: BLE001 - one part never fails the health answer
        log.exception("admin health: firm refresh state unavailable")
        return {"source": source, "error": "unavailable"}
    now = store.now() if hasattr(store, "now") else datetime.now(ZoneInfo("UTC"))
    return firm_refresh.health(state, source=source, now=now)


def add_admin_routes(app: FastAPI) -> None:
    add_portal_routes(app)  # the admin portal (overview, coverage, actions, audit, ...)
    @app.get("/api/admin/health")
    def admin_health(request: Request, user: User = Depends(require_admin)):
        store = request.app.state.store
        projects = [{"id": p["id"], "name": p["name"], "status": p["status"],
                     "syncable": syncable, "connected": bool((ident or {}).get("connected")),
                     # the landing kind's (RFIs while on); a kind switched off never alerts
                     "sync": primary_sync_health(store, p),
                     "itemKinds": list(item_kinds.enabled_kinds(p)),
                     # a row still on a retired mode / highlight source stays visible
                     # here (served as conditions / rules; fix: projects_cli
                     # set-conditions-mode, highlights_cli set-source rules)
                     "conditionsMode": p.get("conditions_mode") or "legacy",
                     "highlightSource": p.get("highlight_source") or "legacy"}
                    for p, ident, syncable in syncable_health(store)]
        return {"version": APP_VERSION, "db": True, "projects": projects,
                "live": live_health(request.app),
                "firmDirectory": firm_directory_health(request.app)}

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
        durations and ACC calls). `next`: the `before` of the next page, null at the end.
        `kind`: a sync mode (RFI runs) or a document kind (`submittal`: its runs, each
        with `itemKind`)."""
        try:
            mode, item_kind = _run_filter(kind)
        except ValueError:
            return JSONResponse({"error": "invalid_kind"}, status_code=400)
        store = request.app.state.store
        projects = _projects(store)
        if project is not None and project not in projects:
            raise NotFound()
        # a deleted project's runs stay stored but are listed nowhere
        rows = store.list_sync_runs([project] if project is not None else list(projects),
                                    mode, limit, before, item_kind=item_kind)
        return {"runs": [{**_run_json(r, projects),
                          **({"itemKind": item_kind} if item_kind != "rfi" else {})}
                         for r in rows],
                "next": rows[-1]["id"] if rows and len(rows) == sync_run_limit(limit) else None}

    @app.get("/api/projects/{pid}/sync-runs")
    def project_sync_runs(request: Request, kind: str | None = None, limit: int = 20,
                          before: int | None = None,
                          ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """The project's own sync history for those managing it (PM, Admin; not Staff):
        newest first, `next` = the `before` of the next page (null at the end). `kind`: a
        sync mode (RFI runs, as before) or a document kind (`?kind=submittal`: only the
        submittal runs; 404 `kind_not_enabled` when off)."""
        try:
            mode, item_kind = _run_filter(kind)
        except ValueError:
            return JSONResponse({"error": "invalid_kind"}, status_code=400)
        if item_kind not in item_kinds.enabled_kinds(ctx.project or ctx.runtime.project):
            return JSONResponse({"error": "kind_not_enabled"}, status_code=404)
        rows = request.app.state.store.list_sync_runs([ctx.pid], mode, limit, before,
                                                      item_kind=item_kind)
        return {"runs": [_project_run_json(r, ctx.access, item_kind) for r in rows],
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
                          "p95Ms": r["p95_ms"]} for r in rows
                         if r["project_id"] in projects]}  # a deleted project's: none

    @app.get("/api/admin/sync-runs/{run_id}")
    def sync_run(request: Request, run_id: int, user: User = Depends(require_admin)):
        store = request.app.state.store
        row = store.get_sync_run(run_id)
        if row is None:
            raise NotFound()
        projects = _projects(store)
        if row.get("project_id") not in projects:  # a deleted project's run
            raise NotFound()
        return {**_run_json(row, projects), "counts": row.get("counts") or {},
                "warnings": row.get("warnings") or [],
                "durationsMs": row.get("durations_ms") or {}, "acc": row.get("acc")}


# ====================================================================== admin portal (Task 4)

PRINCIPAL_ACCESS = Access("principal", False)
AUDIT_PAGE_DEFAULT, AUDIT_PAGE_LIMIT = 100, 200
AUDIT_COUNT_CAP = 20000
AUDIT_EXPORT_BYTE_CAP = 50 * 1024 * 1024
AUDIT_EXPORT_PAGE = 200
FACETS_TTL_SECONDS = 300.0
CATALOG_LRU_MAX = 16
UNAVAILABLE = {"error": "unavailable"}


def require_firm_viewer(user: User = Depends(require_user)) -> User:
    """Firm Admins and Principals (the portal's Projects overview)."""
    if not (user.is_admin or user.is_principal):
        raise Forbidden()
    return user


def _part(name: str, fn):
    """One part of a portal answer: its value, or `{"error": "unavailable"}` (logged)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one part never fails the whole answer
        log.exception("admin portal: %s unavailable", name)
        return dict(UNAVAILABLE)


def _ok(part) -> bool:
    return isinstance(part, dict) and "error" not in part


def _error(code: str, status: int, **extra) -> JSONResponse:
    return JSONResponse({"error": code, **extra}, status_code=status)


def _project_or_404(store, pid: str) -> dict:
    project = store.get_project(pid)
    if project is None:
        raise NotFound()
    return project


def _sched_snapshot(app) -> dict | None:
    sched = getattr(app.state, "scheduler", None)
    return sched.snapshot() if sched is not None else None


def _coord_snapshot(registry, pid: str) -> dict:
    """The landing kind's coordinator snapshot (RFIs while on, keys unchanged); each other
    enabled non-RFI kind's under `kinds[kind]` (with `firstReadRunning`)."""
    rt = registry.peek(pid)
    if rt is None:  # no runtime built in this process: idle
        return {"running": False, "mode": None, "since": None, "last": None, "idle": True}
    kinds = getattr(rt, "kinds", None) or {}
    landing = item_kinds.landing_kind(rt.project)
    out = (kinds[landing].sync if landing in kinds else rt.sync).snapshot()
    others = {k: kr.sync.snapshot() for k, kr in (getattr(rt, "kinds", None) or {}).items()
              if k != "rfi"}
    if others:
        out = {**out, "kinds": others}
    return out


def _primary_sched(entry: dict | None, project: dict) -> dict | None:
    """The scheduler snapshot entry of the project's landing kind: `entry` itself while RFIs
    are on (today's shape); RFIs off: that kind's entry (`entry.kinds[kind]`) with `kinds`
    kept, so the badge reads the back-off of a kind that syncs; None when it has none."""
    landing = item_kinds.landing_kind(project)
    if landing == item_kinds.RFI or not entry:
        return entry
    sub = (entry.get("kinds") or {}).get(landing)
    return {**sub, "kinds": entry.get("kinds")} if sub else None


def _kind_rows(store, p: dict, coord: dict, sched_entry: dict | None) -> dict:
    """Per enabled non-RFI kind of `p`: its sync health, scheduler entry (back-off) and
    coordinator snapshot, for the admin views. {} when only RFIs are on."""
    out = {}
    for kind in item_kinds.enabled_kinds(p):
        if kind == "rfi":
            continue
        out[kind] = {"health": store.sync_health(p["id"], item_kind=kind),
                     "scheduler": ((sched_entry or {}).get("kinds") or {}).get(kind),
                     "coordinator": (coord.get("kinds") or {}).get(kind)
                     if isinstance(coord, dict) else None}
    return out


def _coverage(store, project: dict, identity: dict | None) -> dict:
    """Coverage counts of a syncable, non-archived project (shared `HEALTH_CACHE` entry, no
    runtime build); else `notAvailable` with the reason; a failed read `{"error": ...}`."""
    if project.get("status") == "archived":
        return {"notAvailable": "archived"}
    if not is_syncable(project, identity):
        return {"notAvailable": "not_syncable"}
    try:
        h = views_mod.coverage_counts(store, store, project["id"],
                                      generation_ttl=views_mod.GENERATION_TTL_SECONDS)
    except Exception:  # noqa: BLE001 - loud per project, never the whole answer
        log.exception("admin portal: coverage of a project unavailable")
        return dict(UNAVAILABLE)
    return {"historyUnread": int(h.get("history_unread") or 0),
            "goneFromAcc": int(h.get("gone_from_acc") or 0),
            "detailWaiting": int(h.get("detail_waiting") or 0),
            "ungrouped": int(h.get("ungrouped") or 0),
            "historyInaccessible": int(h.get("history_inaccessible") or 0)}


def _state_json(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


# ------------------------------------------------------------------ audit helpers

def _parse_dt(text: str | None, field: str) -> datetime | None:
    if text in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"bad_{field}") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=ap.UTC)


def encode_cursor(at: datetime, rid: int) -> str:
    raw = f"{at.isoformat()}|{int(rid)}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(text: str) -> tuple[datetime, int]:
    """The opaque keyset cursor `(at, id)`; ValueError `bad_cursor` on anything else."""
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode()
        at, rid = raw.rsplit("|", 1)
        dt = datetime.fromisoformat(at)
        if dt.tzinfo is None:
            raise ValueError
        return dt, int(rid)
    except Exception:  # noqa: BLE001 - any malformed cursor is the caller's error
        raise ValueError("bad_cursor") from None


def _audit_query(request: Request) -> tuple[AuditQuery, dict]:
    """The audit routes' filters -> (AuditQuery, the filters as given). `project`: an id or
    `firm` (rows with no project); `action` repeatable. ValueError `bad_since` / `bad_until`
    / `bad_cursor` (-> 400)."""
    qp = request.query_params
    project = qp.get("project") or None
    actions = tuple(a for a in qp.getlist("action") if a)
    by = qp.get("by") or None
    since, until = _parse_dt(qp.get("since"), "since"), _parse_dt(qp.get("until"), "until")
    cursor = qp.get("cursor")
    # `person`: one NYA-list person's firm-wide rows (the People tab's "Recent changes");
    # only with project=firm (a directory id is project-scoped)
    person = (qp.get("person") or None) if project == "firm" else None
    q = AuditQuery(project_id=None if project in (None, "firm") else project,
                   firm_only=project == "firm", actions=actions, by=by, since=since,
                   until=until, before=decode_cursor(cursor) if cursor else None,
                   person=person)
    filters = {"project": project, "actions": list(actions), "by": by,
               "since": qp.get("since") or None, "until": qp.get("until") or None}
    return q, filters


class _CatalogLru:
    """Field / option names per project, keyed by (store, project, context part of the view
    generation): a catalog is rebuilt only when that project's view context changed."""

    def __init__(self, max_items: int = CATALOG_LRU_MAX):
        self.max_items = max_items
        self._mu = threading.Lock()
        self._items: OrderedDict = OrderedDict()

    def get(self, store, pid: str):
        gen = views_mod.GENERATIONS.get(store, store, pid, views_mod.GENERATION_TTL_SECONDS)
        key = (id(store), pid, split_generation(gen)[1])
        with self._mu:
            hit = self._items.get(key)
            if hit is not None and hit[1] is store:
                self._items.move_to_end(key)
                return hit[0]
        cat = load_catalog(store, pid)
        with self._mu:
            self._items[key] = (cat, store)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
        return cat

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


CATALOGS = _CatalogLru()


def _merge_ids(into: dict, more: dict) -> None:
    for pid, sets in more.items():
        slot = into.setdefault(pid, {"rfis": set(), "views": set(), "fields": set(),
                                     "options": set()})
        for k, v in sets.items():
            slot[k] = slot.get(k, set()) | v


def resolve_names(store, ids: dict, projects: dict[str, dict]) -> ap.AuditNames:
    """Names for `admin_portal.audit_ids` output: per project one `rfi_numbers`, one
    `view_names` and (only when fields / options are referenced) its catalog (`CATALOGS`).
    Ids are project-scoped (two projects both have a view "inc-3"): each project's names are
    kept apart (`AuditNames.per_project`), resolved per entry's project."""
    project_names = {p: v.get("name") for p, v in projects.items()}
    per_project = {}
    firm_people: dict[str, str] = {}
    for pid, want in ids.items():
        if pid is None:
            if want.get("people"):  # firm-wide rows name NYA-list people (R2.7 S4)
                firm_people = dict(store.firm_labels(want["people"]))
            continue
        people = {}
        if want.get("people"):
            people = {k: v["label"] for k, v in store.directory_labels(pid, want["people"]).items()
                      if v.get("label")}
        rfis, views, fields, options, field_options, subs = {}, {}, {}, {}, {}, {}
        if want.get("submittals"):  # decisions on submittal views (itemKind "submittal")
            subs = {k: v for k, v in store.submittal_numbers(pid, want["submittals"]).items()
                    if v}
        if want["rfis"]:
            rfis = {k: v for k, v in store.rfi_numbers(pid, want["rfis"]).items() if v}
        if want["views"]:
            views = dict(store.view_names(pid, want["views"]))
        if want["fields"] or want["options"]:
            clash = set()
            for f in CATALOGS.get(store, pid).fields:
                if f.key in want["fields"]:
                    fields[f.key] = f.label
                for o in f.options:
                    if o.id in want["options"]:
                        field_options[(f.key, o.id)] = o.label
                        if options.get(o.id, o.label) != o.label:
                            clash.add(o.id)  # same option id under two fields: by key only
                        options[o.id] = o.label
            for oid in clash:
                del options[oid]
        per_project[pid] = ap.AuditNames(projects=project_names, rfis=rfis, views=views,
                                         fields=fields, options=options,
                                         field_options=field_options, submittal_numbers=subs,
                                         people=people)
    if firm_people:
        per_project[None] = ap.AuditNames(projects=project_names, people=firm_people)
    return ap.AuditNames(projects=project_names, per_project=per_project)


class _FacetsCache:
    """The audit facets' two skip scans, cached `FACETS_TTL_SECONDS` per process."""

    def __init__(self):
        self._mu = threading.Lock()
        self._entry: tuple | None = None  # (store, monotonic at, actions seen, by values)

    def get(self, store) -> tuple[list[str], list[str]]:
        now = _time.monotonic()
        with self._mu:
            e = self._entry
            if e is not None and e[0] is store and now - e[1] < FACETS_TTL_SECONDS:
                return e[2], e[3]
        actions, by = store.audit_actions_seen(), store.audit_by_values()
        with self._mu:
            self._entry = (store, now, actions, by)
        return actions, by

    def clear(self) -> None:
        with self._mu:
            self._entry = None


FACETS = _FacetsCache()
_GROUP_OF = {a: g for g, acts in ap.AUDIT_GROUPS.items() for a in acts}


class _PmCache:
    """Each project's active PM names (display name, else e-mail; never an oid), cached
    `FACETS_TTL_SECONDS` per process (the facets' pattern)."""

    def __init__(self):
        self._mu = threading.Lock()
        self._items: dict[tuple, tuple[float, list[str]]] = {}

    def get(self, store, pid: str) -> list[str]:
        now = _time.monotonic()
        key = (id(store), pid)
        with self._mu:
            e = self._items.get(key)
            if e is not None and now - e[0] < FACETS_TTL_SECONDS:
                return e[1]
        # the project's current PMs: active staff of its directory (project-inactive,
        # firm-inactive and former people are not listed)
        names = sorted({(p.get("name") or p.get("email") or p.get("memberEmail") or "").strip()
                        for p in store.list_directory(pid)
                        if p.get("kind") == "staff" and p.get("role") == "pm"
                        and p.get("status") == "active"} - {""})
        with self._mu:
            self._items[key] = (now, names)
        return names

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


PM_NAMES = _PmCache()
FIRM_ERROR_RETRY_SECONDS = 300  # a failed firm headline build is retried after this


def firm_responses(app, user: User) -> dict:
    """`GET /api/admin/responses`: per non-archived project the cached firm headline (fresh,
    `updating` when older than the generation or the Pacific day, `pending` when missing) or
    the reason it has none. Reads no RFI rows, builds nothing: missing / stale rows are
    queued on `dashboard.FIRM_BUILDER` and the answer returns at once."""
    from backend.dashboard import FIRM_BUILDER, FIRM_HEADLINES, FIRM_WEEKS

    st = app.state
    store, registry = st.store, st.registry
    now = store.now()
    today = now.astimezone(ap.PT).date()
    rows, want = [], []
    for p in store.list_projects():
        if p.get("status") == "archived" and not user.is_admin:
            continue
        pid = p["id"]
        pms = PM_NAMES.get(store, pid)
        reason = ap.firm_headline_eligible(p, store.get_acc_identity(pid))
        if reason is not None:
            rows.append(ap.firm_response_row(p, None, not_available=reason, pms=pms))
            continue
        got = FIRM_HEADLINES.get(store, pid)
        gen = views_mod.GENERATIONS.get(store, store, pid, views_mod.GENERATION_TTL_SECONDS)
        # a failed build is retried after a cooldown, never on every poll (the builder
        # dedups, so one build per project is in flight at most)
        retry = (got is None or got.get("error") is None
                 or _time.time() - (got.get("at") or 0) >= FIRM_ERROR_RETRY_SECONDS)
        if got is None or got.get("headline") is None:
            rows.append(ap.firm_response_row(p, None, error=(got or {}).get("error"),
                                             pms=pms))
            if retry:
                want.append(pid)
            continue
        fresh = got["gen"] == gen and got["today"] == today
        if not fresh and retry:
            want.append(pid)
        rows.append(ap.firm_response_row(p, got["headline"], error=got.get("error"),
                                         fresh=fresh, pms=pms))
    if want:
        FIRM_BUILDER.request(registry, want)
    return {"asOf": ap.utc_iso(now), "weeks": FIRM_WEEKS, "building": FIRM_BUILDER.busy,
            "projects": ap.sort_firm_responses(rows)}



def _by_facet(stored: list[str], settings) -> list[str]:
    """Stored `by_user` values plus each firm Admin / Principal whose email matches none of
    them case-insensitively (a match lists the stored spelling only); "system" first."""
    folded = {s.casefold() for s in stored}
    extra = [e for e in sorted(set(settings.firm_admins) | set(settings.firm_principals))
             if e.casefold() not in folded]
    out = list(dict.fromkeys([*stored, *extra]))
    return sorted(out, key=lambda v: (v != "system", v.casefold(), v))


def _entry_json(e: dict, names: ap.AuditNames) -> dict:
    pid = e.get("projectId")
    project = ({"id": pid, "name": names.projects.get(pid) or "A deleted project"}
               if pid else None)
    return {"at": ap.utc_iso(e["at"]), "by": e.get("by"), "project": project,
            "action": e["action"], "label": ap.audit_label(e["action"]),
            "summary": ap.audit_summary(e, names)}


class _AuditedStream(StreamingResponse):
    """A StreamingResponse that awaits `on_close` exactly once after the body ended, also
    when the client disconnected or the request task was cancelled (shielded)."""

    def __init__(self, content, on_close, **kw):
        super().__init__(content, **kw)
        self._on_close = on_close

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._on_close()


def _csv_bytes(rows) -> bytes:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerows(rows)
    return buf.getvalue().encode("utf-8")


def _named(pid, names: dict[str, str]) -> str:
    return names.get(pid) or "Other"


def add_portal_routes(app: FastAPI) -> None:  # noqa: C901 - one route table
    @app.get("/api/admin/responses")
    def admin_responses(request: Request, user: User = Depends(require_firm_viewer)):
        """RFI response numbers across projects (Admins and Principals); never builds."""
        return json_response(firm_responses(request.app, user))

    @app.get("/api/admin/overview")
    def admin_overview(request: Request, user: User = Depends(require_firm_viewer)):
        """Every project's sync health (Principals: non-archived, codes only; Admins add the
        account, raw error, scheduler / coordinator / warm-up). DB + memory only: never
        builds a runtime (`peek`), never calls ACC; each part fails alone."""
        st = request.app.state
        store, registry, admin = st.store, st.registry, user.is_admin
        now = store.now()
        sched = _part("scheduler", lambda: _sched_snapshot(request.app))
        hours = (tuple(sched["incrementalHours"])
                 if _ok(sched) and sched.get("incrementalHours") else None)
        prewarm = (_part("prewarm", registry.prewarm.stats)
                   if admin and registry.prewarm is not None else None)
        rows = []
        for p in store.list_projects():
            if not admin and p.get("status") == "archived":
                continue
            pid = p["id"]
            ident = store.get_acc_identity(pid)
            # the landing kind's (RFIs while on): a kind switched off never goes stale here
            health = primary_sync_health(store, p)
            coord = _part("coordinator", lambda pid=pid: _coord_snapshot(registry, pid))
            entry = (_primary_sched((sched.get("projects") or {}).get(pid), p)
                     if _ok(sched) else None)
            badge = ap.classify_health(p, ident, health, entry, bool(coord.get("running")),
                                       now=now, incremental_hours=hours)
            row = {"id": pid, "name": p.get("name"), "status": p.get("status"),
                   "itemKinds": list(item_kinds.enabled_kinds(p)),
                   "health": badge, "connected": bool((ident or {}).get("connected")),
                   "running": bool(coord.get("running") or health.get("running")),
                   "lastIncrementalSuccessAt": health.get("lastIncrementalSuccessAt"),
                   "lastFullSuccessAt": health.get("lastFullSuccessAt"),
                   "stale": bool(health.get("stale")),
                   "lastError": public_error(PRINCIPAL_ACCESS, health.get("lastError"))}
            if admin:
                passes = (prewarm.get("passes") or {}) if _ok(prewarm) else None
                row.update({
                    "lastError": health.get("lastError"),
                    "account": ({"name": ident.get("name"), "email": ident.get("email"),
                                 "connectedAt": ident.get("connected_at"),
                                 "connectedBy": ident.get("connected_by")}
                                if ident else None),
                    "platformProject": (p.get("connector_settings") or {}).get("name"),
                    "scheduler": entry if _ok(sched) else sched,
                    "coordinator": coord,
                    "prewarm": passes.get(pid) if passes is not None else prewarm})
                kinds = _part("kinds", lambda p=p, coord=coord, entry=entry: _kind_rows(store, p, coord, entry))
                if kinds:
                    row["kinds"] = kinds
            rows.append(row)
        rows.sort(key=lambda r: ap.health_sort_key(r["health"]["state"], r["name"]))
        out = {"version": APP_VERSION, "now": ap.utc_iso(now),
               "viewer": "admin" if admin else "principal",
               "summary": ap.attention_summary(r["health"]["state"] for r in rows),
               "projects": rows}
        if admin:
            out["scheduler"] = ({k: v for k, v in sched.items() if k != "projects"}
                                if _ok(sched) else (sched or {"enabled": False}))
        return json_response(out)

    @app.get("/api/admin/coverage")
    def admin_coverage(request: Request, user: User = Depends(require_admin)):
        """On demand (never on the overview poll): coverage counts per project."""
        store = request.app.state.store
        return json_response({"projects": {
            p["id"]: _coverage(store, p, store.get_acc_identity(p["id"]))
            for p in store.list_projects()}})

    @app.get("/api/admin/projects/{pid}/status")
    def admin_project_status(request: Request, pid: str,
                             user: User = Depends(require_admin)):
        st = request.app.state
        store = st.store
        project = _project_or_404(store, pid)
        ident = store.get_acc_identity(pid)
        sched = _part("scheduler", lambda: _sched_snapshot(request.app))
        prewarm = st.registry.prewarm
        coord = _part("coordinator", lambda: _coord_snapshot(st.registry, pid))
        entry = (_primary_sched((sched.get("projects") or {}).get(pid), project)
                 if _ok(sched) else sched)
        out = {
            "project": {"id": pid, "name": project.get("name"),
                        "status": project.get("status")},
            "itemKinds": list(item_kinds.enabled_kinds(project)),
            "sync": {k: _state_json(store.get_sync_state(pid, k)) for k in SYNC_KINDS},
            # the landing kind's (RFIs while on); a kind switched off never goes stale here
            "health": primary_sync_health(store, project),
            "coordinator": coord,
            "scheduler": entry,
            "prewarm": _part("prewarm", lambda: (
                (prewarm.stats().get("passes") or {}).get(pid) if prewarm is not None
                else {"enabled": False})),
            "coverage": _coverage(store, project, ident)}
        # other document kinds (absent when only RFIs are on): health, back-off, coordinator
        kinds = _part("kinds", lambda: _kind_rows(store, project, coord,
                                                  entry if _ok(sched) else None))
        if kinds:
            out["kinds"] = kinds
        return json_response(out)

    @app.post("/api/admin/projects/{pid}/backoff/clear")
    def admin_clear_backoff(request: Request, pid: str, kind: str = "rfi",
                            user: User = Depends(require_admin)):
        """`?kind=` (default rfi): the back-off of that kind's scheduled sync only."""
        st = request.app.state
        _project_or_404(st.store, pid)
        if kind not in item_kinds.ALL_KINDS:
            return _error("invalid_kind", 400)
        if st.scheduler is None:
            return _error("scheduler_off", 409)
        failures = int((st.scheduler.request_clear_backoff(pid) if kind == "rfi"
                        else st.scheduler.request_clear_backoff(pid, kind)) or 0)
        if failures > 0:
            detail = {"failures": failures}
            if kind != "rfi":
                detail["itemKind"] = kind
            st.store.add_audit(pid, user.upn, "sync_backoff_cleared", detail)
        return {"cleared": failures > 0, "failures": failures}

    @app.post("/api/admin/projects/{pid}/prewarm")
    def admin_prewarm(request: Request, pid: str, user: User = Depends(require_admin)):
        st = request.app.state
        project = _project_or_404(st.store, pid)
        registry = st.registry
        if registry.prewarm is None:
            return _error("prewarm_off", 409)
        if not is_syncable(project, st.store.get_acc_identity(pid)):
            return _error("not_syncable", 409)
        if registry.kick_prewarm(pid):
            return {"kicked": True}
        registry.get(pid, project=project)  # registers the project's entry point
        if registry.kick_prewarm(pid):
            return {"kicked": True}
        return {"kicked": False, "reason": "nothing_to_warm"}

    @app.get("/api/admin/audit")
    def admin_audit(request: Request, user: User = Depends(require_admin)):
        try:
            q, _ = _audit_query(request)
        except ValueError as e:
            return _error(str(e), 400)
        try:
            limit = int(request.query_params.get("limit") or AUDIT_PAGE_DEFAULT)
        except ValueError:
            return _error("bad_limit", 400)
        limit = max(1, min(AUDIT_PAGE_LIMIT, limit))
        store = request.app.state.store
        rows = store.search_audit(q, limit)
        # the audit log keeps a deleted project's rows: they still name it
        names = resolve_names(store, ap.audit_ids(rows),
                              {p["id"]: p for p in store.list_projects(include_deleted=True)})
        nxt = encode_cursor(rows[-1]["at"], rows[-1]["id"]) if len(rows) == limit else None
        return json_response({"entries": [_entry_json(e, names) for e in rows],
                              "next": nxt})

    @app.get("/api/admin/audit/count")
    def admin_audit_count(request: Request, user: User = Depends(require_admin)):
        try:
            q, _ = _audit_query(request)
        except ValueError as e:
            return _error(str(e), 400)
        n, over, _top = request.app.state.store.count_audit(q, AUDIT_COUNT_CAP)
        return {"count": n, "overCap": bool(over), "cap": AUDIT_COUNT_CAP}

    @app.get("/api/admin/audit/facets")
    def admin_audit_facets(request: Request, user: User = Depends(require_admin)):
        st = request.app.state
        seen, by = FACETS.get(st.store)
        actions = list(dict.fromkeys([*ap.AUDIT_LABELS, *seen]))
        # deleted projects stay in the audit log: filterable, labelled "(deleted)"
        live = {p["id"] for p in st.store.list_projects()}
        projects = sorted(({"id": p["id"],
                            "name": (p.get("name") if p["id"] in live
                                     else f'{p.get("name") or ""} (deleted)'.lstrip())}
                           for p in st.store.list_projects(include_deleted=True)),
                          key=lambda p: ((p["name"] or "").casefold(), p["id"]))
        return json_response({
            "actions": [{"action": a, "label": ap.audit_label(a),
                         "group": _GROUP_OF.get(a, "Other")} for a in actions],
            "by": _by_facet(by, st.settings), "projects": projects})

    @app.get("/api/admin/audit/export")
    async def admin_audit_export(request: Request, user: User = Depends(require_admin)):
        """CSV (BOM) of the matching rows, pinned at count time (`until <= now`, `max_id`);
        over 20,000 rows or 50 MB of detail -> 409. Pages of 200, each its own short store
        call off the event loop; audited `audit_exported` once, after the stream ended
        (also on a disconnect: `complete: false`)."""
        try:
            q, filters = _audit_query(request)
        except ValueError as e:
            return _error(str(e), 400)
        store = request.app.state.store
        run = anyio.to_thread.run_sync
        now = store.now()
        n, over, top = await run(store.count_audit, q, AUDIT_COUNT_CAP)
        if over:
            return _error("audit_export_too_large", 409, count=n, cap=AUDIT_COUNT_CAP)
        cut = now + timedelta(microseconds=1)  # `until` is exclusive: rows at `now` count
        q = replace(q, until=min(q.until, cut) if q.until else cut,
                    max_id=top if top is not None else 0)
        size = await run(store.audit_detail_bytes, q)
        if size > AUDIT_EXPORT_BYTE_CAP:
            return _error("audit_export_too_large", 409, count=n, cap=AUDIT_COUNT_CAP,
                          bytes=size, byteCap=AUDIT_EXPORT_BYTE_CAP)
        ids: dict = {}
        cursor = None
        while True:  # narrow name pass: ref keys only, never the full detail
            refs = await run(store.audit_export_refs, replace(q, before=cursor),
                             AUDIT_EXPORT_PAGE, ap.AUDIT_REF_KEYS)
            _merge_ids(ids, ap.audit_ids(refs))
            if len(refs) < AUDIT_EXPORT_PAGE:
                break
            cursor = (refs[-1]["at"], refs[-1]["id"])
        # the audit log keeps a deleted project's rows: they still name it
        projects = await run(lambda: {p["id"]: p
                                      for p in store.list_projects(include_deleted=True)})
        names = await run(resolve_names, store, ids, projects)
        state = {"rows": 0, "complete": False, "done": False}

        async def body():
            yield "﻿".encode() + _csv_bytes([ap.CSV_HEADER])
            before = None
            while True:
                page = await run(store.search_audit, replace(q, before=before),
                                 AUDIT_EXPORT_PAGE)
                if page:
                    yield _csv_bytes(ap.audit_csv_rows(page, names))
                    state["rows"] += len(page)
                if len(page) < AUDIT_EXPORT_PAGE:
                    break
                before = (page[-1]["at"], page[-1]["id"])
            state["complete"] = True

        gen = body()

        async def on_close():
            if state["done"]:
                return
            state["done"] = True
            try:
                await gen.aclose()
            except Exception:  # noqa: BLE001
                log.exception("audit export: closing the stream failed")
            try:
                await run(store.add_audit, None, user.upn, "audit_exported",
                          {"filters": filters, "rows": state["rows"],
                           "complete": state["complete"]})
            except Exception:  # noqa: BLE001 - the file went out; say so loudly
                log.exception("audit export: audit row not written")

        stamp = now.astimezone(ap.PT).strftime("%Y-%m-%d-%H%M")
        return _AuditedStream(gen, on_close, media_type="text/csv; charset=utf-8",
                              headers={"Content-Disposition":
                                       f'attachment; filename="activity-log-{stamp}.csv"'})

    @app.get("/api/admin/settings")
    def admin_settings(request: Request, user: User = Depends(require_admin)):
        from backend.app import PREWARM_POOL_SIZE  # app imports this module: lazy
        st = request.app.state
        return json_response(ap.settings_overview(
            st.settings, app_version=APP_VERSION, scheduler=_sched_snapshot(request.app),
            prewarm_enabled=st.registry.prewarm is not None,
            prewarm_pool_size=PREWARM_POOL_SIZE,
            group_build_wait=views_mod.GROUP_BUILD_WAIT_SECONDS,
            catalog_source_env_set=RETIRED_CATALOG_SOURCE in os.environ))

    @app.get("/api/admin/server")
    async def admin_server(request: Request, user: User = Depends(require_admin)):
        """This instance's memory since start: metrics, pools, threads, ACC calls and view
        caches by project name (never ids), scheduler."""
        st = request.app.state
        limiter = anyio.to_thread.current_default_thread_limiter()
        projects = await anyio.to_thread.run_sync(_projects, st.store)
        names = {pid: p.get("name") for pid, p in projects.items()}
        pools = {name: _part("pool", pool.get_stats)
                 for name, pool in (getattr(st, "pools", None) or {}).items()}
        acc = _part("acc", acc_stats.snapshot)
        if _ok(acc):
            for k in ("calls", "retries", "truncated"):
                acc[k] = [{**{x: y for x, y in r.items() if x != "project"},
                           "projectName": _named(r.get("project"), names)}
                          for r in acc.get(k) or []]
        caches = _part("caches", lambda: views_mod.cache_stats(st.registry.prewarm))
        if _ok(caches):
            groups = caches.get("groups") or {}
            groups["byProject"] = [{"projectName": _named(p, names), "groups": n}
                                   for p, n in (groups.get("byProject") or {}).items()]
            pw = caches.get("prewarm") or {}
            if "passes" in pw:
                pw["passes"] = [{"projectName": _named(p, names), **v}
                                for p, v in pw["passes"].items()]
                pw["landing"] = [{"projectName": _named(p, names), "landing": v}
                                 for p, v in (pw.get("landing") or {}).items()]
        sched = _part("scheduler", lambda: _sched_snapshot(request.app))
        if _ok(sched):
            sched = {**sched, "projects": [{"projectName": _named(p, names), **v}
                                           for p, v in (sched.get("projects") or {}).items()]}
        return json_response({
            "version": APP_VERSION, "process": _part("process", obs.metrics),
            "pools": pools,
            "threads": {"limit": limiter.total_tokens, "busy": limiter.borrowed_tokens},
            "acc": acc, "caches": caches, "scheduler": sched or {"enabled": False}})
