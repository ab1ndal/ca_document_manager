"""The NYA firm list's refresh from Microsoft Entra (plan Task 2b, R2.4).

`FirmDirectoryRefresher.run` reads every Entra user through `GraphDirectory` under the lease row
(`firm_directory_sync`; one run at a time across app instances), renewing the lease after every
page and just before the apply; plans with `entra_people.plan_refresh` and applies the plan in one
fenced transaction (`Store.apply_firm_refresh`). A failure anywhere applies nothing: a Graph
error is recorded as its code, anything else as `refresh_failed`, a lost lease as a `warning`
with `lease_lost`. `run_csv` does the same from the Entra admin center's "Download users" file
(a preview first; never complete, so nobody is marked missing); it works with
`FIRM_DIRECTORY_SOURCE=off`.

`FirmRefreshLoop` (started by the app lifespan only when `FIRM_DIRECTORY_SOURCE=graph`) checks
every 15 minutes whether the daily refresh is `due` (Pacific hour >= FIRM_DIRECTORY_REFRESH_HOUR,
not yet succeeded today, at most hourly after a failure). Results, logs and counts hold numbers
and codes only: never names, emails or object ids.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal
from zoneinfo import ZoneInfo

from backend.entra_directory import GraphDirectory, GraphError
from backend.entra_people import parse_users_csv, plan_counts, plan_refresh
from backend.store import FIRM_LEASE_SECONDS, SYNC_TZ_NAME

log = logging.getLogger(__name__)

PACIFIC = ZoneInfo(SYNC_TZ_NAME)
LOOP_EVERY_S = 900  # the loop's due check
ERROR_RETRY = timedelta(hours=1)  # after a failed run, retried at most once an hour
STALE_AFTER = timedelta(hours=36)  # /api/admin/health firmDirectory.stale
GRAPH_DEADLINE_S = 240.0
SAMPLE_MAX = 50  # names shown in a CSV preview, per list
SYSTEM_BY = "system"
TRIGGERS = ("schedule", "admin", "cli", "csv")


class _LeaseLost(Exception):
    pass


def _log_failure(what: str, e: BaseException) -> None:
    """An unexpected refresh failure, logged by its type and SQLSTATE only: a database error's
    text and DETAIL line can hold a UPN, an email or an object id (logs carry codes and counts
    only)."""
    log.error("%s: %s sqlstate=%s", what, type(e).__name__, getattr(e, "sqlstate", None))


def new_holder() -> str:
    """A lease holder naming this host and process (never a person)."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _parse(value) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def due(state: dict, *, now: datetime, hour: int, source: str) -> bool:
    """Whether the daily Entra refresh should run now: Graph on, no lease running, the Pacific
    hour reached, not yet succeeded on today's Pacific date, and not within an hour of a failed
    run (`lastError` set: an error or a lost lease)."""
    if source != "graph" or state.get("running"):
        return False
    local = now.astimezone(PACIFIC)
    if local.hour < hour:
        return False
    last_ok = _parse(state.get("lastSuccessAt"))
    if last_ok is not None and last_ok.astimezone(PACIFIC).date() >= local.date():
        return False
    finished = _parse(state.get("lastFinishedAt"))
    if state.get("lastError") and finished is not None and now - finished < ERROR_RETRY:
        return False
    return True


def health(state: dict, *, source: str, now: datetime) -> dict:
    """`/api/admin/health.firmDirectory` (codes and numbers only)."""
    last_ok = _parse(state.get("lastSuccessAt"))
    return {"source": source, "running": bool(state.get("running")),
            "lastStatus": state.get("lastStatus"), "lastError": state.get("lastError"),
            "lastSuccessAt": state.get("lastSuccessAt"),
            "lastFinishedAt": state.get("lastFinishedAt"),
            "counts": dict(state.get("lastCounts") or {}),
            "stale": source == "graph" and (last_ok is None or now - last_ok > STALE_AFTER)}


def _user_name(u) -> str:
    return (u.display_name or f"{u.given_name} {u.surname}".strip()) or "(no name)"


def _row_name(r) -> str:
    return (r.display_name or f"{r.given_name} {r.surname}".strip()) or "(no name)"


