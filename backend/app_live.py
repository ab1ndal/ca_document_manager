"""NYA cell edit locks and the live stream of a view
(docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md, Task 4). All routes under
`/api/projects/{pid}/views/{view}`:

- `GET live?session=&since=` (`view`): the view's live events as Server-Sent Events. Every
  refusal is a real status with a JSON body, sent before any stream byte (the
  `live_subscription` dependency): 401 first, then 503 `live_off`, 400 `bad_session`, the
  project's 404 / 403, 404 (view not visible), 503 `live_busy`, 429 `too_many_streams`.
  FastAPI's SSE mode is not used (it answers 200 before the endpoint can refuse).
- `GET cell-locks?session=` (`view`): the live locks of the view's NYA columns the caller can
  read.
- `POST cell-locks` (`edit_internal`): acquire `{itemId, columnId, session}` -> `Lock` + the
  `lease` (only here) · 423 `locked` (name, ttlMs, otherTab) · 429 `too_many_locks`.
- `POST cell-locks/renew` / `release` (`edit_internal`): by `{itemId, columnId, lease}` and the
  caller's holder key only (cheap; they keep working after the view changed). Renew: 200
  `{ttlMs}` · 410 `lock_lost` (reason expired | taken_over | max_hold). Release: 204 always.
- `POST cell-locks/take-over` (`edit_internal`; someone else's lock also `edit_settings`):
  `{itemId, columnId, session}` -> `Lock` + `lease` · 404 nothing to take over. Audited
  `cell_lock_taken_over` between different people only.
- `POST presence` (`view`; spec docs/superpowers/specs/2026-12-11-live-presence-design.md):
  `{session, item?, label?, column?, where: table|panel, leave?}` -> 204. Shape checks only
  (never a row read); a session over its token bucket is dropped (still 204); else one
  `presence` NOTIFY through the hub. Nothing stored, no view input, no pre-warm.

Lock writes use the request store; the stream's own reads (hello snapshot, catch-up, access
rechecks) go through the hub's store (its `live` pool on Postgres). Lock writes never move
`view_generation` or `internal_stamp` (separate table) and never kick the pre-warm
(`runtime._NO_PREWARM`). Holders are named by display name only (`who`); leases, holder keys
and session ids of others never leave the server."""
from __future__ import annotations

import asyncio
import logging
import random
import time
import weakref
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import anyio
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import Field, model_validator

from backend import app_internal as ai
from backend import cell_locks as cl
from backend import live
from backend.access import allowed, resolve_access
from backend.api_deps import ProjectCtx, json_response, project_access, require_user
from backend.app_conditions import stored_view
from backend.auth import User
from backend.errors import BadSession, CellLocked, Forbidden, LiveOff, NotFound

logger = logging.getLogger(__name__)

# Seconds / limits of one stream; module-level so tests can make them small.
PING_SECONDS = cl.PING_SECONDS
STREAM_TICK_SECONDS = cl.STREAM_TICK_SECONDS
STREAM_ACCESS_RECHECK_SECONDS = cl.STREAM_ACCESS_RECHECK_SECONDS
STREAM_MAX_SECONDS: float | None = None  # None: random in 480-720 s (`cl.stream_max_seconds`)
# A `columns` / view mark reaches every stream of a project or view at once: each stream waits
# a random 0-this before its recheck, so they never all read at the same moment.
MARK_RECHECK_JITTER_SECONDS = 1.0
# Stream reads (hello snapshot, catch-up, access rechecks) run on their own worker threads, at
# most this many at once, never on the request threads (a reconnect wave or a project-wide
# `columns` mark queues here, not in front of ordinary requests).
LIVE_THREADS = 4
_LIMITERS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, anyio.CapacityLimiter]" = (
    weakref.WeakKeyDictionary())


def _limiter() -> anyio.CapacityLimiter:
    """The live limiter of the running loop (made in it: anyio binds one to its loop)."""
    loop = asyncio.get_running_loop()
    lim = _LIMITERS.get(loop)
    if lim is None:
        lim = _LIMITERS[loop] = anyio.CapacityLimiter(LIVE_THREADS)
    return lim


async def _live_thread(fn, *args):
    return await anyio.to_thread.run_sync(fn, *args, limiter=_limiter())

_SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


# ====================================================================== bodies

class LockBody(ai._Body):
    itemId: str = Field(min_length=1, max_length=96)
    columnId: str = Field(pattern=ai._ID)
    session: str = Field(max_length=64)


