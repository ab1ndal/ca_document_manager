"""Admin portal API (Task 4, `backend/app_admin.py` portal routes): overview, coverage, project
status, back-off clear, warm views, audit search / count / facets / export, settings, server.
InMemoryStore + FakeAcc; never ACC, never a live database."""
from __future__ import annotations

import csv
import io
import json
import threading

import anyio
import pytest

from backend import app_admin
from backend import views as views_mod
from tests import fixtures as fx
from tests.test_app import (ADMIN_AUTH, AUTH, OUTSIDER_AUTH, PM_AUTH, PRINCIPAL_AUTH, P,
                            _second_project, full_sync, make)

OV = "/api/admin/overview"
AUD = "/api/admin/audit"


@pytest.fixture(autouse=True)
def _fresh_caches():
    app_admin.FACETS.clear()
    app_admin.CATALOGS.clear()
    yield
    app_admin.FACETS.clear()


@pytest.fixture
def env(clock):
    return make(clock)


class FakeScheduler:
    def __init__(self, projects=None, failures=0):
        self.projects = projects or {}
        self.failures = failures
        self.cleared: list[str] = []
        self.raise_snapshot = False

    def snapshot(self):
        if self.raise_snapshot:
            raise RuntimeError("boom")
        return {"enabled": True, "every": 600, "fullEvery": 86400,
                "incrementalHours": [0, 24], "fullHours": [1, 5], "maxConcurrent": 2,
                "lastTickAt": None, "projects": dict(self.projects)}

    def request_clear_backoff(self, pid):
        self.cleared.append(pid)
        return self.failures


def _audit_rows(env, action):
    return [a for a in env.store.search_audit(app_admin.AuditQuery(actions=(action,)), 100)]


# ------------------------------------------------------------------ overview


def test_overview_admin_full_principal_limited(env, clock):
    full_sync(env, clock)
    env.store.start_sync(P, "incremental")
    env.store.finish_sync(P, "incremental", "error", {}, [], "HTTP 500 https://acc/x/123", clock())
    _second_project(env.store, "arch-1", status="archived")
    admin = env.http.get(OV, headers=ADMIN_AUTH).json()
    assert admin["viewer"] == "admin"
    row = next(r for r in admin["projects"] if r["id"] == P)
    assert row["lastError"] == "HTTP 500 https://acc/x/123"
    assert row["account"]["name"] == "NYA" and "email" in row["account"]
    assert row["health"]["state"] == "error"
    assert {r["id"] for r in admin["projects"]} >= {P, "arch-1"}
    assert "coverage" not in row
    pr = env.http.get(OV, headers=PRINCIPAL_AUTH)
    assert pr.status_code == 200
    body = pr.json()
    assert body["viewer"] == "principal" and "scheduler" not in body
    assert [r["id"] for r in body["projects"]] == [P]  # archived absent
    prow = body["projects"][0]
    assert prow["lastError"] == "sync_failed"
    assert "account" not in prow and "coverage" not in prow
    assert "https://acc" not in pr.text and "NYA" not in json.dumps(prow)
    assert body["summary"] == {"needAttention": 1, "upToDate": 0}


def test_overview_other_roles_403(env):
    for headers in (AUTH, PM_AUTH, OUTSIDER_AUTH):
        assert env.http.get(OV, headers=headers).status_code == 403


def test_overview_never_calls_acc_and_builds_no_runtime(env):
    for i in range(20):
        _second_project(env.store, f"p-{i}", status=("archived" if i % 3 == 0 else None))
    reg = env.app.state.registry
    reg.prewarm = views_mod.GroupPrewarmer()
    before_rt, before_sv = dict(reg._runtimes), dict(reg.prewarm._services)
    assert env.http.get(OV, headers=ADMIN_AUTH).status_code == 200
    assert env.acc.calls == []
    assert reg._runtimes == before_rt and reg.prewarm._services == before_sv
    rows = env.http.get(OV, headers=ADMIN_AUTH).json()["projects"]
    idle = next(r for r in rows if r["id"] == "p-1")
    assert idle["coordinator"]["idle"] is True and idle["health"]["state"] == "not_syncable"


