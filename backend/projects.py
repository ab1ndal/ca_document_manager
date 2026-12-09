"""Per-project runtime registry: one client, view service and sync coordinator per project,
built lazily from the project row and rebuilt when the row changes."""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from backend import item_kinds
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


def acc_submittal_source(client):
    """The default submittal source of a project: the ACC adapter over its client."""
    from backend.acc.submittals import AccSubmittalSource

    return AccSubmittalSource(client)


@dataclass
class KindRuntime:
    """One document kind of a project: its view service (`ViewService(kind=...)`), its one
    sync coordinator (kept across rebuilds) and its source (new per build, over the runtime's
    client; None for RFIs, which use the client)."""
    kind: str
    views: ViewService | None
    sync: RefreshCoordinator
    source: Any = None


@dataclass
class ProjectRuntime:
    project: dict
    client: Any
    views: ViewService
    sync: RefreshCoordinator
    # optional and last: 4-argument test runtimes still build; consumers treat None as
    # DashboardService(views) (never None from the registry)
    dashboard: DashboardService | None = None
    # the enabled kinds (`item_kinds.enabled_kinds`); `kinds["rfi"]` is `views` / `sync`
    # (filled in when not given, so 4-argument runtimes still have it). RFIs switched off:
    # no "rfi" entry; `views` / `sync` are still built (code that reads them keeps working;
    # routes, scheduler and pre-warm go through `kinds`, so nothing serves or syncs RFIs)
    kinds: dict[str, KindRuntime] = field(default=None)  # type: ignore[assignment]

    def __post_init__(self):
        if self.kinds is None:
            self.kinds = {"rfi": KindRuntime("rfi", self.views, self.sync, None)}

    @property
    def rfi_enabled(self) -> bool:
        """RFIs are switched on for the project (an "rfi" entry in `kinds`)."""
        return item_kinds.RFI in self.kinds

    def coordinators(self) -> list[RefreshCoordinator]:
        """Every sync coordinator of the runtime, the RFI one also while RFIs are off (a
        running RFI job finishes; its client is still swapped once idle)."""
        return [self.sync, *(kr.sync for kr in self.kinds.values() if kr.sync is not self.sync)]


