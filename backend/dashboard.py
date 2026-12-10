"""Response dashboard service: per-RFI facts (`dashboard_metrics.build_fact`) for a project or
a saved view, memoised per RFI (`DASHBOARD_MEMOS`, row version + decision) and cached per view
generation (`DASHBOARD_FACTS`); the payload (`summarize`, any `weeks` / `detail`) is computed
per request and never cached. Reads the store only; `views` never imports this module."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from backend import internal_columns as ic
from backend import review_time, rfi_rounds
from backend import views as views_mod
from backend.dashboard_metrics import (ACC_ASSIGNEE, BAD_PERSON_VALUE, RESPONDER_INITIALS,
                                       WEEK_CHOICES, build_fact, summarize)
from backend.internal_overlay import people_map
from backend.views import (FOREGROUND_BUILDS, GROUP_BUILD_WAIT_SECONDS, PT, GroupResultCache,
                           RowMemoCache, ViewService, status_words)

log = logging.getLogger("backend.dashboard")

WARN_EARLIER_ACCOUNT = ("Some answers were made through an ACC account that is no longer "
                        "connected; response numbers are not shown")
DIMENSIONS = (ACC_ASSIGNEE, RESPONDER_INITIALS)

DASHBOARD_MEMO_MAX = 4
DASHBOARD_MEMOS = RowMemoCache(DASHBOARD_MEMO_MAX)
DASHBOARD_FACTS_MAX = 4
DASHBOARD_FACTS = GroupResultCache(DASHBOARD_FACTS_MAX)
_FALLBACK_WAIT_MAX_SECONDS = 60.0


def _row_id(rfi) -> str | None:
    """The table row id of a (possibly review-round) row: the round's row key
    (`rfi_rounds.row_key`; round 1 = the bare RFI id), else the RFI id."""
    rv = getattr(rfi, "round_view", None)
    return rv.key if rv is not None else rfi.data.get("id")


def _round_inputs(rfi, received: dict, spec) -> tuple[dict, Any, Any]:
    """(data, received at, reason) one fact is built from. A review-round row (`rfi_rounds`):
    its own Received (round 2 on: the round's; round 1: the RFI's), the row's data with only
    the responses created in the round's window (so Responded / response time are the
    round's; none in a current round the log has not confirmed, `RoundView.answer_unknown`),
    `id` = the row key (facts and side-sheet links name the row). Any other RFI: unchanged."""
    rv = getattr(rfi, "round_view", None)
    if rv is None:
        at, why = ViewService.received_source(rfi.data, received, spec)
        if rfi_rounds.row_answer_unknown(rfi):  # an unconfirmed current round's plain row
            return {**rfi.data, "responses": []}, at, why
        return rfi.data, at, why
    if rv.round_no > 1:
        at, why = rv.received, None
    else:
        at, why = ViewService.received_source(rv.rfi_data, received, spec)
    # a current round only the sync saw (not confirmed by the log): no NYA answer counts yet
    resp = [] if rv.answer_unknown else [
        r for r in rv.rfi_data.get("responses") or [] if isinstance(r, dict)
        and rfi_rounds.in_window(r.get("createdAt"), rv.start, rv.end)]
    number = rfi.data.get("customIdentifier")
    if rv.round_no > 1 and number:  # the row's name in the side sheets: "4487.1 (reopened)"
        number = rfi_rounds.round_label(number, rv.round_no)
    return ({**rfi.data, "id": rv.key, "responses": resp, "customIdentifier": number},
            at, why)


class _Facts:
    """One cached facts build: the facts, the build's warnings, the project-wide "With NYA
    now" count, the connected NYA account, how it was built (for the timing log) and the
    Person column's teams (rfi id -> ids, lead first; None without a Person column)."""
    __slots__ = ("facts", "warnings", "project_with_nya", "evaluated", "reused", "kind",
                 "user_id", "engineers", "overdue_by")

    def __init__(self, facts, warnings, project_with_nya, evaluated, reused, kind, user_id,
                 engineers=None, overdue_by=review_time.OVERDUE_BY_DEFAULT):
        self.overdue_by = overdue_by  # the due date the facts' `due_day` is (project setting)
        self.user_id = user_id
        self.engineers = engineers
        self.facts = facts
        self.warnings = warnings
        self.project_with_nya = project_with_nya
        self.evaluated = evaluated
        self.reused = reused
        self.kind = kind


