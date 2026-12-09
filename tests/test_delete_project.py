"""Delete a project (soft delete, wave 3; docs/superpowers/plans/2026-12-08-delete-project.md):
`DELETE /api/projects/{pid}` (Admins), and every place that now leaves a deleted project out.
InMemoryStore + FakeAcc; never ACC, never a live database."""
from __future__ import annotations

import pytest

from backend import sync_core
from backend import views as views_mod
from backend.store import PersonConflict
from backend.sync import NO_PICK_CHECK, PROJECT_DELETED, run_sync
from tests.test_app import (ADMIN_AUTH, AUTH, BASE, OUTSIDER_AUTH, PM_AUTH, PRINCIPAL_AUTH, P,
                            _second_project, full_sync, make)
from tests.test_app_admin import _run


@pytest.fixture
def env(clock):
    return make(clock)


def _ids(env, headers=ADMIN_AUTH):
    return [p["id"] for p in env.http.get("/api/projects", headers=headers).json()["projects"]]


def test_only_admins_delete(env):
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.delete(BASE, headers=headers).status_code == 403
    assert env.http.delete(BASE, headers=OUTSIDER_AUTH).status_code in (403, 404)
    assert env.http.delete(BASE).status_code == 401
    assert env.store.get_project(P) is not None


def test_admin_delete_hides_the_project_everywhere(env, clock):
    full_sync(env, clock)
    other = _second_project(env.store, "other-1", status="active")
    assert P in _ids(env)
    r = env.http.delete(BASE, headers=ADMIN_AUTH)
    assert r.status_code == 200 and r.json() == {"deleted": True}
    # gone for everyone, Admins included
    for headers in (ADMIN_AUTH, PM_AUTH, AUTH, PRINCIPAL_AUTH):
        assert P not in _ids(env, headers)
        for path in (BASE, f"{BASE}/views", f"{BASE}/views/INC%203", f"{BASE}/connection"):
            got = env.http.get(path, headers=headers)
            assert got.status_code == 404 and got.json() == {"error": "not_found"}, path
    assert env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH).status_code == 404
    # a second delete: unknown project
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 404
    # audited, data kept
    (entry,) = [a for a in env.store.list_audit(P) if a["action"] == "project_deleted"]
    assert entry["by"] == "admin@nya.com" and entry["detail"]["name"] == "Test project"
    assert env.store.get_config(P, "rfi_types")  # the project's rows stay
    assert {p["id"] for p in env.store.list_projects(include_deleted=True)} == {P, other}
    assert [p["id"] for p in env.store.list_projects()] == [other]
    assert other in _ids(env)


def test_delete_drops_runtime_and_prewarm(env, clock):
    full_sync(env, clock)
    reg = env.app.state.registry
    reg.prewarm = views_mod.GroupPrewarmer(persist=False)
    assert env.http.get(f"{BASE}/views", headers=ADMIN_AUTH).status_code == 200
    reg.prewarm.register(reg.get(P).views)
    assert [rt.project["id"] for rt in reg.syncable()] == [P]
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 200
    assert reg.peek(P) is None
    assert P not in reg.prewarm._services and P not in reg.prewarm.stats()["landing"]
    assert reg.prewarm.kick(P) is False
    assert reg.syncable() == []  # the scheduler's list: nothing to sync, nothing to warm
    assert reg.prewarm_all() == 0


def test_health_and_admin_views_leave_it_out(env, clock):
    full_sync(env, clock)
    other = _second_project(env.store, "other-1", status="active")
    env.store.clear_connection(P, by="system")  # would count as disconnected
    assert env.http.get("/api/health").json()["disconnected"] == 1
    rid = _run(env.store)
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 200
    health = env.http.get("/api/health").json()
    assert (health["disconnected"], health["stale"]) == (0, False)
    for path in ("/api/admin/health", "/api/admin/overview"):
        body = env.http.get(path, headers=ADMIN_AUTH).json()
        assert P not in {p["id"] for p in body["projects"]}, path
    assert P not in {p["id"] for p in env.http.get(
        "/api/admin/overview", headers=PRINCIPAL_AUTH).json()["projects"]}
    assert env.http.get(f"/api/admin/projects/{P}/status",
                        headers=ADMIN_AUTH).status_code == 404
    runs = env.http.get("/api/admin/sync-runs", headers=ADMIN_AUTH).json()["runs"]
    assert rid not in {r["id"] for r in runs}
    assert env.http.get(f"/api/admin/sync-runs/{rid}", headers=ADMIN_AUTH).status_code == 404
    assert env.http.get(f"/api/admin/sync-runs?project={P}",
                        headers=ADMIN_AUTH).status_code == 404
    summary = env.http.get("/api/admin/sync-runs/summary", headers=ADMIN_AUTH).json()["rows"]
    assert all(r["projectId"] != P for r in summary)
    responses = env.http.get("/api/admin/responses", headers=ADMIN_AUTH).json()
    assert P not in str(responses)
    assert other in str(responses)  # the other project is still listed