class LeaseBody(ai._Body):
    itemId: str = Field(min_length=1, max_length=96)
    columnId: str = Field(pattern=ai._ID)
    lease: str = Field(min_length=1, max_length=64)


class PresenceBody(ai._Body):
    session: str = Field(max_length=64)
    item: str | None = None       # row key; None = in the view, no cell
    label: str | None = None      # the sender's row label, display only
    column: str | None = None     # column key
    where: Literal["table", "panel"] | None = None
    leave: bool = False

    @model_validator(mode="after")
    def _shape(self):
        if not self.leave and self.where is None:
            raise ValueError("where is required")
        for key in (self.item, self.column):
            if key is not None and not cl.valid_presence_key(key):
                raise ValueError("bad item or column")
        if self.label is not None and not cl.valid_label(self.label):
            # display only: a label the browser could not clean is left out, the position stays
            self.label = None
        return self


# ====================================================================== helpers

def hub_of(request_or_app) -> live.LiveHub:
    app = getattr(request_or_app, "app", request_or_app)
    return app.state.live


PRESENCE_VIEW_OK_SECONDS = 30   # a sender's view visibility is re-read at most this often
_PRESENCE_VIEW_OK_MAX = 2000


def _presence_view_check(request: Request, ctx: ProjectCtx, view: str, by: str) -> None:
    """`ai._visible_view` (404 when not visible), remembered per app for
    `PRESENCE_VIEW_OK_SECONDS` when it passed: positions are frequent, losing access is rare
    (the stream's own recheck ends it within a minute)."""
    state = request.app.state
    seen: dict = getattr(state, "presence_view_ok", None)
    if seen is None:
        seen = state.presence_view_ok = {}
    key = (ctx.pid, view, by)
    now = time.monotonic()
    if seen.get(key, 0.0) > now:
        return
    ai._visible_view(store_of(request), ctx, view)
    if len(seen) >= _PRESENCE_VIEW_OK_MAX:
        seen.clear()
    seen[key] = now + PRESENCE_VIEW_OK_SECONDS


def store_of(request: Request):
    return request.app.state.store


def _require_live(request: Request) -> None:
    if not ai.live_on(request):
        raise LiveOff()


def _session(raw: str | None) -> str:
    if not cl.valid_session(raw):
        raise BadSession()
    return raw


def covered_columns(store, ctx: ProjectCtx, saved: dict) -> list[str]:
    """The NYA column ids a viewer of `saved` gets live: listed on the view (and allowed
    there) and readable by the caller, of the view's kind, in the view's order."""
    kind = ai._view_kind(saved)
    readable = {c["id"] for c in ai._readable(store, ctx, kind)}
    return [c["id"] for c in ai._listable_on(store, ctx.pid, saved) if c["id"] in readable]


def _lock_view(payload_row: dict, session: str | None, key: str) -> dict:
    return cl.lock_json(cl.row_payload(payload_row), session, cl.holder_hash(key))


def _current_lock(store, pid: str, column_id: str, item_id: str) -> dict | None:
    return next((r for r in store.list_cell_locks(pid, [column_id])
                 if r["item_id"] == item_id), None)


# ====================================================================== stream state

@dataclass
class _Live:
    """What the dependency hands the endpoint: the subscribed stream and its first facts."""
    sub: live.Subscriber
    hub: live.LiveHub
    user: User
    app: object
    columns_stamp: str
    since: str | None
    opened: float = field(default_factory=time.monotonic)


def _recheck(app, store, user: User, pid: str, view_id: str, kind: str):
    """The stream's access + visibility check (the chain of `project_access`, then the
    visible view), on the hub's store: ("access",) | ("view_gone",) | ("ok", column ids,
    columns stamp)."""
    project = store.get_project(pid)
    if project is None:
        return ("access",)
    role, left = store.member_access(pid, user.oid, user.emails, user.name)
    if left:  # marked "Left NYA" since the stream opened (R2.7): closed like a lost role
        return ("access",)
    access = resolve_access(user, role, project["status"])
    if access is None or not allowed(access, "view"):
        return ("access",)
    ctx = ProjectCtx(app.state.registry.get(pid, project=project), access, user, project)
    try:
        saved = stored_view(store, pid, view_id, user, project=project)
    except NotFound:
        saved = None
    if saved is None or ai._view_kind(saved) != kind:
        return ("view_gone",)
    return ("ok", covered_columns(store, ctx, saved), store.internal_columns_stamp(pid, kind))


