"""Live updates in one API process: the `LiveHub` (stream subscribers, fan-out of the
`cadocmgr_live` NOTIFY events, enrichment of cell events, the held `unlock{saved}`, the
stream-close lock sweep, the listener's down / up state, shutdown) and the listeners that feed it:
`PgListener` (a dedicated LISTEN connection on a daemon thread) and `MemoryListener` (the
in-memory store's `add_live_listener`, for tests and injected stores).

Plan: docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md (Task 3).

Threads: `on_notify` runs on the listener's thread (Postgres) or the writer's (in memory). It
only decodes and buckets. Database reads (enrichment, sweeps) run on the hub's one
`live` worker thread, through the store the hub was built with (on Postgres its own small
`live` pool, never the request pool). Subscriber queues belong to the stream's asyncio loop and
are reached only through `loop.call_soon_threadsafe` (`_deliver`).

Queue items are `LiveEvent`s: `FRAME` (SSE bytes to write as is), `BYE` (write, then end the
stream), and two markers the stream route acts on: `COLUMNS` (recompute the column set and send
`columns{columns, columnsStamp}`) and `RECHECK` (re-run the access + visibility check now).

Presence (docs/superpowers/specs/2026-12-11-live-presence-design.md): every hub keeps the
presence of every project and view it hears (`presence` notifies of all processes, also for
projects without a local stream), in memory only, aged out after `PRESENCE_TTL_SECONDS`. Changes
reach the view's local streams batched per `PRESENCE_BATCH_SECONDS` (latest per session, never
the sender's own session); a new stream gets a snapshot queued at `subscribe` (only when someone
is there: a client clears its presence at every `hello`); a closed stream's session gets a
`leave`, published after the sweep grace unless the session came back on that view."""
from __future__ import annotations

import asyncio
import heapq
import itertools
import logging
import random
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from backend import cell_locks as cl
from backend.errors import LiveBusy, LiveOff, TooManyStreams

logger = logging.getLogger(__name__)

FRAME, BYE, COLUMNS, RECHECK = "frame", "bye", "columns", "recheck"
CLOSE_TIMEOUT_SECONDS = 6.0


class LiveEvent(NamedTuple):
    """One queued item. `name` / `data` = the SSE event name and its JSON (for the route and
    tests); `frame` = the bytes to write (None for the `COLUMNS` / `RECHECK` markers). One
    event object is shared by every subscriber of a variant (built once)."""
    type: str
    name: str | None = None
    data: Any = None
    frame: bytes | None = None


def _event(name: str, data: Any, *, retry: int | None = None, type_: str = FRAME) -> LiveEvent:
    return LiveEvent(type_, name, data, cl.frame(name, data, retry=retry))


COLUMNS_MARK = LiveEvent(COLUMNS)
RECHECK_MARK = LiveEvent(RECHECK)


@dataclass(eq=False)
class Subscriber:
    """One live stream: a browser tab session's view of a project. `columns` = the NYA
    column ids (of the view's `kind`) it may see; the stream route swaps it (one attribute
    assignment) after a `columns` event and at every access recheck."""
    pid: str
    view_id: str
    kind: str
    session: str
    user_key: str
    user_hash: str
    columns: frozenset[str]
    queue: asyncio.Queue
    loop: asyncio.AbstractEventLoop
    opened_at: datetime | None = None
    session_hash: str = ""  # cl.session_hash(session): presence entries are keyed by it

    def __post_init__(self):
        if not self.session_hash:
            self.session_hash = cl.session_hash(self.session)

    @classmethod
    def new(cls, *, pid: str, view_id: str, kind: str, session: str, user_key: str,
            columns: Iterable[str], queue_max: int = cl.SUBSCRIBER_QUEUE_MAX,
            loop: asyncio.AbstractEventLoop | None = None,
            opened_at: datetime | None = None) -> Subscriber:
        """Built inside the stream's loop (the running one, unless `loop` is given)."""
        return cls(pid=pid, view_id=view_id, kind=kind, session=session, user_key=user_key,
                   user_hash=cl.holder_hash(user_key), columns=frozenset(columns),
                   queue=asyncio.Queue(maxsize=queue_max),
                   loop=loop or asyncio.get_running_loop(), opened_at=opened_at)


@dataclass(frozen=True)
class HubStats:
    enabled: bool
    shutting_down: bool
    subscribers: int
    projects: int
    per_project: dict[str, int]
    events_1h: int
    resyncs_1h: int
    overflows_1h: int
    enrich_failures_1h: int
    presence_entries: int = 0
    presence_in_1h: int = 0
    presence_out_1h: int = 0
    presence_dropped_1h: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


