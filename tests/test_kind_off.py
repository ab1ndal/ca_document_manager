"""Setup flow, Task 4 (docs/superpowers/plans/2026-12-08-setup-flow.md): "off" means off in
the backend. One project with RFIs turned off (Submittals on): every RFI route answers 404
`kind_not_enabled` (also the routes called without `?kind=`, which mean RFIs), no RFI sync is
scheduled / started / run, health and the admin views ignore the RFI sync state, the
pre-warm builds no RFI group, the firm "RFI numbers" row is `notAvailable`, the sync CLI
refuses; the submittal paths work and every RFI row stays stored. Turned on again,
everything is back."""
from __future__ import annotations

import pytest

from backend import app as app_module
from backend import item_kinds
from backend import sync as sync_mod
from backend import sync_submittals as ss
from backend.projects import KindRuntime, ProjectRuntime
from backend.scheduler import _kind_syncs
from backend.views import GroupPrewarmer, ViewService
from tests.test_app import ADMIN_AUTH, AUTH, BASE, PM_AUTH, P, FakeSync, full_sync
from tests.test_runtime_kinds import _sched, enable_env

OFF = {"error": "kind_not_enabled"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(ss, "_ON_OPEN_CURSOR", {})


def rfis_off(clock, **kw):
    """Both kinds on with an "All submittals" view, then RFIs off (store only, no route)."""
    env = enable_env(clock, **kw)
    assert app_module._ensure_all_submittals(env.store, P, "admin@nya.com")
    env.rfi_view = env.store.list_views(P, "rfi", None)[0]["id"]
    env.sub_view = env.store.list_views(P, "submittal", None)[0]["id"]
    env.rfi_id = next(iter(env.store.rfi_versions(P)))
    env.n_rfis = len(env.store.rfi_versions(P))
    env.store.set_item_kinds(P, ["submittal"], "admin@nya.com")
    return env


def rfi_routes(env) -> list[tuple[str, str, object]]:
    v, r = env.rfi_view, env.rfi_id
    return [
        # unkinded (= RFIs)
        ("POST", "/views/refresh", None),
        ("POST", "/sync", {"mode": "incremental"}),
        ("GET", "/views", None),
        ("GET", "/sync-runs", None),
        ("POST", "/views", {"name": "Mine", "visibility": "private"}),
        ("PUT", "/views/order", {"ids": [v]}),
        ("GET", f"/views/{v}", None),  # the by-name / by-id view route
        ("GET", "/views/INC%203", None),
        ("GET", f"/views/{v}/rows", None),
        ("PUT", f"/views/{v}", {"version": 1, "name": "X"}),
        ("DELETE", f"/views/{v}", None),
        ("POST", f"/views/{v}/decisions",
         {"rfiId": r, "decision": "accepted", "expectedVersion": None, "signature": "s"}),
        ("POST", f"/views/{v}/seen", {"cutoff": "2026-12-01T00:00:00Z"}),
        ("POST", f"/views/{v}/seen/undo",
         {"cutoff": "2026-12-01T00:00:00Z", "previous": None}),
        ("POST", "/views/starter", {"preset": "all"}),
        ("POST", "/views/increment-rules", {}),
        ("GET", "/coverage/unlisted", None),
        ("POST", "/conditions/try", {"filter": {"all": []}}),
        ("GET", "/conditions/schema", None),
        ("POST", "/conditions/tags/parse", {"text": "INC 3", "tagSet": "inc"}),
        ("GET", "/settings/scope", None),
        ("GET", "/settings/received", None),
        ("GET", "/settings/tags", None),
        ("GET", "/settings/review-days", None),
        ("GET", "/rfis/find?number=1", None),
        ("GET", f"/rfis/{r}", None),
        ("GET", f"/rfis/{r}/attachments", None),
        ("POST", f"/rfis/{r}/attachments/zip", None),
        ("POST", f"/rfis/{r}/attachments/file", {"ref": "x"}),
        ("GET", "/rfis/attributes", None),
        ("GET", "/fields", None),
        ("POST", "/audit/export", {"kind": "excel", "view": "x", "rows": 1}),
        ("GET", "/dashboard", None),
        ("GET", "/highlight-rules", None),
        ("GET", "/internal-columns", None),
        ("GET", "/log-layouts", None),
        ("GET", "/log-review-days", None),
        ("GET", f"/views/{v}/log-layouts", None),
        ("GET", f"/views/{v}/column-tally?person=x", None),
        ("GET", f"/views/{v}/internal-values?rfiId={r}", None),
        ("PUT", f"/views/{v}/internal-values", {"rfiId": r, "columnId": "c1", "value": "x"}),
        ("GET", f"/views/{v}/cell-locks", None),
        ("POST", f"/views/{v}/cell-locks",
         {"session": "s" * 16, "itemId": r, "columnId": "c1"}),
        # explicit ?kind=rfi
        ("POST", "/views/refresh?kind=rfi", None),
        ("POST", "/sync?kind=rfi", None),
        ("GET", "/views?kind=rfi", None),
    ]


def test_every_rfi_route_answers_kind_not_enabled(clock):
    env = rfis_off(clock)
    bad = []
    for method, path, body in rfi_routes(env):
        r = env.http.request(method, BASE + path, json=body, headers=ADMIN_AUTH)
        if r.status_code != 404 or r.json().get("error") != "kind_not_enabled":
            bad.append((method, path, r.status_code, r.text[:120]))
    assert bad == []
    # nothing deleted, no RFI sync started
    assert len(env.store.rfi_versions(P)) == env.n_rfis
    assert not env.app.state.registry.get(P).sync.is_running()


def test_rfi_routes_off_for_every_role(clock):
    env = rfis_off(clock)
    for headers in (PM_AUTH, AUTH):
        for path in ("/views", f"/views/{env.rfi_view}/rows", "/rfis/find?number=1",
                     "/dashboard"):
            r = env.http.get(BASE + path, headers=headers)
            assert (r.status_code, r.json()) == (404, OFF), (path, headers)


def test_unknown_view_rows_is_not_found_while_rfis_off(clock):
    """Existence first: an unknown view id answers a plain 404 `not_found`, never
    `kind_not_enabled` (RFIs off or on)."""
    env = rfis_off(clock)
    r = env.http.get(f"{BASE}/views/no-such-view/rows", headers=PM_AUTH)
    assert (r.status_code, r.json()) == (404, {"error": "not_found"}), r.text
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    r = env.http.get(f"{BASE}/views/no-such-view/rows", headers=PM_AUTH)
    assert (r.status_code, r.json()) == (404, {"error": "not_found"}), r.text


def test_live_stream_of_an_rfi_view_refused(clock):
    env = rfis_off(clock)
    r = env.http.get(f"{BASE}/views/{env.rfi_view}/live?session={'s' * 16}",
                     headers=ADMIN_AUTH)
    assert r.status_code == 404


def test_kind_neutral_and_submittal_routes_still_work(clock):
    env = rfis_off(clock)
    for path in ("", "/connection", "/members", "/people", "/audit", "/sync-runs?kind=submittal",
                 "/views?kind=submittal", f"/views/{env.sub_view}/rows",
                 "/settings/review-days?kind=submittal", "/fields?kind=submittal",
                 "/highlight-rules?kind=submittal", "/internal-columns?kind=submittal",
                 "/lookups"):
        r = env.http.get(BASE + path, headers=ADMIN_AUTH)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    detail = env.http.get(BASE, headers=ADMIN_AUTH).json()
    assert detail["itemKinds"] == ["submittal"]
    r = env.http.post(f"{BASE}/views/refresh?kind=submittal", headers=ADMIN_AUTH)
    assert r.status_code == 200, r.text


def test_runtime_has_no_rfi_kind_and_keeps_the_rfi_service(clock):
    env = rfis_off(clock)
    rt = env.app.state.registry.get(P)
    assert set(rt.kinds) == {"submittal"}
    assert rt.views is not None and rt.sync is not None  # still built, marked off
    assert rt.rfi_enabled is False
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    rt = env.app.state.registry.get(P)
    assert set(rt.kinds) == {"rfi", "submittal"} and rt.rfi_enabled is True
    assert rt.kinds["rfi"].views is rt.views


# ====================================================================== sync

def test_scheduler_skips_an_off_rfi_kind(clock):
    rfi = FakeSync()
    rt = ProjectRuntime({"id": "A", "item_kinds": ["submittal"]}, None, None, rfi,
                        kinds={"submittal": KindRuntime("submittal", None, FakeSync(), None)})
    assert [k for k, _ in _kind_syncs(rt)] == ["submittal"]
    sch, _ = _sched(clock, [rt])
    assert sch.tick() == {("A", "submittal"): "started"}
    assert rfi.started == []
    # a stand-in runtime with no kinds is RFI only (today's shape)
    plain = ProjectRuntime({"id": "B"}, None, None, FakeSync())
    assert [k for k, _ in _kind_syncs(plain)] == ["rfi"]


def test_scheduler_real_runtime_no_rfi_job(clock):
    env = rfis_off(clock)
    rts = env.app.state.registry.syncable()
    keys = [(rt.project["id"], k) for rt in rts for k, _ in _kind_syncs(rt)]
    assert (P, "rfi") not in keys and (P, "submittal") in keys


def test_run_sync_skips_when_rfis_off(clock):
    env = rfis_off(clock)
    res = sync_mod.run_sync(env.acc, env.store, P, "full", now=clock,
                            expect_platform=sync_mod.NO_PICK_CHECK)
    assert res["status"] == "skipped" and res["error"] == "kind_not_enabled"
    assert env.store.get_sync_state(P, "full") is None  # nothing written
    assert env.acc.calls == [] or all(n != "search_rfis" for n, _ in env.acc.calls)


def test_reconnect_starts_no_rfi_sync(clock, monkeypatch):
    env = rfis_off(clock)
    rt = env.app.state.registry.get(P)
    started = []
    monkeypatch.setattr(rt.sync, "start_soon", lambda *a, **k: started.append(a))
    app_module._reconnect_syncs(rt)
    assert started == []


class _Pool:
    closed = False

    def close(self):
        self.closed = True


def _real_build(monkeypatch, env) -> tuple[_Pool, list]:
    """The CLI's own `_build` over the test store: settings, store and client stubbed."""
    from backend import pg_store, settings
    from backend.acc import client as acc_client
    pool, clients = _Pool(), []
    monkeypatch.setattr(settings.Settings, "from_env", staticmethod(lambda **k: object()))
    monkeypatch.setattr(pg_store, "open_store", lambda s: (env.store, pool))
    monkeypatch.setattr(acc_client, "AccClient",
                        lambda *a: clients.append(a) or env.acc)
    return pool, clients


@pytest.mark.parametrize("argv", [["--mode", "incremental"], ["--mode", "full"],
                                  ["--backfill-attachments"], ["--backfill-history"],
                                  ["--mode", "full", "--every", "60"]])
def test_sync_cli_refuses_when_rfis_off(clock, monkeypatch, capsys, argv):
    env = rfis_off(clock)
    pool, clients = _real_build(monkeypatch, env)
    called = []
    for name in ("run_sync", "backfill_attachments", "backfill_history"):
        monkeypatch.setattr(sync_mod, name, lambda *a, _n=name, **k: called.append(_n))
    assert sync_mod.main(["--project", P, *argv]) == 2
    assert called == [] and clients == []  # no ACC client built, nothing read
    assert "RFIs are turned off for this project" in capsys.readouterr().err
    assert pool.closed


def test_sync_cli_runs_when_rfis_on(clock, monkeypatch):
    env = enable_env(clock)
    _, clients = _real_build(monkeypatch, env)
    monkeypatch.setattr(sync_mod, "run_sync", lambda *a, **k: {"status": "ok", "mode": "full"})
    monkeypatch.setattr(sync_mod, "record_run_extras", lambda *a, **k: None)
    assert sync_mod.main(["--project", P, "--mode", "full"]) == 0
    assert len(clients) == 1


def test_sync_cli_every_exits_2_when_rfis_turn_off(clock, monkeypatch, capsys):
    """`--every`: RFIs turned off mid-loop -> exit 2 with the message (no endless loop of
    skipped runs)."""
    env = enable_env(clock)
    _real_build(monkeypatch, env)
    runs = []

    def run(*a, **k):
        runs.append(1)
        if len(runs) == 2:
            env.store.set_item_kinds(P, ["submittal"], "admin@nya.com")
        if sync_mod._rfis_off(env.store, P):  # as run_sync answers
            return {"status": "skipped", "mode": "full", "error": "kind_not_enabled"}
        return {"status": "ok", "mode": "full"}

    monkeypatch.setattr(sync_mod, "run_sync", run)
    monkeypatch.setattr(sync_mod, "record_run_extras", lambda *a, **k: None)
    monkeypatch.setattr(sync_mod.time, "sleep", lambda s: None)
    assert sync_mod.main(["--project", P, "--mode", "full", "--every", "60"]) == 2
    assert len(runs) == 2
    assert "RFIs are turned off for this project" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["backfill_attachments", "backfill_history"])