def test_overview_reads_bounded_per_project(env, monkeypatch):
    for i in range(20):
        _second_project(env.store, f"p-{i}")
    calls = {"n": 0}
    for name in ("get_acc_identity", "sync_health", "list_projects", "get_sync_state",
                 "view_health", "get_project"):
        orig = getattr(env.store, name)

        def counted(*a, _o=orig, **k):
            calls["n"] += 1
            return _o(*a, **k)
        monkeypatch.setattr(env.store, name, counted)
    env.http.get(OV, headers=ADMIN_AUTH)
    assert calls["n"] <= 1 + 2 * 21


def test_overview_part_failure_is_loud_not_fatal(env):
    sched = FakeScheduler()
    sched.raise_snapshot = True
    env.app.state.scheduler = sched
    r = env.http.get(OV, headers=ADMIN_AUTH)
    assert r.status_code == 200
    assert r.json()["scheduler"] == {"error": "unavailable"}
    assert r.json()["projects"][0]["scheduler"] == {"error": "unavailable"}


def test_overview_backoff_from_scheduler(env, clock):
    full_sync(env, clock)
    env.app.state.scheduler = FakeScheduler(
        {P: {"result": "backoff", "failures": 3, "skipTicks": 2, "clearRequested": False}})
    row = env.http.get(OV, headers=ADMIN_AUTH).json()["projects"][0]
    assert row["health"]["state"] == "backoff" and row["scheduler"]["failures"] == 3


# ------------------------------------------------------------------ coverage / status


def test_coverage_on_demand_part_failure(env, clock, monkeypatch):
    full_sync(env, clock)
    _second_project(env.store, "arch-1", status="archived")
    _second_project(env.store, "new-2")
    body = env.http.get("/api/admin/coverage", headers=ADMIN_AUTH).json()["projects"]
    assert set(body[P]) >= {"historyUnread", "goneFromAcc", "detailWaiting"}
    assert body["arch-1"] == {"notAvailable": "archived"}
    assert body["new-2"] == {"notAvailable": "not_syncable"}
    views_mod.HEALTH_CACHE.clear()

    def boom(pid):
        raise RuntimeError("db")
    monkeypatch.setattr(env.store, "view_health", boom)
    body = env.http.get("/api/admin/coverage", headers=ADMIN_AUTH).json()["projects"]
    assert body[P] == {"error": "unavailable"}


def test_project_status_detail_admin_only(env, clock):
    full_sync(env, clock)
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.get(f"/api/admin/projects/{P}/status",
                            headers=headers).status_code == 403
    body = env.http.get(f"/api/admin/projects/{P}/status", headers=ADMIN_AUTH).json()
    assert body["project"]["name"] == "Test project"
    assert body["sync"]["full"]["status"] == "ok" and "coverage" in body
    assert env.http.get("/api/admin/projects/nope/status",
                        headers=ADMIN_AUTH).status_code == 404


# ------------------------------------------------------------------ actions


def test_clear_backoff_audited_and_applied(env):
    sched = env.app.state.scheduler = FakeScheduler(failures=3)
    r = env.http.post(f"/api/admin/projects/{P}/backoff/clear", headers=ADMIN_AUTH)
    assert r.json() == {"cleared": True, "failures": 3} and sched.cleared == [P]
    rows = _audit_rows(env, "sync_backoff_cleared")
    assert [(a["projectId"], a["detail"]) for a in rows] == [(P, {"failures": 3})]


def test_clear_backoff_no_backoff_not_audited(env):
    env.app.state.scheduler = FakeScheduler(failures=0)
    r = env.http.post(f"/api/admin/projects/{P}/backoff/clear", headers=ADMIN_AUTH)
    assert r.json() == {"cleared": False, "failures": 0}
    assert _audit_rows(env, "sync_backoff_cleared") == []


