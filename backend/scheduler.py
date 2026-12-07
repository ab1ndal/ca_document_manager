"""The in-process sync scheduler: per syncable project an incremental every
`SYNC_EVERY_SECONDS` in working hours and a nightly full sync, capped concurrency, per-project
back-off. Syncs run through each project's `backend.runtime.RefreshCoordinator`."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from datetime import time as dtime
from typing import Callable
from zoneinfo import ZoneInfo

from backend.runtime import MAX_CONCURRENT_SYNCS, SyncJob, _utcnow
from backend.store import INCREMENTAL_SYNC_HOURS

logger = logging.getLogger(__name__)

DEFAULT_SYNC_EVERY = 600
DEFAULT_FULL_SYNC_EVERY = 86400
# The daily full sync holds the sync lock for minutes, during which on-open refreshes cannot run
# a delta. Keep it out of the working day: only between these Pacific hours (unless it never
# ran); a missed window (e.g. host asleep) catches up in the next one.
FULL_SYNC_TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_FULL_SYNC_HOURS = (1, 5)  # [start, end) local hour
# Scheduled incremental syncs run only in working hours (Pacific). Outside them only a user's
# Sync now or on-open refresh syncs; the daily full sync keeps its own night window.
DEFAULT_INCREMENTAL_SYNC_HOURS = INCREMENTAL_SYNC_HOURS  # [start, end) local hour, store.py


BACKOFF_MAX_TICKS = 8


class _ProjectSchedule:
    """Scheduler bookkeeping for one project."""

    def __init__(self):
        self.job: SyncJob | None = None  # the last job this scheduler started, until harvested
        self.failures = 0  # consecutive failed scheduled syncs
        self.skip = 0  # ticks still to sit out (back-off)
        self.last_start = -1  # tick number of the last start (fair ordering under the cap)
        # a job running when an Admin cleared the back-off: its result is dropped, not folded
        self.ignore_job: SyncJob | None = None


FIRST_TICK_SECONDS = 60  # scheduler: first tick this long after start


class Scheduler:
    """Fixed-interval, non-blocking sync scheduler over projects. Every `every` seconds each
    project returned by `projects()` gets an incremental, or a full sync when its last full
    success is missing, or (Pacific hour in `full_hours`) before this night's window start
    (`full_every` in whole days, see `full_due`). Syncs are started with `runtime.sync.start(mode)` and never
    waited for, so one slow or failing project never delays another's start.

    Per tick and project: `"running"` (its coordinator already has a job - scheduled or a user
    refresh) or it could not start now (`start` returned None: another process holds its sync
    lock, no free sync slot, or the lock's connection was not free within
    `SYNC_LOCK_CHECKOUT_TIMEOUT` - so a tick never waits long on one project), `"backoff"`,
    `"capped"` (already `max_concurrent` projects running), `"off_hours"` (no full sync due and
    the Pacific hour is outside `incremental_hours`), `"started"`, or `"error"` (could not
    start). `run()` survives any exception from a tick.

    Back-off: the consecutive-failure count comes from the result of the last job this
    scheduler started for the project (status `"error"`, or a start that raised, is a
    failure; `"ok"`/`"warning"` resets it; `"skipped"` leaves it unchanged). After 1, 2, 3, 4+
    consecutive failures the project sits out 1, 2, 4, 8 ticks (capped at 8). Errors are logged;
    the loop never exits on its own."""

    def __init__(self, projects: Callable[[], list], store, *,
                 every: int, full_every: int, now: Callable[[], datetime] | None = None,
                 full_hours: tuple[int, int] = DEFAULT_FULL_SYNC_HOURS,
                 incremental_hours: tuple[int, int] | None = DEFAULT_INCREMENTAL_SYNC_HOURS,
                 wait: Callable[[float], bool] | None = None,
                 on_tick: Callable[[], None] | None = None,
                 max_concurrent: int = MAX_CONCURRENT_SYNCS):
        self.projects = projects
        self.store = store
        self.every = every
        self.full_every = full_every
        # whole Pacific nights between full syncs (86400 = every night; under a day = nightly)
        self.full_days = max(1, round(full_every / 86400))
        self.full_hours = full_hours
        self.incremental_hours = incremental_hours
        self.max_concurrent = max(1, int(max_concurrent))
        self.now = now or _utcnow
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait
        self._on_tick = on_tick
        self._state: dict[str, _ProjectSchedule] = {}
        self._ticks = 0
        self.thread: threading.Thread | None = None
        # Published for request threads (admin portal), guarded by `_snap_mu`; `_state` itself
        # is only ever touched on the scheduler thread.
        self._snap_mu = threading.Lock()
        self._last_tick_at: datetime | None = None
        # pid -> {"result", "failures", "skipTicks"} as of the end of the last tick
        self._last_results: dict[str, dict] = {}
        # pid -> the scheduled job this scheduler holds for it (None: none), kept current
        self._jobs: dict[str, SyncJob | None] = {}
        # pid -> the job running when the clear was requested (None: none); consumed by `tick`
        self._clear_requested: dict[str, SyncJob | None] = {}

    def full_due(self, project_id: str) -> bool:
        """Never had a full success: due now (a new project needs its data). Otherwise only
        inside `full_hours` (Pacific, DST-safe) and only when the last success is before
        today's window start, less `full_days - 1` days: once per Pacific night whatever time
        the last one finished (no drift), a missed window catches up in the next window."""
        st = self.store.get_sync_state(project_id, "full") or {}
        last = st.get("last_success_at")
        if last is None:
            return True
        now_pt = self.now().astimezone(FULL_SYNC_TZ)
        start, end = self.full_hours
        if not start <= now_pt.hour < end:
            return False
        window_start = datetime.combine(now_pt.date(), dtime(start), tzinfo=FULL_SYNC_TZ)
        return last < window_start - timedelta(days=self.full_days - 1)

    def incremental_due(self) -> bool:
        """Scheduled incrementals only inside `incremental_hours` (Pacific; None = always)."""
        if self.incremental_hours is None:
            return True
        start, end = self.incremental_hours
        return start <= self.now().astimezone(FULL_SYNC_TZ).hour < end

    def _failed(self, ps: _ProjectSchedule) -> None:
        ps.failures += 1
        ps.skip = min(2 ** (ps.failures - 1), BACKOFF_MAX_TICKS)

    def _set_job(self, pid: str, ps: _ProjectSchedule, job: SyncJob | None) -> None:
        ps.job = job
        with self._snap_mu:
            self._jobs[pid] = job

    def _harvest(self, pid: str, ps: _ProjectSchedule) -> None:
        """Fold the result of a finished scheduled job into the failure count (not the
        result of a job running when the back-off was cleared: `ignore_job`)."""
        job = ps.job
        if job is None or not job.done.is_set():
            return
        self._set_job(pid, ps, None)
        if job is ps.ignore_job:
            ps.ignore_job = None
            return
        res = job.result or {}
        status = res.get("status")
        # DEBUG: the `sync done` line (runtime) already says all of this
        logger.debug("scheduled %s sync for %s: %s, changed=%s", res.get("mode"), pid, status,
                     res.get("changed"))
        if status == "error":
            self._failed(ps)
        elif status in ("ok", "warning"):
            ps.failures = ps.skip = 0

    def _apply_clear(self, pid: str, ps: _ProjectSchedule) -> None:
        """Consume an Admin's back-off clear (after `_harvest`, before the skip check): zero
        the failures and the ticks to sit out; the job running at the request (if still
        running) is ignored when it finishes."""
        with self._snap_mu:
            if pid not in self._clear_requested:
                return
            running_then = self._clear_requested.pop(pid)
        ps.failures = ps.skip = 0
        if running_then is not None and running_then is ps.job:
            ps.ignore_job = running_then
        logger.info("project %s: scheduled sync back-off cleared", pid)

    def request_clear_backoff(self, project_id: str) -> int:
        """Ask the scheduler thread to clear the project's back-off at its next tick (after
        that tick harvested any finished job). The consecutive failures as of the last tick;
        0 (nothing requested) when there are none or the project is unknown. A scheduled job
        running now is ignored when it finishes (its failure never re-arms the back-off)."""
        with self._snap_mu:
            failures = int((self._last_results.get(project_id) or {}).get("failures") or 0)
            if failures <= 0:
                return 0
            job = self._jobs.get(project_id)
            self._clear_requested[project_id] = (
                job if job is not None and not job.done.is_set() else None)
            return failures

    def snapshot(self) -> dict:
        """A copy of what the scheduler did last (for the admin portal): settings, the last
        tick's time, and per project its last result, consecutive failures, ticks still to
        sit out and whether a back-off clear waits for the next tick."""
        with self._snap_mu:
            projects = {pid: {**r, "clearRequested": pid in self._clear_requested}
                        for pid, r in self._last_results.items()}
            last = self._last_tick_at
        return {"enabled": self.every > 0 and not self._stop.is_set(),
                "every": self.every, "fullEvery": self.full_every,
                "incrementalHours": (list(self.incremental_hours)
                                     if self.incremental_hours is not None else None),
                "fullHours": list(self.full_hours),
                "maxConcurrent": self.max_concurrent,
                "lastTickAt": last.isoformat() if last is not None else None,
                "projects": projects}

    def _publish(self, out: dict[str, str], pids: list[str]) -> None:
        """End of a tick: publish its results; projects no longer syncable are dropped."""
        results = {}
        for pid in pids:
            ps = self._state.get(pid)
            if ps is None or pid not in out:
                continue
            results[pid] = {"result": out[pid], "failures": ps.failures, "skipTicks": ps.skip}
        with self._snap_mu:
            self._last_tick_at = self.now()
            self._last_results = results
            for d in (self._jobs, self._clear_requested):
                for pid in [p for p in d if p not in self._state]:
                    del d[pid]

    def tick(self) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            if self._on_tick is not None:
                self._on_tick()
            runtimes = list(self.projects())
        except Exception:  # noqa: BLE001 - never kills the loop
            logger.exception("scheduled sync tick failed")
            return out
        self._ticks += 1
        pids = [rt.project["id"] for rt in runtimes]
        for pid in list(self._state):
            if pid not in pids:
                del self._state[pid]  # no longer syncable (published dicts: `_publish`)
        running = 0
        for rt in runtimes:
            try:
                if rt.sync.is_running():
                    running += 1
            except Exception:  # noqa: BLE001
                logger.exception("project %s: could not read sync state", rt.project.get("id"))
        # the project that started longest ago goes first, so the cap never starves one
        order = sorted(runtimes,
                       key=lambda rt: self._state.get(rt.project["id"],
                                                      _ProjectSchedule()).last_start)
        for rt in order:
            pid = rt.project["id"]
            ps = self._state.setdefault(pid, _ProjectSchedule())
            try:
                self._harvest(pid, ps)
                self._apply_clear(pid, ps)
                if rt.sync.is_running():
                    out[pid] = "running"
                    continue
                if ps.skip > 0:
                    ps.skip -= 1
                    out[pid] = "backoff"
                    continue
                if running >= self.max_concurrent:
                    out[pid] = "capped"
                    continue
                if self.full_due(pid):
                    mode = "full"
                elif self.incremental_due():
                    mode = "incremental"
                else:
                    out[pid] = "off_hours"  # only a user's Sync now / on-open refresh syncs
                    continue
                job = rt.sync.start(mode, trigger="scheduled")
                if job is None:  # lock held elsewhere / no free slot / lock checkout timed out
                    logger.info("scheduled %s sync for %s not started now", mode, pid)
                    out[pid] = "running"
                    continue
                self._set_job(pid, ps, job)
                ps.last_start = self._ticks
                running += 1
                out[pid] = "started"
            except Exception:  # noqa: BLE001 - one project never blocks the others
                logger.exception("scheduled sync for %s could not start", pid)
                self._failed(ps)
                out[pid] = "error"
        try:
            self._publish(out, pids)
        except Exception:  # noqa: BLE001 - diagnostics never break a tick
            logger.exception("scheduler snapshot not published")
        return {rt.project["id"]: out[rt.project["id"]]
                for rt in runtimes if rt.project["id"] in out}

    def run(self) -> None:
        # First tick soon after start: every deploy/restart would otherwise postpone sync by a
        # whole interval (or forever, with restarts closer together than `every`).
        delay = min(self.every, FIRST_TICK_SECONDS)
        while not self._wait(delay):
            delay = self.every
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop never exits on its own
                logger.exception("scheduled sync tick crashed")

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, daemon=True, name="sync-scheduler")
        self.thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout)