def test_backfill_batches_recheck_rfis_off(clock, name):
    """Each backfill batch re-checks RFIs-off under the lock: off -> skipped, nothing read."""
    env = rfis_off(clock)
    fn = getattr(sync_mod, name)
    res = fn(env.acc, env.store, P, expect_platform=sync_mod.NO_PICK_CHECK, now=clock,
             sleep=lambda s: None, yield_seconds=0)
    assert res["status"] == "skipped" and res["error"] == "kind_not_enabled"
    assert env.acc.calls == [] or all(n != "search_rfis" for n, _ in env.acc.calls)


@pytest.mark.parametrize("argv,name", [(["--backfill-attachments"], "backfill_attachments"),
                                       (["--backfill-history"], "backfill_history")])
def test_backfill_cli_exits_2_when_rfis_turn_off_between_batches(clock, monkeypatch, capsys,
                                                                 argv, name):
    env = enable_env(clock)
    _real_build(monkeypatch, env)
    monkeypatch.setattr(sync_mod, name, lambda *a, **k: {
        "status": "skipped", "batches": 1, "counts": {}, "warnings": [],
        "error": "kind_not_enabled"})
    assert sync_mod.main(["--project", P, *argv]) == 2
    assert "RFIs are turned off for this project" in capsys.readouterr().err


