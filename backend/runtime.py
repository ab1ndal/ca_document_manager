"""Process runtime pieces of the API: per-project sync coordination (`SyncJob`,
`RefreshCoordinator`: syncs under the project's sync lock on daemon threads and the on-open
`views/refresh`), the database state (`DbState`: startup migrations, background re-attempts)
and the ASGI middlewares (`PrewarmOnWrite`, `CompressResponses`). The scheduler is in
`backend.scheduler`; `backend.app` re-exports all of these."""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from starlette.middleware.gzip import GZipMiddleware

from backend import db, memtrim, obs
from backend.acc import stats as acc_stats
from backend.api_deps import DB_ERRORS, iso
from backend.errors import AccAuthExpired
from backend.store import RUNNING_HEARTBEAT_SECONDS, SYNC_KINDS, error_text
from backend.sync import record_run_extras, run_sync
from backend.views import forget_generation

logger = logging.getLogger(__name__)

UTC = timezone.utc

MIGRATE_ATTEMPTS = 3
MIGRATE_DELAYS = (2, 4, 8)  # sleep after failed attempt i (the last one is not slept)
MIGRATE_RETRY_SECONDS = 30.0  # later background re-attempts while the schema is not ready

REFRESH_MAX_WAIT = 12.0
REFRESH_DEBOUNCE_SECONDS = 90.0  # on-open refreshes this close to the last start reuse its result
REFRESH_POLL_SECONDS = 0.5
RECONNECT_SYNC_ATTEMPTS = 30
# Wait at most this long for the sync lock's own pooled connection: a full sync pool means
# "cannot start now" (skip), never a long stall of the scheduler tick or a refresh.
SYNC_LOCK_CHECKOUT_TIMEOUT = 1.0
# Sync slots per document kind, process-wide: one RFI sync and one submittal sync at a time
# (a submittal run never takes the RFI slot); a second project's sync of a kind waits for the
# next tick. The sync pool is 2*N+1 connections on a Postgres server shared with other apps
# (max 50): N = the RFI slots, grown to every kind's slots plus the first-crawl slot once a
# project reads submittals (`SYNC_POOL_SIZE_ALL_KINDS`, `ProjectRegistry.grow_sync_pool`).
SYNC_SLOTS: dict[str, int] = {"rfi": 1, "submittal": 1}
MAX_CONCURRENT_SYNCS = SYNC_SLOTS["rfi"]
# One uncapped first submittal detail crawl per process (after a project's first full run;
# held outside the submittal sync slot, its batches take and release the submittal lock).
FIRST_CRAWL_SLOTS_N = 1
FIRST_CRAWL_SLOTS = threading.BoundedSemaphore(FIRST_CRAWL_SLOTS_N)
# Capped: the Postgres server is shared (max 50 connections); 5 still covers an RFI and a
# submittal run at once (2 each), the first crawl waits for a free connection.
SYNC_POOL_MAX = 5
SYNC_POOL_SIZE_ALL_KINDS = min(SYNC_POOL_MAX,
                               db.sync_pool_size(sum(SYNC_SLOTS.values()) + FIRST_CRAWL_SLOTS_N))
RECONNECT_SYNC_DELAY = 2.0


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _log_sync_done(pid: str, mode: str, res: dict, acc_calls: dict[str, int]) -> None:
    """One structured line per sync run: status, changes, step timings and ACC calls by path
    template (no ids, no error text: that can carry ACC's response body), plus the run's
    `sync_runs` id."""
    line = {"project": pid, "mode": res.get("mode") or mode, "status": res.get("status"),
            "changed": res.get("changed"), "durations_ms": res.get("durations_ms") or {},
            "acc_calls": sum(acc_calls.values()), "acc": acc_calls,
            "run_id": res.get("runId")}
    logger.info("sync done", extra={"data": line})


# what started a sync run (`sync_runs.trigger`)
TRIGGERS = ("scheduled", "on_open", "manual", "reconnect", "after_rules", "cli")
# the submittal sync profile (`sync_submittals.PROFILES`) of each trigger: scheduled runs
# are background (open pass, slice, lookups), on-open ones bounded by the call budget,
# everything a person or a CLI asked for is manual (no budget). Every trigger has one.
SUBMITTAL_PROFILE_BY_TRIGGER = {"scheduled": "background", "on_open": "on_open",
                                "manual": "manual", "reconnect": "manual",
                                "after_rules": "manual", "cli": "manual"}