class FirmDirectoryRefresher:
    """Runs one refresh at a time (lease), from Graph (`run`) or a CSV (`run_csv`)."""

    def __init__(self, store, directory_factory: Callable[[], GraphDirectory], settings, *,
                 now: Callable[[], datetime] | None = None, holder: str | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 deadline_s: float = GRAPH_DEADLINE_S):
        self.store = store
        self.directory_factory = directory_factory
        self.settings = settings
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._holder = holder
        self._clock = clock
        self._deadline_s = deadline_s

    @property
    def domains(self) -> frozenset[str]:
        return frozenset(getattr(self.settings, "firm_email_domains", frozenset()) or ())

    def _claim(self, trigger: str) -> str | None:
        holder = self._holder or new_holder()
        if not self.store.claim_firm_refresh(holder, lease_seconds=FIRM_LEASE_SECONDS,
                                             trigger=trigger):
            log.debug("firm_refresh skipped: running (trigger=%s)", trigger)
            return None
        return holder

    def _renew(self, holder: str) -> None:
        if not self.store.renew_firm_refresh(holder, FIRM_LEASE_SECONDS):
            raise _LeaseLost()

    def _apply(self, holder: str, plan, *, source: str, by: str) -> dict:
        self._renew(holder)
        applied = self.store.apply_firm_refresh(plan, holder=holder, source=source, by=by)
        if applied.get("status") != "applied":
            raise _LeaseLost()
        return applied

    def _log(self, status: str, trigger: str, pages: int, counts: dict, started: float) -> None:
        log.info("firm_refresh status=%s trigger=%s pages=%d adds=%d links=%d updates=%d"
                 " missing=%d ms=%d", status, trigger, pages, counts.get("adds", 0),
                 counts.get("links", 0), counts.get("updates", 0), counts.get("missing", 0),
                 int((self._clock() - started) * 1000))

    def run(self, *, trigger: Literal["schedule", "admin", "cli"], by: str,
            on_plan: Callable[[object, list], None] | None = None) -> dict:
        """One Graph refresh -> `{status: ok|warning|error|skipped, counts, warnings, error}`
        (`skipped` with `reason` `running` (another holder) or `graph_off`). `on_plan(plan,
        users)` runs before the apply (people_cli prints the plan it applies)."""
        if trigger not in ("schedule", "admin", "cli"):
            raise ValueError(f"unknown trigger {trigger!r}")
        if trigger != "cli" and getattr(self.settings, "firm_directory_source", "off") != "graph":
            return {"status": "skipped", "reason": "graph_off"}
        holder = self._claim(trigger)
        if holder is None:
            return {"status": "skipped", "reason": "running"}
        started = self._clock()
        pages = 0
        finished = False
        try:
            directory = self.directory_factory()
            result = directory.list_users(
                priority="high" if trigger == "admin" else "low",
                deadline_s=self._deadline_s, on_page=lambda n: self._renew(holder),
                on_wait=lambda: self._renew(holder))
            pages = result.pages
            plan = plan_refresh(self.store.firm_refresh_rows(), result.users,
                                complete=result.complete, domains=self.domains, source="graph",
                                skipped=result.skipped)
            if on_plan is not None:
                on_plan(plan, result.users)
            applied = self._apply(holder, plan, source="entra", by=by)
            status = "warning" if plan.warnings or plan.ambiguous else "ok"
            counts = {**plan_counts(plan), "written": dict(applied.get("counts") or {}),
                      "pages": pages}
            out = {"status": status, "counts": counts, "warnings": list(plan.warnings),
                   "error": None}
            finished = self.store.finish_firm_refresh(holder, status=status, counts=counts)
            if not finished:  # the lease ran out between the apply and here: still applied
                self.store.record_firm_refresh_outcome(status)
                finished = True
            self._log(status, trigger, pages, counts.get("written", {}), started)
            return out
        except _LeaseLost:
            out = {"status": "warning", "counts": {}, "warnings": [], "error": "lease_lost"}
            self.store.record_firm_refresh_outcome("warning", "lease_lost")
            finished = True
            self._log("lease_lost", trigger, pages, {}, started)
            return out
        except GraphError as e:
            out = {"status": "error", "counts": {"pages": pages}, "warnings": [],
                   "error": e.code}
            if not self.store.finish_firm_refresh(holder, status="error",
                                                  counts=out["counts"], error=e.code):
                self.store.record_firm_refresh_outcome("error", e.code)
            finished = True
            self._log(e.code, trigger, pages, {}, started)
            return out
        except Exception as e:  # noqa: BLE001 - logged by type and SQLSTATE only
            _log_failure("firm_refresh failed (trigger=%s)" % trigger, e)
            return {"status": "error", "counts": {"pages": pages}, "warnings": [],
                    "error": "refresh_failed"}
        finally:
            if not finished:
                self._finish_quietly(holder, "refresh_failed")

    def _finish_quietly(self, holder: str, error: str) -> None:
        try:
            self.store.finish_firm_refresh(holder, status="error", counts={}, error=error)
        except Exception:  # noqa: BLE001 - the lease then expires on its own (2 min)
            log.exception("firm_refresh could not release its lease")

    def _csv_plan(self, csv):
        skipped = Counter(reason for _line, reason in csv.skipped)
        return plan_refresh(self.store.firm_refresh_rows(), csv.users, complete=False,
                            domains=self.domains, source="csv", fields=csv.fields,
                            skipped=dict(skipped))

    def _preview(self, csv, plan) -> dict:
        names = {r.id: _row_name(r) for r in self.store.firm_refresh_rows()} \
            if plan.disabled else {}
        return {"counts": plan_counts(plan), "users": len(csv.users),
                "warnings": sorted(set(plan.warnings) | set(csv.warnings)),
                "adds": sorted(_user_name(u) for u in plan.adds)[:SAMPLE_MAX],
                "disabled": sorted(names.get(rid, "(no name)") for rid in plan.disabled)
                [:SAMPLE_MAX],
                "skippedLines": [{"line": line, "reason": reason}
                                 for line, reason in csv.skipped[:SAMPLE_MAX]],
                "ignoredColumns": list(csv.ignored_columns)}

    def run_csv(self, data: bytes, *, by: str, confirm: bool) -> dict:
        """The Entra admin center's users file. `confirm=False`: `{status: "preview", preview}`
        (counts + up to 50 names of new and newly disabled people; writes nothing). `confirm`:
        under the lease, re-planned from the file and the current rows and applied ->
        `{status, preview, applied, warnings, error}` (`preview` = the re-planned one, so the UI
        can say when the list changed since the check), or `skipped` `running`. A file that
        is not a users download raises `entra_people.CsvFormatError`."""
        csv = parse_users_csv(data)
        if not confirm:
            return {"status": "preview", "preview": self._preview(csv, self._csv_plan(csv))}
        holder = self._claim("csv")
        if holder is None:
            return {"status": "skipped", "reason": "running"}
        started = self._clock()
        finished = False
        try:
            plan = self._csv_plan(csv)
            preview = self._preview(csv, plan)
            applied = self._apply(holder, plan, source="csv", by=by)
            status = "warning" if preview["warnings"] or plan.ambiguous else "ok"
            counts = {**plan_counts(plan), "written": dict(applied.get("counts") or {})}
            finished = self.store.finish_firm_refresh(holder, status=status, counts=counts)
            if not finished:
                self.store.record_firm_refresh_outcome(status)
                finished = True
            self._log(status, "csv", 0, counts["written"], started)
            return {"status": status, "preview": preview, "applied": counts["written"],
                    "warnings": preview["warnings"], "error": None}
        except _LeaseLost:
            self.store.record_firm_refresh_outcome("warning", "lease_lost")
            finished = True
            self._log("lease_lost", "csv", 0, {}, started)
            return {"status": "warning", "preview": None, "applied": {}, "warnings": [],
                    "error": "lease_lost"}
        except Exception as e:  # noqa: BLE001 - logged by type and SQLSTATE only
            _log_failure("firm_refresh csv failed", e)
            return {"status": "error", "preview": None, "applied": {}, "warnings": [],
                    "error": "refresh_failed"}
        finally:
            if not finished:
                self._finish_quietly(holder, "refresh_failed")