# ====================================================================== health

def _stale_rfi_state(env, clock):
    """An RFI sync state long out of date (stale if RFIs counted; written directly: a sync
    of switched-off RFIs is refused)."""
    for mode in ("full", "incremental"):
        env.store.start_sync(P, mode)
        env.store.finish_sync(P, mode, "ok", {}, [], None, None)
    clock.advance(days=5)


def _fresh_submittals(env, clock):
    for mode in ("full", "incremental"):
        env.store.start_sync(P, mode, item_kind="submittal")
        env.store.finish_sync(P, mode, "ok", {}, [], None, None, item_kind="submittal")


def test_health_ignores_an_off_rfi_kind(clock):
    env = rfis_off(clock)
    env.store.update_project(P, {"status": "active"}, "admin@nya.com")
    _stale_rfi_state(env, clock)
    _fresh_submittals(env, clock)
    body = env.http.get("/api/health").json()
    assert (body["stale"], body["ok"], body["disconnected"]) == (False, True, 0), body
    # on again: the stale RFI state counts
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    body = env.http.get("/api/health").json()
    assert (body["stale"], body["ok"]) == (True, False)


def test_health_counts_every_enabled_kind(clock):
    env = enable_env(clock)
    full_sync(env, clock)  # RFIs fresh, submittals never synced: their first read still due
    body = env.http.get("/api/health").json()
    assert body["stale"] is False and body["ok"] is True
    _fresh_submittals(env, clock)
    body = env.http.get("/api/health").json()
    assert body["stale"] is False and body["ok"] is True
    clock.advance(days=5)  # synced before, now out of date: counts
    full_sync(env, clock)
    body = env.http.get("/api/health").json()
    assert body["stale"] is True and body["ok"] is False