assert set(SUBMITTAL_PROFILE_BY_TRIGGER) == set(TRIGGERS), "a trigger without a profile"


# ====================================================================== sync coordination

class SyncJob:
    """One sync run on a daemon thread; `done` is set when it finished (result filled in)."""

    def __init__(self, mode: str):
        self.mode = mode
        self.done = threading.Event()
        self.result: dict | None = None
        self.thread: threading.Thread | None = None
        self.started_at: datetime | None = None  # set by `RefreshCoordinator._launch`
        self.finished_at: datetime | None = None


class RefreshCoordinator:
    """One per project (kept by the registry across client rebuilds). Runs that project's syncs
    under its sync lock on daemon threads, lets callers join a running one, and serves the
    near-real-time `POST /api/projects/{pid}/views/refresh`."""

    def __init__(self, store, client, project_id: str, *,
                 now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic,
                 debounce_seconds: float = REFRESH_DEBOUNCE_SECONDS,
                 poll_seconds: float = REFRESH_POLL_SECONDS,
                 slots: threading.Semaphore | None = None,
                 platform_id: Any,
                 on_finished: Callable[[], None] | None = None,
                 kind: str = "rfi", run: Callable[..., dict] | None = None,
                 source_factory: Callable[[Any], Any] | None = None,
                 first_crawl: Callable[..., dict | None] | None = None):
        # The document kind this coordinator syncs. RFI: today's calls, unchanged (the
        # module global `run_sync`, looked up at call time, so tests can patch it). Other
        # kinds: `run(source, store, pid, mode, *, expect_platform, lock, trigger, profile,
        # open_pass, now)` (default `sync_submittals.run_submittal_sync`) over the source
        # `source_factory(client)` builds (rebuilt when the client is swapped), under the
        # kind's own lock class; after a full run ending ok / warning, `first_crawl`
        # (default `sync_submittals.first_detail_crawl`) runs outside the job and the slot.
        self.kind = kind
        self._run = run
        self.source_factory = source_factory
        self._first_crawl = first_crawl
        self.store = store
        # called (never raising) after every sync run, once its lock is released: the view
        # pre-warm (`GroupPrewarmer.kick`) rebuilds recently requested groups in the background
        self.on_finished = on_finished
        # Process-wide sync slots shared by every project's coordinator (None: unbounded). A
        # start - scheduled or user-triggered - that finds no free slot is skipped.
        self.slots = slots
        self.client = client
        # the platform project `client` was built for: every sync re-checks it (and that the
        # project is still syncable) under the sync lock. NO_PICK_CHECK: no check (tests only)
        self.platform_id = platform_id
        self.pid = project_id
        self.now = now or _utcnow
        self.sleep = sleep
        self.monotonic = monotonic
        self.debounce = timedelta(seconds=debounce_seconds)
        self.poll_seconds = poll_seconds
        self._mu = threading.Lock()
        self._job: SyncJob | None = None
        self.last_job: SyncJob | None = None  # most recently launched (diagnostics / tests)
        self.last_finished: SyncJob | None = None  # most recently finished (admin snapshot)
        self._retrying: set[str] = set()  # modes with a `start_soon` retry thread waiting
        # non-RFI kinds: the source over `client`, and the first detail crawl running now
        # (`{startedAt, batches, read, failing}`; never `_job`) / the last one's outcome
        self.source = (source_factory(client)
                       if source_factory is not None and kind != "rfi" else None)
        self._crawl: dict | None = None
        self.last_crawl: dict | None = None

    def is_running(self) -> bool:
        with self._mu:
            return self._job is not None

    def crawl_state(self) -> dict | None:
        """The first detail crawl running now (a copy), else None. Always None for RFIs."""
        with self._mu:
            return dict(self._crawl) if self._crawl is not None else None

    def snapshot(self) -> dict:
        """The running job (mode, start) and the last finished one, with its raw error text
        (the caller decides who sees it). Non-RFI kinds add `firstReadRunning` (the first
        detail crawl) and `firstRead` (its state, or the last one's outcome); the RFI
        snapshot keeps exactly `{running, mode, since, last}`."""
        with self._mu:
            job, last = self._job, self.last_finished
            crawl, last_crawl = self._crawl, self.last_crawl
        out: dict[str, Any] = {"running": job is not None,
                               "mode": job.mode if job is not None else None,
                               "since": iso(job.started_at) if job is not None else None,
                               "last": None}
        if last is not None:
            res = last.result or {}
            out["last"] = {"mode": res.get("mode") or last.mode, "status": res.get("status"),
                           "changed": res.get("changed"), "error": res.get("error"),
                           "finishedAt": iso(last.finished_at)}
        if self.kind != "rfi":
            out["firstReadRunning"] = crawl is not None
            shown = crawl if crawl is not None else last_crawl
            out["firstRead"] = dict(shown) if shown is not None else None
        return out

    def replace_client_if_idle(self, client, platform_id: Any) -> bool:
        """Swap the client (and the platform project it was built for; a non-RFI kind also
        rebuilds its source from it) only when no job and no first detail crawl is running;
        True if swapped."""
        with self._mu:
            if self._job is not None or self._crawl is not None:
                return False
            self.client, self.platform_id = client, platform_id
            if self.source_factory is not None and self.kind != "rfi":
                self.source = self.source_factory(client)
            return True

    # ------------------------------------------------------------ per-kind store calls

    def _try_lock(self):
        """The kind's sync lock: RFI = today's call (no `kind` keyword, so RFI test doubles
        with today's signature keep working), else the kind's own lock class."""
        if self.kind == "rfi":
            return self.store.try_sync_lock(self.pid, timeout=SYNC_LOCK_CHECKOUT_TIMEOUT)
        return self.store.try_sync_lock(self.pid, timeout=SYNC_LOCK_CHECKOUT_TIMEOUT,
                                        kind=self.kind)

    def _sync_state(self, mode: str) -> dict | None:
        """The kind's sync state row: RFI = today's call (no keyword), else `item_kind`."""
        if self.kind == "rfi":
            return self.store.get_sync_state(self.pid, mode)
        return self.store.get_sync_state(self.pid, mode, item_kind=self.kind)

    def _run_kind(self, client, source, platform_id, mode: str, lock,
                  allow_full_fallback: bool, trigger: str) -> dict:
        if self.kind == "rfi":
            run = self._run if self._run is not None else run_sync  # the global, at call time
            return run(client, self.store, self.pid, mode, lock=lock, now=self.now,
                       allow_full_fallback=allow_full_fallback, lookups=allow_full_fallback,
                       expect_platform=platform_id, trigger=trigger)
        run = self._run
        if run is None:
            from backend.sync_submittals import run_submittal_sync as run
        return run(source, self.store, self.pid, mode, expect_platform=platform_id,
                   lock=lock, trigger=trigger, profile=SUBMITTAL_PROFILE_BY_TRIGGER[trigger],
                   open_pass=True, now=self.now)

    def _maybe_first_crawl(self, job: SyncJob, source, platform_id) -> None:
        """After a full non-RFI run ending ok / warning (lock, slot and `_job` already
        released): the uncapped first detail crawl (it decides itself whether it is due),
        one per process at a time (`FIRST_CRAWL_SLOTS`), tracked as `_crawl`. Never
        raises."""
        res = job.result or {}
        if (self.kind == "rfi" or res.get("mode") != "full"
                or res.get("status") not in ("ok", "warning")):
            return
        if not FIRST_CRAWL_SLOTS.acquire(blocking=False):
            logger.info("first %s detail crawl %s not started: another one runs", self.kind,
                        self.pid)
            return
        crawl = self._first_crawl
        if crawl is None:
            from backend.sync_submittals import first_detail_crawl as crawl
        out: dict | None = None
        try:
            with self._mu:
                self._crawl = {"startedAt": iso(self.now()), "batches": None, "read": None,
                               "failing": None}
            out = crawl(source, self.store, self.pid, expect_platform=platform_id,
                        now=self.now, sleep=self.sleep)
        except Exception as e:  # noqa: BLE001 - a crawl never fails the coordinator
            logger.exception("first %s detail crawl %s crashed", self.kind, self.pid)
            out = {"status": "error", "error": _error_text(e)}
        finally:
            with self._mu:
                started = (self._crawl or {}).get("startedAt")
                self._crawl = None
                if out is not None:
                    counts = out.get("counts") or {}
                    self.last_crawl = {
                        "startedAt": started, "finishedAt": iso(self.now()),
                        "status": out.get("status"), "error": out.get("error"),
                        "batches": out.get("batches"),
                        "read": counts.get("detail_read"),
                        "failing": counts.get("detail_failed"),
                        "pending": out.get("pending")}
            FIRST_CRAWL_SLOTS.release()
        if out is not None and self.on_finished is not None:
            try:
                self.on_finished()
            except Exception:  # noqa: BLE001
                logger.exception("first %s detail crawl: after-sync hook failed", self.kind)

    # ------------------------------------------------------------ running syncs

    def _launch(self, mode: str, allow_full_fallback: bool,
                trigger: str = "manual") -> SyncJob | None:
        """Caller holds `_mu`. Takes a sync slot and the sync lock here and hands them to a
        daemon thread, which releases them in `finally`. None when no slot is free, another
        process holds the lock, or the lock's connection is not available within
        `SYNC_LOCK_CHECKOUT_TIMEOUT`."""
        if self.slots is not None and not self.slots.acquire(blocking=False):
            logger.info("sync %s %s not started: all sync slots busy", self.pid, mode)
            return None
        try:
            cm = self._try_lock()
            lock = cm.__enter__()
        except BaseException:
            self._release_slot()
            raise
        if lock is None:
            cm.__exit__(None, None, None)
            self._release_slot()
            return None
        job = SyncJob(mode)
        job.started_at = self.now()
        # one client (and source) + platform project for the whole run
        client, source, platform_id = self.client, self.source, self.platform_id

        def work():
            acc_before = acc_stats.calls_by_project(self.pid)
            try:
                job.result = self._run_kind(client, source, platform_id, mode, lock,
                                            allow_full_fallback, trigger)
            except BaseException as e:  # noqa: BLE001 - e.g. DB down in start/finish_sync
                logger.exception("sync %s crashed", mode)
                job.result = {"status": "error", "mode": mode, "changed": 0,
                              "error": _error_text(e)}
            finally:
                res = job.result or {}
                calls = acc_stats.diff(acc_before, acc_stats.calls_by_project(self.pid))
                # run_sync reset its run id on return: these lines join the row too
                token = obs.sync_run.set(res.get("runId"))
                try:
                    _log_sync_done(self.pid, mode, res, calls)
                    if self.kind == "rfi":  # other kinds' runs record their own extras
                        record_run_extras(self.store, self.pid, res, calls, self.now)
                except Exception:  # noqa: BLE001
                    logger.exception("sync %s: run record failed", mode)
                finally:
                    obs.sync_run.reset(token)
                try:
                    cm.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    logger.exception("sync lock release failed")
                self._release_slot()
                with self._mu:
                    try:
                        job.finished_at = self.now()
                    except Exception:  # noqa: BLE001 - diagnostics only
                        job.finished_at = _utcnow()
                    self.last_finished = job
                    if self._job is job:
                        self._job = None
                if self.on_finished is not None:
                    try:
                        self.on_finished()
                    except Exception:  # noqa: BLE001
                        logger.exception("sync %s: after-sync hook failed", mode)
                job.done.set()
                memtrim.trim("sync")  # after done: waiters never wait for it; never raises
            # lock, slot and `_job` released: the first detail crawl (non-RFI full runs)
            self._maybe_first_crawl(job, source, platform_id)

        name = f"sync-{mode}" if self.kind == "rfi" else f"sync-{self.kind}-{mode}"
        job.thread = threading.Thread(target=work, daemon=True, name=name)
        self._job = self.last_job = job
        job.thread.start()
        return job

    def _release_slot(self) -> None:
        if self.slots is not None:
            self.slots.release()

    def start(self, mode: str, *, allow_full_fallback: bool = True,
              trigger: str = "manual") -> SyncJob | None:
        """Start a sync in the background. None when one is already running (here or in
        another process)."""
        with self._mu:
            if self._job is not None:
                return None
            return self._launch(mode, allow_full_fallback, trigger)

    def start_unless_recent(self) -> tuple[SyncJob | None, bool]:
        """An incremental start, debounced like `refresh`: `(None, True)` when one started
        within the debounce window (nothing launched; its result stands), else
        `(start(...), False)`."""
        with self._mu:
            if self._job is not None:
                return None, False
            if self._debounced() is not None:
                return None, True
            return self._launch("incremental", True, "manual"), False

    def run(self, mode: str, *, allow_full_fallback: bool = True,
            trigger: str = "manual") -> dict | None:
        """Start a sync and wait for it. None when skipped because one is already running."""
        job = self.start(mode, allow_full_fallback=allow_full_fallback, trigger=trigger)
        if job is None:
            return None
        job.done.wait()
        return job.result

    def start_soon(self, mode: str, *, attempts: int = RECONNECT_SYNC_ATTEMPTS,
                   delay: float = RECONNECT_SYNC_DELAY,
                   trigger: str = "reconnect") -> SyncJob | None:
        """Start now, or keep retrying in the background while another sync holds the lock
        (e.g. a sync fenced by the reconnect is still unwinding). A retry already waiting for
        `mode` is reused (it starts after this call, so its run sees what the caller saved)."""
        job = self.start(mode, trigger=trigger)
        if job is not None:
            return job
        with self._mu:
            if mode in self._retrying:
                return None
            self._retrying.add(mode)

        def retry():
            owned = True  # this thread holds the `_retrying` mark
            try:
                for _ in range(attempts):
                    self.sleep(delay)
                    with self._mu:  # from here a new caller queues its own follow-up
                        self._retrying.discard(mode)
                        owned = False
                    try:
                        if self.start(mode, trigger=trigger) is not None:
                            return
                    except Exception:  # noqa: BLE001
                        logger.exception("background %s sync could not start", mode)
                    with self._mu:
                        if mode in self._retrying:  # another caller's retry took over
                            return
                        self._retrying.add(mode)
                        owned = True
                logger.warning("background %s sync never got the lock", mode)
            finally:
                if owned:
                    with self._mu:
                        self._retrying.discard(mode)

        threading.Thread(target=retry, daemon=True, name=f"sync-{mode}-retry").start()
        return None

    # ------------------------------------------------------------ refresh

    def refresh(self, max_wait: float = REFRESH_MAX_WAIT) -> dict:
        """`{"done": bool, "changed": int, "syncedAt": iso|null[, "error": str]}`. Runs (or
        joins, or waits for another process's) incremental delta; never a full sync. Returns
        within `max_wait` seconds of wall time and never raises."""
        box: dict[str, dict] = {}
        finished = threading.Event()

        def body():
            try:
                box["r"] = self._refresh(max_wait)
            except Exception as e:  # noqa: BLE001 - never raises to the route
                logger.warning("refresh failed: %s", e)
                box["r"] = {"done": True, "changed": 0, "syncedAt": None,
                            "error": _error_text(e)}
            finally:
                finished.set()

        threading.Thread(target=body, daemon=True, name="refresh").start()
        if not finished.wait(max_wait):
            logger.info("refresh %s: not done within %.0f s (the sync goes on)", self.pid,
                        max_wait)
            return {"done": False, "changed": 0, "syncedAt": None}
        return box["r"]

    def _refresh(self, max_wait: float) -> dict:
        deadline = self.monotonic() + max_wait
        with self._mu:
            job = self._job
            if job is None:
                cached = self._debounced()
                if cached is not None:
                    return cached
                job = self._launch("incremental", allow_full_fallback=False,
                                   trigger="on_open")
        if job is None:  # another process holds the lock
            return self._poll(deadline)
        if not job.done.wait(max(0.0, deadline - self.monotonic())):
            logger.info("refresh %s: sync still running at the deadline", self.pid)
            return {"done": False, "changed": 0, "syncedAt": self._synced_at()}
        return self._from_result(job.result or {})

    def _debounced(self) -> dict | None:
        st = self._sync_state("incremental")
        if not st or st.get("last_started_at") is None or st.get("status") == "running":
            return None
        if self.now() - st["last_started_at"] >= self.debounce:
            return None
        return self._from_state(st)

    def _running(self, st: dict | None) -> bool:
        if not st or st.get("status") != "running":
            return False
        beat = st.get("heartbeat_at") or st.get("last_started_at")
        return beat is not None and self.now() - beat <= timedelta(seconds=RUNNING_HEARTBEAT_SECONDS)

    def _poll(self, deadline: float) -> dict:
        while True:
            states = [self._sync_state(k) for k in SYNC_KINDS]
            if not any(self._running(st) for st in states):
                done = [st for st in states if st and st.get("last_finished_at")]
                if not done:
                    return {"done": True, "changed": 0, "syncedAt": None}
                return self._from_state(max(done, key=lambda st: st["last_finished_at"]))
            left = deadline - self.monotonic()
            if left <= 0:
                return {"done": False, "changed": 0, "syncedAt": self._synced_at()}
            self.sleep(min(self.poll_seconds, left))

    def _synced_at(self) -> str | None:
        try:
            st = self._sync_state("incremental") or {}
        except Exception as e:  # noqa: BLE001 - the reply goes out without a sync time
            logger.warning("refresh %s: last sync time not read: %s", self.pid,
                           type(e).__name__)
            return None
        return iso(st.get("last_success_at"))

    def _from_state(self, st: dict) -> dict:
        out = {"done": True, "changed": int((st.get("counts") or {}).get("changed") or 0),
               "syncedAt": self._synced_at()}
        if st.get("status") == "error":
            out["error"] = st.get("error") or "sync_failed"
        return out

    def _from_result(self, res: dict) -> dict:
        out = {"done": True, "changed": int(res.get("changed") or 0),
               "syncedAt": self._synced_at()}
        if res.get("status") == "error" or res.get("error"):
            out["error"] = res.get("error") or "sync_failed"
        return out


