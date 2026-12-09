"""Submittal routes (submittals plan, Task 10), all under `/api/projects/{pid}/submittals`:

- `GET /find?number=` (`view`): live, numbered, not ignored submittals by typed number,
  `{"items": [{id, number, title, state, group, match}]}` (`ViewService.find_items`); empty,
  too long or odd text -> 400 bad_number.
- `GET /{sid}?view=` (`view`): the detail panel (`ViewService.item_detail`; store only, never
  the source; `view`: the open view, which `revisionRows[].listed` is judged against): unknown, other-project, deleted, ignored (void, draft) or refused items -> 404; an
  allow-listed payload (`submittal_rows.detail`: names, never ids, never the raw payload).
- `GET /{sid}/attachments` (`export`): the stored files `{ref, name, category, revision}`
  (`submittal_rows.shown_files`; None = not read yet). `ref` is opaque (by file name), never the
  source's file id or storage URN.
- `POST /{sid}/attachments/zip` (optional body `{"refs": [...]}`: those files, else every
  uploaded one) and `POST /{sid}/attachments/file` (`{"ref"}`), `export`: every ref is resolved
  against a fresh `source.files(sid)` listing (not in it -> 404 file_gone), each file's one-use
  URL comes from `source.download_url` only when it is fetched, and the bytes stream through
  `backend.attachments` (limits, download slots, deadline, "missing files.txt"). A refused
  download (the source says no, or an unusable storage answer) -> 409 download_unavailable; a
  Submittals 429 -> 503 busy. Every delivered download is audited `attachments_downloaded`
  `{"itemKind": "submittal", "itemId", "kind": "zip" | "file", "files", "names"[, "failed"]}`
  (never a URL or storage id).

Every route checks the kind first (`ctx.kind_runtime`: 404 kind_not_enabled when Submittals
are off for the project). The source's own error text (`SourceError.body`) goes to Admins only
(`detail`); everyone else gets the stable code. Downloads are not gzipped (`runtime.
_FILE_DOWNLOAD`)."""
from __future__ import annotations

import logging
import time
from typing import Callable

from fastapi import Depends, FastAPI, Query, Request
from pydantic import BaseModel, Field

from backend import attachments, item_kinds, submittal_revisions
from backend.access import allowed
from backend.acc.client import RATE_PAUSE, SUBMITTALS_RATE_PAUSE, safe_filename
from backend.api_deps import ProjectCtx, json_response, project_access
from backend.errors import Busy, NotFound
from backend.sources.submittals import SourceError
from backend.submittal_rows import shown_files

__all__ = ["add_submittal_routes", "download_pause_left"]

logger = logging.getLogger(__name__)

KIND = item_kinds.SUBMITTAL
FOLDER_FALLBACK = "submittal"


class SubmittalFileBody(BaseModel):
    ref: str = Field(max_length=2000)


class SubmittalZipBody(BaseModel):
    refs: list[str] | None = Field(None, max_length=attachments.MAX_FILES)


def download_pause_left(monotonic: Callable[[], float] = time.monotonic) -> float:
    """Seconds left of the longer ACC 429 pause a submittal download would sit out: the
    Submittals one (the listing and the file's URL) or the process-wide one (the storage
    URL read)."""
    now = monotonic()
    return max(0.0, RATE_PAUSE.until() - now, SUBMITTALS_RATE_PAUSE.until() - now)


def _error(code: str, status: int, ctx: ProjectCtx | None = None,
           source_error: SourceError | None = None):
    body: dict = {"error": code}
    if ctx is not None and source_error is not None and allowed(ctx.access, "connect"):
        body["detail"] = source_error.body or str(source_error)
    return json_response(body, status)


def _refused(e: SourceError, ctx: ProjectCtx):
    """A source refusal as the API answers it: a file the source no longer lists -> 404
    file_gone; a Submittals 429 -> Busy (503); anything else -> 409 download_unavailable
    (the source's text only for Admins)."""
    if e.code == "not_found":
        return _error("file_gone", 404)
    if e.code == "rate_limited":
        raise Busy(attachments.BUSY_RETRY_SECONDS)
    logger.warning("submittals: download refused for %s: %s", ctx.pid, e)
    return _error("download_unavailable", 409, ctx, e)


def _live_item(store, pid: str, key: str):
    """`(item, submittal id, revision or None)` of a stored, live, not ignored submittal of
    `pid` (the store reads by project), else NotFound: the same items the detail route
    serves. `key`: a table row key (`submittal_revisions.row_key`) or a bare submittal id;
    a malformed key, or a revision without a row -> NotFound. A row key follows its row's own
    ignore rule (an earlier revision of a draft item stays served, as in the detail route)."""
    try:
        sid, rev = submittal_revisions.parse_row_key(key) if key else ("", None)
    except ValueError:
        raise NotFound() from None
    if rev is not None:
        row = store.get_submittal_row(pid, key)
        if row is None or row.item.deleted_at is not None or row.rev_ignored:
            raise NotFound()
        return row.item, sid, rev
    item = store.get_submittal(pid, sid) if sid else None
    if item is None or item.deleted_at is not None or item.ignored:
        raise NotFound()
    return item, sid, rev


def _listing(source, sid: str) -> list[dict]:
    """A fresh source listing as download entries: `name` = the source's file name (what the
    opaque refs encode), `shown` = the name shown and zipped (never an id-only name),
    `sourceRef` = the source's own file reference (server side only)."""
    files = source.files(sid)
    names = [f.name or "" for f in files]
    shown = attachments.shown_names([{"name": n, "file": n} for n in names])
    return [{"name": n, "shown": s, "sourceRef": f.ref, "uploaded": bool(f.uploaded),
             "size": None} for f, n, s in zip(files, names, shown)]