def test_clear_backoff_unknown_project_404_no_audit(env):
    sched = env.app.state.scheduler = FakeScheduler(failures=3)
    r = env.http.post("/api/admin/projects/nope/backoff/clear", headers=ADMIN_AUTH)
    assert r.status_code == 404 and sched.cleared == []
    assert _audit_rows(env, "sync_backoff_cleared") == []


def test_clear_backoff_scheduler_off_409(env):
    r = env.http.post(f"/api/admin/projects/{P}/backoff/clear", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "scheduler_off"}


def test_prewarm_unknown_project_404(env):
    assert env.http.post("/api/admin/projects/nope/prewarm",
                         headers=ADMIN_AUTH).status_code == 404


def test_prewarm_kick_admin_only_and_off_409(env):
    env.app.state.registry.prewarm = views_mod.GroupPrewarmer()
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.post(f"/api/admin/projects/{P}/prewarm",
                             headers=headers).status_code == 403
    _second_project(env.store, "new-2")
    r = env.http.post("/api/admin/projects/new-2/prewarm", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "not_syncable"}
    env.app.state.registry.prewarm = None
    r = env.http.post(f"/api/admin/projects/{P}/prewarm", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "prewarm_off"}


def test_prewarm_registers_entry_point_when_nothing_known(env):
    reg = env.app.state.registry
    reg.prewarm = views_mod.GroupPrewarmer()
    reg._runtimes.clear()
    r = env.http.post(f"/api/admin/projects/{P}/prewarm", headers=ADMIN_AUTH)
    assert r.json() == {"kicked": True}
    assert P in reg.prewarm._services
    reg.prewarm.wait_idle(P)


def test_prewarm_nothing_to_warm_worded(env, monkeypatch):
    env.app.state.registry.prewarm = views_mod.GroupPrewarmer()
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm", lambda pid, **k: False)
    r = env.http.post(f"/api/admin/projects/{P}/prewarm", headers=ADMIN_AUTH)
    assert r.json() == {"kicked": False, "reason": "nothing_to_warm"}


def test_admin_writes_do_not_kick_project_prewarm(env, monkeypatch):
    env.app.state.registry.prewarm = views_mod.GroupPrewarmer()
    kicks = []
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm",
                        lambda pid, **k: kicks.append(pid) or True)
    env.app.state.scheduler = FakeScheduler(failures=1)
    env.http.post(f"/api/admin/projects/{P}/backoff/clear", headers=ADMIN_AUTH)
    assert kicks == []
    env.http.post(f"/api/admin/projects/{P}/prewarm", headers=ADMIN_AUTH)
    assert kicks == [P]


# ------------------------------------------------------------------ audit search


def _seed_audit(env, clock, n=5):
    for i in range(n):
        clock.advance()
        env.store.add_audit(P, "pm@nya.com", "member_initials_set",
                            {"email": f"m{i}@nya.com", "role": "staff"})


def test_audit_search_filters_and_cursor(env, clock):
    _seed_audit(env, clock, 5)
    env.store.add_audit(None, "system", "audit_exported", {"rows": 1})
    page = env.http.get(AUD, params={"project": P, "action": "member_initials_set", "limit": 2},
                        headers=ADMIN_AUTH).json()
    assert len(page["entries"]) == 2 and page["next"]
    e = page["entries"][0]
    assert e["project"] == {"id": P, "name": "Test project"}
    assert e["label"] == "Initials set" and e["summary"].startswith("Set the initials of m")
    seen = [x["summary"] for x in page["entries"]]
    cur = page["next"]
    while cur:
        nxt = env.http.get(AUD, params={"project": P, "action": "member_initials_set", "limit": 2,
                                        "cursor": cur}, headers=ADMIN_AUTH).json()
        seen += [x["summary"] for x in nxt["entries"]]
        cur = nxt["next"]
    assert len(seen) == 5 and len(set(seen)) == 5
    firm = env.http.get(AUD, params={"project": "firm"}, headers=ADMIN_AUTH).json()
    # setup's two members were added to the NYA list too (`firm_person_added`, Task 3)
    assert [x["action"] for x in firm["entries"]] == [
        "audit_exported", "firm_person_added", "firm_person_added"]
    assert firm["entries"][0]["project"] is None


