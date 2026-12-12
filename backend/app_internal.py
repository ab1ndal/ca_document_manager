"""NYA internal columns API (docs/superpowers/specs/2026-12-04-internal-columns-design.md,
plan Task 5). All routes under `/api/projects/{pid}`, `view` first (`project_access`):

- `GET /internal-columns[?all=1]`: the columns the caller can list (project scope + those of the
  views they see); `all=1` (`edit_settings`) adds archived and orphaned ones, `valueCount` and
  `viewName`.
- `POST /internal-columns`: create (view scope: `_can_edit` on a shared view; project scope:
  `edit_settings`), optionally listed on a view in the same write (`addTo`).
- `PATCH /internal-columns/{id}`, `POST .../archive`, `.../restore`: as create by the column's
  scope; a view-scope column whose view is gone needs `edit_settings`.
- `GET /internal-columns/{id}/values` (`edit_settings`): every value of one column, audited
  `internal_values_read`.
- `GET /views/{view}/internal-values?rfiId=`: the detail panel's NYA fields of one RFI.
- `PUT /views/{view}/internal-values` (`edit_internal`): one cell, compare-and-set. With
  live updates on, a live NYA cell edit lock of someone else refuses it (423 `locked`, the
  holder by name); the caller's own lock (`lease`, else `session`) is released by the save.
- `POST /views/{view}/internal-values/carry-forward` (`edit_internal`, submittal views): copy
  the NYA values of the previous listed revision row of the same submittal into the empty
  cells of a revision row (never over a value, never into a locked cell; each copied cell
  audited `internal_value_set` with `copiedFrom`); `.../carry-forward/undo` clears exactly the
  cells it copied, at their versions (a cell changed since is kept).
- `POST /views/{view}/internal-columns/copy` / `.../preset`: column definitions from other views
  / a log layout, in one view write.
- `GET|PUT /log-layouts?kind=`, `GET /views/{view}/log-layouts`: the project's log formats, per
  document kind (default rfi; the RFI answer is the one from before kinds). The PUT replaces
  only that kind's ids in the stored plain list (`log_layouts`); a view lists its kind's only.
- `POST /internal-columns/convert-to-person` (`edit_settings` and `manage_members`): every
  same-name Text column into one project-wide Person column (people-directory Task 5b): a
  preview (writes nothing), then `confirm` with the preview's `valuesHash`
  (`backend.person_convert`). The column lists answer `convertedFrom` on a converted Person
  column.
- `GET|PUT /log-review-days?kind=`: the "Due (+N days)" days of the kind's layouts
  (`log_review_days`, `{layout id: 1..90}`; default 21), `edit_settings`, audited
  `log_review_days_set`. The submittal layout has none: its due date is the project's NYA
  review time in business days (`/settings/review-days?kind=submittal`), which
  `GET /views/{view}/log-layouts` answers as `reviewBusinessDays` on a submittal layout.

Item kinds (submittals plan, Task 10): a column belongs to one kind (`itemKind`, default
"rfi"; a kind the project has not switched on -> 404 `kind_not_enabled`, an unknown one ->
400). It is listed, named, copied and written only among that kind's views: the column list
takes `?kind=` (default rfi), a view-scope column takes its view's kind, and a value write or
read through a view of another kind than the column's -> 409 `column_not_in_view`. Values of a
submittal column are written on submittal rows (`rfiId` is read as the item id; the item must
be listed by the view, `ViewService.listed_in_view` of the view's kind), and audited with
`itemKind` / `itemNumber` (RFI rows keep `rfi` / `rfiNumber`).

One target check (`_check_cell_target`) serves the value write, the detail panel read and
the cell lock routes (`backend.app_live`), so their refusals can't drift apart.

People are named by their stored display name only, else "A teammate" (`who`): never an
email, oid or `oid|upn`. Every write forgets this process's cached `internal_stamp`. Value
writes, column edits and the layout setting are no view input (`runtime._NO_PREWARM`)."""
from __future__ import annotations

import logging
from typing import Any

import orjson

from fastapi import Body, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from backend import cell_locks as cl
from backend import internal_columns as ic
from backend import item_kinds, rfi_rounds, submittal_revisions
from backend import log_layouts as LL
from backend import people_tally
from backend import person_convert as pconv
from backend.access import allowed
from backend.attachments import display_files
from backend.api_deps import ProjectCtx, check_kind, json_response, project_access
from backend.app_conditions import _can_edit, _stale_view, _view_json, stored_view
from backend.conditions.fields import PT
from backend.conditions.presets import view_columns
from backend.errors import (BadSession, CellLocked, DuplicateName, Forbidden,
                            InternalValueConflict, NotFound, StaleInternalColumn, StaleView)
from backend.internal_columns import TEAMMATE, who  # noqa: F401  (re-exported)
from backend.internal_overlay import RFI_IDS_MAX, people_map
from backend.store import PersonNotAssignable, UnknownPerson, view_columns_ok
from backend.views import _owner_key, forget_internal_stamp

__all__ = ["add_internal_routes", "who", "TEAMMATE", "MAX_BODY_BYTES",
           "CellTargetRefused"]

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
_ID = ic.ID_RE.pattern


class BodyTooLarge(Exception):
    """413 {"error": "too_large"}: a request body over MAX_BODY_BYTES (refused unparsed)."""


class CellTargetRefused(Exception):
    """`{"error": code}` with `status`: a cell target `_check_cell_target` refuses
    (column_archived 409, column_not_in_view 409 / 403, not_in_view 409)."""

    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code = code
        self.status = status


async def _capped(request: Request) -> None:
    """Refuses a raw body over MAX_BODY_BYTES before the route reads it (413)."""
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise BodyTooLarge()
    if len(await request.body()) > MAX_BODY_BYTES:
        raise BodyTooLarge()


# ====================================================================== bodies

class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


class AddToBody(_Body):
    viewId: str = Field(max_length=64)
    version: StrictInt = Field(ge=1)
    columns: list | None = Field(None, max_length=500)


class CreateColumnBody(_Body):
    name: Any = None
    type: Any = None
    scope: Any = None
    viewId: str | None = Field(None, max_length=64)
    options: list | None = Field(None, max_length=200)
    itemKind: Any = None  # default rfi; a view-scope column: its view's kind
    addTo: AddToBody | None = None


class PatchColumnBody(_Body):
    version: StrictInt = Field(ge=1)
    name: str | None = Field(None, max_length=200)
    options: list | None = Field(None, max_length=200)
    # only Text -> Notes (else 400 type_change_not_allowed)
    type: str | None = Field(None, max_length=20)
    # the column's auto-fill rule (`internal_columns.check_autofill`); null clears it, absent
    # leaves it as it is
    autofill: dict | None = None


class VersionBody(_Body):
    version: StrictInt = Field(ge=1)


class ValueBody(_Body):
    rfiId: str = Field(min_length=1, max_length=96)
    columnId: str = Field(pattern=_ID)
    value: Any = None
    expectedVersion: StrictInt | None = Field(None, ge=1)
    # the caller's cell edit lock (live updates): its lease, else its tab session; both
    # optional (old tabs send neither and save while nobody holds the cell)
    lease: str | None = Field(None, min_length=1, max_length=64)
    session: str | None = Field(None, max_length=64)
    # Person columns: adding someone inactive / left NYA (needs manage_members; audited)
    allowInactive: bool = False


class DismissBody(_Body):
    rfiId: str = Field(min_length=1, max_length=96)
    columnId: str = Field(pattern=_ID)
    values: list[str] = Field(min_length=1, max_length=50)


class CarryBody(_Body):
    itemId: str = Field(min_length=1, max_length=96)
    session: str | None = Field(None, max_length=64)


class CarriedCell(_Body):
    column: str = Field(pattern=_ID)
    version: StrictInt = Field(ge=1)


class UndoCarryBody(_Body):
    itemId: str = Field(min_length=1, max_length=96)
    cells: list[CarriedCell] = Field(min_length=1, max_length=500)
    session: str | None = Field(None, max_length=64)