def _file_source(source, sid: str, client) -> attachments.FileSource:
    """Each file's one-use signed URL from the source when it is fetched, streamed by the
    project's client (`AccClient.iter_signed_url`)."""
    return attachments.url_source(lambda f: source.download_url(sid, f["sourceRef"])[0],
                                  client.iter_signed_url)


def add_submittal_routes(app: FastAPI, *, audit_download: Callable[..., None],
                         file_response: Callable[..., object]) -> None:
    """`audit_download(store, pid, by, item_id, kind, names, failed=None, *, item_kind)` and
    `file_response(fileobj, media_type, filename, release)` are the RFI download routes' own
    (`backend.app`), handed in (no import cycle)."""
    base = "/api/projects/{pid}/submittals"

    def store_of(request: Request):
        return request.app.state.store

    # declared before /{sid}, which would take "find" for an id
    @app.get(f"{base}/find")
    def find_submittals(number: str = "", ctx: ProjectCtx = Depends(project_access("view"))):
        kr = ctx.kind_runtime(KIND)
        try:
            return json_response({"items": kr.views.find_items(number)})
        except ValueError:
            return _error("bad_number", 400)

    @app.get(f"{base}/{{sid}}")
    def submittal_detail(request: Request, sid: str,
                         view: str | None = Query(None, max_length=64),
                         ctx: ProjectCtx = Depends(project_access("view"))):
        """`view` (optional): the submittal view the panel is open in; `revisionRows[].listed`
        then says whether that view lists each row (`listed_in_view`: scope, filter, base),
        so "Open rev N" and the carry-forward source match what the server accepts. An
        unknown, unseen or other-kind view -> listed by mark and group only."""
        from backend.app_conditions import stored_view  # route-time: no import cycle

        kr = ctx.kind_runtime(KIND)
        saved = None
        if view:
            try:
                saved = stored_view(store_of(request), ctx.pid, view, ctx.user,
                                    project=ctx.project)
            except NotFound:
                saved = None
            if saved is not None and (saved.get("item_kind") or "rfi") != KIND:
                saved = None
        return json_response(kr.views.item_detail(sid, project=ctx.project, view=saved))

    @app.get(f"{base}/{{sid}}/attachments")
    def submittal_attachments(request: Request, sid: str,
                              ctx: ProjectCtx = Depends(project_access("export"))):
        ctx.kind_runtime(KIND)
        store = store_of(request)
        _, item_id, rev = _live_item(store, ctx.pid, sid)
        files = (store.get_submittal_derived(ctx.pid, item_id) or {}).get("files")
        if not isinstance(files, list):
            return json_response({"files": None})
        shown = shown_files(files)
        if rev is not None:  # opened from a revision row: that revision's files flagged
            for f in shown:
                f["thisRevision"] = f.get("revision") == rev
        return json_response({"files": shown})

    @app.post(f"{base}/{{sid}}/attachments/zip")
    def submittal_attachments_zip(request: Request, sid: str,
                                  body: SubmittalZipBody | None = None,
                                  ctx: ProjectCtx = Depends(project_access("export"))):
        kr = ctx.kind_runtime(KIND)
        store = store_of(request)
        key = sid  # the row key as given (audited); the files are the submittal's
        item, sid, _ = _live_item(store, ctx.pid, key)
        folder = safe_filename(item.number) if (item.number or "").strip() else FOLDER_FALLBACK
        # full, or ACC paused: 503 busy at once; held until the body is sent
        release = attachments.take_download_slot(pause_left=download_pause_left)
        deadline = time.monotonic() + attachments.DEADLINE_SECONDS
        try:
            listed = _listing(kr.source, sid)
            if body is not None and body.refs is not None:
                picked = []
                for ref in body.refs:
                    f = attachments.find_file(listed, (ref or "").strip())
                    if f is None:
                        release()
                        return _error("file_gone", 404)
                    picked.append(f)
            else:
                picked = [f for f in listed if f["uploaded"]]
            files = [{**f, "name": f["shown"]} for f in picked]
            report: dict = {}
            out, _ = attachments.build_zip(
                None, files, folder, report=report, deadline=deadline,
                source=_file_source(kr.source, sid, ctx.runtime.client))
            audit_download(store, ctx.pid, ctx.user.upn, key, "zip",
                           [files[i]["name"] for i in report["included"]],
                           failed=len(report["failed"]) + len(report["late"]),
                           item_kind=KIND)
            return file_response(out, "application/zip", f"{folder}.zip", release)
        except SourceError as e:
            release()
            return _refused(e, ctx)
        except BaseException:
            release()
            raise

    @app.post(f"{base}/{{sid}}/attachments/file")
    def submittal_attachment_file(request: Request, sid: str, body: SubmittalFileBody,
                                  ctx: ProjectCtx = Depends(project_access("export"))):
        kr = ctx.kind_runtime(KIND)
        store = store_of(request)
        key = sid
        _, sid, _ = _live_item(store, ctx.pid, key)
        release = attachments.take_download_slot(pause_left=download_pause_left)
        deadline = time.monotonic() + attachments.FILE_DEADLINE_SECONDS
        try:
            file = attachments.find_file(_listing(kr.source, sid), body.ref.strip())
            if file is None:
                release()
                return _error("file_gone", 404)
            out = attachments.download_one(
                None, file, deadline=deadline,
                source=_file_source(kr.source, sid, ctx.runtime.client))
            audit_download(store, ctx.pid, ctx.user.upn, key, "file", [file["shown"]],
                           item_kind=KIND)
            return file_response(out, "application/octet-stream", file["shown"], release)
        except SourceError as e:
            release()
            return _refused(e, ctx)
        except BaseException:
            release()
            raise
