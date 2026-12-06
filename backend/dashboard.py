"""Response dashboard service: per-RFI facts (`dashboard_metrics.build_fact`) for a project or
a saved view, memoised per RFI (`DASHBOARD_MEMOS`, row version + decision) and cached per view
generation (`DASHBOARD_FACTS`); the payload (`summarize`, any `weeks` / `detail`) is computed
per request and never cached. Reads the store only; `views` never imports this module."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

from backend import views as views_mod
from backend.dashboard_metrics import (ACC_ASSIGNEE, RESPONDER_INITIALS, WEEK_CHOICES,
                                       build_fact, summarize)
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


class _Facts:
    """One cached facts build: the facts, the build's warnings, the project-wide "With NYA
    now" count, the connected NYA account and how it was built (for the timing log)."""
    __slots__ = ("facts", "warnings", "project_with_nya", "evaluated", "reused", "kind",
                 "user_id")

    def __init__(self, facts, warnings, project_with_nya, evaluated, reused, kind, user_id):
        self.user_id = user_id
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

    def _build(self, view: dict | None, user, gen: str) -> _Facts:
        v = self.views
        inp = v.dashboard_members(view, user, gen)
        ctx, cctx = inp.ctx, inp.cctx
        user_id = ctx["user_id"]
        spec = v.received_spec(cctx)
        earlier = frozenset(a for a in self.store.nya_seen_accounts(self.project_id)
                            if a != user_id)
        since = self.store.conditions_since(self.project_id)
        versions = inp.versions
        memo = None
        if versions is not None:
            key = (id(v._cache_store), self.project_id, view["id"] if view else None)
            context = v.memo_context(gen, ctx, cctx, dated=view is not None) + (
                spec[1], user_id, tuple(sorted(earlier)), since)
            memo = DASHBOARD_MEMOS.get(key, context, v._cache_store)
        results: list[Any] = []
        todo: list[int] = []
        keys: dict[int, tuple] = {}
        for i, rfi in enumerate(inp.rows):
            rid = rfi.data.get("id")
            got = views_mod._MISS
            if memo is not None and rid and versions.get(rid) is not None:
                d = inp.decisions.get(rid)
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
                                               [inp.rows[i].data["id"] for i in chosen])
            people = self.store.get_people(self.project_id) or {}
            for i in chosen:
                rfi = inp.rows[i]
                at, why = ViewService.received_source(
                    rfi.data, received.get(rfi.data["id"]) or {}, spec)
                results[i] = build_fact(
                    rfi.data, received_at=at, received_reason=why, view_group=rfi.view_group,
                    became_candidate_at=rfi.became_candidate_at,
                    first_seen_at=rfi.first_seen_at, conditions_since=since, user_id=user_id,
                    people=people, earlier_accounts=earlier)
        if memo is not None:
            memo.put_many(((rid, rkey, results[i]) for i, (rid, rkey) in keys.items()),
                          versions)
        facts = tuple(f for f in results if f is not None)
        kind = "full" if memo is None or len(todo) == len(inp.rows) else "incremental"
        return _Facts(facts, list(inp.warnings), inp.group_counts.get(1, 0), len(todo),
                      len(inp.rows) - len(todo), kind, user_id)

    def _facts(self, view: dict | None, user, gen: str) -> tuple[_Facts, bool]:
        """(facts, built here) through `DASHBOARD_FACTS` (single flight per key)."""
        v = self.views
        key = (id(v._cache_store), self.project_id, view["id"] if view else None,
               v._ctx_key(gen, "dashboard"), bool(getattr(user, "is_admin", False)))

        def build_and_put(flight) -> _Facts:
            try:
                with FOREGROUND_BUILDS:
                    built = self._build(view, user, gen)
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
                can_see_people: bool = False) -> dict:
        """The dashboard payload (Spec "Metrics"). ValueError("invalid_weeks") for a window
        not in `WEEK_CHOICES`; NotFound for an unknown view or another user's private one."""
        if weeks not in WEEK_CHOICES:
            raise ValueError("invalid_weeks")
        t0 = time.perf_counter()
        v = self.views
        gen = v._generation()  # once, before the view read: never cache older reads as newer
        view = v.dashboard_view(view_id, user)
        built, mine = self._facts(view, user, gen)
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
        body = summarize(facts, today=today, weeks=weeks, dimensions=list(DIMENSIONS),
                         detail=detail, can_see_people=can_see_people,
                         attributable=attributable, status_label=status_words,
                         project_with_nya_now=built.project_with_nya, engineers=None,
                         engineer_column=None, engineer_labels=None)
        ms = (time.perf_counter() - t0) * 1000
        how = "hit" if not mine else (f"{built.kind}: {built.evaluated} evaluated, "
                                      f"{built.reused} reused")
        log.info("dashboard %s view %s: %d facts, %.1f ms (%s)", self.project_id,
                 view_id or "-", len(facts), ms, how)
        meta_scope = ({"view": None} if view is None
                      else {"view": view["id"], "name": view.get("name")})
        return {"generatedAt": now.astimezone(timezone.utc).isoformat(),
                "today": today.isoformat(), "weeks": weeks, "scope": meta_scope,
                "dataAsOf": sync.get("lastIncrementalSuccessAt"),
                "warnings": warnings, **body,
                "durationMs": round((time.perf_counter() - t0) * 1000, 1)}
