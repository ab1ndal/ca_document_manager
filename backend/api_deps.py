"""Shared API building blocks for the route modules (`backend.app`, `backend.app_conditions`,
`backend.app_highlights`, `backend.app_fields`): the auth dependencies, per-project access
(`ProjectCtx`, `project_access`), the one place error text is released (`public_error`), the
orjson-backed `json_response` and `iso`. Imports nothing from the route modules (no cycle)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import orjson
import psycopg
import psycopg_pool
from fastapi import Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from backend import item_kinds
from backend.access import ACTIONS, Access, allowed, resolve_access
from backend.auth import User, current_user
from backend.errors import Forbidden, NotFound, ServiceUnavailable
from backend.store import is_syncable


# What a request-path database failure raises (mapped to 503 db_unavailable).
DB_ERRORS = (ServiceUnavailable, psycopg.OperationalError, psycopg_pool.PoolTimeout)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def require_user(request: Request) -> User:
    user = current_user(request)
    if not request.app.state.db.ensure():
        raise ServiceUnavailable()
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    if not user.is_admin:
        raise Forbidden()
    return user


def syncable_health(store) -> list[tuple[dict, dict | None, bool]]:
    """(project, identity, syncable) for every project: `/api/health` and the admin health."""
    out = []
    for p in store.list_projects():
        ident = store.get_acc_identity(p["id"])
        out.append((p, ident, is_syncable(p, ident)))
    return out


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
    the stdlib dump, else the encoder first.

    Known difference: orjson writes a NaN/Infinity float as `null` (no option makes it
    raise), where the stdlib dump (allow_nan=False) raised -> 500. Detecting one means a walk
    of the whole payload, the cost this path removes; payloads come from Postgres JSON (which
    cannot hold NaN) and integer counts, so it is accepted rather than scanned for."""
    try:
        return _OrjsonResponse(body, status_code=status, headers=headers)
    except TypeError:
        pass
    try:
        return JSONResponse(body, status_code=status, headers=headers)
    except (TypeError, ValueError):
        return JSONResponse(jsonable_encoder(body), status_code=status, headers=headers)


class KindRefused(Exception):
    """A `?kind=` the route cannot serve: 400 `invalid_kind` (not a known kind) or 404
    `kind_not_enabled` (known, not switched on for the project). `{"error": code}`."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def check_kind(kind: str | None, project: dict | None) -> str:
    """`kind` (None = "rfi") checked before any cache key or coordinator lookup: unknown ->
    KindRefused(400, invalid_kind); not enabled for `project` -> KindRefused(404,
    kind_not_enabled)."""
    kind = item_kinds.RFI if kind is None else kind
    if kind not in item_kinds.ALL_KINDS:
        raise KindRefused(400, "invalid_kind")
    if kind not in item_kinds.enabled_kinds(project or {}):
        raise KindRefused(404, "kind_not_enabled")
    return kind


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

    def kind_runtime(self, kind: str | None = None):
        """The runtime of one document kind (`backend.projects.KindRuntime`); None = RFI.
        Unknown kind -> KindRefused 400 `invalid_kind`; not enabled -> 404
        `kind_not_enabled`."""
        kind = check_kind(kind, self.runtime.project)
        kr = (self.runtime.kinds or {}).get(kind)
        if kr is None:  # enabled on the row, runtime not rebuilt yet in this process
            raise KindRefused(404, "kind_not_enabled")
        return kr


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


# Sync/refresh error values that are stable codes (the frontend words them): safe for anyone.
PUBLIC_ERROR_CODES = frozenset({"acc_disconnected", "fenced", "full_sync_required",
                                "platform_project_changed", "db_unavailable", "sync_failed",
                                # submittals (a source's codes; never its text)
                                "submittals_unavailable", "submittals_forbidden",
                                "detail_failing", "identity_mismatch", "kind_not_enabled"})


def public_error(access: Access, error: str | None) -> str | None:
    """The one place sync/ACC error text is released: raw text (may hold ACC URLs or ids) only
    for Admins (`connect`); everyone else gets a stable code (`sync_failed` for raw text)."""
    if not error or allowed(access, "connect"):
        return error
    return error if error in PUBLIC_ERROR_CODES else "sync_failed"
