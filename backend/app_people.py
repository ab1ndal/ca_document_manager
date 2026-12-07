"""People routes (docs/superpowers/plans/2026-12-05-people-directory.md, Task 4).

Project routes (`/api/projects/{pid}/people...`, `project_access`): the project's directory
(NYA staff assigned from the firm list, outside people, companies), the candidates a PM picks
staff from, assignment, edits and "Mark inactive" / "Make active again". Firm routes
(`/api/firm/people...`, firm Admins only): the NYA list, the Entra refresh, the users-file
import, the review queue, statuses, names / initials and the "Same person / New person" link
decision. Ids in paths are opaque; no route returns an Entra object id, and a viewer without
`manage_members` gets only `{id, kind, name, initials, company, status}` per person (R2.7 S1).
The left-company check is `require_user`'s / `project_access`'s (`backend.api_deps`). None of
these writes is a view input: `runtime._NO_PREWARM` skips the project ones, and the firm routes
are outside the project prefix `PrewarmOnWrite` watches.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import Literal

import anyio.to_thread
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend import people_directory as pd
from backend.access import allowed
from backend.api_deps import ProjectCtx, json_response, project_access, require_admin
from backend.auth import User
from backend.entra_people import CsvFormatError
from backend.errors import NotFound
from backend.store import (
    FIRM_REVIEW_BATCH_MAX,
    FirmGuard,
    FirmStatusRefused,
    InitialsTaken,
    PersonConflict,
    StalePerson,
    normalize_emails,
)

log = logging.getLogger(__name__)

NO_STORE = {"Cache-Control": "no-store"}
CANDIDATES_PER_GROUP = 50
CSV_MAX_BYTES = 5 * 1024 * 1024
CSV_TYPES = ("text/csv", "application/vnd.ms-excel")
# what a caller without `manage_members` sees of a person (R2.7 S1)
VIEWER_KEYS = ("id", "kind", "name", "initials", "company", "status")
_VIEWER_STATUS = {"firm_inactive": "inactive"}
MAX_ID = 64  # directory ids are 12 hex, firm ids short: anything longer is refused (422)
# a firm status change refused under the firm lock (`FirmStatusRefused`) -> HTTP status
_REFUSED_STATUS = {"left_company": 403, "cannot_mark_self": 400, "last_admin": 409}


# ====================================================================== request bodies

class AddPersonBody(BaseModel):
    kind: Literal["staff", "outside_person", "company"]
    # staff (assigned from the NYA list)
    firmPersonId: str = Field("", max_length=MAX_ID)
    role: Literal["pm", "staff"] = "staff"
    reactivate: bool = False
    # outside person / company
    name: str = Field("", max_length=pd.MAX_NAME)
    company: str | None = Field(None, max_length=pd.MAX_COMPANY)
    email: str | None = Field(None, max_length=320)
    confirmDuplicate: bool = False
    initials: str | None = Field(None, max_length=pd.COMPANY_MAX_INITIALS)


class PatchPersonBody(BaseModel):
    version: int | None = None
    name: str | None = Field(None, max_length=pd.MAX_NAME)
    company: str | None = Field(None, max_length=pd.MAX_COMPANY)
    email: str | None = Field(None, max_length=320)
    initials: str | None = Field(None, max_length=pd.COMPANY_MAX_INITIALS)


class VersionBody(BaseModel):
    version: int | None = None


class ReviewChange(BaseModel):
    id: str = Field(..., max_length=MAX_ID)
    state: Literal["new", "kept", "excluded"]
    version: int


class ReviewBody(BaseModel):
    changes: list[ReviewChange] = Field(..., min_length=1, max_length=FIRM_REVIEW_BATCH_MAX)


class FirmAddBody(BaseModel):
    email: str = Field(..., max_length=320)
    name: str = Field(..., max_length=pd.MAX_NAME)
    initials: str | None = Field(None, max_length=8)


class FirmPatchBody(BaseModel):
    version: int | None = None
    name: str | None = Field(None, max_length=pd.MAX_NAME)
    initials: str | None = Field(None, max_length=8)


class FirmStatusBody(BaseModel):
    version: int | None = None
    status: Literal["active", "inactive", "left"]


class FirmLinkBody(BaseModel):
    version: int | None = None
    decision: Literal["same", "new"]


# ====================================================================== answers

def _error(code: str, status: int = 409, **extra) -> JSONResponse:
    return JSONResponse({"error": code, **extra}, status_code=status)


def _person_ref(person: dict | None) -> dict | None:
    """The person a refusal names: label (name + initials) and status, never an id or email."""
    if not person:
        return None
    status = person.get("status") or person.get("firmStatus") or "active"
    return {"label": pd.person_label({"kind": person.get("kind") or "staff",
                                      "name": person.get("name"),
                                      "initials": person.get("initials")}),
            "status": status}


def conflict_response(e: PersonConflict) -> JSONResponse:
    """409 `{error: code, person?: {label, status}}`."""
    ref = _person_ref(e.person if isinstance(e.person, dict) else None)
    return _error(e.code, person=ref) if ref else _error(e.code)


def initials_response(e: InitialsTaken) -> JSONResponse:
    """409 `{error: initials_taken, holder, project?}` (a label and a project name only)."""
    extra = {"holder": e.holder}
    if e.project:
        extra["project"] = e.project
    return _error("initials_taken", **extra)


def _viewer_entry(p: dict) -> dict:
    out = {k: p.get(k) for k in VIEWER_KEYS}
    out["status"] = _VIEWER_STATUS.get(out["status"], out["status"])
    return out


def _shape(ctx: ProjectCtx, p: dict) -> dict:
    return p if allowed(ctx.access, "manage_members") else _viewer_entry(p)


# ====================================================================== who is the caller

def _caller_firm_ids(store, user: User) -> tuple[str | None, frozenset[str]]:
    """(`me`, emails): the firm person holding the caller's object id, else None and the
    caller's emails (R3.1: then only unlinked rows match by email)."""
    me = store.find_firm_person(oid=user.oid) if user.oid else None
    return (me["id"] if me else None), frozenset(normalize_emails(user.emails))


