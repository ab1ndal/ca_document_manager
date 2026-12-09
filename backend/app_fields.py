"""Field catalog routes: the project's field catalog for consumers and the setup page editor,
the ACC export upload, and the legacy-shaped `/rfis/attributes` alias. Error bodies carry the
code both as `error` (the app-wide key) and `code`. Added by `backend.app._add_routes` before
`/rfis/{rfi_id}` (route order matters)."""
from __future__ import annotations

import contextlib
import csv
import logging
import os
import tempfile
import time
import zipfile
from typing import Any, Callable

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from openpyxl.utils.exceptions import InvalidFileException
from starlette.concurrency import run_in_threadpool

from backend import item_kinds, sync_core
from backend.access import allowed
from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.api_deps import DB_ERRORS, ProjectCtx, project_access
from backend.catalog import catalog_json, catalog_usage, load_catalog
from backend.errors import DuplicateName, Forbidden, StaleCatalog
from backend.store import AuditQuery
from backend.import_acc_export import (
    MAX_CELLS as IMPORT_MAX_CELLS,
    MAX_ROWS as IMPORT_MAX_ROWS,
    ExportTooLarge,
    import_export,
)
from backend.import_submittal_export import SyncBusy, import_submittal_export

logger = logging.getLogger(__name__)

IMPORT_SUFFIXES = (".xlsx", ".xlsm", ".csv")
IMPORT_MAX_MB = 10
IMPORT_MAX_BYTES = IMPORT_MAX_MB * 1024 * 1024
_IMPORT_CHUNK = 1024 * 1024
_MULTIPART_SLACK = 64 * 1024  # multipart framing + the dryRun field, on top of the file
_XLSX_MAGIC = b"PK\x03\x04"
_TRUTHY = frozenset({"1", "true", "yes", "on"})
# What a malformed upload raises while being read (never shown: the client gets a code).
_UNREADABLE = (ValueError, KeyError, zipfile.BadZipFile, csv.Error, InvalidFileException)
# A submittal import writes its names under the submittal sync lock (the sync rebuilds the
# company / role lists): it waits this long for a running sync (busy -> 409 `sync_running`),
# well below the browser's 60 s upload timeout, so the client always gets the 409.
IMPORT_LOCK_WAIT = 20.0
IMPORT_LOCK_RETRY = 0.5
IMPORT_LOCK_CHECKOUT = 1.0
_IMPORT_AUDIT_KEYS = {
    item_kinds.RFI: ("rows", "joined", "fieldsNamed", "optionsNamed", "peopleNamed"),
    item_kinds.SUBMITTAL: ("rows", "joined", "companiesNamed", "rolesNamed", "peopleNamed",
                           "peopleCompanies"),
}
# how far back the last-import read looks (newest audit rows of the action, any kind)
_LAST_IMPORT_SCAN = 200


def _import_sleep(seconds: float) -> None:
    """The submittal import's lock wait (a seam for tests)."""
    time.sleep(seconds)


def _coded(code: str, status: int, **extra) -> JSONResponse:
    return JSONResponse(jsonable_encoder({"error": code, "code": code, **extra}),
                        status_code=status)


def _kind_refused(kind: str, project) -> JSONResponse | None:
    """An unknown document kind -> 400 `bad_request`; a kind the project has not switched on
    -> 404 `kind_not_enabled`; else None."""
    if kind not in item_kinds.ALL_KINDS:
        return _coded("bad_request", 400, detail="unknown item kind")
    if kind not in item_kinds.enabled_kinds(project or {}):
        return _coded("kind_not_enabled", 404)
    return None


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in _TRUTHY