def test_audit_summary_has_no_ids(env):
    views = env.store.list_views(P, "rfi", None)
    shared = next(v for v in views if v["visibility"] == "shared")
    rid = fx.RFI_05887["id"]
    env.store.add_audit(P, "pm@nya.com", "decision_set",
                        {"view": shared["id"], "rfi": rid, "to": "accepted"})
    r = env.http.get(AUD, headers=ADMIN_AUTH)
    body = r.json()
    text = json.dumps([{k: v for k, v in e.items() if k != "project"}
                       for e in body["entries"]])
    assert rid not in text and shared["id"] not in text
    assert body["entries"][0]["summary"] == f'Accepted RFI {fx.RFI_05887["customIdentifier"]} in {shared["name"]}'


def test_audit_summary_private_view_worded(env):
    r = env.http.post(f"/api/projects/{P}/views", headers=PM_AUTH,
                      json={"name": "My secret view", "visibility": "private"})
    vid = r.json()["view"]["id"] if "view" in r.json() else r.json()["id"]
    env.store.add_audit(P, "pm@nya.com", "decision_set",
                        {"view": vid, "rfi": fx.RFI_05887["id"], "to": "rejected"})
    entries = env.http.get(AUD, params={"action": "decision_set"},
                           headers=ADMIN_AUTH).json()["entries"]
    assert "a private view" in entries[0]["summary"]
    assert "My secret view" not in json.dumps(entries)


def test_audit_bad_cursor_400(env):
    for params in ({"cursor": "!!nope"}, {"since": "yesterday"}, {"until": "x"}):
        r = env.http.get(AUD, params=params, headers=ADMIN_AUTH)
        assert r.status_code == 400 and r.json()["error"].startswith("bad_")


def test_audit_count_capped(env, monkeypatch, clock):
    _seed_audit(env, clock, 3)
    body = env.http.get(f"{AUD}/count", params={"action": "member_initials_set"},
                        headers=ADMIN_AUTH).json()
    assert body == {"count": 3, "overCap": False, "cap": 20000}
    monkeypatch.setattr(app_admin, "AUDIT_COUNT_CAP", 2)
    body = env.http.get(f"{AUD}/count", params={"action": "member_initials_set"},
                        headers=ADMIN_AUTH).json()
    assert body == {"count": 2, "overCap": True, "cap": 2}


def test_audit_facets_include_labelled_actions_and_cached(env, monkeypatch):
    env.store.add_audit(P, "pm@nya.com", "brand_new_action", {})
    body = env.http.get(f"{AUD}/facets", headers=ADMIN_AUTH).json()
    acts = {a["action"]: a for a in body["actions"]}
    assert acts["decision_set"]["group"] == "Decisions"
    assert acts["brand_new_action"] == {"action": "brand_new_action",
                                        "label": "Brand new action", "group": "Other"}
    assert {"id": P, "name": "Test project"} in body["projects"]

    def boom():
        raise AssertionError("store read within the cache window")
    monkeypatch.setattr(env.store, "audit_actions_seen", boom)
    monkeypatch.setattr(env.store, "audit_by_values", boom)
    assert env.http.get(f"{AUD}/facets", headers=ADMIN_AUTH).status_code == 200


def test_audit_facets_by_folds_case_with_settings(env):
    env.store.add_audit(P, "Boss@NYA.com", "member_initials_set", {"email": "x@nya.com"})
    by = env.http.get(f"{AUD}/facets", headers=ADMIN_AUTH).json()["by"]
    assert [b for b in by if b.casefold() == "boss@nya.com"] == ["Boss@NYA.com"]
    app_admin.FACETS.clear()
    by = env.http.get(f"{AUD}/facets", headers=ADMIN_AUTH).json()["by"]
    assert "admin@nya.com" in by and by[0] in ("system", by[0])
    got = env.http.get(AUD, params={"by": "Boss@NYA.com"}, headers=ADMIN_AUTH).json()
    assert len(got["entries"]) == 1