class _HourCounter:
    """Events in the last hour, in 60 one-minute buckets (thread-safe enough under the
    hub's lock; `add` / `total` are called with it held)."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self._now = now
        self._buckets: dict[int, int] = {}

    def add(self, n: int = 1) -> None:
        minute = int(self._now() // 60)
        self._buckets[minute] = self._buckets.get(minute, 0) + n
        if len(self._buckets) > 61:
            self._trim(minute)

    def _trim(self, minute: int) -> None:
        for m in [m for m in self._buckets if m <= minute - 60]:
            del self._buckets[m]

    def total(self) -> int:
        minute = int(self._now() // 60)
        self._trim(minute)
        return sum(self._buckets.values())


class _Batch:
    """The cell events of one project waiting for (or in) one enrichment read, and the
    `unlock{saved}` payloads held behind it (council C3)."""
    __slots__ = ("pairs", "held")

    def __init__(self):
        self.pairs: set[tuple[str, str]] = set()
        self.held: list[dict] = []


class _Timers:
    """One daemon thread that hands due callbacks to the hub's worker (no sleeping on the
    worker itself, so a 10 s sweep never delays a 50 ms enrichment flush)."""

    def __init__(self, submit: Callable[..., Any]):
        self._submit = submit
        self._heap: list[tuple[float, int, Callable, tuple]] = []
        self._seq = itertools.count()
        self._cond = threading.Condition()
        self._stopped = False
        self._thread: threading.Thread | None = None

    def call_later(self, delay: float, fn: Callable, *args) -> None:
        with self._cond:
            if self._stopped:
                return
            heapq.heappush(self._heap, (time.monotonic() + delay, next(self._seq), fn, args))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="live-timers",
                                                daemon=True)
                self._thread.start()
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and (
                        not self._heap or self._heap[0][0] > time.monotonic()):
                    self._cond.wait(None if not self._heap
                                    else max(0.0, self._heap[0][0] - time.monotonic()))
                if self._stopped:
                    return
                _, _, fn, args = heapq.heappop(self._heap)
            self._submit(fn, *args)

    def stop(self, timeout: float) -> None:
        with self._cond:
            self._stopped = True
            self._heap.clear()
            self._cond.notify()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)


class LiveHub:
    """The live fan-out of one API process. `store`: the hub's reads (enrichment, catch-up,
    sweeps; on Postgres a store on the `live` pool). `enabled=False` (the `LIVE_UPDATES=0`
    kill switch): no worker, no timers; `subscribe` raises `LiveOff`, events are ignored.
    `clock`: aware UTC now (cursors: `cells.until`; Python time, the `updated_at` domain)."""

    def __init__(self, store, *, enabled: bool = True,
                 clock: Callable[[], datetime] | None = None,
                 flush_window_s: float = cl.ENRICH_WINDOW_SECONDS,
                 sweep_delay_s: float = cl.LOCK_STREAM_CLOSE_GRACE_SECONDS,
                 max_streams: int = cl.LIVE_MAX_STREAMS,
                 max_sessions_per_user: int = cl.LIVE_MAX_SESSIONS_PER_USER,
                 listening: bool = True,
                 listener_ok_at: Callable[[], datetime | None] | None = None,
                 publish: Callable[[str], None] | None = None,
                 publish_leave: Callable[[str], None] | None = None,
                 presence_batch_s: float = cl.PRESENCE_BATCH_SECONDS,
                 mono: Callable[[], float] = time.monotonic):
        self.store = store
        # sends a NOTIFY payload to every process (Postgres: pg_notify on a request
        # connection); None = this process only (in-memory store, tests)
        self._publish = publish or self.on_notify
        # the worker's leave sender (a short pool checkout); None = `publish`
        self._publish_leave = publish_leave
        self._presence_batch = presence_batch_s
        self._mono = mono
        # whether the events of every other process reach this one (a `PgListener` is
        # LISTENing); while not, `subscribe` refuses (LiveBusy) and no stream is open
        self._listening = listening
        # the listener's last proven-alive time: cursors never run past it (`cursor_now`)
        self._listener_ok_at = listener_ok_at
        self.enabled = enabled
        self._clock = clock or (lambda: datetime.now(UTC))
        self._flush_window = flush_window_s
        self._sweep_delay = sweep_delay_s
        self._max_streams = max_streams
        self._max_sessions = max_sessions_per_user
        self._lock = threading.Lock()
        self._subs: dict[str, set[Subscriber]] = {}
        self._count = 0
        self._pending: dict[str, _Batch] = {}
        self._inflight: dict[str, _Batch] = {}
        self._shutting_down = False
        self._closed = False
        self._futures: set[Future] = set()
        self._events = _HourCounter()
        self._resyncs = _HourCounter()
        self._overflows = _HourCounter()
        self._enrich_failures = _HourCounter()
        # (pid, view) -> session hash -> (presence payload, monotonic time heard)
        self._presence: dict[tuple[str, str], dict[str, tuple[dict, float]]] = {}
        self._presence_pending: dict[tuple[str, str], set[str]] = {}
        self._presence_sweeping = False
        # "s:<session hash>" / "u:<holder hash>" -> [tokens, monotonic]
        self._buckets: dict[str, list[float]] = {}
        self._presence_in = _HourCounter()
        self._presence_out = _HourCounter()
        self._presence_dropped = _HourCounter()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live") \
            if enabled else None
        self._timers = _Timers(self._submit) if enabled else None

    def now(self) -> datetime:
        """The hub's aware UTC now (Python time, the `updated_at` domain)."""
        return self._clock()

    def cursor_now(self) -> datetime:
        """The time a stream's cursor may move to (`hello.now`, `cells.until`, `tick.now`):
        now, but never past the listener's last proven-alive time, so a reconnect catches up
        from before any event a dying LISTEN connection lost (the lookback covers the rest)."""
        now = self._clock()
        ok_at = self._listener_ok_at() if self._listener_ok_at is not None else None
        return min(now, ok_at) if ok_at is not None else now

    @property
    def listening(self) -> bool:
        return self._listening

    # ------------------------------------------------------------ subscribers

    def subscribe(self, sub: Subscriber) -> None:
        """Add a stream. An older local stream of the same (session, project, view) ends with
        `bye{replaced}` and frees its slot first. Refused: `LiveOff` (switched off),
        `LiveBusy` (shutting down, the listener not LISTENing, or `max_streams` here),
        `TooManyStreams` (the user's streams here already span `max_sessions_per_user`
        distinct sessions). Only the same user's stream is replaced."""
        if not self.enabled:
            raise LiveOff()
        replaced: list[Subscriber] = []
        with self._lock:
            if self._shutting_down or self._closed or not self._listening:
                raise LiveBusy()
            for old in list(self._subs.get(sub.pid, ())):
                if (old.session == sub.session and old.view_id == sub.view_id
                        and old.user_key == sub.user_key):
                    self._remove(old)
                    replaced.append(old)
            if self._count >= self._max_streams:
                self._restore(replaced)
                raise LiveBusy()
            sessions = {s.session for subs in self._subs.values() for s in subs
                        if s.user_key == sub.user_key}
            if sub.session not in sessions and len(sessions) >= self._max_sessions:
                self._restore(replaced)
                raise TooManyStreams()
            if sub.opened_at is None:
                sub.opened_at = self._clock()
            self._subs.setdefault(sub.pid, set()).add(sub)
            self._count += 1
            here = self._presence.get((sub.pid, sub.view_id), {})
            # in the order heard, as the batches (the latest person tags a shared cell)
            snapshot = [cl.presence_json(payload, sub.user_hash)
                        for sh, (payload, _) in sorted(here.items(), key=lambda kv: kv[1][1])
                        if sh != sub.session_hash]
            if snapshot:
                # queued under the lock: a batch flushed meanwhile (a leave) lands after it,
                # never before (the client replaces its state with a snapshot)
                self._presence_out.add()
                self._deliver(sub, _event("presence", {"entries": snapshot, "snapshot": True}))
        if replaced:
            bye = _event("bye", {"reason": "replaced"}, retry=cl.BYE_RETRY_MS, type_=BYE)
            for old in replaced:
                self._deliver(old, bye)

    def _remove(self, sub: Subscriber) -> bool:
        subs = self._subs.get(sub.pid)
        if subs is None or sub not in subs:
            return False
        subs.discard(sub)
        if not subs:
            del self._subs[sub.pid]
        self._count -= 1
        return True

    def _restore(self, subs: list[Subscriber]) -> None:
        for s in subs:
            self._subs.setdefault(s.pid, set()).add(s)
            self._count += 1

    def unsubscribe(self, sub: Subscriber) -> None:
        """Remove a stream (idempotent; its slot is free at once). `sweep_delay_s` later the
        worker releases that session's locks not renewed for the grace in database time,
        unless a local stream of the session exists by then (a view switch)."""
        with self._lock:
            removed = self._remove(sub)
        if removed and self._timers is not None and not self._closed:
            self._later(self._sweep_delay, self._sweep, sub.session, sub.user_key)
            self._later(self._sweep_delay, self._presence_close, sub.pid, sub.view_id,
                        sub.session, sub.user_hash, self._now_ms())

    def _sweep(self, session: str, user_key: str) -> None:
        with self._lock:
            if any(s.session == session for subs in self._subs.values() for s in subs):
                return
        try:
            gone = self.store.release_session_locks(
                session, holder_key=user_key, grace_s=cl.LOCK_STREAM_CLOSE_GRACE_SECONDS)
        except Exception:
            logger.warning("live: releasing a closed stream's cell locks failed",
                           exc_info=True)
            return
        if gone:
            logger.info("live: released %d cell lock(s) of a closed stream", len(gone))

    # ------------------------------------------------------------ presence

    def _now_ms(self) -> int:
        return int(self._clock().timestamp() * 1000)

    def publish(self, text: str) -> None:
        """Send a NOTIFY payload to every process (this one included)."""
        self._publish(text)

    def publish_presence(self, *, pid: str, view_id: str, session: str, user_key: str,
                         name: str | None, item: str | None, label: str | None,
                         column: str | None, where: str | None, leave: bool) -> None:
        """One tab's position (or leave) to every process; stamped with the hub's time."""
        self.publish(cl.presence_notify(
            project_id=pid, view_id=view_id, session_hash=cl.session_hash(session),
            holder_hash=cl.holder_hash(user_key), name=name, item=item, label=label,
            column=column, where=where, leave=leave, at_ms=self._now_ms()))

    def holds_presence(self, pid: str, view_id: str, session: str, user_key: str) -> bool:
        """Whether this user's session has an entry in the view (every process holds them all):
        its leave needs no token and no view read; without one a leave changes nothing."""
        with self._lock:
            held = self._presence.get((pid, view_id), {}).get(cl.session_hash(session))
            return held is not None and held[0].get("h") == cl.holder_hash(user_key)

    def allow_presence(self, session: str, user_key: str) -> bool:
        """Two token buckets, both must have a token: the session's
        (`PRESENCE_RATE_PER_SECOND`) and the user's over all their sessions
        (`PRESENCE_USER_RATE_PER_SECOND`, so rotating session ids gains nothing); burst = rate,
        per process. False = drop this update (counted)."""
        now = self._mono()
        keys = (("s", cl.session_hash(session), float(cl.PRESENCE_RATE_PER_SECOND)),
                ("u", cl.holder_hash(user_key), float(cl.PRESENCE_USER_RATE_PER_SECOND)))
        with self._lock:
            filled = []
            for kind, h, rate in keys:
                tokens, last = self._buckets.get(f"{kind}:{h}", (rate, now))
                filled.append((f"{kind}:{h}", min(rate, tokens + (now - last) * rate)))
            if any(tokens < 1 for _, tokens in filled):
                for key, tokens in filled:
                    self._buckets[key] = [tokens, now]
                self._presence_dropped.add()
                return False
            for key, tokens in filled:
                self._buckets[key] = [tokens - 1, now]
            self._schedule_presence_sweep()
            return True

    def _schedule_presence_sweep(self) -> None:
        """With the lock held: start the age-out pass loop unless it runs."""
        if not self._presence_sweeping and self._timers is not None and not self._closed:
            self._presence_sweeping = True
            self._timers.call_later(cl.PRESENCE_SWEEP_SECONDS, self._presence_tick)

    def _on_presence(self, payload: dict) -> None:
        key = (payload["p"], payload["w"])
        sh = payload["s"]
        with self._lock:
            self._presence_in.add()
            entries = self._presence.get(key)
            current = entries.get(sh) if entries else None
            if payload.get("g") == 1:
                # a leave older than what is held (a late leave of a closed stream), or not the
                # holder's own: ignored. Positions are never compared by time: `a` comes from
                # the clock of whichever process served the post (they may differ)
                if (current is None or current[0]["a"] > payload["a"]
                        or current[0].get("h") != payload.get("h")):
                    return
                del entries[sh]
                if not entries:
                    del self._presence[key]
            else:
                entries = self._presence.setdefault(key, {})
                evicted = None
                if current is None:
                    mine = [(at, other) for other, (p, at) in entries.items()
                            if p.get("h") == payload.get("h")]
                    if len(mine) >= cl.PRESENCE_MAX_PER_USER_VIEW:
                        evicted = min(mine)[1]  # their oldest entry makes room
                        del entries[evicted]
                entries[sh] = (payload, self._mono())
                self._schedule_presence_sweep()
                if evicted is not None:
                    self._mark_presence(key, evicted)
            start = self._mark_presence(key, sh)
        if start:
            self._later(self._presence_batch, self._presence_flush, key)

    def _mark_presence(self, key: tuple[str, str], sh: str) -> bool:
        """With the lock held: note a changed entry of a view watched here; True = a new batch
        (the caller schedules its flush)."""
        if not any(s.view_id == key[1] for s in self._subs.get(key[0], ())):
            return False
        pending = self._presence_pending.get(key)
        if pending is None:
            self._presence_pending[key] = {sh}
            return True
        pending.add(sh)
        return False

    def _presence_flush(self, key: tuple[str, str]) -> None:
        """Worker: one `presence{entries}` per local stream of the view, the latest state of
        each changed session (gone = leave), never the stream's own session."""
        with self._lock:
            changed = self._presence_pending.pop(key, None)
            if not changed:
                return
            held = self._presence.get(key, {})
            items = [(sh, held[sh][0] if sh in held else None) for sh in sorted(changed)]
        for sub in self._targets(key[0], lambda s: s.view_id == key[1]):
            entries = [cl.presence_json(p, sub.user_hash) if p is not None
                       else {"key": sh, "leave": True}
                       for sh, p in items if sh != sub.session_hash]
            if entries:
                with self._lock:
                    self._presence_out.add()
                self._deliver(sub, _event("presence", {"entries": entries}))

    def presence_sweep(self) -> None:
        """Drop entries not refreshed for `PRESENCE_TTL_SECONDS` (their watchers get a leave)
        and token buckets idle for a minute."""
        now = self._mono()
        flush: list[tuple[str, str]] = []
        with self._lock:
            for key in list(self._presence):
                entries = self._presence[key]
                for sh in [sh for sh, (_, at) in entries.items()
                           if now - at >= cl.PRESENCE_TTL_SECONDS]:
                    del entries[sh]
                    if self._mark_presence(key, sh):
                        flush.append(key)
                if not entries:
                    del self._presence[key]
            for sh in [sh for sh, (_, at) in self._buckets.items() if now - at >= 60]:
                del self._buckets[sh]
        for key in flush:
            self._later(self._presence_batch, self._presence_flush, key)

    def _presence_tick(self) -> None:
        self.presence_sweep()
        with self._lock:
            self._presence_sweeping = False
            if self._presence or self._buckets:
                self._schedule_presence_sweep()

    def _presence_close(self, pid: str, view_id: str, session: str, user_hash: str,
                        closed_ms: int) -> None:
        """Worker, the sweep grace after a stream closed: publish the session's leave on that
        view, unless the session streams that view here again or its entry is newer than the
        close (it came back through another process) or gone."""
        sh = cl.session_hash(session)
        with self._lock:
            if any(s.session == session and s.view_id == view_id
                   for s in self._subs.get(pid, ())):
                return
            held = self._presence.get((pid, view_id), {}).get(sh)
            if held is None or held[0]["a"] > closed_ms:
                return
        text = cl.presence_notify(
            project_id=pid, view_id=view_id, session_hash=sh, holder_hash=user_hash,
            name=None, item=None, label=None, column=None, where=None, leave=True,
            at_ms=closed_ms)
        # the hub's only worker: never waits long for a busy pool (the entry ages out anyway)
        (self._publish_leave or self.publish)(text)

    # ------------------------------------------------------------ notify

    def on_notify(self, text: Any) -> None:
        """One `cadocmgr_live` payload (listener thread). Never raises."""
        if not self.enabled or self._closed:
            return
        try:
            self._on_notify(text)
        except Exception:
            logger.exception("live: handling a notify failed")

    def _on_notify(self, text: Any) -> None:
        payload = cl.decode(text)
        if payload is None:
            return
        pid, kind = payload["p"], payload["k"]
        if kind == "presence":  # held for every project, watched here or not
            self._on_presence(payload)
            return
        with self._lock:
            if pid not in self._subs:
                return  # nobody here watches that project: no read, no work
            self._events.add()
            if kind == "cell":
                batch = self._pending.get(pid)
                start = batch is None
                if start:
                    batch = self._pending[pid] = _Batch()
                batch.pairs.add((payload["c"], payload["i"]))
            elif kind == "unlock" and payload["r"] == "saved":
                pair = (payload["c"], payload["i"])
                for batch in (self._pending.get(pid), self._inflight.get(pid)):
                    if batch is not None and pair in batch.pairs:
                        batch.held.append(payload)
                        return  # sent right after that batch's `cells` frame
        if kind == "cell":
            if start:
                self._later(self._flush_window, self._flush, pid)
        elif kind == "lock":
            self._send_lock(payload)
        elif kind == "unlock":
            self._send_unlock(payload)
        elif kind == "columns":
            if payload["o"] == "project":
                self._send_where(pid, lambda s: True, COLUMNS_MARK)
            else:
                self._send_where(pid, lambda s: s.view_id == payload["w"], COLUMNS_MARK)
        elif kind == "view":
            self._send_where(pid, lambda s: s.view_id == payload["w"], RECHECK_MARK)

    def _targets(self, pid: str, keep: Callable[[Subscriber], bool]) -> list[Subscriber]:
        with self._lock:
            return [s for s in self._subs.get(pid, ()) if keep(s)]

    def _send_where(self, pid: str, keep: Callable[[Subscriber], bool], ev: LiveEvent) -> None:
        for sub in self._targets(pid, keep):
            self._deliver(sub, ev)

    def _send_lock(self, payload: dict) -> None:
        col = payload["c"]
        variants: dict[tuple[bool, bool], LiveEvent] = {}
        for sub in self._targets(payload["p"], lambda s: col in s.columns):
            same_holder = payload["h"] == sub.user_hash
            key = (same_holder and payload["s"] == sub.session,
                   same_holder and payload["s"] != sub.session)
            ev = variants.get(key)
            if ev is None:
                ev = variants[key] = _event(
                    "lock", cl.lock_json(payload, sub.session, sub.user_hash))
            self._deliver(sub, ev)

    def _send_unlock(self, payload: dict) -> None:
        col = payload["c"]
        variants: dict[bool, LiveEvent] = {}
        for sub in self._targets(payload["p"], lambda s: col in s.columns):
            key = payload.get("h") == sub.user_hash
            ev = variants.get(key)
            if ev is None:
                ev = variants[key] = _event(
                    "unlock", cl.unlock_json(payload, sub.session, sub.user_hash))
            self._deliver(sub, ev)

    # ------------------------------------------------------------ enrichment

    def _flush(self, pid: str) -> None:
        """Worker: one `internal_cells` read for the project's pending cell events, one
        `cells` frame per distinct column view, then the `unlock{saved}` held behind it."""
        with self._lock:
            batch = self._pending.pop(pid, None)
            if batch is None:
                return
            self._inflight[pid] = batch
            watched = pid in self._subs
        try:
            if watched:
                self._send_cells(pid, batch)
        finally:
            with self._lock:
                if self._inflight.get(pid) is batch:
                    del self._inflight[pid]
                held = list(batch.held)
            for payload in held:
                self._send_unlock(payload)

    def _send_cells(self, pid: str, batch: _Batch) -> None:
        pairs = sorted(batch.pairs)
        until = cl.format_cursor(self.cursor_now())
        try:
            found = self.store.internal_cells(pid, pairs, preview=cl.CELL_PREVIEW)
        except Exception as e:
            logger.warning("live: enrich read failed for project %s (%d cells): %s: %s;"
                           " sending resync", pid, len(pairs), type(e).__name__, e)
            with self._lock:
                self._enrich_failures.add()
            self._resync_where(pid, lambda s: True, "gap")
            return
        cells = [(pair, cl.cell_json(found[pair], {"id": pair[0], "type": None}, None))
                 for pair in pairs if pair in found]
        if not cells:
            return
        frames: dict[tuple, LiveEvent] = {}
        for sub in self._targets(pid, lambda s: True):
            mine = tuple(c for pair, c in cells if pair[0] in sub.columns)
            if not mine:
                continue
            key = tuple(id(c) for c in mine)
            ev = frames.get(key)
            if ev is None:
                ev = frames[key] = _event("cells", {"cells": list(mine), "until": until})
            self._deliver(sub, ev)

    # ------------------------------------------------------------ listener state

    def on_listener_down(self) -> None:
        """The LISTEN connection dropped (listener thread): events of other processes stop
        arriving. New streams are refused (LiveBusy) and every open one ends with
        `bye{listener_down}` (a random retry): its client is not live (no coverage) until it
        reconnects with its cursor, after the listener is back, and catches up there."""
        with self._lock:
            self._listening = False
            # re-learned from the heartbeats once the listener is back (no catch-up)
            self._presence.clear()
            self._presence_pending.clear()
        self._end_all("listener_down")

    def on_reconnect(self, since: datetime) -> None:
        """The listener LISTENs (first connect, or back after a gap; `since` = where a
        catch-up would start). Streams are accepted again; any still open (subscribed before
        the drop was noticed) end with `bye{listener_reconnect}`, so each catches up through
        its own reconnect: the stream route re-checks access, view and columns, reads the
        values since its cursor and a fresh lock snapshot (subscribed before that read, so
        no later lock event is overwritten by it)."""
        with self._lock:
            self._listening = True
        self._end_all("listener_reconnect")

    def _end_all(self, reason: str) -> None:
        with self._lock:
            subs = [s for group in self._subs.values() for s in group]
        for sub in subs:
            self._deliver(sub, _event("bye", {"reason": reason},
                                      retry=cl.shutdown_retry_ms(), type_=BYE))

    # ------------------------------------------------------------ resync

    def _resync_where(self, pid: str, keep: Callable[[Subscriber], bool], reason: str) -> None:
        for sub in self._targets(pid, keep):
            self._resync(sub, reason)

    def _resync(self, sub: Subscriber, reason: str) -> None:
        with self._lock:
            self._resyncs.add()
        self._deliver(sub, _resync_event(reason))

    # ------------------------------------------------------------ delivery

    def _deliver(self, sub: Subscriber, ev: LiveEvent) -> None:
        try:
            sub.loop.call_soon_threadsafe(self._put, sub, ev)
        except RuntimeError:  # that stream's loop is closed: it is going away
            pass

    def _put(self, sub: Subscriber, ev: LiveEvent) -> None:
        """On the stream's loop. A `bye` replaces whatever is queued; a full queue is
        emptied and gets one `resync{overflow}` (the client reloads)."""
        q = sub.queue
        if ev.type == BYE:
            _clear(q)
            q.put_nowait(ev)
            return
        try:
            q.put_nowait(ev)
        except asyncio.QueueFull:
            _clear(q)
            with self._lock:
                self._overflows.add()
                self._resyncs.add()
            q.put_nowait(_resync_event("overflow"))

    # ------------------------------------------------------------ worker

    def _submit(self, fn: Callable, *args) -> None:
        if self._worker is None or self._closed:
            return
        try:
            fut = self._worker.submit(self._guard, fn, *args)
        except RuntimeError:  # shut down meanwhile
            return
        with self._lock:
            self._futures.add(fut)
        fut.add_done_callback(self._done)

    def _done(self, fut: Future) -> None:
        with self._lock:
            self._futures.discard(fut)

    @staticmethod
    def _guard(fn: Callable, *args) -> None:
        try:
            fn(*args)
        except Exception:
            logger.exception("live: worker task %s failed", getattr(fn, "__name__", fn))

    def _later(self, delay: float, fn: Callable, *args) -> None:
        if delay <= 0:
            self._submit(fn, *args)
        elif self._timers is not None:
            self._timers.call_later(delay, fn, *args)

    # ------------------------------------------------------------ lifecycle

    def begin_shutdown(self) -> None:
        """Refuse new streams and end every open one with `bye{shutdown}` (a random retry of
        1-8 s per stream, so the reconnect wave after a deploy is spread)."""
        with self._lock:
            self._shutting_down = True
            subs = [s for group in self._subs.values() for s in group]
        for sub in subs:
            self._deliver(sub, _event("bye", {"reason": "shutdown"},
                                      retry=cl.shutdown_retry_ms(), type_=BYE))

    def close(self, timeout: float = CLOSE_TIMEOUT_SECONDS) -> None:
        """Stop the timers and the worker (queued work dropped, a running read waited for
        up to `timeout`). Idempotent."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._shutting_down = True
            futures = set(self._futures)
        if self._timers is not None:
            self._timers.stop(timeout)
        if self._worker is not None:
            self._worker.shutdown(wait=False, cancel_futures=True)
            if futures:
                wait_futures(futures, timeout=timeout)

    def stats(self) -> HubStats:
        with self._lock:
            return HubStats(enabled=self.enabled, shutting_down=self._shutting_down,
                            subscribers=self._count, projects=len(self._subs),
                            per_project={p: len(s) for p, s in self._subs.items()},
                            events_1h=self._events.total(), resyncs_1h=self._resyncs.total(),
                            overflows_1h=self._overflows.total(),
                            enrich_failures_1h=self._enrich_failures.total(),
                            presence_entries=sum(len(e) for e in self._presence.values()),
                            presence_in_1h=self._presence_in.total(),
                            presence_out_1h=self._presence_out.total(),
                            presence_dropped_1h=self._presence_dropped.total())


def _clear(q: asyncio.Queue) -> None:
    while not q.empty():
        q.get_nowait()


def _resync_event(reason: str) -> LiveEvent:
    return _event("resync", {"reason": reason})


# ====================================================================== listeners


class PgListener:
    """`LISTEN cadocmgr_live` on a dedicated autocommit connection (`db.listen_connection`;
    never pooled: a pool's reset or max lifetime would drop the LISTEN) on a daemon thread.
    Each pass reads notifies for up to `pass_seconds`, then `SELECT 1` (keeps the connection
    alive through idle limits, finds a dead socket) and stamps `last_ok_at` (Python UTC, the
    cursor domain). Every LISTEN start (the first one too) calls
    `on_reconnect(last_ok_at - CATCHUP_LOOKBACK_SECONDS)`; a lost connection after LISTEN calls
    `on_down()` first. Any error: close (on this thread), back off within `backoff` with
    jitter, reconnect, LISTEN again. No
    planned reconnect: an Entra token is checked only at connect. `stop()` only sets a flag
    and joins (the pass ends within `pass_seconds`); the thread closes its own connection
    (psycopg's `close()` from another thread races `notifies()`)."""

    def __init__(self, settings, on_notify: Callable[[str], None],
                 on_reconnect: Callable[[datetime], None], *, pass_seconds: float = 5.0,
                 backoff: tuple[float, float] = (1.0, 30.0),
                 connect: Callable[[], Any] | None = None,
                 clock: Callable[[], datetime] | None = None,
                 on_down: Callable[[], None] | None = None):
        self._settings = settings
        self._on_notify = on_notify
        self._on_reconnect = on_reconnect
        self._on_down = on_down
        self._pass = pass_seconds
        self._backoff = backoff
        self._connect = connect or self._listen_connection
        self._clock = clock or (lambda: datetime.now(UTC))
        self._stop = threading.Event()
        self._listening = threading.Event()
        self._conn = None
        self._conn_lock = threading.Lock()
        self.state = "stopped"
        self.last_ok_at: datetime | None = None
        self.last_notify_at: datetime | None = None
        self.reconnects = 0
        self.thread: threading.Thread | None = None

    def _listen_connection(self):
        from backend import db
        return db.listen_connection(self._settings)

    def start(self) -> None:
        if self.thread is not None:
            return
        self.state = "reconnecting"
        self.last_ok_at = self._clock()  # events from here on are this process's to deliver
        self.thread = threading.Thread(target=self._run, name="live-listener", daemon=True)
        self.thread.start()

    def wait_listening(self, timeout: float) -> bool:
        return self._listening.wait(timeout)

    def _run(self) -> None:
        delay = self._backoff[0]
        first = True
        while not self._stop.is_set():
            conn = None
            try:
                conn = self._connect()
                with self._conn_lock:
                    self._conn = conn
                conn.execute("LISTEN " + cl.CHANNEL)
                # every LISTEN start, the first one too: from start() (or the last proven
                # pass) to here nothing was delivered; the hub accepts streams from now on
                since = (self.last_ok_at or self._clock()) - timedelta(
                    seconds=cl.CATCHUP_LOOKBACK_SECONDS)
                if not first:
                    self.reconnects += 1
                    logger.info("live: listener reconnected; catching up from %s",
                                since.isoformat())
                first = False
                self.state = "listening"
                self.last_ok_at = self._clock()
                self._listening.set()
                try:
                    self._on_reconnect(since)
                except Exception:
                    logger.exception("live: reconnect catch-up failed to start")
                delay = self._backoff[0]
                while not self._stop.is_set():
                    for n in conn.notifies(timeout=self._pass):
                        self.last_notify_at = self._clock()
                        try:
                            self._on_notify(n.payload)
                        except Exception:
                            logger.exception("live: notify handler failed")
                        if self._stop.is_set():
                            break
                    if self._stop.is_set():
                        break
                    conn.execute("SELECT 1")
                    self.last_ok_at = self._clock()
            except Exception as e:
                if self._stop.is_set():
                    break
                was_listening = self._listening.is_set()
                self.state = "reconnecting"
                self._listening.clear()
                logger.warning("live: listener connection lost (%s: %s); reconnecting in"
                               " ~%.1f s", type(e).__name__, e, delay)
                if was_listening and self._on_down is not None:
                    try:
                        self._on_down()
                    except Exception:
                        logger.exception("live: listener-down handler failed")
            finally:
                self._close(conn)
            if self._stop.is_set():
                break
            self._stop.wait(delay * random.uniform(0.7, 1.3))
            delay = min(self._backoff[1], delay * 2)
        self.state = "stopped"
        self._listening.clear()

    def _close(self, conn) -> None:
        with self._conn_lock:
            if self._conn is conn:
                self._conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.debug("live: closing the listener connection failed", exc_info=True)

    def stop(self, timeout: float = CLOSE_TIMEOUT_SECONDS) -> None:
        # Only a flag: the thread sees it at the end of its pass (<= `pass_seconds`) and
        # closes its own connection. No close() here (it races notifies()), and no
        # cancel_safe(): a cancel request does not wake a wait with no query running.
        self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout)
            if self.thread.is_alive():
                logger.warning("live: listener thread did not stop within %.0f s", timeout)
        self.state = "stopped"

    def status(self) -> dict:
        return {"state": self.state,
                "lastOkAt": self.last_ok_at.isoformat() if self.last_ok_at else None,
                "lastNotifyAt": (self.last_notify_at.isoformat()
                                 if self.last_notify_at else None),
                "reconnects": self.reconnects}


class MemoryListener:
    """The in-memory store's live events (`add_live_listener`), called after each write is
    applied, as NOTIFY delivers at commit. For tests and apps built with an injected store."""

    def __init__(self, store, on_notify: Callable[[str], None],
                 clock: Callable[[], datetime] | None = None):
        self._store = store
        self._on_notify = on_notify
        self._clock = clock or (lambda: datetime.now(UTC))
        self.state = "stopped"
        self.last_notify_at: datetime | None = None
        self._registered = False

    def start(self) -> None:
        if not self._registered:
            self._store.add_live_listener(self._forward)
            self._registered = True
        self.state = "listening"

    def _forward(self, text: str) -> None:
        if self.state == "listening":
            self.last_notify_at = self._clock()
            self._on_notify(text)

    def stop(self, timeout: float = 0) -> None:
        self.state = "stopped"

    def status(self) -> dict:
        return {"state": self.state, "lastOkAt": None,
                "lastNotifyAt": (self.last_notify_at.isoformat()
                                 if self.last_notify_at else None),
                "reconnects": 0}


# ====================================================================== shutdown hook

_shutdown_hook: Callable[[], None] | None = None


def set_shutdown_hook(fn: Callable[[], None] | None) -> None:
    """The app's way to end live streams on SIGTERM (`main._Server.handle_exit`), set in the
    lifespan (a `loop.call_soon_threadsafe(hub.begin_shutdown)`), cleared at its end."""
    global _shutdown_hook
    _shutdown_hook = fn


def run_shutdown_hook() -> None:
    """Best effort: never raises."""
    fn = _shutdown_hook
    if fn is None:
        return
    try:
        fn()
    except Exception:
        logger.warning("live: shutdown hook failed", exc_info=True)
