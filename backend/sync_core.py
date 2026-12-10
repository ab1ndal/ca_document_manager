"""Kind-aware sync helpers for the non-RFI document kinds (submittals first): the per-kind
sync lock (acquire / wait), the platform-pick re-check with the kind's switch, the run record
(sync state + `sync_runs` row, heartbeat, fence) and a batch / yield loop for one-off
backfills.

New code, not a refactor: the RFI sync (`backend/sync.py`) keeps its own `_Run`, lock waits
and backfill loops, and tests patch `backend.sync` globals, so nothing is moved out of it.
The stateless RFI helpers are imported from it unchanged (`Fenced`, `_utcnow`, `_result` as
`result`, `_pick_still_valid`, `_safe_history`). Only submittal code calls this module.
Paging (`page_verified`) lives in `backend/sources/paging.py`, not here."""
from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Callable

from backend import item_kinds
from backend.store import Store, SyncLock
from backend.sync import (PROJECT_DELETED, Fenced, ProjectGone, _pick_still_valid,
                          _safe_history, _utcnow)
from backend.sync import _result as result
from backend.version import APP_VERSION

logger = logging.getLogger(__name__)

__all__ = ["PROJECT_DELETED", "Fenced", "ProjectGone", "RunRecord", "acquire_sync_lock", "batch_loop", "pick_still_valid",
           "record_run_extras", "result", "waiting_sync_lock", "_utcnow"]

BATCH_LOOP_MAX = 1000  # batches per call: a `due` that never shrinks still ends


def _check_kind(kind: str) -> str:
    item_kinds.spec(kind)  # unknown kind -> ValueError
    return kind


def _try_lock(store: Store, project_id: str, kind: str, timeout: float | None, share=None):
    """The kind's sync lock context manager. RFIs call `try_sync_lock` exactly as today
    (no `kind=`), so stores and doubles with today's signature keep working."""
    if kind == item_kinds.RFI:
        return store.try_sync_lock(project_id, timeout=timeout)
    if share is not None:  # on the held lock's session (see `Store.try_sync_lock`)
        return store.try_sync_lock(project_id, timeout=timeout, kind=kind, share=share)
    return store.try_sync_lock(project_id, timeout=timeout, kind=kind)


def acquire_sync_lock(store: Store, project_id: str, sleep: Callable[[float], None],
                      wait: float, retry: float, *, kind: str = "rfi",
                      checkout_timeout: float | None = None, share=None):
    """(context manager, held lock) of the project's sync lock of `kind`, polling every
    `retry` seconds for up to `wait` seconds while another session holds it; (None, None) if
    it never came free. Another kind's lock never blocks it. The caller exits the context
    manager to release it (as `backend.sync.acquire_sync_lock`)."""
    _check_kind(kind)
    waited = 0.0
    while True:
        cm = _try_lock(store, project_id, kind, checkout_timeout, share)
        held = cm.__enter__()
        if held is not None:
            return cm, held
        cm.__exit__(None, None, None)
        if waited >= wait:
            return None, None
        logger.info("project %s: another session holds the %s sync lock; waiting",
                    project_id, kind)
        sleep(retry)
        waited += retry


@contextmanager
def waiting_sync_lock(store: Store, project_id: str, sleep: Callable[[float], None],
                      wait: float, retry: float, *, kind: str = "rfi",
                      checkout_timeout: float | None = None, share=None):
    """`acquire_sync_lock` as a `with` block: yields the held lock, or None if it never came
    free; released on exit. `share`: a held lock whose session takes this one too (a non-RFI
    kind; no second connection)."""
    cm, held = acquire_sync_lock(store, project_id, sleep, wait, retry, kind=kind,
                                 checkout_timeout=checkout_timeout, share=share)
    if held is None:
        yield None
        return
    try:
        yield held
    finally:
        cm.__exit__(None, None, None)


def pick_still_valid(store: Store, project_id: str, expect_platform, *,
                     kind: str = "rfi") -> bool:
    """Under the kind's sync lock: `backend.sync._pick_still_valid` (still syncable, the
    stored platform project is the one the client was built for) and, for a non-RFI kind,
    the kind still enabled for the project (a kind switched off mid-run: the next batch is
    skipped, nothing written). A deleted project (`get_project` None) is never syncable."""
    _check_kind(kind)
    if not _pick_still_valid(store, project_id, expect_platform):
        return False
    if kind == item_kinds.RFI:
        return True
    project = store.get_project(project_id)
    return bool(project) and kind in item_kinds.enabled_kinds(project)