class ProjectRegistry:
    def __init__(self, settings, store, sync_store, *, now: Callable | None = None,
                 client_factory: Callable | None = None, sync_slots=None,
                 prewarm_store=None, sync_slots_by_kind: dict | None = None,
                 source_factory: Callable | None = None,
                 grow_sync_pool: Callable[[], None] | None = None):
        self.settings = settings
        # view pre-warm builds read through this store (own small pool; None = `store`)
        self.prewarm_store = prewarm_store
        # the RFI sync slots, shared by every RFI coordinator (cap on concurrent syncs)
        self.sync_slots = sync_slots
        # per kind (None = `{"rfi": sync_slots}`; a kind without slots is unbounded)
        self.sync_slots_by_kind = (dict(sync_slots_by_kind) if sync_slots_by_kind is not None
                                   else {"rfi": sync_slots})
        # a project's submittal source from its client (default: the ACC adapter)
        self.source_factory = source_factory or acc_submittal_source
        # called once, before the first non-RFI coordinator is built: grows the sync pool
        # to hold every kind's sync and the first crawl at once (None: nothing to grow)
        self.grow_sync_pool = grow_sync_pool
        self._grown = False
        # (pid, kind) -> the one coordinator of a non-RFI kind, kept while the kind is off
        # (re-enabling reuses it: never two coordinators for one project and kind)
        self._kind_coords: dict[tuple[str, str], RefreshCoordinator] = {}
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
                    and cur.project.get("updated_at") == project.get("updated_at")
                    # a kind switched on / off in the same instant still rebuilds
                    and (item_kinds.enabled_kinds(cur.project)
                         == item_kinds.enabled_kinds(project))):
                # retry a swap deferred because a job (or a first crawl) was running
                for coord in cur.coordinators():
                    if coord.client is not cur.client:
                        coord.replace_client_if_idle(cur.client, _platform_id(cur.project))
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
        enabled = item_kinds.enabled_kinds(project)
        if self.prewarm is not None:
            # a kind switched off: its services, landing group and recents are dropped (no
            # group of it is built); the entry point is then the first enabled kind's
            self.prewarm.retire_kinds(pid, enabled)
            if item_kinds.RFI in enabled:
                self.prewarm.register(views)  # its entry point is warmed even with no recents
        kinds = ({"rfi": KindRuntime("rfi", views, sync, None)} if item_kinds.RFI in enabled
                 else {})
        for kind in enabled:
            if kind != "rfi":
                kind_views = ViewService(self.store, pid, now=self.now, prewarm=self.prewarm,
                                         prewarm_store=self.prewarm_store,
                                         generation_ttl=GENERATION_TTL_SECONDS, kind=kind)
                if self.prewarm is not None:
                    self.prewarm.register(kind_views)  # its entry point too (after RFI's)
                kinds[kind] = KindRuntime(kind, kind_views,
                                          self._kind_coordinator(pid, kind, client,
                                                                 platform_id),
                                          self.source_factory(client))
        return ProjectRuntime(project, client, views, sync, DashboardService(views), kinds)

    def _kind_coordinator(self, pid: str, kind: str, client,
                          platform_id) -> RefreshCoordinator:
        """The project's one coordinator of a non-RFI kind (caller holds `_lock`): reused
        (an idle one repointed at the new client, a running one swapped later by `get`),
        else built on the kind's own slots and lock class."""
        coord = self._kind_coords.get((pid, kind))
        if coord is not None:
            coord.replace_client_if_idle(client, platform_id)
            return coord
        if not self._grown and self.grow_sync_pool is not None:
            try:
                self.grow_sync_pool()
                self._grown = True
            except Exception:  # noqa: BLE001 - loud; the kind still syncs (pool may wait)
                logger.exception("sync pool could not grow for %s syncs", kind)
        coord = RefreshCoordinator(self.sync_store, client, pid,
                                   now=self.now or getattr(self.sync_store, "now", None),
                                   slots=self.sync_slots_by_kind.get(kind),
                                   platform_id=platform_id,
                                   on_finished=lambda: self.after_sync(pid, kind=kind),
                                   kind=kind, source_factory=self.source_factory)
        self._kind_coords[(pid, kind)] = coord
        return coord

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

    def after_sync(self, project_id: str, *, kind: str = "rfi") -> None:
        """A sync run finished: kick the pre-warm, then (a successful RFI run) queue the
        project's firm headline once per Pacific day (a background build like the
        pre-warm: off with it, `VIEW_PREWARM=0`; it reads the RFI coordinator, so never
        after another kind's run). Never raises."""
        try:
            gone = self.store.get_project(project_id) is None
        except Exception:  # noqa: BLE001 - never into the coordinator; treated as present
            gone = False
        if gone:  # deleted (maybe by another instance) while the run went: drop, no pre-warm
            self.forget(project_id)
            return
        if kind != "rfi":
            try:
                self.kick_prewarm(project_id)
            except Exception:  # noqa: BLE001 - never into the coordinator
                logger.exception("view pre-warm kick failed after a %s sync", kind)
            return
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

    def forget(self, project_id: str) -> None:
        """A deleted project: drop its runtime, its kinds' coordinators and its pre-warm state
        in this process (a sync already running stops at its next batch; nothing lists the
        project again, so nothing restarts it). Never raises."""
        with self._lock:
            self._runtimes.pop(project_id, None)
            self._stale.discard(project_id)
            for k in [k for k in self._kind_coords if k[0] == project_id]:
                del self._kind_coords[k]
        try:
            forget_generation(project_id)
            if self.prewarm is not None:
                self.prewarm.drop(project_id)
        except Exception:  # noqa: BLE001 - the delete already happened
            logger.exception("project %s: pre-warm state not dropped", project_id)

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
        # runtimes of projects no longer listed (deleted, maybe by another instance)
        listed = {p["id"] for p in projects}
        with self._lock:
            gone = {pid for pid in self._runtimes if pid not in listed}
            gone |= {pid for pid, _ in self._kind_coords if pid not in listed}
        for pid in gone:
            self.forget(pid)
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