def _is_caller(store, user: User, firm: dict | None) -> bool:
    """Whether firm person `firm` (a `firm_view`) is the caller, by `member_access`'s matcher:
    the object id when a firm row holds it, else an email on a row without one (S8). A row
    blocked from email matches still counts here (the safe side: another Admin can mark it)."""
    if not firm:
        return False
    me, emails = _caller_firm_ids(store, user)
    if me is not None:
        return firm["id"] == me
    if firm.get("linked"):
        return False
    return bool({(firm.get("upn") or "").lower(), (firm.get("email") or "").lower()}
                & emails - {""})


def _last_admin(store, settings, target: dict) -> bool:
    """Marking `target` left / inactive would leave no env Admin who is not left (S8)."""
    admins = {a.lower() for a in settings.firm_admins}
    keys = {(target.get("upn") or "").lower(), (target.get("email") or "").lower()} - {""}
    if not keys & admins:
        return False
    left_emails: set[str] = set()
    for f in store.list_firm_people():
        if f["firmStatus"] == "left" or f["id"] == target["id"]:
            left_emails.update(e for e in ((f.get("upn") or "").lower(),
                                           (f.get("email") or "").lower()) if e)
    return not (admins - left_emails)


# ====================================================================== candidates

def _matches(q: str, f: dict) -> bool:
    if not q:
        return True
    name = pd.fold(f.get("name"))
    if q in name:
        return True
    if pd.fold(f.get("initials")).startswith(q):
        return True
    return any((e or "").lower().startswith(q) for e in (f.get("upn"), f.get("email")))