def test_audit_log_keeps_and_names_the_deleted_project(env):
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 200
    entries = env.http.get("/api/admin/audit", params={"action": "project_deleted"},
                           headers=ADMIN_AUTH).json()["entries"]
    (e,) = entries
    assert e["project"] == {"id": P, "name": "Test project"}
    assert e["label"] == "Project deleted"
    assert e["summary"] == 'Deleted project "Test project"'


def test_new_project_cannot_reuse_a_deleted_id(env):
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 200
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": P, "name": "Again"})
    assert r.status_code in (400, 409) and r.json()["error"] == "project_exists"


def test_any_status_can_be_deleted(env):
    for status in ("setup", "archived"):
        pid = _second_project(env.store, f"p-{status}", status=status)
        r = env.http.delete(f"/api/projects/{pid}", headers=ADMIN_AUTH)
        assert r.status_code == 200, status
        assert env.store.get_project(pid) is None


# ---------------------------------------------------------------- review round


def test_running_sync_stops_at_its_next_batch_after_delete(env, clock):
    full_sync(env, clock)
    real = env.store.heartbeat
    calls = []

    def heartbeat(pid, kind, **kw):  # the delete lands while the run is going
        calls.append(kind)
        if len(calls) == 1:
            env.store.delete_project(P, "admin@nya.com")
        return real(pid, kind, **kw)

    env.store.heartbeat = heartbeat
    res = run_sync(env.acc, env.store, P, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert (res["status"], res["error"]) == ("skipped", PROJECT_DELETED)
    assert len(calls) == 1  # no batch after the check
    run = env.store.list_sync_runs([P], None, 5, None)[0]
    assert run["status"] == "interrupted" and run["error"] == PROJECT_DELETED


def test_pick_check_refuses_a_deleted_project(env, clock):
    full_sync(env, clock)
    plat = env.store.get_project(P)["connector_settings"]["project_id"]
    assert sync_core.pick_still_valid(env.store, P, plat)
    env.store.delete_project(P, "admin@nya.com")
    assert not sync_core.pick_still_valid(env.store, P, plat)
    res = run_sync(env.acc, env.store, P, "incremental", now=clock, expect_platform=plat)
    assert res["status"] == "skipped"


def test_after_sync_on_a_project_deleted_elsewhere_drops_state(env, clock):
    full_sync(env, clock)
    reg = env.app.state.registry
    reg.prewarm = views_mod.GroupPrewarmer(persist=False)
    reg.prewarm.register(reg.get(P).views)
    started = reg.prewarm.threads_started
    env.store.delete_project(P, "admin@nya.com")  # another instance: no forget here
    reg.after_sync(P)
    assert reg.prewarm.threads_started == started  # no pre-warm kicked
    assert reg.peek(P) is None and P not in reg.prewarm._services


def test_prewarm_pass_drops_a_deleted_project_and_never_persists(env, clock):
    full_sync(env, clock)
    reg = env.app.state.registry
    pw = views_mod.GroupPrewarmer(persist=True)
    reg.prewarm = pw
    svc = reg.get(P).views
    pw.register(svc)
    pw._restored.add(P)
    env.store.delete_project(P, "admin@nya.com")
    pw._pass(P)
    assert P not in pw._services and P not in pw._restored
    pw._persist_now(P, svc)
    assert pw.persist_writes == 0
    assert env.store.get_config(P, views_mod.PREWARM_RECENT_KEY) is None


def test_audit_export_and_facets_name_the_deleted_project(env):
    assert env.http.delete(BASE, headers=ADMIN_AUTH).status_code == 200
    facets = env.http.get("/api/admin/audit/facets", headers=ADMIN_AUTH).json()["projects"]
    assert {"id": P, "name": "Test project (deleted)"} in facets
    csv = env.http.get("/api/admin/audit/export", params={"action": "project_deleted"},
                       headers=ADMIN_AUTH)
    assert csv.status_code == 200
    assert "Test project" in csv.text


def test_firm_review_ignores_deleted_projects(env):
    other = _second_project(env.store, "other-1", status="active",
                            members=[("solo@nya.com", "staff")])
    (person,) = [f for f in env.store.list_firm_people()
                 if "solo@nya.com" in (f["email"].lower(), f["upn"].lower())]
    assert [p["projectId"] for p in person["projects"]] == [other]
    with pytest.raises(PersonConflict):
        env.store.set_firm_review([{"id": person["id"], "state": "excluded",
                                    "version": person["version"]}], by="admin@nya.com")
    env.store.delete_project(other, "admin@nya.com")
    (out,) = env.store.set_firm_review([{"id": person["id"], "state": "excluded",
                                         "version": person["version"]}], by="admin@nya.com")
    assert out["reviewState"] == "excluded" and out["projects"] == []