def test_health_never_synced_rfis_still_count(clock):
    """RFIs behave as before: never synced = stale."""
    env = enable_env(clock)
    env.store.update_project(P, {"status": "active"}, "admin@nya.com")
    body = env.http.get("/api/health").json()
    assert body["stale"] is True and body["ok"] is False


def _keep_check(env, kind, ok, code=None):
    project = env.store.get_project(P)
    app_module._keep_check(env.store, P, project, kind, {"ok": ok, "code": code},
                           "admin@nya.com", env.store.now)


def test_health_leaves_out_a_refused_submittal_kind(clock):
    """A submittal kind refused to the account (stored check ok False for the current pick /
    account) never flips health, even with a stale sync state; an answer for another account
    is no answer (the stale state counts again)."""
    env = enable_env(clock)
    full_sync(env, clock)
    _fresh_submittals(env, clock)
    clock.advance(days=5)
    full_sync(env, clock)  # RFIs fresh, submittals 5 days old
    assert env.http.get("/api/health").json()["ok"] is False
    _keep_check(env, "submittal", False, "submittals_forbidden")
    body = env.http.get("/api/health").json()
    assert body["stale"] is False and body["ok"] is True
    # a check for another ACC account does not count
    ident = env.store.get_acc_identity(P)
    env.store.set_connection_user(P, "someone-else", ident["name"], ident["email"], "system")
    assert env.http.get("/api/health").json()["ok"] is False
    # an RFI refusal never hides RFIs
    _keep_check(env, "submittal", True)
    _keep_check(env, "rfi", False, "rfis_forbidden")
    clock.advance(days=5)
    assert env.http.get("/api/health").json()["ok"] is False