async def live_subscription(request: Request, pid: str, view: str,
                            session: str | None = Query(None),
                            since: str | None = Query(None),
                            user: User = Depends(require_user)):
    """Every refusal of the stream, before any response byte (council C1), in order: 401
    (`require_user`), 503 live_off, 400 bad_session, the project's 404 / 403, 404 (view not
    visible), then `hub.subscribe` (503 live_busy, 429 too_many_streams). Subscribing before
    the hello snapshot loses nothing in between (duplicates are harmless). Teardown (request
    exit stack, after the response or the disconnect): `hub.unsubscribe`."""
    _require_live(request)
    session = _session(session)
    ctx: ProjectCtx = await anyio.to_thread.run_sync(
        project_access("view"), request, pid, user)
    store = request.app.state.store

    def read():
        saved = ai._visible_view(store, ctx, view)
        kind = ai._view_kind(saved)
        return kind, covered_columns(store, ctx, saved), store.internal_columns_stamp(pid, kind)

    kind, columns, stamp = await anyio.to_thread.run_sync(read)
    hub = hub_of(request)
    sub = live.Subscriber.new(pid=pid, view_id=view, kind=kind, session=session,
                              user_key=ai._by(ctx), columns=columns)
    hub.subscribe(sub)
    try:
        yield _Live(sub=sub, hub=hub, user=user, app=request.app, columns_stamp=stamp,
                    since=since)
    finally:
        hub.unsubscribe(sub)


async def _stream(st: _Live) -> AsyncIterator[bytes]:
    """The SSE body: hello, the catch-up, then queued events, pings, ticks, access rechecks
    and the max age. Never raises a refusal; an error after the first byte is logged and
    ends the stream (the client reconnects)."""
    sub, hub = st.sub, st.hub
    store = hub.store
    clock = hub.now

    def opening():
        now = hub.cursor_now()  # never past the listener's last proven-alive pass
        cols = sorted(sub.columns)
        locks = store.list_cell_locks(sub.pid, cols) if cols else []
        cursor = cl.parse_cursor(st.since, clock()) if st.since is not None else None
        if st.since is not None and cursor is None:
            cursor = "too_old"  # unreadable: the client reloads instead of guessing
        cells, changed = None, False
        if isinstance(cursor, datetime):
            start = cl.catchup_since(cursor)
            rows = (store.internal_changes_since(sub.pid, cols, start, cl.CATCHUP_MAX_CELLS,
                                                 cl.CELL_PREVIEW) if cols else [])
            if rows is None:
                cursor = "too_old"
            else:
                cells = [cl.cell_json(r, {"id": r["columnId"], "type": None}, None)
                         for r in rows]
                changed = store.internal_columns_changed_since(sub.pid, sub.kind, start)
        return now, locks, cursor, cells, changed

    try:
        now, locks, cursor, cells, changed = await _live_thread(opening)
        yield cl.frame("hello", {
            "now": cl.format_cursor(now), "session": sub.session,
            "locks": [cl.lock_json(cl.row_payload(r), sub.session, sub.user_hash)
                      for r in locks],
            "liveOff": False, "columns": sorted(sub.columns),
            "columnsStamp": st.columns_stamp,
            "coveredFrom": st.since if isinstance(cursor, datetime) else None})
        if cursor == "too_old":
            yield cl.frame("resync", {"reason": "too_old"})
        elif cells is not None:
            yield cl.frame("cells", {"cells": cells, "until": cl.format_cursor(now)})
            if changed:
                ok = await _columns_frame(st, always=True)
                if ok is not None:
                    yield ok
        async for chunk in _loop(st):
            yield chunk
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except Exception:
        logger.exception("live: stream of view %s ended by an error", sub.view_id)


async def _columns_frame(st: _Live, *, always: bool) -> bytes | None:
    """Re-run the access check and recompute the column set: a `bye` frame (access lost or
    the view gone; the caller ends the stream), a `columns` frame (changed, or `always`), or
    None. A failed read is logged and changes nothing (the next recheck tries again)."""
    sub = st.sub
    try:
        got = await _live_thread(_recheck, st.app, st.hub.store, st.user,
                                 sub.pid, sub.view_id, sub.kind)
    except Exception as e:
        logger.warning("live: access recheck failed for view %s: %s: %s", sub.view_id,
                       type(e).__name__, e)
        return None
    if got[0] != "ok":
        return cl.frame("bye", {"reason": got[0]}, retry=cl.BYE_RETRY_MS)
    columns, stamp = frozenset(got[1]), got[2]
    if not always and columns == sub.columns and stamp == st.columns_stamp:
        return None
    sub.columns = columns  # one attribute swap: the hub filters by it from now on
    st.columns_stamp = stamp
    return cl.frame("columns", {"columns": sorted(columns), "columnsStamp": stamp})