class RunRecord:
    """The bookkeeping of one run of a kind under its held lock: the kind's sync state
    (start / heartbeat / finish) and its `sync_runs` row, as the RFI `_Run` keeps them. The
    run-history writes are best effort (never fail the run); the sync-state writes are not."""

    def __init__(self, store: Store, project_id: str, mode: str, *, item_kind: str,
                 trigger: str = "cli"):
        self.store = store
        self.pid = project_id
        self.mode = mode
        self.item_kind = _check_kind(item_kind)
        self.trigger = trigger
        self.run_id: int | None = None

    def begin(self) -> int | None:
        """Mark the kind's state `running` and insert the run row (other running rows of the
        same kind are marked interrupted; another kind's never). The run id, or None when the
        history write failed."""
        self.store.start_sync(self.pid, self.mode, item_kind=self.item_kind)
        self.run_id = _safe_history("begin", self._begin)
        return self.run_id

    def _begin(self) -> int:
        return self.store.begin_sync_run(self.pid, self.mode, self.trigger, APP_VERSION,
                                         item_kind=self.item_kind)

    def heartbeat(self) -> None:
        self.store.heartbeat(self.pid, self.mode, item_kind=self.item_kind)

    def guard(self, lock: SyncLock, credentials_version: Callable[[], object],
              gen: object) -> None:
        """Before each batch (as `_Run.guard`): heartbeat, then `Fenced` on a lost lock or a
        changed connection (`credentials_version()` != the run-start `gen`). The platform
        pick / kind switch is re-checked by the caller with `pick_still_valid`."""
        self.heartbeat()
        if not lock.alive():
            raise Fenced("sync lock lost")
        if self.store.get_project(self.pid) is None:
            raise ProjectGone("project deleted")
        if credentials_version() != gen:
            raise Fenced("ACC connection changed")

    def finish(self, status: str, counts: dict, warnings: list[str], error: str | None,
               watermark: datetime | None, durations: dict) -> dict:
        """Record the end of the run (state + run row) and return the run result
        (`backend.sync._result` shape). A full run with a watermark (verified) also restarts
        the kind's incremental window, as the RFI sync does. `finish_sync` sets
        `last_success_at` for `ok` / `warning` only."""
        self.store.finish_sync(self.pid, self.mode, status, counts, warnings, error, watermark,
                               item_kind=self.item_kind)
        if self.mode == "full" and watermark is not None:
            self.store.finish_sync(self.pid, "incremental", status, counts, warnings, None,
                                   watermark, item_kind=self.item_kind)
        changed = int((counts or {}).get("changed", 0))
        if self.run_id is not None:
            _safe_history("finish", self.store.finish_sync_run, self.run_id, status, changed,
                          counts, warnings, error, durations)
        return result(status, self.mode, counts, warnings, durations, error, self.run_id)


def record_run_extras(store: Store, project_id: str, run_result: dict,
                      acc_calls: dict[str, int], *, item_kind: str,
                      now: Callable[[], datetime] = _utcnow) -> None:
    """After a run of `item_kind`: its source calls onto the run row, and a successful full
    run prunes the project's old run rows of that kind (the RFI `_Run` keeps
    `backend.sync.record_run_extras`)."""
    _check_kind(item_kind)
    run_id = (run_result or {}).get("runId")
    if run_id is None:
        return
    _safe_history("acc calls", store.set_sync_run_acc, run_id, sum(acc_calls.values()),
                  acc_calls)
    if run_result.get("mode") == "full" and run_result.get("status") in ("ok", "warning"):
        _safe_history("prune", lambda: store.prune_sync_runs(project_id, now(),
                                                             item_kind=item_kind))


def batch_loop(due: Callable[[], list[str]], run_batch: Callable[[list[str]], dict], *,
               batch: int, yield_seconds: float, lock_factory, sleep: Callable[[float], None],
               max_batches: int = BATCH_LOOP_MAX, with_lock: bool = False) -> dict:
    """A one-off backfill: `batch` due ids at a time, each batch under a lock from
    `lock_factory()` (a context manager yielding the held lock, or None when it never came
    free), pausing `yield_seconds` with the lock released before the next batch so scheduled
    syncs and on-open refreshes get in. Each id is tried at most once per call (one still due
    after its batch failed is left to the next call).

    `run_batch(ids)` returns `{"status": "ok"|"skipped"|"error", "error", "counts" (numbers,
    summed over batches), "warnings", "tried" (default: ids)}`; a `skipped` or `error` batch
    ends the loop with that status and error. Returns `{"status": ok|warning|incomplete|
    skipped|error, "batches", "counts", "warnings", "error", "pending"}`: `incomplete` when
    the lock never came free (`error` "locked") or ids are still due at the end (`pending`,
    a fresh `due()` count). `with_lock`: `run_batch(ids, held)` gets the batch's held lock,
    to check it is still alive before writing what it read."""
    if batch < 1:
        raise ValueError("batch must be >= 1")
    counts: dict[str, int] = {}
    warnings: list[str] = []
    tried: set[str] = set()
    batches = 0

    def finish(status: str, error: str | None = None) -> dict:
        pending = len(due())
        if status in ("ok", "warning") and pending:
            status = "incomplete"
        return {"status": status, "batches": batches, "counts": counts, "warnings": warnings,
                "error": error, "pending": pending}

    while batches < max_batches:
        ids = [i for i in due() if i not in tried][:batch]
        if not ids:
            break
        if batches and yield_seconds > 0:
            sleep(yield_seconds)
        t0 = time.monotonic()
        with lock_factory() as held:
            if held is None:
                return finish("incomplete", "locked")
            out = (run_batch(ids, held) if with_lock else run_batch(ids)) or {}
        batches += 1
        tried.update(out.get("tried", ids))
        for k, v in (out.get("counts") or {}).items():
            counts[k] = counts.get(k, 0) + int(v)
        warnings.extend(out.get("warnings") or [])
        logger.info("backfill batch %d: %d ids in %d ms", batches, len(ids),
                    int((time.monotonic() - t0) * 1000))
        if out.get("status") in ("skipped", "error"):
            return finish(out["status"], out.get("error"))
    return finish("warning" if warnings else "ok")