def test_health_disconnected_counts_a_submittal_only_project(clock):
    env = rfis_off(clock)
    env.store.update_project(P, {"status": "active"}, "admin@nya.com")
    _fresh_submittals(env, clock)
    env.store.clear_connection(P, by="system")
    body = env.http.get("/api/health").json()
    assert body["disconnected"] == 1 and body["ok"] is False


def test_admin_views_use_the_enabled_kind(clock):
    env = rfis_off(clock)
    env.store.update_project(P, {"status": "active"}, "admin@nya.com")
    _stale_rfi_state(env, clock)
    _fresh_submittals(env, clock)
    sub = env.store.sync_health(P, item_kind="submittal")
    (row,) = [r for r in env.http.get("/api/admin/overview", headers=ADMIN_AUTH)
              .json()["projects"] if r["id"] == P]
    assert row["itemKinds"] == ["submittal"]
    assert row["stale"] is False and row["health"]["state"] != "stale"
    assert row["lastFullSuccessAt"] == sub["lastFullSuccessAt"]
    (h,) = [p for p in env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()["projects"]
            if p["id"] == P]
    assert h["sync"]["stale"] is False and h["itemKinds"] == ["submittal"]
    status = env.http.get(f"/api/admin/projects/{P}/status", headers=ADMIN_AUTH).json()
    assert status["health"]["stale"] is False and status["itemKinds"] == ["submittal"]
    conn = env.http.get(f"{BASE}/connection", headers=ADMIN_AUTH).json()
    assert conn["lastSyncAt"] == sub["lastFullSuccessAt"] or conn["lastSyncAt"] == sub[
        "lastIncrementalSuccessAt"]