class FirmRefreshLoop:
    """The daily refresh: a daemon thread checking `due` every `every` seconds. Never raises;
    skips (no store call) until `ready()` (migrations done)."""

    def __init__(self, refresher: FirmDirectoryRefresher, store, settings, *,
                 every: float = LOOP_EVERY_S, ready: Callable[[], bool] = lambda: True,
                 now: Callable[[], datetime] | None = None):
        self.refresher = refresher
        self.store = store
        self.settings = settings
        self.every = every
        self.ready = ready
        self.now = now or refresher.now
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> dict | None:
        """One due check (and run); the run's result, or None."""
        try:
            if not self.ready():
                log.debug("firm_refresh loop: database not ready")
                return None
            state = self.store.firm_refresh_state()
            if not due(state, now=self.now(), hour=self.settings.firm_directory_refresh_hour,
                       source=self.settings.firm_directory_source):
                return None
            return self.refresher.run(trigger="schedule", by=SYSTEM_BY)
        except Exception:  # noqa: BLE001 - the loop outlives any failure
            log.exception("firm_refresh loop tick failed")
            return None

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.every)

    def start(self) -> "FirmRefreshLoop":
        self._thread = threading.Thread(target=self._run, daemon=True, name="firm-refresh")
        self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)


def start_loop(refresher: FirmDirectoryRefresher, store, settings, *,
               ready: Callable[[], bool] = lambda: True,
               every: float = LOOP_EVERY_S) -> FirmRefreshLoop | None:
    """The loop, started, when `FIRM_DIRECTORY_SOURCE=graph`; else None (no thread)."""
    if getattr(settings, "firm_directory_source", "off") != "graph":
        return None
    return FirmRefreshLoop(refresher, store, settings, every=every, ready=ready).start()