class CopyBody(_Body):
    sourceIds: list[str] = Field(min_length=1, max_length=200)
    version: StrictInt = Field(ge=1)
    columns: list | None = Field(None, max_length=500)


class PresetBody(_Body):
    layout: str = Field(max_length=64)
    version: StrictInt = Field(ge=1)
    columns: list | None = Field(None, max_length=500)


class ConvertBody(_Body):
    columnIds: list[str] = Field(min_length=1, max_length=20)
    versions: dict[str, StrictInt] = Field(default_factory=dict, max_length=20)
    valuesHash: str | None = Field(None, max_length=64)
    confirm: bool = False


class LayoutsBody(_Body):
    layouts: list[str] = Field(max_length=50)


# ====================================================================== helpers

# the tally strip's loud lines (people-directory Task 9b)
TALLY_NO_ACCOUNT = ("No ACC account connected: answers can't be matched, so every RFI counts "
                    "as waiting.")
TALLY_UNKNOWN_PERSON = ("Some Person values name no one on this project's people list; they "
                        "are counted under Unknown person.")
TALLY_UNKNOWN_OPTION = ("Some status values match none of the column's options; they are "
                        "counted under Unknown option.")


def _err(code: str, status: int, **extra) -> JSONResponse:
    return json_response({"error": code, **extra}, status)


def _by(ctx: ProjectCtx) -> str:
    return f"{ctx.user.oid}|{ctx.user.upn}"


def column_json(column: dict) -> dict:
    """A column as the API answers it: people by display name only."""
    out = {k: column.get(k) for k in ("id", "key", "itemKind", "name", "type", "scope",
                                      "viewId", "options", "autofill", "archivedAt",
                                      "version",
                                      "createdAt", "updatedAt", "orphaned")}
    out["createdBy"] = who(column.get("createdByName"))
    out["updatedBy"] = who(column.get("updatedByName"))
    out["archivedBy"] = (who(column.get("archivedByName"))
                         if column.get("archivedAt") is not None else None)
    return out


def _cell_json(cell: dict) -> dict:
    return {"value": cell.get("value"), "version": cell.get("version"),
            "updatedAt": cell.get("updatedAt"),
            "updatedBy": who(cell.get("updatedByName")) if cell.get("version") else None}


def _people(store, pid: str, cells: list[tuple[dict, Any]]) -> dict[str, dict]:
    """`internalPeople` of a response carrying (column, value) pairs: the labels of the ids
    held by its Person values (one `directory_labels` read when any), `{}` when none."""
    ids = [i for column, value in cells if column.get("type") == "person"
           for i in ic.stored_person_ids(value)]
    names = ", ".join(sorted({c["id"] for c, _ in cells if c.get("type") == "person"}))
    return people_map(store, pid, ids, column=names or None)


def _person_refused(e: PersonNotAssignable, *, manage: bool) -> JSONResponse:
    """400 person_unnamed; 403 person_inactive (`scope: "firm"` when inactive at NYA, only for
    a `manage_members` caller: R2.7 S1) / person_former, naming the person by label only."""
    if e.code == "person_unnamed":
        return _err(e.code, 400)
    extra = ({"scope": "firm"} if manage and e.person.get("status") == "firm_inactive"
             else {})
    return _err(e.code, 403, person={"label": e.person.get("label")}, **extra)


def _kinds(ctx: ProjectCtx) -> tuple[str, ...]:
    """The item kinds the project has switched on (RFIs always)."""
    return item_kinds.enabled_kinds(ctx.project or ctx.runtime.project)


def _views_by_id(store, pid: str, kinds: tuple[str, ...] = ("rfi",)) -> dict[str, dict]:
    """Every view (any owner) of the given kinds, by id."""
    out: dict[str, dict] = {}
    for kind in kinds:
        out.update({v["id"]: v for v in store.list_all_views(pid, kind)})
    return out


def _views_of(ctx: ProjectCtx, kind: str):
    """The ViewService of `kind` (RFI: the project's own, as before); 404 `kind_not_enabled`
    for a kind switched off (RFIs too)."""
    return ctx.kind_runtime(kind).views


def _view_kind(view: dict) -> str:
    return view.get("item_kind") or "rfi"


def _row_label(number: str | None, item_id: str) -> str:
    """A submittal table row's name: "03 30 00-12 rev 2" for a row key (never the key), the
    bare number for a bare id ("" when none)."""
    try:
        _, rev = submittal_revisions.parse_row_key(item_id)
    except ValueError:
        rev = None
    if rev is None:
        return number or ""
    return submittal_revisions.submittal_revision_label(number, rev)


def _item_number(store, pid: str, kind: str, item_id: str) -> tuple[bool, str | None]:
    """(the item is stored and live, its number) of an RFI or another kind's item. A
    submittal table row: its revision label ("03 30 00-12 rev 2"), so audits name the row;
    a malformed key is not stored."""
    if kind == "rfi":
        try:  # a review round's row (`rfi_rounds.row_key`): its RFI, named "4487.1 (reopened)"
            bare, n = rfi_rounds.parse_row_key(item_id)
        except ValueError:
            return False, None
        rfi = store.get_rfi(pid, bare)
        if rfi is None:
            return False, None
        number = (rfi.data or {}).get("customIdentifier")
        return True, (rfi_rounds.round_label(number, n) if n > 1 else number)
    try:
        row = store.get_submittal_row(pid, item_id)
    except ValueError:
        return False, None
    if row is None:
        return False, None
    number = (submittal_revisions.submittal_revision_label(row.item.number, row.revision_no)
              if row.row_key else row.item.number)
    return row.item.deleted_at is None, number


def _with_revision_row(store, pid: str, cells: list[dict]) -> list[dict]:
    """The submittal cells keyed by an existing revision row (a value keyed by a bare id,
    written before migration 26, is kept in place but never listed)."""
    keys = {}
    for cell in cells:
        try:
            sid, rev = submittal_revisions.parse_row_key(cell["rfiId"])
        except ValueError:
            continue
        if rev is not None:
            keys[cell["rfiId"]] = (sid, rev)
    marks = store.submittal_revision_marks(pid, {sid for sid, _ in keys.values()})
    return [c for c in cells if c["rfiId"] in keys
            and keys[c["rfiId"]][1] in (marks.get(keys[c["rfiId"]][0]) or {})]


def _empty_value(value) -> bool:
    """An NYA cell with nothing in it (never written, cleared, or an empty text / team)."""
    return value is None or value == "" or value == [] or value == {}


def _files_of_rfi(store, pid: str, column: dict, item_id: str, value, kept) -> list | None:
    """A Files value to write on row `item_id`: the refs it adds (not in the stored cell
    `kept`) must be among the row's RFI's stored ACC files (`display_files`, the listing the
    Files picker writes through), named as stored there; refs already in the cell stay even
    when ACC no longer lists them (a file may leave ACC later). Not a Files column or nothing
    added: `value` as is. -> None when an added ref is not one of the RFI's files (a ref of
    another RFI, or made up)."""
    if column.get("type") != "files" or not value:
        return value
    had = {f.get("ref") for f in kept or [] if isinstance(f, dict)}
    added = [f for f in value if f["ref"] not in had]
    if not added:
        return value
    rid, _ = rfi_rounds.parse_row_key(item_id)
    known = {f["ref"]: f["name"]
             for f in display_files(store.get_rfi_derived(pid, [rid]).get(rid)) or []}
    if any(f["ref"] not in known for f in added):
        return None
    return [{**f, "name": known[f["ref"]]} if f["ref"] not in had else f for f in value]