def test_firm_numbers_not_available_when_rfis_off(clock):
    env = rfis_off(clock)
    rows = env.http.get("/api/admin/responses", headers=ADMIN_AUTH).json()["projects"]
    (row,) = [r for r in rows if r["project"]["id"] == P]
    assert row["notAvailable"] == "rfis_off"


# ====================================================================== pre-warm

def _with_prewarm(env) -> GroupPrewarmer:
    """A real pre-warmer (the suite runs with VIEW_PREWARM=0), debounce 0, not persisted."""
    registry = env.app.state.registry
    registry.prewarm = GroupPrewarmer(debounce=0, write_debounce=0, persist=False)
    registry.invalidate(P)
    registry.get(P)
    return registry.prewarm


def test_prewarm_builds_no_rfi_group_when_off(clock, monkeypatch):
    env = rfis_off(clock)
    prewarm = _with_prewarm(env)
    with prewarm._mu:
        assert P not in prewarm._services  # no RFI service registered
        assert (P, "submittal") in prewarm._kind_services
    built = []
    monkeypatch.setattr(ViewService, "prewarm_group",
                        lambda self, view_id, *a, **k: built.append((self.kind, view_id)) or True)
    assert env.app.state.registry.kick_prewarm(P)
    assert prewarm.wait_idle(P)
    assert built and all(kind == "submittal" for kind, _ in built)
    assert built[0] == ("submittal", env.sub_view)  # the entry point = the landing kind's


def test_prewarm_drops_an_off_kind(clock):
    env = enable_env(clock)
    assert app_module._ensure_all_submittals(env.store, P, "admin@nya.com")
    prewarm = _with_prewarm(env)
    rt = env.app.state.registry.get(P)
    user = object()
    prewarm.note(rt.views, "inc-1", user, None, "with_nya", saved_query=True)
    prewarm.note(rt.kinds["submittal"].views, "v", user, None, "with_nya", saved_query=True)
    with prewarm._mu:
        assert P in prewarm._services and P in prewarm._landing
    env.store.set_item_kinds(P, ["submittal"], "admin@nya.com")
    env.app.state.registry.get(P)
    with prewarm._mu:
        assert P not in prewarm._services and P not in prewarm._landing
        kinds = {getattr(r.service, "kind", "rfi") for k, r in prewarm._recent.items()
                 if k[0] == P}
        assert kinds == {"submittal"}
    env.store.set_item_kinds(P, ["rfi"], "admin@nya.com")
    env.app.state.registry.get(P)
    with prewarm._mu:
        assert P in prewarm._services
        assert (P, "submittal") not in prewarm._kind_services
        assert (P, "submittal") not in prewarm._kind_landing
        assert not any(k[0] == P for k in prewarm._recent)


# ====================================================================== back on

def test_turned_on_again_everything_is_back(clock):
    env = rfis_off(clock)
    assert env.http.get(f"{BASE}/views", headers=ADMIN_AUTH).status_code == 404
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    for path in ("/views", f"/views/{env.rfi_view}/rows", "/rfis/find?number=1",
                 f"/rfis/{env.rfi_id}", "/fields", "/highlight-rules", "/internal-columns"):
        r = env.http.get(BASE + path, headers=ADMIN_AUTH)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    rows = env.http.get(f"{BASE}/views/{env.rfi_view}/rows?group=all",
                        headers=ADMIN_AUTH).json()
    assert rows  # stored RFIs served at once
    rt = env.app.state.registry.get(P)
    assert [k for k, _ in _kind_syncs(rt)] == ["rfi", "submittal"]


def test_landing_kind_helpers():
    assert item_kinds.landing_kind({"item_kinds": ["submittal"]}) == "submittal"
    assert item_kinds.landing_kind({"item_kinds": ["rfi", "submittal"]}) == "rfi"