def _error_text(e: BaseException) -> str:
    if isinstance(e, DB_ERRORS):
        return "db_unavailable"
    if isinstance(e, AccAuthExpired):
        return "acc_disconnected"
    return error_text(e, limit=200)


# ====================================================================== view pre-warm

_PROJECT_WRITE = re.compile(r"^/api/projects/([^/]+)/(.+)$")
# project POSTs that write nothing views read (or whose sync kicks the pre-warm itself)
_NO_PREWARM = re.compile(r"^(views/refresh|sync|views/[^/]+/seen(/undo)?|conditions/try"
                         r"|conditions/tags/parse|audit/export"
                         # NYA columns and values, the log layout setting: no view input
                         r"|views/[^/]+/internal-values(/dismiss|/carry-forward(/undo)?)?"
                         # the tally strip (a read; listed so a POST alias never pre-warms)
                         r"|views/[^/]+/column-tally"
                         r"|internal-columns/(?!convert-to-person$)[^/]+(/archive|/restore)?"
                         r"|log-layouts"
                         # NYA cell edit locks (a heartbeat every 7 s per editor): no view input
                         r"|views/[^/]+/cell-locks(/renew|/release|/take-over)?"
                         # live presence (memory only, several a second per tab)
                         r"|views/[^/]+/presence"
                         # people and members (directory, assignments): no view input
                         r"|people(/.*)?|members(/.*)?)$")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _adds_to_view(raw: bytes, key: str = "addTo") -> bool:
    """A POST /internal-columns body with a non-empty `addTo` (it lists the new column in
    views), or a convert-to-person body with `confirm` (`key`; the preview writes nothing);
    an unreadable body counts as one (the kick is the safe side)."""
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return True
    return not isinstance(data, dict) or bool(data.get(key))