class DashboardService:
    def __init__(self, views: ViewService, now: Callable[[], datetime] | None = None):
        self.views = views
        self.store = views.store
        self.project_id = views.project_id
        self.now = now or views.now

    # ------------------------------------------------------------------ facts

    def person_columns(self) -> list[dict]:
        """The project's live project-scope Person columns, in column order (never found by
        a name)."""
        return [c for c in self.store.list_internal_columns(self.project_id, kind="rfi")
                if c.get("type") == "person" and c.get("scope") == "project"
                and c.get("archivedAt") is None]

    def engineers(self, column: dict | None) -> dict[str, tuple[str, ...]] | None:
        """The Person column's teams: rfi id -> its ids, lead first (one read). A value that
        is not an id list counts as "Unknown person" (one WARNING, never the value)."""
        if column is None:
            return None
        out: dict[str, tuple[str, ...]] = {}
        bad = 0
        for cell in self.store.internal_column_values(self.project_id, column["id"]):
            value = cell.get("value")
            ids = ic.stored_person_ids(value)
            malformed = not isinstance(value, (list, str)) or any(
                not ic.PERSON_ID_RE.match(i) for i in ids) or (
                isinstance(value, list) and len(ids) != len(value))
            if malformed:
                bad += 1
                ids = [i for i in ids if ic.PERSON_ID_RE.match(i)] + [BAD_PERSON_VALUE]
            if ids:
                out[cell["rfiId"]] = tuple(dict.fromkeys(ids))
        if bad:
            log.warning("dashboard %s: %d Person value(s) of column %s are not id lists",
                        self.project_id, bad, column["id"])
        return out

    def _build(self, view: dict | None, user, gen: str, *, snapshot: bool = True,
               person_column: dict | None = None) -> _Facts:
        v = self.views
        inp = v.dashboard_members(view, user, gen, snapshot=snapshot)
        ctx, cctx = inp.ctx, inp.cctx
        user_id = ctx["user_id"]
        spec = v.received_spec(cctx)
        earlier = frozenset(a for a in self.store.nya_seen_accounts(self.project_id)
                            if a != user_id)
        since = self.store.conditions_since(self.project_id)
        # the due date "overdue" counts against (project setting) and the RFI review time
        overdue_by = ctx.get("overdue_by") or review_time.OVERDUE_BY_DEFAULT
        rt = ctx.get("review_time")
        versions = inp.versions
        memo = None
        if versions is not None:
            key = (id(v._cache_store), self.project_id, view["id"] if view else None)
            context = v.memo_context(gen, ctx, cctx, dated=view is not None) + (
                spec[1], user_id, tuple(sorted(earlier)), since, overdue_by, rt)
            memo = DASHBOARD_MEMOS.get(key, context, v._cache_store)
        results: list[Any] = []
        todo: list[int] = []
        keys: dict[int, tuple] = {}
        for i, rfi in enumerate(inp.rows):
            rid = _row_id(rfi)
            got = views_mod._MISS
            if memo is not None and rid and versions.get(rid) is not None:
                d = inp.decisions.get(rfi.data.get("id"))  # decisions are per RFI
                rkey = (versions[rid], None if d is None else (d.decision, d.version, d.signature))
                got = memo.get(rid, rkey)
                if got is views_mod._MISS:
                    keys[i] = (rid, rkey)
            results.append(got)
            if got is views_mod._MISS:
                todo.append(i)
        chosen = []
        for i in todo:
            rfi = inp.rows[i]
            results[i] = None
            if inp.plan is not None:
                sel = v._select(rfi, inp.plan, inp.decisions, inp.saved, [])
                if sel is None or sel[0] not in ("items", "review"):
                    continue  # not listed, or rejected: not counted
            chosen.append(i)
        if chosen:
            received = self.store.rfi_received(self.project_id,
                                               sorted({inp.rows[i].data["id"] for i in chosen}))
            people = self.store.get_people(self.project_id) or {}
            for i in chosen:
                rfi = inp.rows[i]
                data, at, why = _round_inputs(rfi, received.get(rfi.data["id"]) or {}, spec)
                results[i] = build_fact(
                    data, received_at=at, received_reason=why, view_group=rfi.view_group,
                    became_candidate_at=rfi.became_candidate_at,
                    first_seen_at=rfi.first_seen_at, conditions_since=since, user_id=user_id,
                    people=people, earlier_accounts=earlier, overdue_by=overdue_by,
                    review_time=rt)
        if memo is not None:
            memo.put_many(((rid, rkey, results[i]) for i, (rid, rkey) in keys.items()),
                          versions)
        facts = tuple(f for f in results if f is not None)
        kind = "full" if memo is None or len(todo) == len(inp.rows) else "incremental"
        return _Facts(facts, list(inp.warnings), inp.group_counts.get(1, 0), len(todo),
                      len(inp.rows) - len(todo), kind, user_id,
                      self.engineers(person_column), overdue_by)

    def _facts(self, view: dict | None, user, gen: str, *, person_column: dict | None = None,
               extra_key: tuple = ()) -> tuple[_Facts, bool]:
        """(facts, built here) through `DASHBOARD_FACTS` (single flight per key). `extra_key`
        = (Person column id, `Store.internal_stamp`): Person values are no view input, so an
        assignment rebuilds the facts list (every memo row still a hit) without moving the
        generation."""
        v = self.views
        key = (id(v._cache_store), self.project_id, view["id"] if view else None,
               v._ctx_key(gen, "dashboard"), *extra_key,
               bool(getattr(user, "is_admin", False)))

        def build_and_put(flight) -> _Facts:
            try:
                with FOREGROUND_BUILDS:
                    built = self._build(view, user, gen, person_column=person_column)
                DASHBOARD_FACTS.put(key, v._cache_store, built)
                return built
            finally:
                DASHBOARD_FACTS.release(key, flight)

        start = time.monotonic()
        while True:
            got = DASHBOARD_FACTS.get(key)
            if got is not None:
                return got, False
            flight, mine = DASHBOARD_FACTS.claim(key)
            if mine:
                return build_and_put(flight), True
            left = GROUP_BUILD_WAIT_SECONDS - (time.monotonic() - start)
            if left > 0 and flight.done.wait(left):
                continue
            if DASHBOARD_FACTS.take_fallback(key, flight):
                return build_and_put(flight), True
            flight.done.wait(_FALLBACK_WAIT_MAX_SECONDS)

    # ------------------------------------------------------------------ payload

    def summary(self, view_id: str | None, user, *, weeks: int = 26, detail: bool = False,
                can_see_people: bool = False, snapshot: bool = True,
                person_column: str | None = None) -> dict:
        """The dashboard payload (Spec "Metrics"). ValueError("invalid_weeks") for a window
        not in `WEEK_CHOICES`, then ValueError("invalid_person_column") for a `person_column`
        that is not one of `person_columns` (None: the first); NotFound for an unknown view
        or another user's private one. `snapshot` False (the firm builder): rows read
        directly, no memo, the facts not put in `DASHBOARD_FACTS` (only `FIRM_HEADLINES` is
        written)."""
        if weeks not in WEEK_CHOICES:
            raise ValueError("invalid_weeks")
        # no people numbers (the firm headlines build): no Person column read at all
        pcols = self.person_columns() if can_see_people else []
        if person_column is not None:
            column = next((c for c in pcols if c["id"] == person_column), None)
            if column is None:
                raise ValueError("invalid_person_column")
        else:
            column = pcols[0] if pcols else None
        t0 = time.perf_counter()
        v = self.views
        gen = v._generation()  # once, before the view read: never cache older reads as newer
        view = v.dashboard_view(view_id, user)
        extra_key = ((column["id"], self.store.internal_stamp(self.project_id))
                     if column is not None else ())
        if snapshot:
            built, mine = self._facts(view, user, gen, person_column=column,
                                      extra_key=extra_key)
        else:
            built, mine = self._build(view, user, gen, snapshot=False,
                                      person_column=column), True
        facts = built.facts
        warnings = list(built.warnings)
        sync = self.store.sync_health(self.project_id)
        stale = v.stale_warning(sync)
        if stale is not None:
            warnings.append(stale)
        earlier = any(f.earlier_account_response for f in facts)
        has_user = built.user_id is not None
        attributable = has_user and not earlier
        if has_user and earlier:
            warnings.append(WARN_EARLIER_ACCOUNT)
        now = self.now()
        today = now.astimezone(PT).date()
        engineers = built.engineers
        labels = None
        if can_see_people and engineers:  # labels per request: a rename shows at once
            labels = people_map(self.store, self.project_id,
                                [i for team in engineers.values() for i in team
                                 if i != BAD_PERSON_VALUE], column=column["id"])
        body = summarize(facts, today=today, weeks=weeks, dimensions=list(DIMENSIONS),
                         detail=detail, can_see_people=can_see_people,
                         attributable=attributable, status_label=status_words,
                         project_with_nya_now=built.project_with_nya,
                         engineers=engineers if column is not None else None,
                         engineer_column=column, engineer_labels=labels)
        if can_see_people:
            body["personColumns"] = [{"id": c["id"], "name": c["name"]} for c in pcols]
        ms = (time.perf_counter() - t0) * 1000
        how = "hit" if not mine else (f"{built.kind}: {built.evaluated} evaluated, "
                                      f"{built.reused} reused")
        log.info("dashboard %s view %s: %d facts, %.1f ms (%s)", self.project_id,
                 view_id or "-", len(facts), ms, how)
        meta_scope = ({"view": None} if view is None
                      else {"view": view["id"], "name": view.get("name")})
        out = {"generatedAt": now.astimezone(timezone.utc).isoformat(),
               "today": today.isoformat(), "weeks": weeks, "scope": meta_scope,
               "dataAsOf": sync.get("lastIncrementalSuccessAt"),
               "warnings": warnings, **body,
               # the due date "overdue", "due today / soon" and "on time" count against
               "overdueBy": built.overdue_by,
               "durationMs": round((time.perf_counter() - t0) * 1000, 1)}
        if view is None and weeks == FIRM_WEEKS and not getattr(user, "is_admin", False):
            # the firm overview's row (non-admin only: admin-only warnings never reach it)
            FIRM_HEADLINES.put(v._cache_store, self.project_id, gen, today, out)
        return out