async def _loop(st: _Live) -> AsyncIterator[bytes]:
    sub = st.sub
    start = time.monotonic()
    max_age = STREAM_MAX_SECONDS if STREAM_MAX_SECONDS is not None else cl.stream_max_seconds()
    if st.user.exp is not None:
        max_age = min(max_age, max(0.0, st.user.exp - time.time()))
    end = start + max_age
    next_tick = start + STREAM_TICK_SECONDS
    next_check = start + STREAM_ACCESS_RECHECK_SECONDS
    last_write = time.monotonic()
    while True:
        now = time.monotonic()
        if now >= end:
            yield cl.frame("bye", {"reason": "max_age"}, retry=cl.BYE_RETRY_MS)
            return
        if now >= next_check:
            next_check = now + STREAM_ACCESS_RECHECK_SECONDS
            out = await _columns_frame(st, always=False)
            if out is not None:
                yield out
                last_write = time.monotonic()
                if out.startswith(b"event: bye"):
                    return
            continue
        if now >= next_tick:
            next_tick = now + STREAM_TICK_SECONDS
            yield cl.frame("tick", {"now": cl.format_cursor(st.hub.cursor_now())})
            last_write = time.monotonic()
            continue
        wait = min(end, next_tick, next_check, last_write + PING_SECONDS) - now
        try:
            ev = await asyncio.wait_for(sub.queue.get(), timeout=max(0.0, wait))
        except TimeoutError:
            if time.monotonic() >= last_write + PING_SECONDS:
                yield cl.PING
                last_write = time.monotonic()
            continue
        if ev.type == live.FRAME:
            yield ev.frame
        elif ev.type == live.BYE:
            yield ev.frame
            return
        else:  # COLUMNS (a column write) / RECHECK (a view write): access + columns now
            if MARK_RECHECK_JITTER_SECONDS > 0:
                await asyncio.sleep(random.uniform(0, MARK_RECHECK_JITTER_SECONDS))
            # a view write sends `columns` only when the set or the stamp changed (a rename
            # changes neither); a column write always (the client reloads its fields)
            out = await _columns_frame(st, always=ev.type == live.COLUMNS)
            if out is None:
                continue
            yield out
            if out.startswith(b"event: bye"):
                return
        last_write = time.monotonic()


# ====================================================================== routes

