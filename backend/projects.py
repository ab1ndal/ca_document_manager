"""Per-project runtime registry: one client, view service and sync coordinator per project,
built lazily from the project row and rebuilt when the row changes."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable

from backend.acc.client import AccClient
from backend.app import RefreshCoordinator
from backend.errors import NotFound
from backend.views import ViewService

logger = logging.getLogger(__name__)

SYNCABLE_STATUSES = ("setup", "active")


def is_syncable(project: dict, identity: dict | None) -> bool:
    """Status setup/active, a platform project set, and a connected, identified account."""
    return (project.get("status") in SYNCABLE_STATUSES
            and bool((project.get("connector_settings") or {}).get("project_id"))
            and bool(identity) and bool(identity.get("connected"))
            and bool(identity.get("user_id")))


@dataclass
class ProjectRuntime:
    project: dict
    client: Any
    views: ViewService
    sync: RefreshCoordinator


class ProjectRegistry:
    def __init__(self, settings, store, sync_store, *, now: Callable | None = None,
                 client_factory: Callable | None = None, sync_slots=None):
        self.settings = settings
        self.sync_slots = sync_slots  # shared by every coordinator (cap on concurrent syncs)
        self.store = store
        self.sync_store = sync_store
        self.now = now
        self.client_factory = client_factory or AccClient
        self._lock = threading.Lock()
        self._runtimes: dict[str, ProjectRuntime] = {}
        self._stale: set[str] = set()  # invalidated: rebuild on the next get()

    def get(self, project_id: str) -> ProjectRuntime:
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
                    cur.sync.replace_client_if_idle(cur.client)
                return cur
            rt = self._build(project, cur)
            self._runtimes[project_id] = rt
            self._stale.discard(project_id)
            return rt

    def _build(self, project: dict, old: ProjectRuntime | None) -> ProjectRuntime:
        pid = project["id"]
        platform_id = (project.get("connector_settings") or {}).get("project_id")
        client = self.client_factory(self.settings, self.sync_store, pid, platform_id)
        views = ViewService(self.store, pid, now=self.now)
        sync = old.sync if old is not None else None
        if sync is None:
            sync = RefreshCoordinator(self.sync_store, client, pid,
                                      now=self.now or getattr(self.sync_store, "now", None),
                                      slots=self.sync_slots)
        else:
            # Never two coordinators for one project. An idle one is repointed at the new
            # client; a running one keeps its old client; get() retries the swap later.
            sync.replace_client_if_idle(client)
        return ProjectRuntime(project, client, views, sync)

    def invalidate(self, project_id: str) -> None:
        """Rebuild the project's runtime (new client from the stored row) on the next `get`,
        keeping its one sync coordinator."""
        with self._lock:
            if project_id in self._runtimes:
                self._stale.add(project_id)

    def syncable(self) -> list[ProjectRuntime]:
        out = []
        for p in self.store.list_projects():
            try:
                if p.get("status") not in SYNCABLE_STATUSES:
                    continue  # skip the identity read for archived projects
                if not is_syncable(p, self.store.get_acc_identity(p["id"])):
                    continue
                out.append(self.get(p["id"]))
            except NotFound:
                continue
            except Exception:  # noqa: BLE001 - one project must not block the others
                logger.exception("project %s skipped this tick", p.get("id"))
        return out