# ---------------------------------------------------------------- firm response numbers

FIRM_WEEKS = 26


class FirmHeadlines:
    """Per (cache store, project): {gen, today (PT day), headline, at, error}. Filled by every
    non-admin project-scope 26-week summary and by the firm builder; read by
    `GET /api/admin/responses`. A few hundred bytes per project, bounded by the projects."""

    def __init__(self):
        self._mu = threading.Lock()
        self._items: dict[tuple, dict] = {}

    def put(self, cache_store, pid: str, gen: str, today, summary: dict) -> None:
        from backend import admin_portal  # it imports this module: no cycle at import

        entry = {"gen": gen, "today": today, "headline": admin_portal.firm_headline(summary),
                 "at": time.time(), "error": None}
        with self._mu:
            self._items[(id(cache_store), pid)] = entry

    def put_error(self, cache_store, pid: str, code: str) -> None:
        """A failed build: the last good headline (if any) stays, marked with the error."""
        with self._mu:
            key = (id(cache_store), pid)
            old = self._items.get(key) or {"gen": None, "today": None, "headline": None}
            self._items[key] = {**old, "error": code, "at": time.time()}

    def get(self, cache_store, pid: str) -> dict | None:
        with self._mu:
            got = self._items.get((id(cache_store), pid))
            return dict(got) if got is not None else None

    def clear(self) -> None:
        with self._mu:
            self._items.clear()