# ------------------------------------------------------------------ audit export


def _csv_rows(text):
    assert text.startswith("﻿")
    return list(csv.reader(io.StringIO(text[1:])))


def test_audit_export_csv_headers_bom_and_injection_guard(env):
    env.store.add_audit(P, "=cmd@nya.com", "member_initials_set", {"email": "@evil", "role": "staff"})
    r = env.http.get(f"{AUD}/export", headers=ADMIN_AUTH)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="activity-log-' in r.headers["content-disposition"]
    rows = _csv_rows(r.content.decode("utf-8"))
    assert rows[0] == list(app_admin.ap.CSV_HEADER)
    assert rows[1][2] == "'=cmd@nya.com"


def test_audit_export_over_cap_409(env, monkeypatch, clock):
    _seed_audit(env, clock, 3)
    monkeypatch.setattr(app_admin, "AUDIT_COUNT_CAP", 2)
    r = env.http.get(f"{AUD}/export", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json()["error"] == "audit_export_too_large"
    assert _audit_rows(env, "audit_exported") == []


def test_audit_export_over_byte_budget_409(env, monkeypatch, clock):
    _seed_audit(env, clock, 2)
    monkeypatch.setattr(app_admin, "AUDIT_EXPORT_BYTE_CAP", 10)
    searched = []
    monkeypatch.setattr(env.store, "search_audit", lambda *a, **k: searched.append(a) or [])
    r = env.http.get(f"{AUD}/export", headers=ADMIN_AUTH)
    assert r.status_code == 409
    body = r.json()
    assert body["byteCap"] == 10 and body["bytes"] > 10 and searched == []
    assert _audit_rows(env, "audit_exported") == []


def test_audit_export_pinned_to_count_and_audited_after(env, monkeypatch, clock):
    _seed_audit(env, clock, 450)
    orig = env.store.search_audit
    pages = []

    def search(q, limit):
        pages.append(limit)
        if len(pages) == 1:  # rows added during the export are not in the file
            env.store.add_audit(P, "pm@nya.com", "member_initials_set", {"email": "late@nya.com"})
        return orig(q, limit)
    monkeypatch.setattr(env.store, "search_audit", search)
    refs = []
    orig_refs = env.store.audit_export_refs
    monkeypatch.setattr(env.store, "audit_export_refs",
                        lambda *a: refs.append(a[1]) or orig_refs(*a))
    r = env.http.get(f"{AUD}/export", params={"action": "member_initials_set"}, headers=ADMIN_AUTH)
    rows = _csv_rows(r.content.decode("utf-8"))
    assert len(rows) - 1 == 450 and "late@nya.com" not in r.text
    assert set(pages) == {200} and set(refs) == {200}  # narrow name pass, 200-row pages
    (audit,) = _audit_rows(env, "audit_exported")
    assert audit["projectId"] is None
    assert audit["detail"]["rows"] == 450 and audit["detail"]["complete"] is True
    assert audit["detail"]["filters"]["actions"] == ["member_initials_set"]


def test_audit_export_resolves_names_once_per_project(env, monkeypatch):
    rid = fx.RFI_05887["id"]
    for _ in range(450):
        env.store.add_audit(P, "pm@nya.com", "attachments_downloaded", {"rfiId": rid, "files": 1})
    n = {"rfi": 0}
    orig = env.store.rfi_numbers
    monkeypatch.setattr(env.store, "rfi_numbers",
                        lambda *a: n.__setitem__("rfi", n["rfi"] + 1) or orig(*a))
    r = env.http.get(f"{AUD}/export", headers=ADMIN_AUTH)
    assert n["rfi"] == 1 and fx.RFI_05887["customIdentifier"] in r.text


def test_audit_names_catalog_cached_by_context_generation(env, monkeypatch):
    env.store.add_audit(P, "pm@nya.com", "field_updated",
                        {"key": "status", "before": {"name": "A"}, "after": {"name": "B"}})
    loads = []
    orig = app_admin.load_catalog
    monkeypatch.setattr(app_admin, "load_catalog", lambda *a: loads.append(a) or orig(*a))
    for _ in range(3):
        assert env.http.get(AUD, headers=ADMIN_AUTH).status_code == 200
    assert len(loads) == 1


def test_audit_export_disconnect_audits_once_off_loop(env, monkeypatch, clock):
    _seed_audit(env, clock, 450)
    threads = []
    orig_add = env.store.add_audit

    def add_audit(*a):
        threads.append(threading.current_thread())
        return orig_add(*a)
    monkeypatch.setattr(env.store, "add_audit", add_audit)
    sent: list[bytes] = []
    loop_thread = []

    async def drive():
        loop_thread.append(threading.current_thread())
        first = anyio.Event()

        async def receive():
            await first.wait()
            return {"type": "http.disconnect"}

        async def send(msg):
            if msg["type"] == "http.response.body" and msg.get("body"):
                sent.append(msg["body"])
                first.set()
                await anyio.sleep(0.05)

        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                 "http_version": "1.1", "method": "GET", "scheme": "http",
                 "path": f"{AUD}/export", "raw_path": f"{AUD}/export".encode(),
                 "query_string": b"", "root_path": "",
                 "headers": [(b"host", b"test"), (b"authorization", b"Bearer admin-token")],
                 "client": ("127.0.0.1", 1), "server": ("test", 80), "state": {}}
        await env.app(scope, receive, send)

    anyio.run(drive)
    rows = _audit_rows(env, "audit_exported")
    assert len(rows) == 1
    d = rows[0]["detail"]
    assert d["complete"] is False and d["rows"] < 450
    assert threads and threads[-1] is not loop_thread[0]