def _carry_source(store, ctx: ProjectCtx, saved: dict, item_id: str) -> str:
    """The row key carry-forward copies from: the highest revision below `item_id`'s that the
    view lists (not necessarily the one just before). None listed -> 409
    `no_previous_revision`. An RFI view: the highest earlier review round the view lists
    (`rfi_rounds`; none -> 409 `no_previous_round`)."""
    if _view_kind(saved) == "rfi":
        rid, n = rfi_rounds.parse_row_key(item_id)
        views = _views_of(ctx, "rfi")
        for r in range(n - 1, 0, -1):
            key = rfi_rounds.row_key(rid, r)
            if views.listed_in_view(saved, key):
                return key
        raise CellTargetRefused("no_previous_round", 409)
    sid, rev = submittal_revisions.parse_row_key(item_id)
    marks = store.submittal_revision_marks(ctx.pid, [sid]).get(sid) or {}
    views = _views_of(ctx, "submittal")
    for r in sorted((r for r in marks if r < rev), reverse=True):
        key = submittal_revisions.row_key(sid, r)
        if views.listed_in_view(saved, key):
            return key
    raise CellTargetRefused("no_previous_revision", 409)


def _owning_view(column: dict, views: dict[str, dict]) -> dict | None:
    """The view owning a view-scope column (same id and created_at), else None."""
    view = views.get(column.get("viewId") or "")
    return view if view is not None and ic.owns(view, column) else None


def _visible_to(view: dict, ctx: ProjectCtx) -> bool:
    """Shared, or the caller's own private view."""
    if view["visibility"] == "shared":
        return True
    return bool(view.get("owner_key")) and view.get("owner_key") == _owner_key(ctx.user)


def _readable(store, ctx: ProjectCtx, kind: str = "rfi") -> list[dict]:
    """The live columns of `kind` the caller can list: project scope, and view scope of a
    view they see (orphaned ones are listed only by `?all=1`)."""
    views = _views_by_id(store, ctx.pid, _kinds(ctx))
    out = []
    for c in store.list_internal_columns(ctx.pid, kind=kind):
        if c["scope"] == "project":
            out.append(c)
            continue
        view = _owning_view(c, views)
        if view is not None and _visible_to(view, ctx):
            out.append(c)
    return out


def _column(store, pid: str, col_id: str) -> dict:
    col = next((c for c in store.list_internal_columns(pid, include_archived=True)
                if c["id"] == col_id), None)
    if col is None:
        raise NotFound()
    return col


def _check_definition_rights(store, ctx: ProjectCtx, column: dict) -> None:
    """View scope with its owning view present: `_can_edit(view)`; owning view gone (or
    recreated) and project scope: `edit_settings`."""
    if column["scope"] == "view":
        view = _owning_view(column, _views_by_id(store, ctx.pid, _kinds(ctx)))
        if view is not None:
            if not _visible_to(view, ctx) or not _can_edit(view, ctx):
                raise Forbidden()
            return
    if not allowed(ctx.access, "edit_settings"):
        raise Forbidden()


def _listed_keys(view: dict, *, shown_only: bool = False) -> list[str]:
    """The `nya:` keys the view's saved columns list, shown or hidden (`shown_only`: the
    enabled ones, as the table and panel show them), in order."""
    return [c["key"] for c in view_columns(view.get("columns")) if ic.parse_key(c["key"])
            and (not shown_only or c["enabled"])]


def _alias_candidates(store, pid: str, view: dict) -> list[dict]:
    """Columns that can stand in for a log header on this view: the ones it lists, the same
    set the export maps (`match_log_columns`), so "covered" never claims a column the export
    would not read. A project column not shown on the view does not count."""
    return _listable_on(store, pid, view)


def _listable_on(store, pid: str, view: dict, *, shown_only: bool = False) -> list[dict]:
    """The live columns of the view's kind the view lists (enabled or not; `shown_only`:
    enabled) and may list, in its order."""
    by_key = {c["key"]: c for c in store.list_internal_columns(pid, kind=_view_kind(view))}
    out = []
    for key in _listed_keys(view, shown_only=shown_only):
        col = by_key.get(key)
        if col is not None and ic.may_list(col, view):
            out.append(col)
    return out


def _cctx(ctx: ProjectCtx, view: dict | None = None):
    """The condition context of the view's kind (no view: RFIs)."""
    return _views_of(ctx, _view_kind(view or {})).condition_context()


def _visible_view(store, ctx: ProjectCtx, view_id: str) -> dict:
    view = stored_view(store, ctx.pid, view_id, ctx.user, project=ctx.project)
    if view is None:
        raise NotFound()
    return view


def _view_target(store, ctx: ProjectCtx, view_id: str) -> dict:
    """A view new columns go on: visible (404), editable by the caller (403)."""
    view = _visible_view(store, ctx, view_id)
    if not _can_edit(view, ctx):
        raise Forbidden()
    return view


def _audit_target(saved: dict, column: dict, kind: str, item_id: str,
                  number: str | None) -> dict:
    """The audit detail naming a cell (value writes, lock take-overs): the view only when it
    is shared (the audit is readable by PMs), the RFI by number, another kind's item by its
    kind and number (the item id stays under `rfi`, as decisions)."""
    shared = saved["visibility"] == "shared"
    audit = {"column": column["id"], "columnName": column["name"],
             "view": saved["id"] if shared else None,
             "viewName": saved["name"] if shared else None,
             "rfi": item_id}
    if kind == "rfi":
        audit["rfiNumber"] = number
    else:
        audit.update({"itemKind": kind, "itemNumber": number})
    return audit


def _check_cell_target(store, ctx: ProjectCtx, saved: dict, column_id: str | None,
                       item_id: str) -> tuple[dict | None, str | None]:
    """The one check of an NYA cell target on a visible view `saved` (`_visible_view`: 404
    before this), shared by the value write, the detail panel read and the cell lock routes
    (council C4), in order:
    - the column (`column_id` None: none, the detail panel) exists (404), is not archived
      (409 `column_archived`), is of the view's kind (409 `column_not_in_view`), may be
      listed on the view and is (403 `column_not_in_view`);
    - the item is stored and live, read per kind (404);
    - the view lists it (409 `not_in_view`).
    -> (column, item number). Refusals: NotFound / CellTargetRefused."""
    kind = _view_kind(saved)
    column = None
    if column_id is not None:
        column = next((c for c in store.list_internal_columns(ctx.pid, include_archived=True)
                       if c["id"] == column_id), None)
        if column is None:
            raise NotFound()
        if column["archivedAt"] is not None:
            raise CellTargetRefused("column_archived", 409)
        if ic.kind_of(column) != kind:  # a column of another kind than the view's
            raise CellTargetRefused("column_not_in_view", 409)
        if not ic.may_list(column, saved) or column["key"] not in _listed_keys(saved):
            raise CellTargetRefused("column_not_in_view", 403)
    live, number = _item_number(store, ctx.pid, kind, item_id)
    if not live:
        raise NotFound()
    if not _views_of(ctx, kind).listed_in_view(saved, item_id):
        raise CellTargetRefused("not_in_view", 409)
    return column, number


def _session_of(raw: str | None) -> str | None:
    """A body's optional tab session: None, or valid (else 400 bad_session)."""
    if raw is not None and not cl.valid_session(raw):
        raise BadSession()
    return raw


def live_on(request: Request) -> bool:
    """LIVE_UPDATES (the kill switch): off -> no stream, no locks, value writes ignore locks."""
    return bool(getattr(request.app.state.settings, "live_updates", True))


def _write_errors(e: Exception, ctx: ProjectCtx) -> JSONResponse:
    """The shared refusals of the column writes."""
    if isinstance(e, ic.InvalidColumn):
        return _err(e.code, 400)
    if isinstance(e, DuplicateName):
        return _err("duplicate_name", 409, name=e.name)
    if isinstance(e, StaleView):
        return _stale_view(e.view, ctx, _cctx(ctx, e.view))
    if isinstance(e, StaleInternalColumn):
        return _err("stale_internal_column", 409, column=column_json(e.current))
    if isinstance(e, KeyError):
        raise NotFound() from None
    code = str(e)
    if code == "view_missing":
        return _err(code, 404)
    if code in ("too_many_columns",):
        return _err(code, 409)
    return _err(code, 400)