def candidates(store, pid: str, q: str) -> dict:
    """Firm people a PM can assign (`store.firm_candidates`: active at NYA, not left out, not
    active on the project; an inactive assignment comes back with `onProject: "inactive"`),
    matched by folded name, initials or email prefix; `kept` (reviewed) and `new` (not yet
    reviewed), at most 50 each. `email` = the UPN, else the email."""
    folded = pd.fold(q)
    groups: dict[str, list[dict]] = {"kept": [], "new": []}
    truncated = False
    for f in store.firm_candidates(pid):
        if not _matches(folded, f):
            continue
        group = groups["kept" if f["reviewState"] == "kept" else "new"]
        if len(group) >= CANDIDATES_PER_GROUP:
            truncated = True
            continue
        group.append({"firmPersonId": f["firmPersonId"], "name": f["name"],
                      "initials": f["initials"], "email": f["upn"] or f["email"],
                      "jobTitle": f["jobTitle"], "onProject": f["onProject"]})
    return {**groups, "truncated": truncated}


# ====================================================================== routes

def add_people_routes(app: FastAPI) -> None:
    _add_project_routes(app)
    _add_firm_routes(app)


def _add_project_routes(app: FastAPI) -> None:
    @app.get("/api/projects/{pid}/people")
    def list_people(request: Request, ctx: ProjectCtx = Depends(project_access("view"))):
        """Every person of the project, every status (pickers hide inactive ones themselves);
        the full shape only for `manage_members`."""
        people = request.app.state.store.list_directory(ctx.pid)
        manage = allowed(ctx.access, "manage_members")
        return json_response({"people": [_shape(ctx, p) for p in people],
                              "canSeeInactive": manage, "canManage": manage},
                             headers=NO_STORE)

    @app.get("/api/projects/{pid}/people/candidates")
    def people_candidates(request: Request, q: str = Query("", max_length=100),
                          ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return json_response(candidates(request.app.state.store, ctx.pid, q),
                             headers=NO_STORE)

    @app.post("/api/projects/{pid}/people", status_code=201)
    def add_person(request: Request, body: AddPersonBody,
                   ctx: ProjectCtx = Depends(project_access("manage_members"))):
        store = request.app.state.store
        with _writing():
            if body.kind == "staff":
                if not body.firmPersonId:
                    return _error("firm_person_required", 400)
                person = store.assign_firm_person(
                    ctx.pid, body.firmPersonId, body.role, by=ctx.user.upn,
                    initials=body.initials or None, reactivate=body.reactivate)
            else:
                person = store.add_directory_person(
                    ctx.pid, body.kind, name=body.name, company=body.company,
                    email=body.email, initials=body.initials or None, by=ctx.user.upn,
                    confirm_duplicate=body.confirmDuplicate)
        return person

    @app.patch("/api/projects/{pid}/people/{person_id}")
    def patch_person(request: Request, person_id: str, body: PatchPersonBody,
                     ctx: ProjectCtx = Depends(project_access("manage_members"))):
        """Outside person / company: name, company, email, initials. Staff: `initials` only
        (a project-only override, "" clears); their name and email live on the NYA list
        (400 `staff_fields_on_firm_list`)."""
        store = request.app.state.store
        person = store.directory_person(ctx.pid, person_id)
        if person is None:
            raise NotFound()
        version = body.version
        fields = {k: getattr(body, k) for k in ("name", "company", "email")
                  if getattr(body, k) is not None}
        with _writing():
            if fields:
                person = store.update_directory_person(ctx.pid, person_id,
                                                       expected_version=version,
                                                       by=ctx.user.upn, **fields)
                version = person["version"]
            if body.initials is not None:
                person = store.set_directory_initials(ctx.pid, person_id, body.initials,
                                                      expected_version=version,
                                                      by=ctx.user.upn)
        return person

    def _set_active(request: Request, ctx: ProjectCtx, person_id: str, version: int | None,
                    active: bool):
        store = request.app.state.store
        person = store.directory_person(ctx.pid, person_id)
        if person is None:
            raise NotFound()
        if (not active and person["kind"] == "staff" and not ctx.user.is_admin
                and _is_caller(store, ctx.user, store.firm_person(person["firmPersonId"])
                               if person.get("firmPersonId") else None)):
            return _error("cannot_mark_self", 400)
        with _writing():
            return store.set_directory_active(ctx.pid, person_id, active,
                                              expected_version=version, by=ctx.user.upn)

    @app.post("/api/projects/{pid}/people/{person_id}/inactive")
    def mark_inactive(request: Request, person_id: str, body: VersionBody,
                      ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return _set_active(request, ctx, person_id, body.version, False)

    @app.post("/api/projects/{pid}/people/{person_id}/active")
    def mark_active(request: Request, person_id: str, body: VersionBody,
                    ctx: ProjectCtx = Depends(project_access("manage_members"))):
        return _set_active(request, ctx, person_id, body.version, True)


def member_is_caller(store, user: User, pid: str, email: str) -> bool:
    """Whether the member the old `DELETE /members/{email}` names is the caller."""
    member = next((m for m in store.list_members(pid)
                   if m["email"] and m["email"].lower() == email.strip().lower()), None)
    if member is None or not member.get("personId"):
        return False
    person = store.directory_person(pid, member["personId"])
    fid = (person or {}).get("firmPersonId")
    return bool(fid) and _is_caller(store, user, store.firm_person(fid))


def _add_firm_routes(app: FastAPI) -> None:
    def _domains(request: Request) -> frozenset[str]:
        return frozenset(getattr(request.app.state.settings, "firm_email_domains", ()) or ())

    def _source(request: Request) -> str:
        return getattr(request.app.state.settings, "firm_directory_source", "off")

    @app.get("/api/firm/people")
    def firm_people(request: Request, user: User = Depends(require_admin)):
        store = request.app.state.store
        domains = _domains(request)
        return json_response({"people": store.list_firm_people(domains=domains),
                              "refresh": store.firm_refresh_state(),
                              "source": _source(request), "domainsSet": bool(domains),
                              "domains": sorted(domains)},
                             headers=NO_STORE)

    @app.get("/api/firm/people/refresh")
    def firm_refresh_state(request: Request, user: User = Depends(require_admin)):
        return json_response(request.app.state.store.firm_refresh_state(), headers=NO_STORE)

    @app.post("/api/firm/people/refresh", status_code=202)
    def firm_refresh_now(request: Request, user: User = Depends(require_admin)):
        """Start an Entra refresh on a daemon thread (202); the page polls the state."""
        st = request.app.state
        if _source(request) != "graph":
            return _error("graph_off")
        if st.store.firm_refresh_state().get("running"):
            return _error("refresh_running")
        refresher = st.firm_refresher

        def run() -> None:
            try:
                refresher.run(trigger="admin", by=user.upn)
            except Exception:  # noqa: BLE001 - recorded by the refresher; never a thread crash
                log.exception("firm refresh (admin) failed")

        threading.Thread(target=run, daemon=True, name="firm-refresh-admin").start()
        return {"started": True}

    @app.post("/api/firm/people/import-csv")
    async def firm_import_csv(request: Request, confirm: int = Query(0, ge=0, le=1),
                              user: User = Depends(require_admin)):
        """The Entra admin center's "Download users" file as the raw body (never multipart:
        nothing is spooled to disk), at most 5 MB. `confirm=0` previews (writes nothing),
        `confirm=1` applies under the refresh lease. The body is parsed in memory and dropped;
        never logged."""
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype not in CSV_TYPES:
            return _error("not_csv", 400)
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > CSV_MAX_BYTES:
                    return _error("too_large", 413)
            except ValueError:
                return _error("bad_request", 400)
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > CSV_MAX_BYTES:
                return _error("too_large", 413)
        refresher = request.app.state.firm_refresher
        try:
            result = await anyio.to_thread.run_sync(
                lambda: refresher.run_csv(bytes(data), by=user.upn, confirm=bool(confirm)))
        except CsvFormatError as e:
            if e.code == "too_large":
                return _error("too_large", 413)
            return _error(e.code, 400, columns=e.columns, found=e.found)
        finally:
            data.clear()
        if result.get("status") == "skipped":
            return _error("refresh_running")
        return json_response(result)

    @app.post("/api/firm/people/review")
    def firm_review(request: Request, body: ReviewBody, user: User = Depends(require_admin)):
        with _writing():
            people = request.app.state.store.set_firm_review(
                [c.model_dump() for c in body.changes], by=user.upn)
        return json_response({"people": people})

    @app.post("/api/firm/people", status_code=201)
    def firm_add(request: Request, body: FirmAddBody, user: User = Depends(require_admin)):
        with _writing():
            return request.app.state.store.add_firm_person_manual(
                email=body.email, name=body.name, initials=body.initials or None, by=user.upn)

    def _firm_or_404(store, person_id: str) -> dict:
        person = store.firm_person(person_id)
        if person is None:
            raise NotFound()
        return person

    @app.patch("/api/firm/people/{person_id}")
    def firm_patch(request: Request, person_id: str, body: FirmPatchBody,
                   user: User = Depends(require_admin)):
        store = request.app.state.store
        _firm_or_404(store, person_id)
        with _writing():
            return store.set_firm_person(person_id, expected_version=body.version,
                                         by=user.upn, name_override=body.name,
                                         initials=body.initials or None)

    @app.post("/api/firm/people/{person_id}/status")
    def firm_status(request: Request, person_id: str, body: FirmStatusBody,
                    user: User = Depends(require_admin)):
        st = request.app.state
        target = _firm_or_404(st.store, person_id)
        if body.status != "active" and target["firmStatus"] != body.status:
            if _is_caller(st.store, user, target):
                return _error("cannot_mark_self", 400)
            if _last_admin(st.store, st.settings, target):
                return _error("last_admin")
        # the same checks again inside the write, under the firm lock (two Admins marking each
        # other at once: the second sees the first)
        guard = FirmGuard(caller_oid=user.oid or "",
                          caller_emails=frozenset(normalize_emails(user.emails)),
                          env_admins=frozenset(a.lower() for a in st.settings.firm_admins))
        try:
            with _writing():
                return st.store.set_firm_status(person_id, body.status,
                                                expected_version=body.version, by=user.upn,
                                                guard=guard)
        except FirmStatusRefused as e:
            return _error(e.code, _REFUSED_STATUS[e.code])

    @app.post("/api/firm/people/{person_id}/link")
    def firm_link(request: Request, person_id: str, body: FirmLinkBody,
                  user: User = Depends(require_admin)):
        store = request.app.state.store
        _firm_or_404(store, person_id)
        with _writing():
            return store.resolve_firm_link(person_id, body.decision,
                                           expected_version=body.version, by=user.upn)


class _Refused(Exception):
    """A plain ValueError of a people write (bad email, initials, name): 400 `bad_request`."""


@contextmanager
def _writing():
    """Around a store write: KeyError (unknown person or project) -> 404, a plain ValueError
    -> 400 `bad_request` (the people refusals are ValueErrors too: they pass through to their
    handlers)."""
    try:
        yield
    except KeyError:
        raise NotFound() from None
    except (PersonConflict, InitialsTaken, pd.PersonInputError):
        raise
    except ValueError as e:
        raise _Refused(str(e)) from None


def add_people_exception_handlers(app: FastAPI) -> None:
    """The people writes' refusals, for every route that lets them through (the old member
    routes catch their own first). A stale write answers the current row(s): those routes
    are `manage_members` / Admin only, so the full shape."""
    app.add_exception_handler(PersonConflict, lambda request, e: conflict_response(e))
    app.add_exception_handler(InitialsTaken, lambda request, e: initials_response(e))
    app.add_exception_handler(StalePerson,
                              lambda request, e: _error("stale_person", current=e.current))
    app.add_exception_handler(pd.PersonInputError, lambda request, e: _error(e.code, 400))
    app.add_exception_handler(_Refused,
                              lambda request, e: _error("bad_request", 400, detail=str(e)))