# ------------------------------------------------------------------ settings / server


def test_settings_never_contains_secrets(env):
    r = env.http.get("/api/admin/settings", headers=ADMIN_AUTH)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == set(app_admin.ap.SETTINGS_ALLOWED)
    s = env.app.state.settings
    for secret in (s.aps_client_secret, s.pg_user, *s.token_enc_keys):
        assert secret not in r.text
    assert body["apsClientId"] == "cid" and body["schedulerEnabled"] is False


def test_server_stats_names_projects(env, clock):
    from backend.acc import stats as acc_stats
    acc_stats.record_call(P, "GET", "https://developer.api.autodesk.com/x", 200)
    r = env.http.get("/api/admin/server", headers=ADMIN_AUTH)
    assert r.status_code == 200
    body = r.json()
    calls = body["acc"]["calls"]
    assert calls and all("project" not in c for c in calls)
    assert any(c["projectName"] == "Test project" for c in calls)
    assert "groups" in body["caches"] and "views" in body["process"]


def test_audit_firm_person_filter_names_the_current_label(env):
    """The NYA people tab's "Recent changes" (people-directory Task 8b): one person's firm-wide
    rows, worded with their current label (an override renames the history), never an id."""
    firm = env.store.list_firm_people()
    fid = firm[0]["id"]
    env.store.set_firm_person(fid, expected_version=firm[0]["version"], by="admin@nya.com",
                              name_override="Former employee 12")
    body = env.http.get(AUD, params={"project": "firm", "person": fid},
                        headers=ADMIN_AUTH).json()
    actions = [e["action"] for e in body["entries"]]
    assert actions[0] == "firm_person_renamed" and "firm_person_added" in actions
    assert all("Former employee 12" in e["summary"] for e in body["entries"])
    assert fid not in json.dumps(body["entries"])
    # `person` applies only to firm-wide rows
    every = env.http.get(AUD, params={"person": fid}, headers=ADMIN_AUTH).json()
    assert len(every["entries"]) > len(body["entries"])