FIRM_HEADLINES = FirmHeadlines()


def _firm_viewer():
    from backend.auth import User

    return User(oid="firm-headlines", upn="firm-headlines@internal", name="Firm overview",
                is_admin=False)


# a fixed non-admin user: the headline is the same whoever asks for it
FIRM_VIEWER = _firm_viewer()


class FirmBuilder:
    """One daemon thread per process building firm headlines, one project at a time; a
    `request` while it runs only adds project ids to its queue (deduplicated). Each build
    waits for request builds (`FOREGROUND_BUILDS.wait_idle`), reads through the pre-warm
    store when there is one, bypasses every view / dashboard cache
    (`summary(..., snapshot=False)`) and writes only `FIRM_HEADLINES`."""

    def __init__(self):
        self._mu = threading.Lock()
        self._queue: list[str] = []
        self._current: str | None = None  # the project being built (never queued twice)
        self._registry = None
        self._thread: threading.Thread | None = None
        # True from the start of a worker until it leaves its loop (cleared under _mu, so a
        # request never sees a worker that will not pick up its pid)
        self._running = False
        self._daily: dict[str, Any] = {}  # pid -> the PT day `daily` last queued it
        self.builds = 0

    @property
    def busy(self) -> bool:
        with self._mu:
            return bool(self._queue) or self._running

    def queued(self) -> list[str]:
        with self._mu:
            return list(self._queue)

    def request(self, registry, pids) -> None:
        """Queue `pids` (deduplicated) and start the thread unless it runs."""
        with self._mu:
            self._registry = registry
            for pid in pids:
                if pid not in self._queue and pid != self._current:
                    self._queue.append(pid)
            if not self._queue or self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._run, name="firm-headlines",
                                            daemon=True)
            try:
                self._thread.start()
            except BaseException:
                self._running = False
                raise

    def daily(self, registry, pid: str, today) -> bool:
        """Queue `pid` at most once per Pacific day `today`. Never raises."""
        try:
            with self._mu:
                if self._daily.get(pid) == today:
                    return False
                self._daily[pid] = today
            self.request(registry, [pid])
            return True
        except Exception:  # noqa: BLE001 - never into the sync hook
            log.exception("firm headlines: daily queue failed")
            return False

    def wait(self, timeout: float = 10.0) -> bool:
        """Tests: wait until the queue is empty and the thread ended."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.busy:
                return True
            time.sleep(0.01)
        return False

    def reset(self) -> None:
        self.wait(5)
        with self._mu:
            self._queue.clear()
            self._daily.clear()
            self._registry = None
            self.builds = 0

    def _run(self) -> None:
        while True:
            with self._mu:
                if not self._queue:
                    self._current = None
                    self._running = False
                    return
                pid = self._current = self._queue.pop(0)
                registry = self._registry
            try:
                self._build_one(registry, pid)
            except BaseException:
                with self._mu:  # never leave `_running` set behind a dead worker
                    self._current = None
                    self._running = False
                raise

    def _build_one(self, registry, pid: str) -> None:
        FOREGROUND_BUILDS.wait_idle(10)
        cache_store = registry.store
        try:
            rt = registry.get(pid)
            cache_store = rt.views._cache_store
            views = rt.views._prewarm_service()
            service = (DashboardService(views) if views is not rt.views
                       else (rt.dashboard or DashboardService(rt.views)))
            service.summary(None, FIRM_VIEWER, weeks=FIRM_WEEKS, snapshot=False)
            with self._mu:
                self.builds += 1
        except Exception as e:  # noqa: BLE001 - loud per project, never the whole loop
            log.warning("firm headlines: project %s failed (%s)", pid, type(e).__name__)
            FIRM_HEADLINES.put_error(cache_store, pid, "unavailable")


FIRM_BUILDER = FirmBuilder()