# POST paths whose body decides whether they write a view -> the deciding body key
_BODY_DECIDES = {"internal-columns": "addTo", "internal-columns/convert-to-person": "confirm"}


class PrewarmOnWrite:
    """ASGI middleware: after a successful (< 400) write to `/api/projects/{pid}/...` (a
    decision, a view or settings change, ...), `kick(pid)` - the registry's view pre-warm,
    which rebuilds that project's recently requested groups in the background. The response
    is never delayed or changed; a failing kick is logged."""

    def __init__(self, app, kick: Callable[[str], None]):
        self.app = app
        self.kick = kick

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in _WRITE_METHODS:
            return await self.app(scope, receive, send)
        m = _PROJECT_WRITE.match(scope.get("path") or "")
        if m is None or _NO_PREWARM.match(m.group(2)):
            return await self.app(scope, receive, send)
        status: list[int] = []
        # POST /internal-columns writes a view only with `addTo`, a convert only with
        # `confirm`: the body decides
        decides = (_BODY_DECIDES.get(m.group(2)) if scope.get("method") == "POST" else None)
        body: list[bytes] | None = [] if decides is not None else None
        app_receive = receive
        if body is not None:
            async def app_receive():
                message = await receive()
                if message.get("type") == "http.request":
                    body.append(message.get("body") or b"")
                return message

        def writes_views() -> bool:
            return body is None or _adds_to_view(b"".join(body), decides or "addTo")

        async def capture(message):
            if message.get("type") == "http.response.start":
                status.append(int(message.get("status") or 500))
                if status[0] < 400 and writes_views():
                    # before the client sees the answer: its next view request must read
                    # the new generation (not one cached for GENERATION_TTL_SECONDS)
                    forget_generation(m.group(1))
            await send(message)

        await self.app(scope, app_receive, capture)
        if status and status[0] < 400 and writes_views():
            try:
                self.kick(m.group(1))
            except Exception:  # noqa: BLE001
                logger.exception("view pre-warm kick failed")