def _added(store, ctx: ProjectCtx, view: dict, definitions: list[dict], version: int,
           columns: list | None) -> JSONResponse:
    if columns is not None and not view_columns_ok(columns):
        return _err("bad_request", 400, detail="columns must be a list of fields with a key")
    if view["visibility"] != "shared":
        return _err("view_not_shared", 400)
    try:
        created, skipped, updated = store.add_internal_columns(
            ctx.pid, definitions, view_id=view["id"], expected_version=version,
            draft_columns=columns, by=_by(ctx), by_name=ctx.user.name)
    except (ic.InvalidColumn, DuplicateName, StaleView, KeyError, ValueError) as e:
        return _write_errors(e, ctx)
    forget_internal_stamp(ctx.pid)
    return json_response({"created": [column_json(c) for c in created], "skipped": skipped,
                          "view": _view_json(updated, ctx, _cctx(ctx, updated))}, 201)


def _converted_from(store, pid: str, columns: list[dict]) -> dict[str, list[dict]]:
    """{Person column id: [{columnId, viewName}]} of the converted Person columns among
    `columns` (one audit read, only when a Person column is listed; view names only)."""
    if not any(c.get("type") == "person" for c in columns):
        return {}
    converted = store.internal_columns_converted(pid)
    wanted = {c["id"] for c in columns} & set(converted)
    if not wanted:
        return {}
    views = _views_by_id(store, pid)
    return {cid: [{"columnId": s["column"],
                   "viewName": (views.get(s["view"]) or {}).get("name") if s["view"] else None}
                  for s in converted[cid]] for cid in wanted}


def _with_converted(out: dict, converted: dict[str, list[dict]]) -> dict:
    if out["id"] in converted:
        out["convertedFrom"] = converted[out["id"]]
    return out


def _refused(e: pconv.ConversionRefused) -> JSONResponse:
    status = 409 if e.code == "same_name_column_left_out" else 400
    return _err(e.code, status, **e.detail)


def _numbers(store, pid: str, ids) -> dict[str, str]:
    rfis = store.get_rfis(pid, list(ids))
    return {i: ((r.data or {}).get("customIdentifier") or "") for i, r in rfis.items()}


def _conversion_json(store, pid: str, sources: list[dict], views: dict[str, dict],
                     plan: dict, numbers: dict, values_hash: str | None) -> dict:
    """The preview / result body: names, counts and the RFIs that get no value, by RFI
    number and view name (no person, column or RFI id outside `internalPeople` keys)."""
    per_source: dict[str, int] = {}
    for row in plan["items"].values():
        for t in row["texts"]:
            per_source[t["columnId"]] = per_source.get(t["columnId"], 0) + 1
    rows = []
    for item_id, row in plan["items"].items():
        if row["result"] in ("matched", "empty"):
            continue
        out = {"rfiNumber": numbers.get(item_id) or "",
               "texts": [{"viewName": t["viewName"], "text": t["text"]} for t in row["texts"]
                         if t["text"]],
               "result": row["result"]}
        if row.get("failedParts"):
            out["failedParts"] = row["failedParts"]
        rows.append(out)
    rows.sort(key=lambda r: r["rfiNumber"])
    ids = {i for row in plan["items"].values() for i in row.get("ids") or ()}
    body = {"name": pconv.target_name(sources),
            "sources": [{"viewName": pconv.view_name(c, views),
                         "values": per_source.get(c["id"], 0)} for c in sources],
            "counts": plan["counts"], "rows": rows[:pconv.ROWS_MAX],
            "rowsMore": max(0, len(rows) - pconv.ROWS_MAX),
            "unmatchedTexts": plan["unmatchedTexts"],
            "internalPeople": people_map(store, pid, sorted(ids), column="convert")}
    if values_hash is not None:
        body["valuesHash"] = values_hash
    return body


def _layouts_setting(store, pid: str) -> list[str]:
    return [lay.id for lay in LL.project_layouts(store.get_config(pid, LL.CONFIG_KEY))]


def _layouts_json(store, pid: str, kind: str = "rfi") -> dict:
    on = set(_layouts_setting(store, pid))
    return {"layouts": [{"id": lay.id, "name": lay.name, "description": lay.description,
                         "enabled": lay.id in on} for lay in LL.layouts_of_kind(kind)]}


def _review_days_json(store, pid: str, kind: str) -> dict:
    saved = store.get_config(pid, LL.REVIEW_DAYS_KEY)
    return {"reviewDays": {lay.id: LL.review_days(saved, lay.id)
                           for lay in LL.layouts_of_kind(kind)
                           if lay.review_days_default is not None}}


def _kind_detail(detail: dict, kind: str) -> dict:
    """An audit detail with `itemKind` only when it is not RFI (the RFI detail as before)."""
    return detail if kind == "rfi" else {**detail, "itemKind": kind}


# ====================================================================== routes