def _editor_catalog(store, pid: str, kind: str) -> dict:
    """The project catalog (the data the editor changes), every field and option, with usage."""
    return catalog_json(load_catalog(store, pid, kind), all_=True,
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


def add_field_routes(app: FastAPI) -> None:
    @app.get("/api/projects/{pid}/fields")
    def get_fields(request: Request, kind: str = "rfi",
                   all_: str | None = Query(None, alias="all"),
                   ctx: ProjectCtx = Depends(project_access("view"))):
        """The project's field catalog: visible fields and named options for consumers;
        `all=1` (edit_settings) every field and option with usage, for the setup page."""
        refused = _kind_refused(kind, ctx.project)
        if refused is not None:
            return refused
        store = request.app.state.store
        if not _truthy(all_):
            return catalog_json(load_catalog(store, ctx.pid, kind))
        if not allowed(ctx.access, "edit_settings"):
            raise Forbidden()
        return _editor_catalog(store, ctx.pid, kind)

    @app.patch("/api/projects/{pid}/fields/{key}")
    def patch_field(request: Request, key: str, body: Any = Body(None), kind: str = "rfi",
                    ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Name (null/blank clears the manual name) or hide one field; version-checked,
        audited `field_updated` by the store."""
        refused = _kind_refused(kind, ctx.project)
        if refused is not None:
            return refused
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
        refused = _kind_refused(kind, ctx.project)
        if refused is not None:
            return refused
        parsed = _patch_changes(body)
        if isinstance(parsed, JSONResponse):
            return parsed
        version, changes = parsed
        store = request.app.state.store
        return _catalog_update(store, ctx.pid, kind, lambda: store.update_catalog_option(
            ctx.pid, kind, key, option_id, expected_version=version, by=ctx.user.upn,
            **changes))

    @app.post("/api/projects/{pid}/fields/import")
    async def import_fields(request: Request, kind: str = "rfi",
                            ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Upload an ACC log export of the document `kind` (RFI log: field / option / people
        names into the catalog; Submittals log: company / role / people names, custom
        columns checked; multipart `file`: .xlsx/.xlsm/.csv, at most 10 MB; `dryRun` form
        field or query: preview, nothing written). Returns the import's id-free summary; an
        applied import is audited `fields_imported` (with `itemKind`). A submittal import
        writes under the submittal sync lock (busy -> 409 `sync_running`, nothing written).
        The body is read only after the access check."""
        refused = _kind_refused(kind, ctx.project)
        if refused is not None:
            return refused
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
            if kind == item_kinds.SUBMITTAL:
                def lock():
                    return sync_core.waiting_sync_lock(
                        store, ctx.pid, lambda sec: _import_sleep(sec), IMPORT_LOCK_WAIT,
                        IMPORT_LOCK_RETRY, kind=kind, checkout_timeout=IMPORT_LOCK_CHECKOUT)

                summary = await run_in_threadpool(import_submittal_export, path, store,
                                                  ctx.pid, dry_run, ctx.user.upn, lock)
            else:
                summary = await run_in_threadpool(import_export, path, store, ctx.pid,
                                                  dry_run, ctx.user.upn)
        except SyncBusy:
            return _coded("sync_running", 409)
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
                k: ui[k] for k in _IMPORT_AUDIT_KEYS[kind]} | {
                    "conflicts": len(ui["conflicts"]), "itemKind": kind})
        return ui

    @app.get("/api/projects/{pid}/fields/import/last")
    def last_import(request: Request, kind: str = "rfi",
                    ctx: ProjectCtx = Depends(project_access("view"))):
        """When an ACC export of `kind` was last applied (`fields_imported` audit rows; one
        without `itemKind` is an RFI import): `{imported, at}`; never who."""
        refused = _kind_refused(kind, ctx.project)
        if refused is not None:
            return refused
        rows = request.app.state.store.search_audit(
            AuditQuery(project_id=ctx.pid, actions=("fields_imported",)), _LAST_IMPORT_SCAN)
        for row in rows:
            if ((row.get("detail") or {}).get("itemKind") or item_kinds.RFI) == kind:
                at = row.get("at")
                return {"imported": True, "at": at.isoformat() if at is not None else None}
        return {"imported": False, "at": None}

    @app.get("/api/projects/{pid}/rfis/attributes")
    def rfi_attributes(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """Legacy alias (until the frontend reads /fields): the visible catalog fields in the
        old shape, from the project catalog. Database unavailable -> built-ins only
        (never raw custom keys). 404 `kind_not_enabled` while RFIs are off."""
        ctx.require_rfis()
        try:
            catalog = load_catalog(request.app.state.store, ctx.pid)
        except DB_ERRORS as e:
            logger.warning("attributes: catalog unavailable: %s", e)
            return {"attributes": [{"key": f["key"], "label": f["name"], "type": f["type"],
                                    "category": f["category"]} for f in BUILTIN_RFI_FIELDS]}
        return {"attributes": [_legacy_attribute(f) for f in catalog.visible_fields()]}