_FILE_DOWNLOAD = re.compile(
    r"^/api/projects/[^/]+/(?:rfis|submittals)/[^/]+/attachments/(?:zip|file)$")


class CompressResponses:
    """ASGI middleware: gzip responses of at least `minimum_size` bytes for clients that
    accept it (the JSON views shrink several-fold), except the attachment downloads: a zip
    or an arbitrary file is streamed as is, keeping its Content-Length and costing no CPU.
    Headers such as Server-Timing pass through unchanged."""

    def __init__(self, app, minimum_size: int = 1024):
        self.app = app
        # level 6: ~half the CPU of the default 9 for ~10% more bytes (3 MB view: 24 vs 40 ms)
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=6)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or _FILE_DOWNLOAD.match(scope.get("path") or ""):
            return await self.app(scope, receive, send)
        return await self.gzip(scope, receive, send)


# ====================================================================== database state

class DbState:
    """Whether migrations ran. With an owned pool, failed startup migrations are re-attempted
    in the background (throttled) so the API recovers when the database returns."""

    def __init__(self, pool=None, *, sleep: Callable[[float], None] = time.sleep,
                 retry_seconds: float = MIGRATE_RETRY_SECONDS):
        self.pool = pool
        self.ready = pool is None
        self.sleep = sleep
        self.retry_seconds = retry_seconds
        self._last_try = -math.inf
        self._busy = threading.Lock()

    def migrate_at_startup(self) -> None:
        for attempt in range(MIGRATE_ATTEMPTS):
            try:
                db.migrate(self.pool)
                self.ready = True
                return
            except Exception as e:  # noqa: BLE001 - start anyway; /api/health reports db:false
                # A cold start often misses its first connection (Entra token + first connect
                # during the deploy overlap): a retried attempt is a WARNING, only the last an ERROR.
                if attempt < MIGRATE_ATTEMPTS - 1:
                    logger.warning("migrate attempt %d/%d failed (retrying in %s s): %s",
                                   attempt + 1, MIGRATE_ATTEMPTS, MIGRATE_DELAYS[attempt], e)
                    self.sleep(MIGRATE_DELAYS[attempt])
                else:
                    logger.error("migrate attempt %d/%d failed: %s", attempt + 1, MIGRATE_ATTEMPTS, e)
        self._last_try = time.monotonic()
        logger.error("starting without migrations; will retry in the background")

    def ensure(self) -> bool:
        """Never blocks: returns the current state, kicking off a background attempt if due."""
        if self.ready:
            return True
        if time.monotonic() - self._last_try < self.retry_seconds:
            return False
        if not self._busy.acquire(blocking=False):
            return False
        self._last_try = time.monotonic()

        def attempt():
            try:
                db.migrate(self.pool)
                self.ready = True
                logger.info("database reachable again; migrations applied")
            except Exception as e:  # noqa: BLE001
                logger.warning("background migrate failed: %s", e)
            finally:
                self._busy.release()

        threading.Thread(target=attempt, daemon=True, name="migrate-retry").start()
        return False
