"""Per-project runtime registry: one client, view service and sync coordinator per project,
built lazily from the project row and rebuilt when the row changes."""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable

from backend.acc.client import AccClient
from backend.dashboard import FIRM_BUILDER, DashboardService
from backend.runtime import RefreshCoordinator
from backend.errors import NotFound
from backend.store import SYNCABLE_STATUSES, is_syncable  # noqa: F401 - re-exported
from backend.views import (GENERATION_TTL_SECONDS, HEALTH_CACHE, GroupPrewarmer,  # noqa: F401
                           size_coverage_caches,
                           ViewService, forget_generation)

logger = logging.getLogger(__name__)


def _platform_id(project: dict) -> str | None:
    return (project.get("connector_settings") or {}).get("project_id")


@dataclass
class ProjectRuntime:
    project: dict
    client: Any
    views: ViewService
    sync: RefreshCoordinator
    # optional and last: 4-argument test runtimes still build; consumers treat None as
    # DashboardService(views) (never None from the registry)
    dashboard: DashboardService | None = None


class ProjectRegistry:
    def __init__(self, settings, store, sync_store, *, now: Callable | None = None,
                 client_factory: Callable | None = None, sync_slots=None,
                 prewarm_store=None):
        self.settings = settings
        # view pre-warm builds read through this store (own small pool; None = `store`)
        self.prewarm_store = prewarm_store
        self.sync_slots = sync_slots  # shared by every coordinator (cap on concurrent syncs)
        self.store = store
        self.sync_store = sync_store
        self.now = now
        self.client_factory = client_factory or AccClient
        self._lock = threading.Lock()
        self._runtimes: dict[str, ProjectRuntime] = {}
        self._stale: set[str] = set()  # invalidated: rebuild on the next get()
        # rebuilds recently requested view groups after syncs and writes (`VIEW_PREWARM=0`: off)
        self.prewarm = (GroupPrewarmer() if os.environ.get("VIEW_PREWARM", "1") != "0"
                        else None)

    def get(self, project_id: str, *, project: dict | None = None) -> ProjectRuntime:
        """The project's runtime, rebuilt when its row changed. `project`: the row the caller
        just read (`project_access`), saving a second read; None = read it here."""
        if project is None:
            project = self.store.get_project(project_id)
        if project is None:
            with self._lock:
                self._runtimes.pop(project_id, None)
            raise NotFound(f"project {project_id!r} not found")
        with self._lock:
            cur = self._runtimes.get(project_id)
            if (cur is not None and project_id not in self._stale
                    and cur.project.get("updated_at") == project.get("updated_at")):
                # retry a swap deferred because a job was running
                if cur.sync.client is not cur.client:
                    cur.sync.replace_client_if_idle(cur.client, _platform_id(cur.project))
                return cur
            rt = self._build(project, cur)
            self._runtimes[project_id] = rt
            self._stale.discard(project_id)
            return rt

    def peek(self, project_id: str) -> ProjectRuntime | None:
        """The project's runtime if one was built (read-only: never builds, reads nothing,
        ignores a pending rebuild). None = idle in this process."""
        with self._lock:
            return self._runtimes.get(project_id)

    def _build(self, project: dict, old: ProjectRuntime | None) -> ProjectRuntime:
        pid = project["id"]
        platform_id = _platform_id(project)
        client = self.client_factory(self.settings, self.sync_store, pid, platform_id)
        views = ViewService(self.store, pid, now=self.now, prewarm=self.prewarm,
                            prewarm_store=self.prewarm_store,
                            generation_ttl=GENERATION_TTL_SECONDS)
        sync = old.sync if old is not None else None
        if sync is None:
            sync = RefreshCoordinator(self.sync_store, client, pid,
                                      now=self.now or getattr(self.sync_store, "now", None),
                                      slots=self.sync_slots, platform_id=platform_id,
                                      on_finished=lambda: self.after_sync(pid))
        else:
            # Never two coordinators for one project. An idle one is repointed at the new
            # client; a running one keeps its old client; get() retries the swap later.
            sync.replace_client_if_idle(client, platform_id)
        if self.prewarm is not None:
            self.prewarm.register(views)  # its entry point is warmed even with no recents
        return ProjectRuntime(project, client, views, sync, DashboardService(views))

    def kick_prewarm(self, project_id: str, *, write: bool = False) -> bool:
        """After a sync run or a write route (`write`: debounced longer): rebuild the
        project's entry point and recently requested view groups in the background (never
        blocks, never raises). This process wrote: its next view request reads the
        generation again. `GroupPrewarmer.kick`'s answer: False when pre-warm is off or the
        project has nothing to warm (no runtime built, nothing requested)."""
        forget_generation(project_id)
        if self.prewarm is None:
            return False
        return bool(self.prewarm.kick(project_id, write=write))

    def after_sync(self, project_id: str) -> None:
        """A sync run finished: kick the pre-warm, then (a successful run) queue the
        project's firm headline once per Pacific day (a background build like the
        pre-warm: off with it, `VIEW_PREWARM=0`). Never raises."""
        try:
            self.kick_prewarm(project_id)
        finally:
            try:
                self._firm_daily(project_id)
            except Exception:  # noqa: BLE001 - never into the coordinator
                logger.exception("firm headlines: daily hook failed")

    def _firm_daily(self, project_id: str) -> bool:
        from backend import admin_portal
        from backend.conditions.fields import PT

        if self.prewarm is None:
            return False
        rt = self.peek(project_id)
        job = rt.sync.last_finished if rt is not None else None
        if job is None or (job.result or {}).get("status") not in ("ok", "warning"):
            return False
        project = self.store.get_project(project_id)
        if project is None or admin_portal.firm_headline_eligible(
                project, self.store.get_acc_identity(project_id)) is not None:
            return False
        now = self.now() if self.now is not None else self.store.now()
        return FIRM_BUILDER.daily(self, project_id, now.astimezone(PT).date())

    def prewarm_all(self) -> int:
        """At startup: pre-warm every syncable project's entry point (in the background, one
        build at a time); the number of projects kicked. Nothing when `VIEW_PREWARM=0`."""
        if self.prewarm is None:
            return 0
        kicked = 0
        # list through the pre-warm pool: startup must not take request connections
        for rt in self.syncable(store=self.prewarm_store or self.store):
            kicked += bool(self.prewarm.kick(rt.project["id"]))
        return kicked

    def invalidate(self, project_id: str) -> None:
        """Rebuild the project's runtime (new client from the stored row) on the next `get`,
        keeping its one sync coordinator."""
        with self._lock:
            if project_id in self._runtimes:
                self._stale.add(project_id)

    def syncable(self, *, store=None) -> list[ProjectRuntime]:
        """Runtimes of every syncable project. `store`: the store to list through (default the
        registry's); the listed row is handed to `get`, so no second project read."""
        store = store or self.store
        out = []
        projects = store.list_projects()
        # one coverage-count entry per project and cache store, every project fits
        size_coverage_caches(len(projects))
        for p in projects:
            try:
                if p.get("status") not in SYNCABLE_STATUSES:
                    continue  # skip the identity read for archived projects
                if not is_syncable(p, store.get_acc_identity(p["id"])):
                    continue
                out.append(self.get(p["id"], project=p))
            except NotFound:
                continue
            except Exception:  # noqa: BLE001 - one project must not block the others
                logger.exception("project %s skipped this tick", p.get("id"))
        return out