def add_internal_routes(app: FastAPI) -> None:
    app.add_exception_handler(BodyTooLarge, lambda request, e: JSONResponse(
        {"error": "too_large"}, status_code=413))
    app.add_exception_handler(CellTargetRefused, lambda request, e: JSONResponse(
        {"error": e.code}, status_code=e.status))

    def store_of(request: Request):
        return request.app.state.store

    base = "/api/projects/{pid}"

    # ------------------------------------------------------------ columns

    @app.get(f"{base}/internal-columns")
    def list_columns(request: Request, all_: bool = Query(False, alias="all"),
                     kind: str | None = None,
                     ctx: ProjectCtx = Depends(project_access("view"))):
        """`?kind=` (default rfi; unknown 400, not switched on 404): that kind's columns."""
        kind = check_kind(kind, ctx.project)
        store = store_of(request)
        if not all_:
            cols = _readable(store, ctx, kind)
            converted = _converted_from(store, ctx.pid, cols)
            return json_response({"columns": [_with_converted(column_json(c), converted)
                                              for c in cols]})
        if not allowed(ctx.access, "edit_settings"):
            raise Forbidden()
        views = _views_by_id(store, ctx.pid, _kinds(ctx))
        counts = store.count_internal_values(ctx.pid)
        out = []
        cols = store.list_internal_columns(ctx.pid, include_archived=True, kind=kind)
        converted = _converted_from(store, ctx.pid, cols)
        for c in cols:
            view = _owning_view(c, views) if c["scope"] == "view" else None
            if view is not None and not _visible_to(view, ctx):
                continue  # another user's private view (cannot own columns; defensive)
            out.append({**_with_converted(column_json(c), converted),
                        "valueCount": counts.get(c["id"], 0),
                        "viewName": view["name"] if view is not None else None})
        return json_response({"columns": out})

    @app.post(f"{base}/internal-columns", status_code=201)
    def create_column(request: Request, body: CreateColumnBody,
                      ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        raw = body.model_dump(exclude={"addTo"}, exclude_none=True)
        view = None
        if raw.get("scope") == "view" and isinstance(raw.get("viewId"), str) and raw["viewId"]:
            view = _visible_view(store, ctx, raw["viewId"])
            # a view-scope column takes its view's kind unless it names one
            raw.setdefault("itemKind", _view_kind(view))
        try:
            definition = ic.check_new_column(raw)
        except ic.InvalidColumn as e:
            return _err(e.code, 400)
        except ValueError:
            return _err("invalid_type", 400)
        check_kind(definition["itemKind"], ctx.project)
        if definition["scope"] == "view":
            if view["visibility"] != "shared":
                return _err("view_not_shared", 400)
            if not _can_edit(view, ctx):
                raise Forbidden()
            if _view_kind(view) != definition["itemKind"]:
                return _err("column_not_in_view", 409)
        elif not allowed(ctx.access, "edit_settings"):
            raise Forbidden()
        add_to = None
        if body.addTo is not None:
            target = _view_target(store, ctx, body.addTo.viewId)
            if _view_kind(target) != definition["itemKind"]:
                return _err("column_not_in_view", 409)
            if body.addTo.columns is not None and not view_columns_ok(body.addTo.columns):
                return _err("bad_request", 400,
                            detail="columns must be a list of fields with a key")
            add_to = (target["id"], body.addTo.version, body.addTo.columns)
        try:
            column, updated = store.create_internal_column(
                ctx.pid, definition, by=_by(ctx), by_name=ctx.user.name, add_to_view=add_to)
        except (ic.InvalidColumn, DuplicateName, StaleView, KeyError, ValueError) as e:
            return _write_errors(e, ctx)
        forget_internal_stamp(ctx.pid)
        out: dict = {"column": column_json(column)}
        if updated is not None:
            out["view"] = _view_json(updated, ctx, _cctx(ctx, updated))
        return json_response(out, 201)

    @app.patch(f"{base}/internal-columns/{{col_id}}")
    def patch_column(request: Request, col_id: str, body: PatchColumnBody,
                     ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        column = _column(store, ctx.pid, col_id)
        _check_definition_rights(store, ctx, column)
        rule = body.autofill if "autofill" in body.model_fields_set else ic.UNSET
        try:
            out = store.update_internal_column(
                ctx.pid, col_id, expected_version=body.version, by=_by(ctx),
                by_name=ctx.user.name, name=body.name, options=body.options, type_=body.type,
                autofill=rule)
        except (ic.InvalidColumn, DuplicateName, StaleInternalColumn, KeyError,
                ValueError) as e:
            return _write_errors(e, ctx)
        forget_internal_stamp(ctx.pid)
        if out.get("autofill") and out.get("autofill") != column.get("autofill"):
            from backend import autofill
            # the sync store: the whole-column pass reads every candidate RFI at once, which
            # the request pool's statement timeout cancels on a big project
            autofill.start_background(request.app.state.sync_store, ctx.pid,
                                      col_id)  # fill at once, not next sync
        return json_response(column_json(out))

    def _archive(request: Request, col_id: str, body: VersionBody, ctx: ProjectCtx,
                 archived: bool):
        store = store_of(request)
        column = _column(store, ctx.pid, col_id)
        _check_definition_rights(store, ctx, column)
        try:
            out = store.set_internal_column_archived(
                ctx.pid, col_id, archived, expected_version=body.version, by=_by(ctx),
                by_name=ctx.user.name)
        except (DuplicateName, StaleInternalColumn, KeyError) as e:
            return _write_errors(e, ctx)
        except ValueError as e:  # restore: view_missing, view_not_shared, too_many_columns
            return _err(str(e), 409)
        forget_internal_stamp(ctx.pid)
        return json_response(column_json(out))

    @app.post(f"{base}/internal-columns/{{col_id}}/archive")
    def archive_column(request: Request, col_id: str, body: VersionBody,
                       ctx: ProjectCtx = Depends(project_access("view"))):
        return _archive(request, col_id, body, ctx, True)

    @app.post(f"{base}/internal-columns/{{col_id}}/restore")
    def restore_column(request: Request, col_id: str, body: VersionBody,
                       ctx: ProjectCtx = Depends(project_access("view"))):
        return _archive(request, col_id, body, ctx, False)

    @app.get(f"{base}/internal-columns/{{col_id}}/values")
    def column_values(request: Request, col_id: str,
                      ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        store = store_of(request)
        column = _column(store, ctx.pid, col_id)
        view = (_owning_view(column, _views_by_id(store, ctx.pid, _kinds(ctx)))
                if column["scope"] == "view" else None)
        cells = store.internal_column_values(ctx.pid, col_id)
        if ic.kind_of(column) == "submittal":
            cells = _with_revision_row(store, ctx.pid, cells)
        people = _people(store, ctx.pid, [(column, c["value"]) for c in cells])
        values = []
        if ic.kind_of(column) == "rfi":
            # a review round's cell (`rfi_rounds.row_key`) names its RFI "4487.1 (reopened)"
            keys = {}
            for c in cells:
                try:
                    keys[c["rfiId"]] = rfi_rounds.parse_row_key(c["rfiId"])
                except ValueError:
                    keys[c["rfiId"]] = (c["rfiId"], 1)
            rfis = store.get_rfis(ctx.pid, sorted({b for b, _ in keys.values()}))
            for cell in cells:
                bare, n = keys[cell["rfiId"]]
                rfi = rfis.get(bare)
                data = rfi.data if rfi is not None else {}
                number = data.get("customIdentifier") or ""
                values.append({"rfiNumber": rfi_rounds.round_label(number, n) if n > 1
                               else number,
                               "title": data.get("title") or "",
                               "viewName": view["name"] if view is not None else None,
                               "value": cell["value"],
                               "display": ic.display_value(column, cell["value"], people,
                                                           with_status=True),
                               "updatedAt": cell["updatedAt"],
                               "updatedBy": who(cell.get("updatedByName"))})
        else:  # another kind: its own number and title (`itemNumber`), one read
            heads = store.submittal_heads(ctx.pid, [c["rfiId"] for c in cells])
            for cell in cells:
                number, title = heads.get(cell["rfiId"], (None, None))
                values.append({"itemNumber": _row_label(number, cell["rfiId"]),
                               "title": title or "",
                               "viewName": view["name"] if view is not None else None,
                               "value": cell["value"],
                               "display": ic.display_value(column, cell["value"], people,
                                                           with_status=True),
                               "updatedAt": cell["updatedAt"],
                               "updatedBy": who(cell.get("updatedByName"))})
        store.add_audit(ctx.pid, ctx.user.upn, "internal_values_read",
                        {"column": col_id, "columnName": column["name"],
                         "count": len(values)})
        return json_response({"column": column_json(column), "values": values,
                              "internalPeople": people})

    @app.get(f"{base}/internal-columns/{{col_id}}/converted-texts")
    def converted_texts(request: Request, col_id: str,
                        view: str | None = Query(None, max_length=64),
                        ctx: ProjectCtx = Depends(project_access("export"))):
        """The old Text values of a converted Person column for the RFIs it has no team for
        (the INC 3 log's "Engr" until a PM assigns one): `{texts: {rfi id: [{viewName, text,
        thisView}]}}`, the source of `view` (and a project-scope source) first. RFI ids are
        keys only; no person, column or email is answered."""
        if not view:
            return _err("view_required", 400)
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        column = _column(store, ctx.pid, col_id)
        sources = (store.internal_columns_converted(ctx.pid).get(col_id)
                   if column.get("type") == "person" else None)
        if not sources:
            return _err("not_converted_column", 400)
        assigned = {c["rfiId"] for c in store.internal_column_values(ctx.pid, col_id)
                    if ic.stored_person_ids(c.get("value"))}
        views = _views_by_id(store, ctx.pid)
        ordered = sorted(sources, key=lambda s: 0 if (not s["view"] or s["view"] == saved["id"])
                         else 1)
        texts: dict[str, list[dict]] = {}
        for s in ordered:
            this_view = not s["view"] or s["view"] == saved["id"]
            name = (views.get(s["view"]) or {}).get("name") if s["view"] else None
            for cell in store.internal_column_values(ctx.pid, s["column"]):
                text = cell.get("value")
                if cell["rfiId"] in assigned or not isinstance(text, str) or not text.strip():
                    continue
                texts.setdefault(cell["rfiId"], []).append(
                    {"viewName": name, "text": text.strip(), "thisView": this_view})
        return json_response({"texts": texts})

    # ------------------------------------------------------------ tally strip

    @app.get(f"{base}/views/{{view}}/column-tally")
    def column_tally(request: Request, view: str,
                     person: str | None = Query(None, max_length=64),
                     status: str | None = Query(None, max_length=64),
                     ctx: ProjectCtx = Depends(project_access("view"))):
        """The "Engr" tally strip over the view's "With NYA now" group (the RFIs the table
        lists there: included + needs review): per person of the Person column `person`
        (awaiting / overdue / answered-waiting / lead) and per option of the Choice column
        `status`. 400 `column_required` (neither given), `not_person_column` /
        `not_choice_column` (archived, not listable on the view, or another type),
        `not_rfi_view`; 202 `{preparing: true}` while the group is still being built. RFI
        ids only as filter lists; never a person id or an option id (entries carry
        response-local keys). Not cached; not a view input."""
        if not person and not status:
            return _err("column_required", 400)
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        if _view_kind(saved) != "rfi":
            return _err("not_rfi_view", 400)
        live = {c["id"]: c for c in store.list_internal_columns(ctx.pid, kind="rfi")}

        def pick(col_id: str | None, type_: str, code: str):
            if not col_id:
                return None, None
            c = live.get(col_id)
            if c is None or c.get("type") != type_ or not ic.may_list(c, saved):
                return None, _err(code, 400)
            return c, None

        pcol, bad = pick(person, "person", "not_person_column")
        if bad is not None:
            return bad
        scol, bad = pick(status, "choice", "not_choice_column")
        if bad is not None:
            return bad
        got = ctx.runtime.views.group_items(saved, ctx.user)
        if got is None:
            return json_response({"preparing": True}, 202)
        ids = [people_tally.row_id(i) for i in got.items]  # review rounds: row keys
        cols = [c["id"] for c in (pcol, scol) if c is not None]
        read = (store.get_internal_values(ctx.pid, cols, saved["id"], saved.get("created_at"),
                                          ids if len(ids) <= RFI_IDS_MAX else None)
                if ids else {})
        wanted = set(ids)

        def values_of(col: dict) -> dict[str, Any]:
            got_col = read.get(col["id"])
            if got_col is None:
                return {}
            return {rid: orjson.loads(text) for rid, (text, _) in got_col.cells.items()
                    if rid in wanted and text != "null"}

        today = ctx.runtime.views.now().astimezone(PT).date()
        warnings = list(got.warnings)
        if not got.ball.user_id:
            warnings.append(TALLY_NO_ACCOUNT)
        out: dict[str, Any] = {"groupTotal": len(ids), "today": today.isoformat(),
                               "built": got.built,
                               # which due date "overdue" counts against (project setting)
                               "overdueBy": got.ball.overdue_by}
        if pcol is not None:
            values = values_of(pcol)
            team_ids = [i for v in values.values() for i in ic.stored_person_ids(v)]
            people = people_map(store, ctx.pid, team_ids, column=pcol["id"])
            part = people_tally.counts(got.items, values, people, today=today, ball=got.ball)
            if "unknown" in part:
                warnings.append(TALLY_UNKNOWN_PERSON)
            out["person"] = {"column": {"name": pcol["name"]}, **part}
        if scol is not None:
            part = people_tally.choice_counts(got.items, values_of(scol), scol)
            if "unknown" in part:
                warnings.append(TALLY_UNKNOWN_OPTION)
            out["status"] = {"column": {"name": scol["name"]}, **part}
        out["warnings"] = warnings
        return json_response(out)

    # ------------------------------------------------------------ values

    @app.get(f"{base}/views/{{view}}/internal-values")
    def detail_values(request: Request, view: str, rfi_id: str = Query(alias="rfiId",
                                                                         max_length=96),
                      ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        _check_cell_target(store, ctx, saved, None, rfi_id)  # as put_value
        columns = _listable_on(store, ctx.pid, saved)
        cells = (store.get_internal_cell(ctx.pid, [c["id"] for c in columns], rfi_id)
                 if columns else {})
        fields = []
        for c in columns:
            cell = _cell_json(cells.get(c["id"]) or {})
            fields.append({"key": c["key"], "name": c["name"], "type": c["type"],
                           "options": c["options"], **cell})
        if _view_kind(saved) == "rfi" and any(c.get("autofill") for c in columns):
            _detail_suggestions(store, ctx.pid, rfi_id, fields)
        people = _people(store, ctx.pid, [(c, f["value"]) for c, f in zip(columns, fields)])
        return json_response({"fields": fields, "internalPeople": people})

    def _detail_suggestions(store, pid: str, row_id: str, fields: list[dict]) -> None:
        """`suggest` on the fields whose person-written cell lacks values its auto-fill rule
        finds (`autofill.suggestions`, as the table's `_suggest`). A failure leaves the
        fields without suggestions (logged): the panel still loads."""
        from backend import autofill

        row = {"id": row_id, "rfiId": row_id.split("~", 1)[0],
               **{f["key"]: f.get("value") for f in fields}}
        try:
            autofill.suggestions(
                store, pid, [row], [f["key"] for f in fields],
                lambda ids: {i: (v, r) for i, (v, r, _) in
                             store.rfi_rows_versioned(pid, list(ids)).items()})
        except Exception:  # noqa: BLE001 - suggestions are extra; the values still answer
            logger.exception("detail values %s: auto-fill suggestions not computed", pid)
            return
        for f in fields:
            got = (row.get("_suggest") or {}).get(f["key"])
            if got:
                f["suggest"] = got

    @app.put(f"{base}/views/{{view}}/internal-values", dependencies=[Depends(_capped)])
    def put_value(request: Request, view: str, body: ValueBody,
                  ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        store = store_of(request)
        session = _session_of(body.session)
        saved = _visible_view(store, ctx, view)
        column, number = _check_cell_target(store, ctx, saved, body.columnId, body.rfiId)
        value = body.value
        try:
            normalized = ic.validate_value(column, value)
        except ic.InvalidValue as e:
            stored = store.get_internal_cell(ctx.pid, [column["id"]], body.rfiId)
            kept = (stored.get(column["id"]) or {}).get("value")
            if kept is None or not ic.same_value(value, kept):  # a retired choice kept
                return _err(e.code, 400)
        else:
            if column.get("type") == "files" and normalized:
                stored = store.get_internal_cell(ctx.pid, [column["id"]], body.rfiId)
                value = _files_of_rfi(store, ctx.pid, column, body.rfiId, normalized,
                                      (stored.get(column["id"]) or {}).get("value"))
                if value is None:
                    return _err("unknown_file", 400)
        audit = _audit_target(saved, column, _view_kind(saved), body.rfiId, number)
        # Person: adding someone inactive / left NYA needs manage_members AND the flag (the
        # store judges only the people added to the stored team, under the people locks)
        allow_inactive = body.allowInactive and allowed(ctx.access, "manage_members")
        try:
            cell = store.set_internal_value(
                ctx.pid, column_id=column["id"], rfi_id=body.rfiId, value=value,
                expected_version=body.expectedVersion, by=_by(ctx), by_name=ctx.user.name,
                audit=audit, lease_id=body.lease, session_id=session,
                ignore_locks=not live_on(request), allow_inactive=allow_inactive)
        except CellLocked as e:  # someone else edits this cell: nothing written
            return json_response(cl.locked_json(e.current, viewer_session=session,
                                                viewer_key=_by(ctx)), 423)
        except InternalValueConflict as e:
            current = _cell_json(e.current)
            return _err("conflict", 409, **current,
                        internalPeople=_people(store, ctx.pid, [(column, current["value"])]))
        except UnknownPerson:
            return _err("unknown_person", 400)
        except PersonNotAssignable as e:
            return _person_refused(e, manage=allowed(ctx.access, "manage_members"))
        except ic.InvalidValue as e:
            return _err(e.code, 400)
        except KeyError:
            raise NotFound() from None
        except ValueError as e:
            if str(e) == "archived":
                return _err("column_archived", 409)
            raise
        forget_internal_stamp(ctx.pid)
        out = _cell_json(cell)
        return json_response({**out, "internalPeople": _people(store, ctx.pid,
                                                                [(column, out["value"])])})

    @app.post(f"{base}/views/{{view}}/internal-values/dismiss")
    def dismiss_suggestions(request: Request, view: str, body: DismissBody,
                            ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        """Auto-fill suggestions a person dismissed on one cell (references as found, files by
        ref): they never come back on that cell. Not a value write: no version, no event."""
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        column, _ = _check_cell_target(store, ctx, saved, body.columnId, body.rfiId)
        if not column.get("autofill"):
            return _err("no_autofill_rule", 400)
        try:
            n = store.dismiss_autofill(ctx.pid, column_id=column["id"], item_id=body.rfiId,
                                       values=body.values, by=_by(ctx))
        except ValueError as e:
            return _err(str(e), 400)
        return json_response({"dismissed": n})

    # ------------------------------------------------------------ carry-forward

    def _carry_target(request: Request, ctx: ProjectCtx, view: str, item_id: str, *,
                      shown_only: bool):
        """(store, view, item number, columns) of a carry-forward on a submittal view's
        revision row, or an RFI view's later review round row (`rfi_rounds`: round 2 on; round
        1 / a bare id -> 409 `no_previous_round`); another kind -> 404, an unlisted row -> 409
        `not_in_view`. `shown_only`: the columns the view shows (a copy never fills a hidden
        cell)."""
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        if _view_kind(saved) not in ("submittal", "rfi"):
            raise NotFound()
        if _view_kind(saved) == "rfi":
            try:
                _, n = rfi_rounds.parse_row_key(item_id)
            except ValueError:
                raise CellTargetRefused("not_in_view", 409) from None
            if n < 2:
                raise CellTargetRefused("no_previous_round", 409)
        _, number = _check_cell_target(store, ctx, saved, None, item_id)
        return store, saved, number, _listable_on(store, ctx.pid, saved,
                                                  shown_only=shown_only)

    @app.post(f"{base}/views/{{view}}/internal-values/carry-forward",
              dependencies=[Depends(_capped)])
    def carry_forward(request: Request, view: str, body: CarryBody,
                      ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        """Copy the previous listed revision row's NYA values into this row's empty cells.
        -> `{copied: [{column, version}], skippedFilled, skippedLocked, fromRevision}` (and
        `skippedInvalid` when a value no longer fits its column). Numbers only: the words are
        the UI's."""
        session = _session_of(body.session)
        store, saved, number, columns = _carry_target(request, ctx, view, body.itemId,
                                                      shown_only=True)
        source = _carry_source(store, ctx, saved, body.itemId)
        kind = _view_kind(saved)
        _, from_rev = (rfi_rounds.parse_row_key(source) if kind == "rfi"
                       else submittal_revisions.parse_row_key(source))
        ids = [c["id"] for c in columns]
        src = store.get_internal_cell(ctx.pid, ids, source) if ids else {}
        dst = store.get_internal_cell(ctx.pid, ids, body.itemId) if ids else {}
        copied: list[dict] = []
        filled = locked = invalid = 0
        for column in columns:
            value = (src.get(column["id"]) or {}).get("value")
            if _empty_value(value):
                continue
            target = dst.get(column["id"]) or {}
            if not _empty_value(target.get("value")):
                filled += 1
                continue
            try:  # as the PUT route: a value that no longer fits (a retired choice) is skipped
                normalized = ic.validate_value(column, value)
            except ic.InvalidValue:
                invalid += 1
                continue
            if column.get("type") == "files":  # every file is added: the RFI must list it
                value = _files_of_rfi(store, ctx.pid, column, body.itemId, normalized, None)
                if value is None:
                    invalid += 1
                    continue
            audit = {**_audit_target(saved, column, kind, body.itemId, number),
                     "copiedFrom": source}
            try:
                # strict: a cell someone filled meanwhile, even with the same value, is a
                # conflict, so Undo only ever clears what this copy wrote
                cell = store.set_internal_value(
                    ctx.pid, column_id=column["id"], rfi_id=body.itemId, value=value,
                    expected_version=target.get("version"), by=_by(ctx),
                    by_name=ctx.user.name, audit=audit, session_id=session,
                    ignore_locks=not live_on(request), strict=True)
            except InternalValueConflict:  # written meanwhile: never overwritten
                filled += 1
                continue
            except CellLocked:  # someone edits it (locked before or during the copy)
                locked += 1
                continue
            except (ic.InvalidValue, UnknownPerson, PersonNotAssignable, KeyError,
                    ValueError):  # the value no longer fits the column (or it went away)
                invalid += 1
                continue
            copied.append({"column": column["id"], "version": cell.get("version")})
        if copied:
            forget_internal_stamp(ctx.pid)
        out = {"copied": copied, "skippedFilled": filled, "skippedLocked": locked,
               ("fromRound" if kind == "rfi" else "fromRevision"): from_rev}
        if invalid:
            out["skippedInvalid"] = invalid
        return json_response(out)

    @app.post(f"{base}/views/{{view}}/internal-values/carry-forward/undo",
              dependencies=[Depends(_capped)])
    def undo_carry_forward(request: Request, view: str, body: UndoCarryBody,
                           ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        """Clear the cells a carry-forward copied, each only at the version it wrote (a cell
        changed since is kept and counted). -> `{cleared: [{column, version}],
        skippedChanged, skippedLocked}`."""
        session = _session_of(body.session)
        store, saved, number, columns = _carry_target(request, ctx, view, body.itemId,
                                                      shown_only=False)
        by_id = {c["id"]: c for c in columns}
        cleared: list[dict] = []
        changed = locked = 0
        for want in body.cells:
            column = by_id.get(want.column)
            if column is None:  # no longer listed on the view: left alone
                changed += 1
                continue
            audit = {**_audit_target(saved, column, _view_kind(saved), body.itemId, number),
                     "undoCarryForward": True}
            try:
                cell = store.set_internal_value(
                    ctx.pid, column_id=column["id"], rfi_id=body.itemId, value=None,
                    expected_version=want.version, by=_by(ctx), by_name=ctx.user.name,
                    audit=audit, session_id=session, ignore_locks=not live_on(request))
            except InternalValueConflict:
                changed += 1
                continue
            except CellLocked:
                locked += 1
                continue
            except (KeyError, ValueError):
                changed += 1
                continue
            cleared.append({"column": column["id"], "version": cell.get("version")})
        if cleared:
            forget_internal_stamp(ctx.pid)
        return json_response({"cleared": cleared, "skippedChanged": changed,
                              "skippedLocked": locked})

    # ------------------------------------------------------------ Text -> Person

    @app.post(f"{base}/internal-columns/convert-to-person", dependencies=[Depends(_capped)])
    def convert_to_person(request: Request, body: ConvertBody,
                          ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """Preview (`confirm` false: writes and audits nothing) or convert (`confirm` with
        the preview's `valuesHash`). Inactive matches are assignments of inactive people,
        so `manage_members` too."""
        if not allowed(ctx.access, "manage_members"):
            raise Forbidden()
        store = store_of(request)
        people = store.list_directory(ctx.pid)
        if not people:
            return _err("no_people", 400)
        views = _views_by_id(store, ctx.pid)
        try:
            sources = pconv.check_sources(
                store.list_internal_columns(ctx.pid, include_archived=True),
                body.columnIds, views)
        except pconv.ConversionRefused as e:
            return _refused(e)
        except KeyError:
            raise NotFound() from None
        for c in sources:
            if c["version"] != body.versions.get(c["id"]):
                return _err("stale_internal_column", 409, column=column_json(c),
                            viewName=pconv.view_name(c, views))
        if not body.confirm:
            values = [{"columnId": c["id"], "itemId": v["rfiId"], "value": v["value"],
                       "version": v["version"]}
                      for c in sources for v in store.internal_column_values(ctx.pid, c["id"])]
            if len(values) > pconv.MAX_VALUES:
                return _err("too_many_values", 413)
            plan = pconv.plan_person_conversion(sources, values, people, views)
            return json_response(_conversion_json(
                store, ctx.pid, sources, views, plan, _numbers(store, ctx.pid, plan["items"]),
                pconv.values_hash(values)))
        if not body.valuesHash:
            return _err("bad_request", 400, detail="valuesHash is required to convert")
        try:
            result = store.convert_internal_columns_to_person(
                ctx.pid, body.columnIds, expected_versions=body.versions,
                expected_values_hash=body.valuesHash, by=_by(ctx), by_name=ctx.user.name)
        except StaleInternalColumn as e:
            return _err("stale_internal_column", 409, column=column_json(e.current),
                        viewName=pconv.view_name(e.current, views))
        except pconv.ConversionRefused as e:
            return _refused(e)
        except pconv.StalePreview:
            return _err("stale_preview", 409)
        except pconv.TooManyValues:
            return _err("too_many_values", 413)
        except DuplicateName:  # a same-name column the checks did not see: never a 500
            try:
                pconv.check_sources(store.list_internal_columns(ctx.pid, include_archived=True),
                                    body.columnIds, _views_by_id(store, ctx.pid))
            except pconv.ConversionRefused as e:
                return _refused(e)
            except KeyError:
                pass
            return _err("same_name_column_left_out", 409, columns=[])
        except KeyError:
            raise NotFound() from None
        forget_internal_stamp(ctx.pid)
        views = _views_by_id(store, ctx.pid)
        sources = result["sources"]
        out = _conversion_json(store, ctx.pid, sources, views, result["plan"],
                               {k: v or "" for k, v in result["numbers"].items()}, None)
        column = column_json(result["column"])
        column["convertedFrom"] = [{"columnId": c["id"],
                                    "viewName": pconv.view_name(c, views)} for c in sources]
        logger.info("internal columns: %d Text column(s) converted to one Person column,"
                    " %d values written", len(sources), result["plan"]["counts"]["matched"])
        return json_response({**out, "column": column}, 201)

    # ------------------------------------------------------------ copy / preset

    @app.post(f"{base}/views/{{view}}/internal-columns/copy", status_code=201)
    def copy_columns(request: Request, view: str, body: CopyBody,
                     ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        target = _view_target(store, ctx, view)
        readable = {c["id"]: c for c in _readable(store, ctx, _view_kind(target))}
        sources = []
        for sid in body.sourceIds:
            src = readable.get(sid)
            if src is None:
                raise NotFound()
            sources.append(src)
        definitions = [{"name": s["name"], "type": s["type"], "options": s["options"],
                        "origin": {"copiedFrom": {"column": s["id"], "view": s["viewId"]}}}
                       for s in sources]
        return _added(store, ctx, target, definitions, body.version, body.columns)

    @app.post(f"{base}/views/{{view}}/internal-columns/preset", status_code=201)
    def preset_columns(request: Request, view: str, body: PresetBody,
                       ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        target = _view_target(store, ctx, view)
        known = LL.LAYOUTS.get(body.layout)
        if known is not None and known.item_kind != _view_kind(target):
            return _err("layout_other_kind", 400)
        layout = next((lay for lay in LL.project_layouts(store.get_config(ctx.pid,
                                                                          LL.CONFIG_KEY))
                       if lay.id == body.layout), None)
        if layout is None:
            return _err("layout_not_enabled", 400)
        covered = LL.alias_covered(layout, _alias_candidates(store, ctx.pid, target))
        definitions = [{**c, "origin": {"preset": layout.id}}
                       for c in LL.preset_columns(layout) if c["name"] not in covered]
        return _added(store, ctx, target, definitions, body.version, body.columns)

    # ------------------------------------------------------------ log layouts

    @app.get(f"{base}/log-layouts")
    def get_layouts(request: Request, kind: str | None = None,
                    ctx: ProjectCtx = Depends(project_access("view"))):
        kind = check_kind(kind, ctx.project)
        return json_response(_layouts_json(store_of(request), ctx.pid, kind))

    @app.put(f"{base}/log-layouts")
    def put_layouts(request: Request, body: LayoutsBody, kind: str | None = None,
                    ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        kind = check_kind(kind, ctx.project)
        store = store_of(request)
        if any(lid not in LL.LAYOUTS or LL.LAYOUTS[lid].item_kind != kind
               for lid in body.layouts):
            return _err("unknown_layout", 400)
        before = _layouts_setting(store, ctx.pid)
        # only this kind's ids change; the stored value stays a plain list of ids
        after = LL.replace_kind_ids(before, kind, body.layouts)
        if store.get_config(ctx.pid, LL.CONFIG_KEY) != after:
            store.set_config(ctx.pid, LL.CONFIG_KEY, after)
            store.add_audit(ctx.pid, ctx.user.upn, "log_layouts_set",
                            _kind_detail({"before": before, "after": after}, kind))
        return json_response(_layouts_json(store, ctx.pid, kind))

    @app.get(f"{base}/log-review-days")
    def get_review_days(request: Request, kind: str | None = None,
                        ctx: ProjectCtx = Depends(project_access("view"))):
        kind = check_kind(kind, ctx.project)
        return json_response(_review_days_json(store_of(request), ctx.pid, kind))

    @app.put(f"{base}/log-review-days")
    def put_review_days(request: Request, kind: str | None = None,
                        body: dict[str, Any] = Body(...),
                        ctx: ProjectCtx = Depends(project_access("edit_settings"))):
        """`{layout id: days}` (1..90) for the kind's layouts with a "Due (+N days)" column;
        other layouts' saved days are kept."""
        kind = check_kind(kind, ctx.project)
        store = store_of(request)
        ours = {lay.id for lay in LL.layouts_of_kind(kind)
                if lay.review_days_default is not None}
        if not body or any(lid not in ours for lid in body):
            return _err("unknown_layout", 400)
        if not all(LL.valid_review_days(v) for v in body.values()):
            return _err("bad_review_days", 422)
        saved = store.get_config(ctx.pid, LL.REVIEW_DAYS_KEY)
        stored = dict(saved) if isinstance(saved, dict) else {}
        before = _review_days_json(store, ctx.pid, kind)["reviewDays"]
        if {**stored, **body} != saved:
            store.set_config(ctx.pid, LL.REVIEW_DAYS_KEY, {**stored, **body})
            after = _review_days_json(store, ctx.pid, kind)["reviewDays"]
            store.add_audit(ctx.pid, ctx.user.upn, "log_review_days_set",
                            _kind_detail({"before": before, "after": after}, kind))
        return json_response(_review_days_json(store, ctx.pid, kind))

    @app.get(f"{base}/views/{{view}}/log-layouts")
    def view_layouts(request: Request, view: str,
                     ctx: ProjectCtx = Depends(project_access("view"))):
        store = store_of(request)
        saved = _visible_view(store, ctx, view)
        kind = _view_kind(saved)
        layouts = LL.view_layouts(store.get_config(ctx.pid, LL.CONFIG_KEY), kind)
        if not layouts:
            return json_response({"layouts": []})
        listed = [{"key": c["key"], "name": c["name"], "type": c["type"]}
                  for c in _listable_on(store, ctx.pid, saved)]
        days = (store.get_config(ctx.pid, LL.REVIEW_DAYS_KEY)
                if any(lay.review_days_default is not None for lay in layouts) else None)
        live = store.list_internal_columns(ctx.pid, kind=kind)  # the view's kind only
        business = None
        if kind == "submittal":
            from backend import review_time
            business = review_time.read(store, ctx.pid, kind).days
        out = []
        for lay in layouts:
            match = LL.match_log_columns(lay, listed)
            covered = LL.alias_covered(lay, _alias_candidates(store, ctx.pid, saved))
            preset = [{**c, "onView": c["name"] in covered
                       or ic.name_conflict(c["name"], "view", saved["id"], live,
                                           kind=kind) is not None}
                      for c in LL.preset_columns(lay)]
            out.append({"id": lay.id, "name": lay.name, "description": lay.description,
                        "headers": list(lay.headers),
                        "team": [h for h in lay.headers if h in lay.team],
                        "overridable": [h for h in lay.headers if h in lay.overridable],
                        "columnWins": [h for h in lay.headers if h in lay.column_wins],
                        "mapping": match["mapping"], "notInLayout": match["notInLayout"],
                        "presetColumns": preset,
                        # only a layout with a "Due (+N days)" column (the RFI answer as before)
                        **({"reviewDays": LL.review_days(days, lay.id)}
                           if lay.review_days_default is not None else {}),
                        # a submittal layout: the project's NYA review time (business days)
                        **({"reviewBusinessDays": business} if business is not None else {})})
        return json_response({"layouts": out})