def add_live_routes(app: FastAPI) -> None:
    base = "/api/projects/{pid}/views/{view}"

    def store_of(request: Request):
        return request.app.state.store

    @app.get(f"{base}/live")
    async def live_stream(st: _Live = Depends(live_subscription)):
        return StreamingResponse(_stream(st), media_type="text/event-stream",
                                 headers=_SSE_HEADERS)

    @app.post(f"{base}/presence", status_code=204)
    def presence(request: Request, view: str, body: PresenceBody,
                 ctx: ProjectCtx = Depends(project_access("view"))):
        _require_live(request)
        session = _session(body.session)
        hub = hub_of(request)
        by = ai._by(ctx)
        if body.leave:
            # a leave is never rate limited (it would linger); one with no entry changes nothing
            if not hub.holds_presence(ctx.pid, view, session, by):
                return Response(status_code=204)
        else:
            # the buckets before the view read: an update over the limit costs no query
            if not hub.allow_presence(session, by):
                return Response(status_code=204)
            # the view must be visible to the sender (a private view's owner never sees
            # others); remembered a while, as a stream rechecks its access
            _presence_view_check(request, ctx, view, by)
        hub.publish_presence(pid=ctx.pid, view_id=view, session=session,
                             user_key=by, name=ctx.user.name,
                             item=None if body.leave else body.item,
                             label=None if body.leave else body.label,
                             column=None if body.leave else body.column,
                             where=body.where, leave=body.leave)
        return Response(status_code=204)

    @app.get(f"{base}/cell-locks")
    def list_locks(request: Request, view: str,
                   session: str | None = Query(None),
                   ctx: ProjectCtx = Depends(project_access("view"))):
        _require_live(request)
        if session is not None:
            session = _session(session)
        store = store_of(request)
        saved = ai._visible_view(store, ctx, view)
        cols = covered_columns(store, ctx, saved)
        rows = store.list_cell_locks(ctx.pid, cols) if cols else []
        return json_response({"locks": [_lock_view(r, session, ai._by(ctx)) for r in rows]})

    @app.post(f"{base}/cell-locks")
    def acquire(request: Request, view: str, body: LockBody,
                ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        _require_live(request)
        session = _session(body.session)
        store = store_of(request)
        saved = ai._visible_view(store, ctx, view)
        column, _ = ai._check_cell_target(store, ctx, saved, body.columnId, body.itemId)
        key = ai._by(ctx)
        try:
            row = store.acquire_cell_lock(
                ctx.pid, column_id=column["id"], item_id=body.itemId,
                lease_id=cl.new_lease(), holder_key=key, holder_name=ctx.user.name,
                session_id=session, view_id=saved["id"], ttl_s=cl.LOCK_TTL_SECONDS,
                max_hold_s=cl.LOCK_MAX_HOLD_SECONDS, max_per_user=cl.LOCK_MAX_PER_USER)
        except CellLocked as e:
            return json_response(cl.locked_json(e.current, viewer_session=session,
                                                viewer_key=key), 423)
        return json_response(cl.lock_answer(row, viewer_session=session, viewer_key=key,
                                            max_hold_ms=row.get("max_hold_ms")))

    @app.post(f"{base}/cell-locks/renew")
    def renew(request: Request, body: LeaseBody,
              ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        _require_live(request)
        store = store_of(request)
        key = ai._by(ctx)
        ttl = store.renew_cell_lock(ctx.pid, column_id=body.columnId, item_id=body.itemId,
                                    lease_id=body.lease, holder_key=key,
                                    ttl_s=cl.LOCK_TTL_SECONDS,
                                    max_hold_s=cl.LOCK_MAX_HOLD_SECONDS)
        if ttl is not None:
            return json_response({"ttlMs": ttl})
        current = _current_lock(store, ctx.pid, body.columnId, body.itemId)
        if current is None:
            return json_response({"error": "lock_lost", "reason": "expired"}, 410)
        if current["lease_id"] == body.lease and current["holder_key"] == key:
            return json_response({"error": "lock_lost", "reason": "max_hold"}, 410)
        return json_response({"error": "lock_lost", "reason": "taken_over",
                              "name": ai.who(current.get("holder_name"))}, 410)

    @app.post(f"{base}/cell-locks/release", status_code=204)
    def release(request: Request, body: LeaseBody,
                ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        _require_live(request)
        store_of(request).release_cell_lock(
            ctx.pid, column_id=body.columnId, item_id=body.itemId, lease_id=body.lease,
            holder_key=ai._by(ctx))
        return Response(status_code=204)

    @app.post(f"{base}/cell-locks/take-over")
    def take_over(request: Request, view: str, body: LockBody,
                  ctx: ProjectCtx = Depends(project_access("edit_internal"))):
        _require_live(request)
        session = _session(body.session)
        store = store_of(request)
        saved = ai._visible_view(store, ctx, view)
        column, number = ai._check_cell_target(store, ctx, saved, body.columnId, body.itemId)
        key = ai._by(ctx)
        current = _current_lock(store, ctx.pid, column["id"], body.itemId)
        if current is None:
            raise NotFound()
        # one's own lock from another tab ("Edit here") needs only edit_internal; the store
        # judges it again on the row it locks (the lock may change hands in between)
        may_take_others = allowed(ctx.access, "edit_settings")
        if current["holder_key"] != key and not may_take_others:
            raise Forbidden()
        audit = ai._audit_target(saved, column, ai._view_kind(saved), body.itemId, number)
        _, row = store.take_over_cell_lock(
            ctx.pid, column_id=column["id"], item_id=body.itemId, by_key=key,
            by_name=ctx.user.name, session_id=session, view_id=saved["id"],
            lease_id=cl.new_lease(), ttl_s=cl.LOCK_TTL_SECONDS,
            max_per_user=cl.LOCK_MAX_PER_USER, audit=audit, may_take_others=may_take_others)
        if row is None:  # freed in between: the caller simply acquires
            raise NotFound()
        return json_response(cl.lock_answer(row, viewer_session=session, viewer_key=key,
                                            max_hold_ms=cl.LOCK_MAX_HOLD_SECONDS * 1000))


__all__ = ["add_live_routes", "live_subscription", "covered_columns"]
