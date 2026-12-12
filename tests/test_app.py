"""Task 8 (FastAPI app) and Task 8b (refresh coordinator, scheduler).

FakeAcc-based client + InMemoryStore + TestClient; never live ACC. The Postgres variant of
`test_view_statement_timeout_returns_503_fast` runs only with PG_TEST_DB.
"""
from __future__ import annotations

import contextlib
import io
import re
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import psycopg
import psycopg_pool
import pytest
from fastapi.testclient import TestClient

from backend import app as app_mod
from backend.acc.client import authorize_url
from backend.app import RefreshCoordinator, Scheduler, create_app
from backend.auth import User
from backend.conditions import project as cp
from backend.errors import AccAuthExpired, AccError, AuthRequired, ServiceUnavailable
from backend.projects import ProjectRuntime
from backend.rfi_columns import parse_ts
from backend.settings import Settings
from backend.store import DiscoveredField
from backend.sync import NO_PICK_CHECK, run_sync
from tests import fixtures as fx
from tests.fakes import (FakeAcc, InMemoryStore,
                         force_highlight_source)

P = fx.PROJECT_ID
BASE = f"/api/projects/{P}"
FRONT = "http://localhost:5173"
SETTINGS = Settings(
    app_env="dev", bind_host="127.0.0.1", aps_client_id="cid", aps_client_secret="secret",
    aps_redirect_uri="http://localhost:8000/callback",
    frontend_origins=(FRONT,), pg_host="pg.invalid", pg_db="cadocmgr_none", pg_user="nobody",
    entra_tenant_id="tenant", entra_api_audience="aud-guid", auth_mode="entra",
    firm_admins=frozenset({"admin@nya.com", "boss@nya.com"}),
    token_enc_keys=(fx.TEST_TOKEN_KEY,))

USER = User("oid-user", "user@nya.com", "Ursula", False, frozenset({"user@nya.com"}))  # staff
PM = User("oid-pm", "pm@nya.com", "Pam", False, frozenset({"pm@nya.com"}))
PRINCIPAL = User("oid-pr", "pr@nya.com", "Pria", False, frozenset({"pr@nya.com"}), True)
OUTSIDER = User("oid-out", "out@nya.com", "Otto", False, frozenset({"out@nya.com"}))
ADMIN = User("oid-admin", "admin@nya.com", "Ada", True, frozenset({"admin@nya.com"}))
AUTH = {"Authorization": "Bearer user-token"}
PM_AUTH = {"Authorization": "Bearer pm-token"}
PRINCIPAL_AUTH = {"Authorization": "Bearer principal-token"}
OUTSIDER_AUTH = {"Authorization": "Bearer outsider-token"}
ADMIN_AUTH = {"Authorization": "Bearer admin-token"}
TOKENS = {"user-token": USER, "pm-token": PM, "principal-token": PRINCIPAL,
          "outsider-token": OUTSIDER, "admin-token": ADMIN}


class FakeValidator:
    def validate(self, raw: str) -> User:
        user = TOKENS.get(raw)
        if user is None:
            raise AuthRequired()
        return user


class FakeClient(FakeAcc):
    """FakeAcc (AccLike) plus the OAuth / download surface of AccClient."""

    def __init__(self, store, rfis=(), *, project_id=P, **kw):
        super().__init__(rfis, types=fx.RFI_TYPES, **kw)
        self.store = store
        self.project_id = project_id
        self.connect_codes: list[str] = []
        self.next_user = (fx.NYA_USER_ID, "NYA")
        # the attachment folder every RFI has here: (name, bytes) in listing order
        self.files = [("Sheet A-101.pdf", b"%PDF-1.7 sheet")]
        self.fetched: list[str] = []  # version ids downloaded
        self.download_error: Exception | None = None
        self.download_urns: list[str] = []
        self.hubs = [{"id": "b.hub-1", "name": "NYA Hub", "region": "US"}]
        self.hub_projects = {"b.hub-1": [{"id": "plat-b", "name": "Project B"},
                                         {"id": "plat-c", "name": "Project C"}]}
        self.platform_error: Exception | None = None

    def list_hubs(self) -> list[dict]:
        if self.platform_error is not None:
            raise self.platform_error
        return [dict(h) for h in self.hubs]

    def list_projects(self, hub_id: str) -> list[dict]:
        if self.platform_error is not None:
            raise self.platform_error
        return [dict(p) for p in self.hub_projects.get(hub_id, [])]

    def authorize_url(self, state: str) -> str:
        return f"https://developer.api.autodesk.com/authentication/v2/authorize?state={state}"

    def exchange_code(self, code: str) -> dict:
        self.connect_codes.append(code)
        return {"access_token": "at-new", "refresh_token": "rt-new", "expires_in": 3600}

    def connect_with_code(self, code: str, *, by: str = "system") -> None:
        tok = self.exchange_code(code)
        self.store.replace_connection(self.project_id, tok["access_token"],
                                      tok["refresh_token"], tok["expires_in"], None, "", by=by)

    def identify(self, access_token: str | None = None) -> dict:
        self.identify_tokens = getattr(self, "identify_tokens", []) + [access_token]
        uid, name = self.next_user
        return {"user_id": uid, "name": name, "email": ""}

    def folder_files(self, folder_urn: str, *, deadline=None) -> list[dict]:
        self.deadlines = getattr(self, "deadlines", []) + [("list", deadline)]
        self.download_urns.append(folder_urn)
        if self.download_error is not None:
            raise self.download_error
        return [{"name": n, "versionId": f"v{i}", "size": len(b), "modifiedAt": None}
                for i, (n, b) in enumerate(self.files)]

    def iter_version(self, version_id: str, *, deadline=None):
        self.deadlines = getattr(self, "deadlines", []) + [("file", deadline)]
        self.fetched.append(version_id)
        yield self.files[int(version_id[1:])][1]


def landing(acc: str, pid: str = P) -> str:
    """Where the OAuth callback sends the browser: the project's setup page."""
    return f"{FRONT}/?project={pid}&page=setup&acc={acc}"


def setup_project(store, *, connect=True, views=True):
    """P as an existing project registered in place (status active, platform project = P,
    the connection relabeled to it): the shape UCSF has. Members: USER staff, PM pm."""
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    if connect:
        store.replace_connection("global", "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.register_existing(P, "Test project", "admin@nya.com", {})
    # INC 1-6 as views (conditions mode; `views=False`: none yet)
    if views:
        fx.seed_inc_views(store, P)
    store.upsert_member(P, USER.upn, "staff", "admin@nya.com", create_firm_person=True)
    store.upsert_member(P, PM.upn, "pm", "admin@nya.com", create_firm_person=True)


def make(clock, *, store=None, rfis=None, connect=True, client_cls=FakeClient, views=True,
         **kw):
    store = store if store is not None else InMemoryStore(now=clock)
    rfis = fx.real_rfis() if rfis is None else rfis
    if store.get_project(P) is None:
        setup_project(store, connect=connect, views=views)
    if rfis:
        store.upsert_detail_rows(P, rfis)
        cp.apply_rules(store, P, rederive_limit=None)  # NYA marks, groups, scope (a sync's end)
    clients: dict[str, FakeClient] = {}

    def client_factory(settings, sync_store, project_id, platform_id):
        if project_id not in clients:
            clients[project_id] = client_cls(store, rfis if project_id == P else (),
                                             project_id=project_id, now=clock)
        return clients[project_id]

    client_factory(SETTINGS, store, P, P)
    kw.setdefault("sync_every", 0)
    app = create_app(settings=SETTINGS, store=store, client_factory=client_factory,
                     validator=FakeValidator(), now=clock, **kw)
    return SimpleNamespace(app=app, store=store, acc=clients[P], clients=clients,
                           http=TestClient(app), coord=app.state.registry.get(P).sync)


def full_sync(env, clock):
    res = run_sync(env.acc, env.store, P, "full", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] == "ok", res
    env.acc.calls.clear()
    return res


def window_passes(acc):
    return [a for n, a in acc.calls if n == "search_rfis"
            and "updatedAt" in (a.get("filter") or {}) and a.get("offset", 0) == 0
            and "fields" not in a]  # the customAttributes pass is not a window pass


def all_searches(acc):
    return [a for n, a in acc.calls if n == "search_rfis"]


@pytest.fixture
def env(clock):
    return make(clock)


# ====================================================================== auth gate

DECISION = {"rfiId": "x", "decision": "accepted", "expectedVersion": None, "signature": "s"}
PROTECTED = [
    ("GET", "/api/me", None, "user"),
    ("GET", "/api/projects", None, "user"),
    ("GET", "/api/admin/health", None, "admin"),
    ("GET", "/api/admin/metrics", None, "admin"),
    ("GET", "/api/admin/sync-runs", None, "admin"),
    ("GET", "/api/admin/sync-runs/summary", None, "admin"),
    ("GET", "/api/admin/sync-runs/1", None, "admin"),
    ("GET", "/api/admin/overview", None, "firm_viewer"),
    ("GET", "/api/admin/responses", None, "firm_viewer"),
    ("GET", "/api/admin/coverage", None, "admin"),
    ("GET", f"/api/admin/projects/{P}/status", None, "admin"),
    ("POST", f"/api/admin/projects/{P}/backoff/clear", None, "admin"),
    ("POST", f"/api/admin/projects/{P}/prewarm", None, "admin"),
    ("GET", "/api/admin/audit", None, "admin"),
    ("GET", "/api/admin/audit/count", None, "admin"),
    ("GET", "/api/admin/audit/facets", None, "admin"),
    ("GET", "/api/admin/audit/export", None, "admin"),
    ("GET", "/api/admin/settings", None, "admin"),
    ("GET", "/api/admin/server", None, "admin"),
    ("POST", "/api/client-events", {"events": []}, "user"),
    ("GET", BASE, None, "view"),
    ("POST", f"{BASE}/connection/connect", None, "connect"),
    ("POST", f"{BASE}/connection/disconnect", None, "connect"),
    ("GET", f"{BASE}/views/INC%203", None, "view"),
    ("POST", f"{BASE}/views/INC%203/decisions", DECISION, "decide"),
    ("POST", f"{BASE}/views/INC%203/seen", {"cutoff": "2026-11-25T12:00:00+00:00"}, "view"),
    ("POST", f"{BASE}/views/INC%203/seen/undo",
     {"cutoff": "2026-11-25T12:00:00+00:00", "previous": None}, "view"),
    ("POST", f"{BASE}/views/refresh", None, "view"),
    ("POST", f"{BASE}/sync", None, "view"),
    ("GET", f"{BASE}/rfis/attributes", None, "view"),
    ("GET", f"{BASE}/rfis/find?number=5887", None, "view"),
    ("GET", f"{BASE}/rfis/{fx.RFI_05887['id']}", None, "view"),
    ("GET", f"{BASE}/lookups", None, "view"),
    ("GET", f"{BASE}/config/increments", None, "view"),
    ("POST", f"{BASE}/config/increments", {"configs": {"INC 1": {"searchTerm": "x"}}}, "edit_settings"),
    ("GET", f"{BASE}/rfis/{fx.RFI_05887['id']}/attachments", None, "export"),
    ("POST", f"{BASE}/rfis/{fx.RFI_05887['id']}/attachments/zip", None, "export"),
    ("POST", f"{BASE}/rfis/{fx.RFI_05887['id']}/attachments/file", {"ref": "x"}, "export"),
    ("POST", "/api/projects", {"id": "new-1", "name": "New"}, "create_project"),
    ("PATCH", BASE, {"name": "Renamed"}, "manage_project"),
    ("DELETE", BASE, None, "manage_project"),
    ("GET", f"{BASE}/connection", None, "manage_members"),
    ("GET", f"{BASE}/platform/hubs", None, "connect"),
    ("GET", f"{BASE}/platform/hubs/b.hub-1/projects", None, "connect"),
    ("PUT", f"{BASE}/platform-project",
     {"hubId": "b.hub-1", "projectId": "plat-b", "name": "Project B", "region": "US"}, "connect"),
    ("GET", f"{BASE}/members", None, "manage_members"),
    ("POST", f"{BASE}/members", {"email": "new@nya.com", "role": "staff"}, "manage_members"),
    ("DELETE", f"{BASE}/members/user%40nya.com", None, "manage_members"),
    ("PATCH", f"{BASE}/members/user%40nya.com", {"initials": "UU"}, "manage_members"),
    ("GET", f"{BASE}/audit", None, "manage_members"),
    ("POST", f"{BASE}/audit/export", {"kind": "excel", "view": "INC 3", "rows": 1}, "export"),
    ("GET", f"{BASE}/fields", None, "view"),
    ("GET", f"{BASE}/dashboard", None, "view"),
    ("PATCH", f"{BASE}/fields/status", {"hidden": True, "version": 0}, "edit_settings"),
    ("PATCH", f"{BASE}/fields/status/options/open", {"hidden": True, "version": 0}, "edit_settings"),
    ("POST", f"{BASE}/fields/import", None, "edit_settings"),
    ("GET", f"{BASE}/fields/import/last", None, "view"),
    ("GET", f"{BASE}/views", None, "view"),
    ("POST", f"{BASE}/views", {"name": "Mine", "visibility": "private"}, "view"),
    ("PUT", f"{BASE}/views/order", {"ids": []}, "edit_settings"),
    ("POST", f"{BASE}/views/starter", {"preset": "all"}, "edit_settings"),
    ("POST", f"{BASE}/views/increment-rules", {"views": []}, "edit_settings"),
    ("PUT", f"{BASE}/views/INC%203", {"version": 1, "name": "X"}, "view"),
    ("DELETE", f"{BASE}/views/INC%203?version=1", None, "view"),
    ("GET", f"{BASE}/views/INC%203/rows", None, "view"),
    ("POST", f"{BASE}/conditions/try", {"kind": "rfi", "target": "filter"}, "view"),
    ("GET", f"{BASE}/conditions/schema", None, "view"),
    ("GET", f"{BASE}/coverage/unlisted", None, "manage_members"),
    ("GET", f"{BASE}/sync-runs", None, "manage_members"),
    ("POST", f"{BASE}/conditions/tags/parse", {"tagSet": "inc", "text": "INC 3"}, "view"),
    ("GET", f"{BASE}/settings/scope", None, "view"),
    ("PUT", f"{BASE}/settings/scope", {"version": 0, "value": None}, "edit_settings"),
    ("GET", f"{BASE}/settings/received", None, "view"),
    ("PUT", f"{BASE}/settings/received", {"version": 0, "value": None}, "edit_settings"),
    ("GET", f"{BASE}/settings/tags", None, "view"),
    ("PUT", f"{BASE}/settings/tags", {"version": 0, "value": []}, "edit_settings"),
    ("GET", f"{BASE}/settings/nya-parties?kind=submittal", None, "edit_settings"),
    ("PUT", f"{BASE}/settings/nya-parties?kind=submittal", {"version": 0, "refs": []},
     "edit_settings"),
    ("GET", f"{BASE}/settings/nya-parties/preview?kind=submittal", None, "edit_settings"),
    ("GET", f"{BASE}/settings/nya", None, "edit_settings"),
    ("POST", f"{BASE}/settings/nya/preview", {"doc": {"v": 1}}, "edit_settings"),
    ("PUT", f"{BASE}/settings/nya", {"version": 0, "doc": {"v": 1}, "previewHash": "x"},
     "edit_settings"),
    ("GET", f"{BASE}/settings/review-days?kind=submittal", None, "view"),
    ("PUT", f"{BASE}/settings/review-days?kind=submittal", {"reviewBusinessDays": 15},
     "edit_settings"),
    ("GET", f"{BASE}/settings/overdue-by", None, "view"),
    ("PUT", f"{BASE}/settings/overdue-by", {"overdueBy": "acc"}, "edit_settings"),
    ("GET", f"{BASE}/highlight-rules", None, "view"),
    ("POST", f"{BASE}/highlight-rules", {"kind": "rfi", "name": "X", "color": "red"}, "edit_rules"),
    ("PUT", f"{BASE}/highlight-rules/order", {"kind": "rfi", "ids": []}, "edit_rules"),
    ("PUT", f"{BASE}/highlight-rules/hr_000001", {"version": 1, "name": "X"}, "edit_rules"),
    ("DELETE", f"{BASE}/highlight-rules/hr_000001?version=1", None, "edit_rules"),
    ("GET", f"{BASE}/internal-columns", None, "view"),
    # route needs `view`; a project-scope column needs `edit_settings` (view scope: the view's
    # edit right, tests/test_app_internal.py)
    ("POST", f"{BASE}/internal-columns", {"name": "Hot", "type": "text", "scope": "project"},
     "edit_settings"),
    ("PATCH", f"{BASE}/internal-columns/hot", {"version": 1, "name": "X"}, "view"),
    ("POST", f"{BASE}/internal-columns/hot/archive", {"version": 1}, "view"),
    ("POST", f"{BASE}/internal-columns/hot/restore", {"version": 1}, "view"),
    ("GET", f"{BASE}/internal-columns/hot/values", None, "edit_settings"),
    ("GET", f"{BASE}/internal-columns/hot/converted-texts?view=inc-3", None, "export"),
    ("GET", f"{BASE}/views/INC%203/column-tally?person=engr", None, "view"),
    ("POST", f"{BASE}/internal-columns/convert-to-person",
     {"columnIds": ["hot"], "versions": {"hot": 1}}, "edit_settings"),
    ("GET", f"{BASE}/views/INC%203/internal-values?rfiId=x", None, "view"),
    ("PUT", f"{BASE}/views/INC%203/internal-values",
     {"rfiId": "x", "columnId": "hot", "value": "A", "expectedVersion": None}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/internal-values/carry-forward", {"itemId": "x"},
     "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/internal-values/dismiss",
     {"rfiId": "x", "columnId": "hot", "values": ["x"]}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/internal-values/carry-forward/undo",
     {"itemId": "x", "cells": [{"column": "hot", "version": 1}]}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/internal-columns/copy",
     {"sourceIds": ["hot"], "version": 1}, "view"),
    ("POST", f"{BASE}/views/INC%203/internal-columns/preset",
     {"layout": "inc3-log", "version": 1}, "view"),
    # live updates (backend/app_live.py): without the lifespan the hub is the disabled stub,
    # so an allowed stream answers 503 live_off (never an endless body here)
    ("GET", f"{BASE}/views/INC%203/live?session=abcdefghijklmnop0001", None, "view"),
    ("GET", f"{BASE}/views/INC%203/cell-locks", None, "view"),
    ("POST", f"{BASE}/views/INC%203/cell-locks",
     {"itemId": "x", "columnId": "hot", "session": "abcdefghijklmnop0001"}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/cell-locks/renew",
     {"itemId": "x", "columnId": "hot", "lease": "l"}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/cell-locks/release",
     {"itemId": "x", "columnId": "hot", "lease": "l"}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/cell-locks/take-over",
     {"itemId": "x", "columnId": "hot", "session": "abcdefghijklmnop0001"}, "edit_internal"),
    ("POST", f"{BASE}/views/INC%203/presence",
     {"session": "abcdefghijklmnop0001", "where": "table"}, "view"),
    ("GET", f"{BASE}/log-layouts", None, "view"),
    ("PUT", f"{BASE}/log-layouts", {"layouts": []}, "edit_settings"),
    ("GET", f"{BASE}/views/INC%203/log-layouts", None, "view"),
    ("GET", f"{BASE}/log-review-days", None, "view"),
    ("PUT", f"{BASE}/log-review-days", {"x": 1}, "edit_settings"),
    ("PUT", f"{BASE}/item-kinds", {"kinds": ["rfi"]}, "manage_project"),
    ("POST", f"{BASE}/item-kinds/check?kind=rfi", None, "manage_project"),
    ("GET", f"{BASE}/submittals/find?number=1", None, "view"),
    ("GET", f"{BASE}/submittals/sub-x", None, "view"),
    # people (backend/app_people.py): the directory is read by every viewer (pickers), the
    # rest is manage_members; the NYA list is firm Admins only
    ("GET", f"{BASE}/people", None, "view"),
    ("GET", f"{BASE}/people/candidates?q=a", None, "manage_members"),
    ("POST", f"{BASE}/people", {"kind": "company", "name": "HDR"}, "manage_members"),
    ("PATCH", f"{BASE}/people/dp-x", {"version": 1, "name": "X"}, "manage_members"),
    ("POST", f"{BASE}/people/dp-x/inactive", {"version": 1}, "manage_members"),
    ("POST", f"{BASE}/people/dp-x/active", {"version": 1}, "manage_members"),
    ("GET", "/api/firm/people", None, "firm_admin"),
    ("GET", "/api/firm/people/refresh", None, "firm_admin"),
    ("POST", "/api/firm/people/refresh", None, "firm_admin"),
    ("POST", "/api/firm/people/import-csv", None, "firm_admin"),
    ("POST", "/api/firm/people/review",
     {"changes": [{"id": "fp-x", "state": "kept", "version": 1}]}, "firm_admin"),
    ("POST", "/api/firm/people", {"email": "z@nya.com", "name": "Z"}, "firm_admin"),
    ("PATCH", "/api/firm/people/fp-x", {"version": 1, "name": "Z"}, "firm_admin"),
    ("POST", "/api/firm/people/fp-x/status", {"version": 1, "status": "left"}, "firm_admin"),
    ("POST", "/api/firm/people/fp-x/link", {"version": 1, "decision": "same"}, "firm_admin"),
    ("GET", f"{BASE}/submittals/sub-x/attachments", None, "export"),
    ("POST", f"{BASE}/submittals/sub-x/attachments/zip", None, "export"),
    ("POST", f"{BASE}/submittals/sub-x/attachments/file", {"ref": "x"}, "export"),
]
PUBLIC = {"/api/acc/connect/start", "/callback", "/api/health"}


def _template(path: str) -> str:
    path = path.split("?")[0]
    return (path.replace("/api/admin/projects/" + P, "/api/admin/projects/{pid}")
            .replace(BASE, "/api/projects/{pid}").replace("INC%203", "{view}")
            .replace("hubs/b.hub-1/", "hubs/{hub_id}/")
            .replace("members/user%40nya.com", "members/{email}")
            .replace(f"rfis/{fx.RFI_05887['id']}", "rfis/{rfi_id}")
            .replace("submittals/sub-x", "submittals/{sid}")
            .replace("fields/status/options/open", "fields/{key}/options/{option_id}")
            .replace("fields/status", "fields/{key}")
            .replace("highlight-rules/hr_000001", "highlight-rules/{rule_id}")
            .replace("internal-columns/hot", "internal-columns/{col_id}")
            .replace("sync-runs/1", "sync-runs/{run_id}")
            .replace("people/dp-x", "people/{person_id}")
            .replace("people/fp-x", "people/{person_id}"))


def test_requires_bearer_except_oauth_routes(env):
    # every API route is either protected (each checked by the test below) or a public one
    declared = {(m, r.path) for r in env.app.routes if hasattr(r, "methods")
                for m in r.methods if m != "HEAD"
                if r.path.startswith("/api") or r.path == "/callback"}
    covered = {(m, _template(p)) for m, p, _, _ in PROTECTED}
    assert {(m, p) for m, p in declared if p not in PUBLIC} == covered


# one test per route, so xdist spreads the sweep over the workers
@pytest.mark.parametrize("method,path,body", [e[:3] for e in PROTECTED],
                         ids=[f"{m} {_template(p)}" for m, p, _, _ in PROTECTED])
def test_protected_route_without_bearer_is_401(env, method, path, body):
    for headers in ({}, {"Authorization": "Bearer junk"}, {"Authorization": "Basic x"}):
        r = env.http.request(method, path, json=body, headers=headers)
        assert r.status_code == 401, (method, path, headers, r.text)
        assert r.json() == {"error": "unauthenticated"}
    # no side effects
    assert env.acc.calls == [] and env.acc.download_urns == []
    assert env.store.get_config(P, "increments") is None
    assert env.store.get_acc_identity(P)["connected"] is True
    assert env.store.get_project("new-1") is None
    assert len(env.store.list_members(P)) == 2


def test_bearerless_routes_are_guarded_otherwise(env):
    # the bearer-less routes are guarded by state/nonce/cookie instead, never 401
    assert env.http.get("/api/acc/connect/start", follow_redirects=False).status_code == 400
    assert env.http.get("/callback?code=c&state=s", follow_redirects=False).status_code == 400
    assert env.http.get("/api/health").status_code == 200

    me = env.http.get("/api/me", headers=AUTH)
    assert me.json() == {"oid": "oid-user", "upn": "user@nya.com", "name": "Ursula",
                         "isAdmin": False, "isPrincipal": False}
    assert env.http.get("/api/me", headers=PRINCIPAL_AUTH).json()["isPrincipal"] is True


def test_admin_only_connect_disconnect(env):
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.post(f"{BASE}/connection/connect", headers=headers).status_code == 403
        assert env.http.post(f"{BASE}/connection/disconnect", headers=headers).status_code == 403
    assert env.store.get_acc_identity(P)["connected"] is True

    r = env.http.post(f"{BASE}/connection/connect", headers=ADMIN_AUTH)
    assert r.status_code == 200
    start = urlparse(r.json()["startUrl"])
    assert start.path == "/api/acc/connect/start"
    qs = parse_qs(start.query)
    state, nonce = qs["state"][0], qs["nonce"][0]
    assert env.store.consume_oauth_state(state, nonce)[:3] == (P, "oid-admin", "admin@nya.com")

    r = env.http.post(f"{BASE}/connection/disconnect", headers=ADMIN_AUTH)
    assert r.status_code == 200
    ident = env.store.get_acc_identity(P)
    assert ident["connected"] is False and ident["user_id"] == fx.NYA_USER_ID
    assert env.store.list_audit(P)[0]["action"] == "disconnected"
    assert env.store.list_audit(P)[0]["by"] == "admin@nya.com"
    detail = env.http.get(BASE, headers=PM_AUTH).json()
    assert detail["connection"]["connected"] is False
    assert detail["connection"]["accountName"] == "NYA"
    assert set(detail["sync"]) >= {"running", "lastIncrementalSuccessAt", "stale"}


# ====================================================================== project access

def _second_project(store, pid="other-1", *, status=None, members=()):
    store.create_project(pid, f"Project {pid}", "acc", "admin@nya.com")
    if status is not None:
        store.update_project(pid, {"status": status}, "admin@nya.com")
    for email, role in members:
        store.upsert_member(pid, email, role, "admin@nya.com", create_firm_person=True)
    return pid


def _ids(resp):
    return [p["id"] for p in resp.json()["projects"]]


def test_projects_list_member_sees_only_own(env):
    _second_project(env.store, "other-1")
    _second_project(env.store, "gone-1", status="archived", members=[(USER.upn, "pm")])
    r = env.http.get("/api/projects", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"projects": [{"id": P, "name": "Test project", "status": "active",
                                      "role": "staff",
                                      "permissions": ["view", "export", "decide",
                                                      "edit_rules", "edit_internal"],
                                      "itemKinds": ["rfi"]}]}
    assert env.http.get("/api/projects", headers=OUTSIDER_AUTH).json() == {"projects": []}
    principal = env.http.get("/api/projects", headers=PRINCIPAL_AUTH).json()["projects"]
    assert sorted(p["id"] for p in principal) == sorted([P, "other-1"])
    assert all(p["role"] == "principal" and p["permissions"] == ["view", "export"]
               for p in principal)
    admin = env.http.get("/api/projects", headers=ADMIN_AUTH).json()["projects"]
    assert sorted(p["id"] for p in admin) == sorted([P, "other-1", "gone-1"])
    assert all(p["role"] == "admin" for p in admin)


def test_project_detail_shape_and_connection_fields(env):
    staff = env.http.get(BASE, headers=AUTH)
    assert staff.status_code == 200
    body = staff.json()
    assert body["id"] == P and body["name"] == "Test project" and body["status"] == "active"
    assert body["role"] == "staff"
    assert body["permissions"] == ["view", "export", "decide", "edit_rules",
                                   "edit_internal"]
    assert body["connection"] == {"connected": True}  # no account details without manage_members
    for key in body:
        assert "_" not in key  # camelCase JSON
    pm = env.http.get(BASE, headers=PM_AUTH).json()
    assert pm["role"] == "pm" and "manage_members" in pm["permissions"]
    assert pm["connection"]["connected"] is True and pm["connection"]["accountName"] == "NYA"
    assert "accountEmail" in pm["connection"]


def test_principal_unassigned_view_export_only(env):
    urn = "urn:adsk.wipprod:fs.folder:co.p1"
    rfi = fx.make_rfi(virtualFolderUrn=urn)
    env.store.upsert_detail_rows(P, [rfi])
    h = PRINCIPAL_AUTH
    detail = env.http.get(BASE, headers=h).json()
    assert detail["role"] == "principal" and detail["permissions"] == ["view", "export"]
    assert detail["connection"] == {"connected": True}
    assert env.http.get(f"{BASE}/views/INC%203", headers=h).status_code == 200
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=h)
    assert r.status_code == 200
    assert env.http.post(f"{BASE}/views/INC%203/decisions", headers=h,
                         json=DECISION).status_code == 403
    assert env.http.post(f"{BASE}/config/increments", headers=h,
                         json={"configs": {}}).status_code == 403
    # assigned (a member) -> the PM set
    env.store.upsert_member(P, PRINCIPAL.upn, "staff", "admin@nya.com", create_firm_person=True)
    assigned = env.http.get(BASE, headers=h).json()
    assert assigned["permissions"] == ["view", "export", "decide", "edit_rules",
                                       "manage_members", "edit_settings", "edit_internal"]


def test_unknown_project_404(env):
    for headers in (AUTH, ADMIN_AUTH, OUTSIDER_AUTH):
        for method, path, body in [("GET", "/api/projects/nope-1", None),
                                   ("GET", "/api/projects/nope-1/views/INC%203", None),
                                   ("POST", "/api/projects/nope-1/sync", None),
                                   ("POST", "/api/projects/nope-1/rfis/x/attachments/zip",
                                    None)]:
            r = env.http.request(method, path, json=body, headers=headers)
            assert r.status_code == 404 and r.json() == {"error": "not_found"}, (path, r.text)


def test_archived_project_404_for_pm_200_for_admin(env):
    env.store.update_project(P, {"status": "archived"}, "admin@nya.com")
    for headers in (PM_AUTH, AUTH, PRINCIPAL_AUTH):
        assert env.http.get(BASE, headers=headers).status_code == 404
        assert env.http.get(f"{BASE}/views/INC%203", headers=headers).status_code == 404
    assert env.http.get(BASE, headers=ADMIN_AUTH).status_code == 200
    assert env.http.get(f"{BASE}/views/INC%203", headers=ADMIN_AUTH).status_code == 200
    assert _ids(env.http.get("/api/projects", headers=PM_AUTH)) == []


# (role id, headers, Access as access.py models that user on P; "assigned" principal = a
# principal who is also a project member)
ROLES = [
    ("pm", PM_AUTH, ("pm", True)),
    ("staff", AUTH, ("staff", True)),
    ("principal", PRINCIPAL_AUTH, ("principal", False)),
    ("principal_assigned", PRINCIPAL_AUTH, ("principal", True)),
]


def _expect_forbidden(access, action: str) -> bool:
    from backend.access import Access, allowed
    if action == "user":
        return False
    if action in ("admin", "firm_admin"):  # firm Admins only (require_admin); none of ROLES
        return True
    if action == "firm_viewer":  # firm Admins and Principals (require_firm_viewer)
        return access[0] != "principal"
    return not allowed(Access(*access), action)


# one test per route and role (a fresh app each: an allowed write must not leak into the
# next role's request), so xdist spreads the sweep over the workers
@pytest.mark.parametrize("method,path,body,action", PROTECTED,
                         ids=[f"{m} {_template(p)}" for m, p, _, _ in PROTECTED])
@pytest.mark.parametrize("role,headers,access", ROLES, ids=[r[0] for r in ROLES])
def test_role_route_matrix(clock, method, path, body, action, role, headers, access):
    """T5: each route answers 403 exactly when access.allowed(role, its action) is false."""
    env = make(clock)
    if role == "principal_assigned":
        env.store.upsert_member(P, PRINCIPAL.upn, "staff", "admin@nya.com", create_firm_person=True)
    r = env.http.request(method, path, json=body, headers=headers)
    if _expect_forbidden(access, action):
        assert r.status_code == 403 and r.json() == {"error": "forbidden"}, (role, r.text)
    else:
        assert r.status_code != 403, (role, action, r.text)


def test_non_member_403(env):
    for method, path, body, _ in PROTECTED:
        if not path.startswith(BASE):
            continue
        r = env.http.request(method, path, json=body, headers=OUTSIDER_AUTH)
        assert r.status_code == 403 and r.json() == {"error": "forbidden"}, (method, path)
    assert env.acc.calls == [] and env.acc.download_urns == []
    assert env.store.get_project(P)["name"] == "Test project"
    assert len(env.store.list_members(P)) == 2


def test_staff_can_decide(env):
    view = env.http.get(f"{BASE}/views/INC%203", headers=AUTH).json()
    row = next(r for r in view["items"] if r["id"] == fx.RFI_05887["id"])
    r = env.http.post(f"{BASE}/views/INC%203/decisions", headers=AUTH,
                      json={"rfiId": row["id"], "decision": "accepted",
                            "expectedVersion": row["decisionVersion"],
                            "signature": row["signature"]})
    assert r.status_code == 200 and r.json()["row"]["decision"] == "accepted"


def test_staff_cannot_save_increments(env):
    r = env.http.post(f"{BASE}/config/increments", headers=AUTH,
                      json={"configs": {"INC 1": {"searchTerm": "x"}}})
    assert r.status_code == 403
    assert env.store.get_config(P, "increments") is None
    assert env.http.get(f"{BASE}/config/increments", headers=AUTH).status_code == 200


def test_config_increments_stubs(env):
    """Retired with the legacy mode (stale browser tabs until the next release): GET returns
    the stored document unchanged, POST is always 410 `retired` for a caller who may edit
    settings (nothing written, the views untouched); staff still get 403."""
    assert env.http.get(f"{BASE}/config/increments", headers=AUTH).json() == {}
    stored = {"INC 3": {"searchTerm": "INC 3 OR INC3", "fields": ["title", "question"]},
              "Custom Search": {"searchTerm": "", "fields": []}}
    env.store.set_config(P, "increments", stored)
    assert env.http.get(f"{BASE}/config/increments", headers=AUTH).json() == stored
    views = env.store.list_views(P, "rfi", None)
    for body in ({"configs": {"INC 3": {"searchTerm": "x", "fields": ["title"]}}},
                 {"configs": ["no"]}, {}):
        r = env.http.post(f"{BASE}/config/increments", headers=PM_AUTH, json=body)
        assert r.status_code == 410 and r.json() == {"error": "retired"}
    assert env.store.get_config(P, "increments") == stored
    assert env.store.list_views(P, "rfi", None) == views
    r = env.http.post(f"{BASE}/config/increments", headers=AUTH, json={"configs": {}})
    assert r.status_code == 403


def test_full_sync_requires_admin(clock):
    env = make(clock, client_cls=BlockingClient)
    env.acc.block = False
    for headers in (AUTH, PM_AUTH):
        r = env.http.post(f"{BASE}/sync", headers=headers, json={"mode": "full"})
        assert r.status_code == 403
    assert env.coord.last_job is None
    r = env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH, json={"mode": "full"})
    assert r.json() == {"started": True}
    assert env.coord.last_job.done.wait(5) and env.coord.last_job.result["mode"] == "full"


def test_full_sync_start_audited_incremental_not(clock):
    env = make(clock, client_cls=BlockingClient)
    env.acc.block = False
    r = env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH, json={"mode": "incremental"})
    assert r.status_code == 200
    assert env.coord.last_job.done.wait(5)
    assert not [a for a in env.store.list_audit(P) if a["action"] == "sync_requested"]
    r = env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH, json={"mode": "full"})
    assert r.json() == {"started": True}
    assert env.coord.last_job.done.wait(5)
    rows = [a for a in env.store.list_audit(P) if a["action"] == "sync_requested"]
    assert [(a["by"], a["detail"]) for a in rows] == [
        ("admin@nya.com", {"mode": "full", "started": True})]
    for headers in (AUTH, PM_AUTH):  # refused full syncs write nothing
        env.http.post(f"{BASE}/sync", headers=headers, json={"mode": "full"})
    assert len([a for a in env.store.list_audit(P) if a["action"] == "sync_requested"]) == 1


@pytest.mark.parametrize("method,path,body",
                         [e[:3] for e in PROTECTED if e[3] in ("admin", "firm_viewer")],
                         ids=[f"{m} {_template(p)}" for m, p, _, a in PROTECTED
                              if a in ("admin", "firm_viewer")])
def test_admin_routes_ok_for_admin(clock, method, path, body):
    """Admin-only and firm-viewer routes work for an Admin (2xx, or a 404/409 that is the
    route's own answer), never 403."""
    env = make(clock)
    if path.startswith("/api/admin/sync-runs/1"):
        env.store.begin_sync_run(P, "incremental", "scheduled", "test")
    r = env.http.request(method, path, json=body, headers=ADMIN_AUTH)
    assert r.status_code < 300 or r.status_code == 409, (path, r.status_code, r.text)


def test_health_aggregate_has_no_project_ids(env, clock):
    other = _second_project(env.store, "other-1")
    full_sync(env, clock)
    r = env.http.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"running", "lastIncrementalSuccessAt", "lastFullSuccessAt",
                         "lastError", "stale", "version", "db", "ok", "disconnected"}
    assert body["db"] is True and body["lastFullSuccessAt"] == clock().isoformat()
    text = r.text
    for secret in (P, other, "Test project", "Project other-1", "NYA"):
        assert secret not in text


def test_health_db_down_reports_stale_and_not_ok(env, clock, monkeypatch):
    full_sync(env, clock)
    monkeypatch.setattr(env.app.state.db, "ensure", lambda: False)
    r = env.http.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert (body["stale"], body["ok"], body["db"], body["disconnected"]) == (True, False, False, 0)


def test_health_db_check_exception_reports_stale(env, clock, monkeypatch):
    full_sync(env, clock)

    def boom(pid):
        raise RuntimeError("db gone")

    monkeypatch.setattr(env.store, "sync_health", boom)
    r = env.http.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert (body["stale"], body["ok"], body["db"]) == (True, False, False)


def test_health_ok_true_when_db_up_and_fresh(env, clock):
    full_sync(env, clock)
    body = env.http.get("/api/health").json()
    assert (body["stale"], body["ok"], body["db"], body["disconnected"]) == (False, True, True, 0)


def test_health_body_has_no_project_ids(env, clock):
    full_sync(env, clock)
    env.store.clear_connection(P, by="system")
    text = env.http.get("/api/health").text
    for secret in (P, "Test project", "NYA"):
        assert secret not in text


def test_health_stale_when_active_project_disconnected(env, clock):
    full_sync(env, clock)
    env.store.update_project(P, {"status": "active"}, "admin@nya.com")
    assert env.http.get("/api/health").json()["ok"] is True
    env.store.clear_connection(P, by="system")  # as a dead refresh token does
    r = env.http.get("/api/health")
    body = r.json()
    assert (body["stale"], body["ok"], body["disconnected"]) == (True, False, 1)
    assert P not in r.text and "Test project" not in r.text


def test_health_setup_project_not_counted(env, clock):
    full_sync(env, clock)
    _second_project(env.store, "fresh-1")  # setup, never synced, not connected
    body = env.http.get("/api/health").json()
    assert (body["disconnected"], body["stale"], body["ok"]) == (0, False, True)


def test_health_archived_project_not_counted(env, clock):
    full_sync(env, clock)
    env.store.clear_connection(P, by="system")
    env.store.update_project(P, {"status": "archived"}, "admin@nya.com")
    body = env.http.get("/api/health").json()
    assert (body["disconnected"], body["stale"]) == (0, False)


def test_admin_health_requires_admin(env, clock):
    full_sync(env, clock)
    assert env.http.get("/api/admin/health").status_code == 401
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.get("/api/admin/health", headers=headers).status_code == 403
    r = env.http.get("/api/admin/health", headers=ADMIN_AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["db"] is True and "version" in body
    proj = {p["id"]: p for p in body["projects"]}
    assert proj[P]["syncable"] is True and proj[P]["connected"] is True
    assert proj[P]["sync"]["lastFullSuccessAt"] == clock().isoformat()


def test_cors_allows_put_patch_delete(env):
    for method in ("PUT", "PATCH", "DELETE", "GET", "POST"):
        r = env.http.options(BASE, headers={"Origin": FRONT,
                                            "Access-Control-Request-Method": method,
                                            "Access-Control-Request-Headers": "authorization"})
        assert r.status_code == 200, method
        assert method in r.headers["access-control-allow-methods"]


def test_old_routes_gone(env):
    old = [("GET", "/api/acc/status"), ("POST", "/api/acc/connect"),
           ("POST", "/api/acc/disconnect"), ("GET", "/api/views/INC%203"),
           ("POST", "/api/views/INC%203/decisions"), ("POST", "/api/views/INC%203/seen"),
           ("POST", "/api/views/refresh"), ("POST", "/api/sync"),
           ("GET", "/api/rfis/attributes"), ("GET", "/api/lookups"),
           ("GET", "/api/config/increments"), ("POST", "/api/config/increments"),
           ("POST", "/api/acc/download-zip")]
    for method, path in old:
        r = env.http.request(method, path, headers=ADMIN_AUTH, json={})
        assert r.status_code == 404, (method, path, r.status_code)
    assert env.acc.calls == [] and env.acc.download_urns == []


def test_registry_wired_with_shared_sync_slots(env):
    st = env.app.state
    assert st.registry.sync_slots is st.sync_slots
    assert env.coord.slots is st.sync_slots
    assert not hasattr(st, "client") and not hasattr(st, "sync")


# ====================================================================== OAuth

def test_connect_start_sets_cookie_and_redirects(env):
    r = env.http.get("/api/acc/connect/start?state=st-1&nonce=nonce-1", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == authorize_url(SETTINGS, "st-1")  # no project client needed
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("acc_oauth_nonce=nonce-1;")
    low = cookie.lower()
    assert "httponly" in low and "path=/callback" in low and "samesite=lax" in low
    assert "max-age=600" in low
    assert "secure" not in low  # http redirect URI

    https = make(env.store.now, store=InMemoryStore(now=env.store.now))
    https.app.state.settings = SETTINGS.__class__(**{
        **SETTINGS.__dict__, "aps_redirect_uri": "https://cadm.example.com/callback"})
    r = https.http.get("/api/acc/connect/start?state=a&nonce=b", follow_redirects=False)
    assert "secure" in r.headers["set-cookie"].lower()


def test_callback_requires_state_and_matching_cookie_no_side_effects(env):
    ident0 = env.store.get_acc_identity(P)

    def cb(query, nonce=None):
        headers = {"Cookie": f"acc_oauth_nonce={nonce}"} if nonce is not None else {}
        return env.http.get(f"/callback?{query}", headers=headers, follow_redirects=False)

    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    assert cb(f"code=c&state={state}").status_code == 400  # no cookie
    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    assert cb(f"code=c&state={state}", "wrong").status_code == 400  # cookie mismatch
    assert cb("code=c", nonce).status_code == 400  # no state
    assert cb("code=c&state=unknown", nonce).status_code == 400  # unknown state
    r = cb(f"code=c&state={state}", nonce)  # state consumed by the mismatch above
    assert r.status_code == 400 and "text/html" in r.headers["content-type"]
    assert env.acc.connect_codes == []
    assert env.store.get_acc_identity(P) == ident0

    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    r = cb(f"code=good&state={state}", nonce)
    assert r.status_code == 302 and r.headers["location"] == landing("connected")
    assert env.acc.connect_codes == ["good"]
    assert env.store.get_acc_identity(P)["connected_by"] == "admin@nya.com"  # from the state
    assert "acc_oauth_nonce=" in r.headers.get("set-cookie", "")  # cookie cleared
    assert cb(f"code=again&state={state}", nonce).status_code == 400  # single use
    assert env.acc.connect_codes == ["good"]


def test_callback_rejects_state_without_a_project(env):
    """A state must name a registered project: none, the legacy 'global' connection or an
    unknown id is invalid and nothing is exchanged or stored."""
    ident0 = env.store.get_acc_identity(P)
    for project in (None, "global", "nope-1"):
        state, nonce = env.store.create_oauth_state(project, "oid-admin", "admin@nya.com")
        r = env.http.get(f"/callback?code=c&state={state}",
                         headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)
        assert r.status_code == 400 and "text/html" in r.headers["content-type"], project
    assert all(c.connect_codes == [] for c in env.clients.values())
    assert env.store.get_acc_identity(P) == ident0


def _callback_for(env, pid, upn="admin@nya.com", code="c"):
    state, nonce = env.store.create_oauth_state(pid, "oid-admin", upn)
    return env.http.get(f"/callback?code={code}&state={state}",
                        headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)


def test_callback_connects_project_from_state_only(env):
    other = _second_project(env.store, "other-1")
    state, nonce = env.store.create_oauth_state(other, "oid-admin", "admin@nya.com")
    pending = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    ident_p, creds_p = env.store.get_acc_identity(P), env.store.get_credentials(P)
    r = env.http.get(f"/callback?code=c2&state={state}",
                     headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == landing("connected", other)
    assert env.clients[other].connect_codes == ["c2"] and env.acc.connect_codes == []
    # no platform project yet: tokens stored, nobody identified, no sync
    assert env.store.get_credentials(other) is not None
    assert env.store.get_acc_identity(other) is None
    # B (P) untouched, and its pending state is still valid
    assert env.store.get_acc_identity(P) == ident_p
    assert env.store.get_credentials(P) == creds_p
    assert env.store.consume_oauth_state(*pending) is not None


def test_callback_audit_by_is_state_upn(env):
    """`by` is the upn stored with the state (the browser's callback carries no bearer)."""
    r = _callback_for(env, P, upn="boss@nya.com")
    assert r.status_code == 302 and r.headers["location"] == landing("connected")
    log = [(a["action"], a["by"]) for a in env.store.list_audit(P)[:2]]
    # tokens + verified identity stored in one write: one `connected` entry
    assert log[0] == ("connected", "boss@nya.com") and log[1][0] != "connected"
    assert env.store.get_acc_identity(P)["connected_by"] == "boss@nya.com"


def test_callback_rejects_former_admin_or_archived_project(env):
    ident0, creds0 = env.store.get_acc_identity(P), env.store.get_credentials(P)
    r = _callback_for(env, P, upn="former@nya.com")  # no longer a firm admin
    assert r.status_code == 400 and "text/html" in r.headers["content-type"]
    env.store.update_project(P, {"status": "archived"}, "admin@nya.com")
    r = _callback_for(env, P)
    assert r.status_code == 400 and "text/html" in r.headers["content-type"]
    assert env.acc.connect_codes == []
    assert env.store.get_acc_identity(P) == ident0 and env.store.get_credentials(P) == creds0


def test_callback_admin_matched_by_upn_with_other_preferred_username(env):
    """F5: an admin listed by `upn` whose `preferred_username` is an unlisted alias (User.upn
    = the alias) can complete the connect; audit `by` stays the user's upn as today."""
    alias = User("oid-alias", "alias@nya.com", "Al", True,
                 frozenset({"alias@nya.com", "admin@nya.com"}))
    TOKENS["alias-token"] = alias
    try:
        r = env.http.post(f"{BASE}/connection/connect",
                          headers={"Authorization": "Bearer alias-token"})
        assert r.status_code == 200
        qs = parse_qs(urlparse(r.json()["startUrl"]).query)
        cb = env.http.get(f"/callback?code=c&state={qs['state'][0]}",
                          headers={"Cookie": f"acc_oauth_nonce={qs['nonce'][0]}"},
                          follow_redirects=False)
        assert cb.status_code == 302 and cb.headers["location"] == landing("connected")
        entry = env.store.list_audit(P)[0]
        assert (entry["action"], entry["by"]) == ("connected", "alias@nya.com")
        # neither claim listed any more -> rejected
        state, nonce = env.store.create_oauth_state(P, "oid-alias", "alias@nya.com",
                                                    ["alias@nya.com", "former@nya.com"])
        cb = env.http.get(f"/callback?code=c&state={state}",
                          headers={"Cookie": f"acc_oauth_nonce={nonce}"},
                          follow_redirects=False)
        assert cb.status_code == 400
    finally:
        del TOKENS["alias-token"]


def test_callback_error_param_redirects(env):
    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    r = env.http.get(f"/callback?error=access_denied&state={state}",
                     headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == landing("denied")
    assert env.acc.connect_codes == []

    # a connect failure is a redirect too (the browser is mid-navigation), nothing stored
    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    env.acc.exchange_code = lambda code: (_ for _ in ()).throw(AccError(400, "bad"))
    r = env.http.get(f"/callback?code=x&state={state}",
                     headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == landing("error")


def test_callback_identity_change_triggers_full_sync(env, clock):
    def connect():
        state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
        r = env.http.get(f"/callback?code=c&state={state}",
                         headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].endswith("acc=connected")

    connect()  # same ACC user as before: no sync
    assert env.coord.last_job is None

    env.acc.next_user = ("NEWUSER0001", "Someone Else")
    connect()
    job = env.coord.last_job
    assert job is not None and job.mode == "full"
    assert job.done.wait(5)
    assert job.result["status"] in ("ok", "warning") and job.result["mode"] == "full"
    assert env.store.get_sync_state(P, "full")["status"] in ("ok", "warning")


def _failing_identify(env):
    def boom(access_token=None):
        raise AccError(403, "forbidden")
    env.acc.identify = boom


def _callback(env):
    state, nonce = env.store.create_oauth_state(P, "oid-admin", "admin@nya.com")
    return env.http.get(f"/callback?code=c&state={state}",
                        headers={"Cookie": f"acc_oauth_nonce={nonce}"}, follow_redirects=False)


def test_callback_identify_failure_keeps_prior_identity(env):
    """F2: a reconnect whose account cannot be verified leaves the prior connection exactly as
    it was - tokens, identity (incl. email) and generation - and audits a failed connect."""
    env.store.set_connection_user(P, fx.NYA_USER_ID, "NYA", "nya@acc.com", "admin@nya.com")
    before, creds = env.store.get_acc_identity(P), env.store.get_credentials(P)
    gen, audit = env.store.connection_generation(P), env.store.list_audit(P)
    assert before["user_id"] == fx.NYA_USER_ID
    _failing_identify(env)
    r = _callback(env)
    assert r.status_code == 302 and r.headers["location"] == landing("error")
    assert env.store.get_acc_identity(P) == before  # user, name, email, version, connected_*
    assert env.store.get_credentials(P) == creds  # the new account's tokens never stored
    assert env.store.connection_generation(P) == gen
    new = env.store.list_audit(P)[:-len(audit)]
    assert [(a["action"], a["by"], a["detail"]) for a in new] == [
        ("connect_failed", "admin@nya.com", {"reason": "acc_error", "status": 403})]
    assert env.coord.last_job is None  # no full sync


def test_callback_verifies_new_token_before_storing(env):
    """F2: the new account is identified with its own (not yet stored) token; tokens and
    identity are then stored together in one write."""
    env.acc.next_user = ("NEWUSER0001", "Someone Else")
    gen = env.store.connection_generation(P)
    r = _callback(env)
    assert r.status_code == 302 and r.headers["location"] == landing("connected")
    assert env.acc.identify_tokens == ["at-new"]
    assert env.store.get_credentials(P).access_token == "at-new"
    ident = env.store.get_acc_identity(P)
    assert ident["user_id"] == "NEWUSER0001" and ident["version"] == gen + 1
    assert [a["action"] for a in env.store.list_audit(P)[:1]] == ["connected"]


def test_callback_identify_failure_without_prior_identity(clock):
    env = make(clock, connect=False)
    assert env.store.get_acc_identity(P) is None
    _failing_identify(env)
    r = _callback(env)
    assert r.status_code == 302 and r.headers["location"] == landing("error")
    assert env.store.get_acc_identity(P) is None
    assert env.coord.last_job is None


# ====================================================================== project setup

PLATFORM = {"hubId": "b.hub-1", "projectId": "b.plat-b", "name": "Project B", "region": "US"}


def _fresh(env, pid="new-1", *, connect=True):
    """A new project in setup: connected (tokens, nobody identified yet), no platform project."""
    env.store.create_project(pid, "New", "acc", "admin@nya.com")
    if connect:
        env.store.replace_connection(pid, "at", "rt", 3600, None, "", by="admin@nya.com")
    return pid


def test_admin_creates_project(env):
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": " New "})
    assert r.status_code == 201
    body = r.json()
    assert (body["id"], body["name"], body["status"]) == ("new-1", "New", "setup")
    assert body["connector"] == "acc" and body["platformProject"] is None
    assert "notices" not in body
    entry = next(a for a in env.store.list_audit("new-1") if a["action"] == "project_created")
    assert entry["by"] == "admin@nya.com"
    # a new project starts with one shared "All RFIs" view (no increment views)
    (view,) = env.store.list_views("new-1", "rfi", None)
    assert (view["name"], view["visibility"], view["base_filter"]) == ("All RFIs", "shared", None)
    for bad in ({"id": "Bad Id", "name": "X"}, {"id": "a", "name": "X"},
                {"id": "ok-2", "name": "  "}):
        r = env.http.post("/api/projects", headers=ADMIN_AUTH, json=bad)
        assert r.status_code == 400 and r.json()["error"] == "bad_request", bad
        assert r.json()["detail"]
    assert env.store.get_project("ok-2") is None
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": "Y"})
    assert r.status_code == 409 and r.json() == {"error": "project_exists"}

    r = env.http.patch("/api/projects/new-1", headers=ADMIN_AUTH,
                       json={"name": "Renamed", "status": "active"})
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["status"]) == ("Renamed", "active")
    entry = env.store.list_audit("new-1")[0]
    assert (entry["action"], entry["by"]) == ("project_updated", "admin@nya.com")
    for bad in ({"status": "weird"}, {}, {"name": " "}):
        r = env.http.patch("/api/projects/new-1", headers=ADMIN_AUTH, json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad
    assert env.store.get_project("new-1")["name"] == "Renamed"


def test_create_project_keeps_the_project_when_the_starter_view_fails(env, monkeypatch):
    """Loud, not fatal: the project is created, the response says the view is missing."""
    from backend import app as app_module

    def boom(*a, **k):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(env.store, "create_views_atomic", boom)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-2", "name": "N"})
    assert r.status_code == 201, r.text
    assert r.json()["notices"] == [app_module.STARTER_VIEW_FAILED,
                                   app_module.STARTER_SUBMITTALS_VIEW_FAILED]
    assert env.store.get_project("new-2") is not None


def test_non_admin_cannot_create_project(env):
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH, OUTSIDER_AUTH):
        r = env.http.post("/api/projects", headers=headers, json={"id": "new-1", "name": "N"})
        assert r.status_code == 403 and r.json() == {"error": "forbidden"}
        r = env.http.patch(BASE, headers=headers, json={"name": "X", "status": "archived"})
        assert r.status_code == 403
    assert env.store.get_project("new-1") is None
    assert env.store.get_project(P)["name"] == "Test project"
    assert env.store.get_project(P)["status"] == "active"


def test_connection_detail_hidden_from_staff(env, clock):
    for headers in (AUTH, PRINCIPAL_AUTH, OUTSIDER_AUTH):
        assert env.http.get(f"{BASE}/connection", headers=headers).status_code == 403
    for headers in (PM_AUTH, ADMIN_AUTH):
        r = env.http.get(f"{BASE}/connection", headers=headers)
        assert r.status_code == 200
        assert r.json() == {"connected": True, "accountName": "NYA", "accountEmail": None,
                            "connectedAt": clock().isoformat(), "connectedBy": "system",
                            "lastSyncAt": None, "lastError": None,
                            "apsClientId": env.app.state.settings.aps_client_id}
        assert r.json()["apsClientId"]  # the id the owner's ACC admin must allow
    env.store.start_sync(P, "incremental")
    env.store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    clock.advance(minutes=1)
    raw = "ACC error 500: https://developer.api.autodesk.com/x"
    env.store.start_sync(P, "full")
    env.store.finish_sync(P, "full", "error", {}, [], raw, None)
    conn = env.http.get(f"{BASE}/connection", headers=PM_AUTH).json()
    assert conn["lastError"] == "sync_failed"  # raw ACC text: Admins only
    assert conn["lastSyncAt"] == (clock() - timedelta(minutes=1)).isoformat()
    assert env.http.get(f"{BASE}/connection", headers=ADMIN_AUTH).json()["lastError"] == raw


RAW_ACC_ERROR = "ACC error 500: https://developer.api.autodesk.com/construction/rfis/v3/b.123"


@pytest.mark.parametrize("who, headers, raw", [
    ("staff", AUTH, False), ("unassigned principal", PRINCIPAL_AUTH, False),
    ("assigned principal", PRINCIPAL_AUTH, False), ("pm", PM_AUTH, False),
    ("admin", ADMIN_AUTH, True)])
def test_raw_acc_errors_admin_only(env, clock, who, headers, raw):
    """F4: raw stored ACC error text reaches Admins only (`connect`); every other role gets
    a stable code on project detail, connection detail, views and refresh."""
    if who == "assigned principal":
        env.store.upsert_member(P, PRINCIPAL.upn, "staff", "admin@nya.com", create_firm_person=True)
    env.store.start_sync(P, "incremental")
    env.store.finish_sync(P, "incremental", "error", {}, [], RAW_ACC_ERROR, None)
    expected = RAW_ACC_ERROR if raw else "sync_failed"
    responses = {
        "detail": env.http.get(BASE, headers=headers).json()["sync"]["lastError"],
        "view": env.http.get(f"{BASE}/views/INC%203", headers=headers).json()["sync"]["lastError"],
        "refresh": env.http.post(f"{BASE}/views/refresh", headers=headers).json()["error"],
    }
    conn = env.http.get(f"{BASE}/connection", headers=headers)
    if conn.status_code == 200:  # manage_members only
        responses["connection"] = conn.json()["lastError"]
    else:
        assert who in ("staff", "unassigned principal") and conn.status_code == 403
    assert responses == {k: expected for k in responses}, who
    # stable codes pass through unchanged for everyone
    clock.advance(minutes=1)
    env.store.start_sync(P, "full")
    env.store.finish_sync(P, "full", "error", {}, [], "acc_disconnected", None)
    assert env.http.get(BASE, headers=headers).json()["sync"]["lastError"] == "acc_disconnected"


def test_hubs_integration_required_on_403_or_empty(env):
    pid = _fresh(env)
    base = f"/api/projects/{pid}"
    client = env.app.state.registry.get(pid).client
    r = env.http.get(f"{base}/platform/hubs", headers=ADMIN_AUTH)
    assert r.status_code == 200
    assert r.json() == {"hubs": [{"id": "b.hub-1", "name": "NYA Hub", "region": "US"}]}
    r = env.http.get(f"{base}/platform/hubs/b.hub-1/projects", headers=ADMIN_AUTH)
    assert r.status_code == 200
    assert [p["name"] for p in r.json()["projects"]] == ["Project B", "Project C"]

    client.hubs = []
    r = env.http.get(f"{base}/platform/hubs", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "integration_required"}
    client.hubs = [{"id": "b.hub-1", "name": "NYA Hub", "region": "US"}]
    client.platform_error = AccError(403, "not provisioned")
    for path in ("platform/hubs", "platform/hubs/b.hub-1/projects"):
        r = env.http.get(f"{base}/{path}", headers=ADMIN_AUTH)
        assert r.status_code == 409 and r.json() == {"error": "integration_required"}, path
    client.platform_error = AccError(500, "boom")
    assert env.http.get(f"{base}/platform/hubs", headers=ADMIN_AUTH).status_code == 502
    # admin only (connect)
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.get(f"{BASE}/platform/hubs", headers=headers).status_code == 403
        assert env.http.put(f"{BASE}/platform-project", headers=headers,
                            json=PLATFORM).status_code == 403


def test_platform_project_set_identifies_connection(env):
    pid = _fresh(env)
    r = env.http.put(f"/api/projects/{pid}/platform-project", headers=ADMIN_AUTH, json=PLATFORM)
    assert r.status_code == 200
    body = r.json()
    assert body["platformProject"] == {"name": "Project B"}
    assert body["connection"]["connected"] is True
    assert body["connection"]["accountName"] == "NYA"
    assert "plat-b" not in r.text and "hub-1" not in r.text  # no raw ids
    assert env.store.get_project(pid)["connector_settings"] == {
        "hub_id": "b.hub-1", "project_id": "plat-b", "name": "Project B", "region": "US"}
    assert env.store.get_acc_identity(pid)["user_id"] == fx.NYA_USER_ID
    rt = env.app.state.registry.get(pid)
    assert rt.project["connector_settings"]["project_id"] == "plat-b"  # runtime rebuilt
    assert [x.project["id"] for x in env.app.state.registry.syncable()].count(pid) == 1
    log = [(a["action"], a["by"]) for a in env.store.list_audit(pid)[:2]]
    assert log == [("connection_user_set", "admin@nya.com"),
                   ("platform_project_set", "admin@nya.com")]
    for bad in ({**PLATFORM, "name": ""}, {**PLATFORM, "region": " "},
                {**PLATFORM, "projectId": "b."}, {**PLATFORM, "hubId": ""}):
        r = env.http.put(f"/api/projects/{pid}/platform-project", headers=ADMIN_AUTH, json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad


def test_platform_project_identify_403_keeps_settings(env):
    pid = _fresh(env)
    client = env.app.state.registry.get(pid).client

    def forbidden():
        raise AccError(403, "not provisioned")
    client.identify = forbidden
    r = env.http.put(f"/api/projects/{pid}/platform-project", headers=ADMIN_AUTH, json=PLATFORM)
    assert r.status_code == 409 and r.json() == {"error": "integration_required"}
    assert env.store.get_project(pid)["connector_settings"]["project_id"] == "plat-b"
    assert env.store.get_acc_identity(pid) is None  # not identified, not syncable
    # not connected yet: saved, identified later by the callback
    other = _fresh(env, "new-2", connect=False)
    r = env.http.put(f"/api/projects/{other}/platform-project", headers=ADMIN_AUTH,
                     json=PLATFORM)
    assert r.status_code == 200 and r.json()["connection"]["connected"] is False


@pytest.mark.parametrize("err, status, code", [
    (AccError(403, "not provisioned"), 409, "integration_required"),
    (AccError(500, "boom"), 502, "acc_error"),
    (AccAuthExpired(), 409, "acc_disconnected")])
def test_platform_repick_identify_failure_clears_identity(env, err, status, code):
    """A changed pick that cannot be verified leaves the project unidentified (not syncable),
    so no sync can write sync_state and lock in the unverified project."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    assert env.store.get_acc_identity(pid)["user_id"] == fx.NYA_USER_ID
    client = env.app.state.registry.get(pid).client

    def fail():
        raise err
    client.identify = fail
    r = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == status and r.json()["error"] == code
    assert env.store.get_project(pid)["connector_settings"]["project_id"] == "plat-c"  # kept
    assert env.store.get_acc_identity(pid) is None
    assert env.store.get_credentials(pid) is not None
    assert pid not in [rt.project["id"] for rt in env.app.state.registry.syncable()]
    assert env.store.get_sync_state(pid, "incremental") is None
    assert env.store.get_sync_state(pid, "full") is None
    entry = env.store.list_audit(pid)[0]
    assert (entry["action"], entry["by"]) == ("connection_user_cleared", "admin@nya.com")
    # a later successful PUT identifies it again
    del client.identify
    assert env.http.put(url, headers=ADMIN_AUTH,
                        json={**PLATFORM, "projectId": "plat-c"}).status_code == 200
    assert env.store.get_acc_identity(pid)["user_id"] == fx.NYA_USER_ID


def test_platform_identify_overlapping_repick_publishes_nothing(env):
    """F1: request A (plat-b) pauses in identify(); request B saves plat-c and fails to
    verify. A's late identity must not be published against plat-c (it would make the
    unverified pick syncable, and the first failed sync would lock it in)."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    client = env.app.state.registry.get(pid).client
    calls = []

    def identify():
        calls.append(len(calls))
        if len(calls) == 1:  # A, paused: B runs to completion meanwhile
            rb = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-c"})
            assert rb.status_code == 409 and rb.json()["error"] == "integration_required"
            return {"user_id": fx.NYA_USER_ID, "name": "NYA", "email": ""}
        raise AccError(403, "not provisioned")  # B
    client.identify = identify
    ra = env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM)
    assert ra.status_code == 409 and ra.json() == {"error": "connection_changed"}
    assert env.store.get_project(pid)["connector_settings"]["project_id"] == "plat-c"
    assert env.store.get_acc_identity(pid) is None
    assert pid not in [rt.project["id"] for rt in env.app.state.registry.syncable()]
    assert all(a["action"] != "connection_user_set" for a in env.store.list_audit(pid))


def test_callback_identify_overlapping_repick_publishes_nothing(clock):
    """F1 via the OAuth callback: the pick changes while the callback verifies the account."""
    env = make(clock)
    pid = _fresh(env, connect=False)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    client = env.app.state.registry.get(pid).client

    def identify(access_token=None):
        env.store.set_platform_project(pid, "b.hub-1", "plat-c", "Project C", "US",
                                       "admin@nya.com")
        return {"user_id": fx.NYA_USER_ID, "name": "NYA", "email": ""}
    client.identify = identify
    r = _callback_for(env, pid)
    assert r.status_code == 302 and r.headers["location"] == landing("error", pid)
    assert env.store.get_acc_identity(pid) is None
    assert env.store.get_credentials(pid) is None  # nothing stored
    assert env.store.list_audit(pid)[0]["action"] == "connect_failed"


def test_platform_repick_while_disconnected_clears_identity(env):
    """Disconnected: the pick is saved, the old identity dropped, so a failed identify at the
    next callback cannot restore an identity that was never proven against the new pick."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    env.store.clear_connection(pid, by="admin@nya.com")
    r = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == 200 and r.json()["connection"]["connected"] is False
    assert env.store.get_acc_identity(pid) is None
    assert env.store.list_audit(pid)[0]["action"] == "connection_user_cleared"


def test_sync_gate_passed_then_pick_changes_writes_nothing(env):
    """Gate passed on the old pick, the pick changes (unverified), then the sync takes the
    lock: it re-checks under the lock, writes no rfis or sync_state, and is skipped."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    gated = [rt for rt in env.app.state.registry.syncable() if rt.project["id"] == pid]
    assert len(gated) == 1  # the scheduler's gate passed on plat-b
    client = gated[0].client

    def fail():
        raise AccError(403, "not provisioned")
    client.identify = fail
    r = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == 409
    calls = len(client.calls)
    res = gated[0].sync.run("full")
    assert (res["status"], res["error"]) == ("skipped", "platform_project_changed")
    assert len(client.calls) == calls  # no ACC read
    assert env.store.list_rfis(pid) == []
    assert env.store.get_sync_state(pid, "full") is None
    assert env.store.get_sync_state(pid, "incremental") is None
    # the pick is still correctable
    del client.identify
    r = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-d"})
    assert r.status_code == 200


def test_sync_with_client_for_previous_pick_writes_nothing(env):
    """A coordinator still holding the client built for the previous pick (deferred swap)
    never syncs the new, re-identified pick with it."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    co = env.app.state.registry.get(pid).sync
    stale = co.client
    assert env.http.put(url, headers=ADMIN_AUTH,
                        json={**PLATFORM, "projectId": "plat-c"}).status_code == 200
    assert env.store.get_acc_identity(pid)["user_id"] == fx.NYA_USER_ID  # verified on plat-c
    assert co.replace_client_if_idle(stale, "plat-b")  # the previous pair
    res = co.run("full")
    assert (res["status"], res["error"]) == ("skipped", "platform_project_changed")
    assert env.store.get_sync_state(pid, "full") is None
    env.app.state.registry.invalidate(pid)
    rt = env.app.state.registry.get(pid)  # rebuilt for plat-c: syncs
    assert rt.sync is co and co.platform_id == "plat-c"
    assert co.run("full")["status"] in ("ok", "warning")


def test_platform_same_pick_identify_failure_keeps_identity(env):
    """Re-PUT of the same (locked) platform project: allowed; a failed identify changes
    nothing about the proven identity."""
    before = env.store.get_acc_identity(P)

    def fail():
        raise AccError(403, "not provisioned")
    env.acc.identify = fail
    r = env.http.put(f"{BASE}/platform-project", headers=ADMIN_AUTH,
                     json={**PLATFORM, "projectId": f"b.{P}", "name": "Same"})
    assert r.status_code == 409 and r.json() == {"error": "integration_required"}
    assert env.store.get_project(P)["connector_settings"]["name"] == "Same"
    assert env.store.get_acc_identity(P) == before
    assert all(a["action"] != "connection_user_cleared" for a in env.store.list_audit(P))


def test_create_project_rejects_reserved_global_id(env):
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "global", "name": "G"})
    assert r.status_code == 400 and "reserved" in r.json()["detail"]
    assert env.store.get_project("global") is None


def test_platform_project_locked_after_rfis_or_sync_state(env):
    # P has stored RFIs: a different platform project is refused, the same one is renamed
    r = env.http.put(f"{BASE}/platform-project", headers=ADMIN_AUTH, json=PLATFORM)
    assert r.status_code == 409 and r.json() == {"error": "platform_project_locked"}
    assert env.store.get_project(P)["connector_settings"] == {"project_id": P}
    r = env.http.put(f"{BASE}/platform-project", headers=ADMIN_AUTH,
                     json={**PLATFORM, "projectId": f"b.{P}", "name": "Same project"})
    assert r.status_code == 200 and r.json()["platformProject"] == {"name": "Same project"}
    # a new project: free until its first sync_state row
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    env.store.start_sync(pid, "incremental")
    r = env.http.put(url, headers=ADMIN_AUTH, json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == 409 and r.json() == {"error": "platform_project_locked"}
    assert env.store.get_project(pid)["connector_settings"]["project_id"] == "plat-b"


def test_project_detail_platform_project_locked_flag(env):
    # P has stored RFIs: locked; only connect-capable viewers (Admins) get the flag
    assert env.http.get(BASE, headers=ADMIN_AUTH).json()["platformProjectLocked"] is True
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert "platformProjectLocked" not in env.http.get(BASE, headers=headers).json()
    # a new project: free (also after picking), locked from its first sync_state row
    pid = _fresh(env)
    url = f"/api/projects/{pid}"
    assert env.http.get(url, headers=ADMIN_AUTH).json()["platformProjectLocked"] is False
    r = env.http.put(f"{url}/platform-project", headers=ADMIN_AUTH, json=PLATFORM)
    assert r.status_code == 200 and r.json()["platformProjectLocked"] is False
    env.store.start_sync(pid, "incremental")
    assert env.http.get(url, headers=ADMIN_AUTH).json()["platformProjectLocked"] is True
    r = env.http.put(f"{url}/platform-project", headers=ADMIN_AUTH,
                     json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == 409  # the flag and the store's refusal agree


def test_project_detail_platform_project_locked_by_submittals(env):
    """A project that synced only submittals is locked too (flag and store agree)."""
    pid = _fresh(env)
    url = f"/api/projects/{pid}"
    assert env.http.put(f"{url}/platform-project", headers=ADMIN_AUTH,
                        json=PLATFORM).status_code == 200
    env.store.start_sync(pid, "incremental", item_kind="submittal")
    assert env.http.get(url, headers=ADMIN_AUTH).json()["platformProjectLocked"] is True
    r = env.http.put(f"{url}/platform-project", headers=ADMIN_AUTH,
                     json={**PLATFORM, "projectId": "plat-c"})
    assert r.status_code == 409


def test_platform_project_change_clears_lookups_when_unlocked(env):
    pid = _fresh(env)
    url = f"/api/projects/{pid}/platform-project"
    assert env.http.put(url, headers=ADMIN_AUTH, json=PLATFORM).status_code == 200
    env.store.set_config(pid, "rfi_types", fx.RFI_TYPES)
    env.store.set_locations(pid, {"loc-1": "Level 1"})
    env.store.merge_people(pid, {fx.OTHER_USER_ID: "Other"}, "export")
    env.store.set_config(pid, "increments", {"INC 1": {"searchTerm": "x"}})
    r = env.http.put(url, headers=ADMIN_AUTH,
                     json={**PLATFORM, "projectId": "plat-c", "name": "Project C"})
    assert r.status_code == 200 and r.json()["platformProject"] == {"name": "Project C"}
    assert env.store.get_config(pid, "rfi_types") is None
    assert env.store.get_locations(pid) == {} and env.store.get_people(pid) == {}
    assert env.store.get_config(pid, "increments") == {"INC 1": {"searchTerm": "x"}}
    assert env.store.get_config(P, "rfi_types") == fx.RFI_TYPES  # other project untouched
    audit = env.http.get(f"/api/projects/{pid}/audit", headers=ADMIN_AUTH)
    assert audit.status_code == 200 and "plat-c" not in audit.text


def test_staff_cannot_add_member(env):
    for headers in (AUTH, PRINCIPAL_AUTH):
        r = env.http.post(f"{BASE}/members", headers=headers,
                          json={"email": "new@nya.com", "role": "staff"})
        assert r.status_code == 403
        assert env.http.delete(f"{BASE}/members/pm%40nya.com", headers=headers).status_code == 403
        assert env.http.get(f"{BASE}/audit", headers=headers).status_code == 403
        # the member list is for setup only (least privilege): manage_members
        assert env.http.get(f"{BASE}/members", headers=headers).status_code == 403
    assert {m["email"] for m in env.store.list_members(P)} == {USER.upn, PM.upn}
    r = env.http.get(f"{BASE}/members", headers=PM_AUTH)
    assert r.status_code == 200
    assert {m["email"]: m["role"] for m in r.json()["members"]} == {USER.upn: "staff",
                                                                    PM.upn: "pm"}
    assert all(set(m) == MEMBER_KEYS for m in r.json()["members"])


MEMBER_KEYS = {"email", "name", "initials", "role", "status", "addedAt", "addedBy", "personId",
               "projectStatus", "firmStatus", "signIn", "addressable"}


def test_pm_adds_member_audited(env):
    """A PM assigns people on the NYA list only (Task 3); removing marks them inactive."""
    r = env.http.post(f"{BASE}/members", headers=PM_AUTH,
                      json={"email": "new.person@nya.com", "role": "staff"})
    assert r.status_code == 409 and r.json() == {"error": "not_in_firm_list"}
    env.store.add_firm_person_manual(email="new.person@nya.com", name="New Person",
                                   by="admin@nya.com")
    r = env.http.post(f"{BASE}/members", headers=PM_AUTH,
                      json={"email": " New.Person@NYA.com ", "role": "staff"})
    assert r.status_code == 200
    m = r.json()
    assert set(m) == MEMBER_KEYS
    assert (m["email"], m["role"], m["status"], m["addedBy"]) == (
        "new.person@nya.com", "staff", "Invited", "pm@nya.com")
    r = env.http.post(f"{BASE}/members", headers=PM_AUTH,
                      json={"email": "new.person@nya.com", "role": "pm"})
    assert r.status_code == 200 and r.json()["role"] == "pm"
    for bad in ({"email": "not-an-email", "role": "staff"}, {"email": "", "role": "staff"},
                {"email": "a@nya.com", "role": "admin"}, {"email": "a b@nya.com", "role": "pm"}):
        r = env.http.post(f"{BASE}/members", headers=PM_AUTH, json=bad)
        assert r.status_code == 400 and r.json()["error"] == "bad_request", bad
        assert r.json()["detail"]
    r = env.http.delete(f"{BASE}/members/new.person%40nya.com", headers=PM_AUTH)
    assert r.status_code == 200 and r.json() == {"removed": True, "inactive": True}
    r = env.http.delete(f"{BASE}/members/nobody%40nya.com", headers=PM_AUTH)
    assert r.status_code == 404
    assert {x["email"]: x["projectStatus"] for x in env.store.list_members(P)}[
        "new.person@nya.com"] == "inactive"
    r = env.http.get(f"{BASE}/audit", headers=PM_AUTH)
    assert r.status_code == 200
    entries = r.json()["entries"]
    assert [(e["action"], e["by"]) for e in entries[:3]] == [
        ("person_inactivated", "pm@nya.com"), ("role_changed", "pm@nya.com"),
        ("member_added", "pm@nya.com")]
    assert entries[2]["detail"] == {"person": m["personId"], "role": "staff", "initials": "NP"}
    assert all(set(e) == {"at", "by", "action", "detail"} for e in entries)
    assert len(env.http.get(f"{BASE}/audit?limit=1", headers=PM_AUTH).json()["entries"]) == 1
    assert env.http.get(f"{BASE}/audit?limit=0", headers=PM_AUTH).status_code == 422


def test_member_added_with_name_gets_initials(env):
    """An Admin adding someone not on the NYA list adds them to it (a manual firm person)."""
    r = env.http.post(f"{BASE}/members", headers=ADMIN_AUTH,
                      json={"email": "es@nya.com", "role": "staff", "name": " Eleanor Siow "})
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["initials"]) == ("Eleanor Siow", "ES")
    r = env.http.post(f"{BASE}/members", headers=ADMIN_AUTH,
                      json={"email": "es2@nya.com", "role": "staff", "name": "Ella Sims"})
    assert r.json()["initials"] == "ESI"
    r = env.http.post(f"{BASE}/members", headers=ADMIN_AUTH,
                      json={"email": "x@nya.com", "role": "staff", "name": "x" * 201})
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    assert "x@nya.com" not in {m["email"] for m in env.store.list_members(P)}


def test_set_member_initials_route(env):
    env.store.upsert_member(P, "es@nya.com", "staff", "pm@nya.com", name="Eleanor Siow", create_firm_person=True)
    env.store.upsert_member(P, "yh@nya.com", "staff", "pm@nya.com", name="Yue Hua", create_firm_person=True)
    url = f"{BASE}/members/yh%40nya.com"
    for headers in (AUTH, PRINCIPAL_AUTH):  # needs manage_members
        assert env.http.patch(url, headers=headers, json={"initials": "YY"}).status_code == 403
    r = env.http.patch(url, headers=PM_AUTH, json={"initials": " yhu "})
    assert r.status_code == 200
    assert (r.json()["email"], r.json()["initials"]) == ("yh@nya.com", "YHU")
    r = env.http.patch(url, headers=PM_AUTH, json={"initials": "es"})
    assert r.status_code == 409 and r.json() == {"error": "initials_taken"}
    for bad in ({"initials": ""}, {"initials": "ABCDE"}, {"initials": "Y1"}, {}):
        r = env.http.patch(url, headers=PM_AUTH, json=bad)
        assert r.status_code == 400 and r.json()["error"] == "bad_request", bad
    r = env.http.patch(f"{BASE}/members/nobody%40nya.com", headers=PM_AUTH,
                       json={"initials": "NB"})
    assert r.status_code == 404
    r = env.http.patch("/api/projects/nope-1/members/yh%40nya.com", headers=ADMIN_AUTH,
                       json={"initials": "NB"})
    assert r.status_code == 404
    assert {m["email"]: m["initials"] for m in env.store.list_members(P)}["yh@nya.com"] == "YHU"
    entry = env.http.get(f"{BASE}/audit", headers=PM_AUTH).json()["entries"][0]
    yh = {m["email"]: m["personId"] for m in env.store.list_members(P)}["yh@nya.com"]
    assert (entry["action"], entry["by"], entry["detail"]) == (
        "person_initials_override", "pm@nya.com",
        {"person": yh, "kind": "staff", "initials": "YHU"})


# ====================================================================== views

def test_view_contract_and_url_encoded_name(env):
    r = env.http.get(f"{BASE}/views/INC%203", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"view", "viewId", "increment", "generatedAt", "items", "review",
                         "rejected", "hasReview", "warnings", "sync", "counts", "flagDefs",
                         "group", "groupCounts", "coverage"}
    assert body["view"] == "INC 3" and body["increment"] == 3
    assert set(body["counts"]) == {"items", "review", "rejected", "new", "updated"}
    assert set(body["sync"]) == {"running", "lastIncrementalSuccessAt", "lastFullSuccessAt",
                                 "lastError", "stale"}
    ids = {r["id"] for b in ("items", "review", "rejected") for r in body[b]}
    assert fx.RFI_05887["id"] in ids
    row = body["items"][0]
    for k in ("id", "customIdentifier", "title", "status", "matchedBy", "reason", "signature",
              "decision", "decisionVersion", "decisionStale", "newState"):
        assert k in row

    picked = env.http.get(f"{BASE}/views/INC%203?fields=question,dueDate", headers=AUTH).json()
    assert "question" in picked["items"][0] and "createdAt" not in picked["items"][0]
    assert env.http.get(f"{BASE}/views/INC%203?q=Seq", headers=AUTH).status_code == 200
    r = env.http.get(f"{BASE}/views/INC%209", headers=AUTH)
    assert r.status_code == 404 and r.json() == {"error": "not_found"}
    assert env.acc.calls == []  # views never call ACC


def test_server_timing_header(env):
    r = env.http.get(f"{BASE}/views/INC%203", headers=AUTH)
    assert re.fullmatch(r"view;dur=\d+(\.\d+)?, total;dur=\d+\.\d", r.headers["server-timing"])
    assert "durationMs" not in r.json()


def test_large_json_is_gzipped_and_keeps_server_timing(env):
    env.store.upsert_detail_rows(P, [fx.make_rfi(title=f"INC 3 - item {i}") for i in range(40)])
    r = env.http.get(f"{BASE}/views/INC%203", headers={**AUTH, "Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in r.headers["vary"].lower()
    assert re.fullmatch(r"view;dur=\d+(\.\d+)?, total;dur=\d+\.\d", r.headers["server-timing"])
    assert len(r.json()["items"]) >= 40  # decoded by the client
    small = env.http.get("/api/health", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in small.headers  # under 1 KB: sent as is


def test_attachment_downloads_are_never_gzipped(env):
    rfi = _files_env(env)
    env.acc.files = [("Big.txt", b"a" * 50_000)]
    gz = {**AUTH, "Accept-Encoding": "gzip"}
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=gz)
    assert r.status_code == 200 and "content-encoding" not in r.headers
    assert r.headers["content-length"] == str(len(r.content))
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][0]["ref"]
    got = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=gz, json={"ref": ref})
    assert got.status_code == 200 and "content-encoding" not in got.headers
    assert got.headers["content-length"] == "50000" and got.content == b"a" * 50_000


def test_decision_conflict_409_with_row(env):
    view = env.http.get(f"{BASE}/views/INC%203", headers=AUTH).json()
    row = next(r for r in view["items"] if r["id"] == fx.RFI_05887["id"])
    body = {"rfiId": row["id"], "decision": "accepted", "expectedVersion": 7,
            "signature": row["signature"]}
    r = env.http.post(f"{BASE}/views/INC%203/decisions", json=body, headers=AUTH)
    assert r.status_code == 409
    assert r.json()["error"] == "conflict" and r.json()["row"]["id"] == row["id"]
    assert r.json()["bucket"] == "items"  # UI can place the row without a reload

    body["expectedVersion"] = row["decisionVersion"]
    r = env.http.post(f"{BASE}/views/INC%203/decisions", json=body, headers=AUTH)
    assert r.status_code == 200
    out = r.json()
    assert out["bucket"] == "items" and out["row"]["decision"] == "accepted"
    assert out["row"]["decisionVersion"] == 1
    d = env.store.get_view_decisions(P, "inc-3")[row["id"]]
    assert d.decided_by == "oid-user|user@nya.com"

    bad = env.http.post(f"{BASE}/views/INC%203/decisions", headers=AUTH,
                        json={**body, "decision": "maybe"})
    assert bad.status_code == 422
    seen = env.http.post(f"{BASE}/views/INC%203/seen", headers=AUTH,
                         json={"cutoff": view["generatedAt"]})
    assert seen.status_code == 200
    assert env.store.get_last_seen(P, "oid-user", "inc-3") is not None
    assert env.http.post(f"{BASE}/views/INC%203/seen", headers=AUTH,
                         json={"cutoff": "not a date"}).status_code == 400


def test_seen_undo_route(env, clock):
    url = f"{BASE}/views/INC%203/seen"
    first = env.http.post(url, headers=AUTH, json={"cutoff": fx.iso(clock())})
    assert first.status_code == 200
    one = first.json()
    assert one["ok"] and one["previous"] is None and one["undoable"] is True
    clock.advance(minutes=5)
    two = env.http.post(url, headers=AUTH, json={"cutoff": fx.iso(clock())}).json()
    assert two["previous"] == one["cutoff"] and two["undoable"] is True
    # an older tab: nothing moves, no Undo offered
    stale = env.http.post(url, headers=AUTH, json={"cutoff": one["cutoff"]}).json()
    assert stale == {"ok": True, "previous": two["cutoff"], "cutoff": two["cutoff"],
                     "undoable": False}

    undo = {"cutoff": two["cutoff"], "previous": two["previous"]}
    r = env.http.post(f"{url}/undo", headers=AUTH, json=undo)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert env.store.get_last_seen(P, "oid-user", "inc-3") == parse_ts(one["cutoff"])
    r = env.http.post(f"{url}/undo", headers=AUTH, json=undo)  # already undone: moved
    assert r.status_code == 409 and r.json() == {"error": "seen_moved"}
    for bad in ({"cutoff": "not a date", "previous": None},
                {"cutoff": one["cutoff"], "previous": "nope"},
                {"cutoff": one["cutoff"], "previous": two["cutoff"]}):
        assert env.http.post(f"{url}/undo", headers=AUTH, json=bad).status_code == 400
    assert env.store.get_last_seen(P, "oid-user", "inc-3") == parse_ts(one["cutoff"])
    r = env.http.post(f"{url}/undo", headers=AUTH, json={"cutoff": one["cutoff"],
                                                          "previous": None})
    assert r.status_code == 200
    assert env.store.get_last_seen(P, "oid-user", "inc-3") is None


def test_acc_disconnected_409(env):
    rfi = fx.make_rfi(virtualFolderUrn="urn:f")
    env.store.upsert_detail_rows(P, [rfi])
    env.acc.download_error = AccAuthExpired()
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 409 and r.json() == {"error": "acc_disconnected"}


def test_acc_error_502(env):
    rfi = fx.make_rfi(virtualFolderUrn="urn:f")
    env.store.upsert_detail_rows(P, [rfi])
    env.acc.download_error = AccError(503, "upstream down")
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 502 and r.json() == {"error": "acc_error", "status": 503}


def _files_env(env, urn="urn:adsk.wipprod:fs.folder:co.abc", **kw):
    rfi = fx.make_rfi(virtualFolderUrn=urn, customIdentifier="05887", **kw)
    env.store.upsert_detail_rows(P, [rfi])
    env.acc.files = [("Sheet.pdf", b"one"), ("Photo.jpg", b"two"), ("Sheet.pdf", b"three")]
    return rfi


def test_download_zip_has_every_file(env):
    rfi = _files_env(env)
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 200
    assert r.headers["content-length"] == str(len(r.content))
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == {
            "05887/Sheet.pdf": b"one", "05887/Photo.jpg": b"two", "05887/Sheet (2).pdf": b"three"}


def test_rfi_attachments_zip_route(env):
    rfi = _files_env(env)
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=PRINCIPAL_AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == (
        "attachment; filename=\"05887.zip\"; filename*=UTF-8''05887.zip")
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert len(zf.namelist()) == 3


def test_rfi_attachments_list_and_file(env):
    rfi = _files_env(env)
    r = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH)
    assert r.status_code == 200
    files = r.json()["files"]
    assert [(f["name"], f["size"]) for f in files] == [("Sheet.pdf", 3), ("Photo.jpg", 3),
                                                       ("Sheet.pdf", 5)]
    assert "urn:" not in r.text and '"v0"' not in r.text  # no ids
    # names are written through for the next (DB-only) panel open
    detail = env.http.get(f"{BASE}/rfis/{rfi['id']}", headers=AUTH).json()
    assert detail["attachmentNames"] == ["Sheet.pdf", "Photo.jpg", "Sheet.pdf"]
    assert [a["ref"] for a in detail["attachments"]] == [f["ref"] for f in files]

    got = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                        json={"ref": files[2]["ref"]})
    assert got.status_code == 200 and got.content == b"three"
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"Sheet.pdf\"; filename*=UTF-8''Sheet.pdf")
    assert env.acc.fetched == ["v2"]


def test_rfi_attachment_file_rejects_unknown_ref_and_foreign_rfi(env):
    rfi = _files_env(env)
    url = f"{BASE}/rfis/{rfi['id']}/attachments/file"
    for ref in ("", "garbage", "WyJPdGhlci5wZGYiLDBd"):  # ["Other.pdf",0]
        r = env.http.post(url, headers=AUTH, json={"ref": ref})
        assert r.status_code == 404 and r.json() == {"error": "not_found"}
    other = _second_project(env.store, "other-1", members=[(USER.upn, "staff")])
    theirs = fx.make_rfi(virtualFolderUrn="urn:adsk.wipprod:fs.folder:co.theirs")
    env.store.upsert_detail_rows(other, [theirs])
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][0]["ref"]
    env.acc.download_urns.clear()
    for method, path, body in [("GET", f"{BASE}/rfis/{theirs['id']}/attachments", None),
                               ("POST", f"{BASE}/rfis/{theirs['id']}/attachments/zip", None),
                               ("POST", f"{BASE}/rfis/{theirs['id']}/attachments/file",
                                {"ref": ref}),
                               ("POST", f"{BASE}/rfis/nope/attachments/file", {"ref": ref})]:
        r = env.http.request(method, path, headers=AUTH, json=body)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}, path
    assert env.acc.download_urns == []  # never listed a foreign folder


def test_rfi_attachments_deleted_or_folderless_rfi_404(env):
    rfi = _files_env(env)
    env.store.mark_deleted(P, {rfi["id"]})
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip",
                         headers=AUTH).status_code == 404
    bare = fx.make_rfi(virtualFolderUrn=None)
    env.store.upsert_detail_rows(P, [bare])
    assert env.http.get(f"{BASE}/rfis/{bare['id']}/attachments", headers=AUTH).status_code == 404
    assert env.acc.download_urns == []


def test_rfi_attachments_too_large_413(env, monkeypatch):
    from backend import attachments as att
    rfi = _files_env(env)
    monkeypatch.setattr(att, "MAX_FILES", 2)
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    assert env.acc.fetched == []


def test_rfi_attachments_empty_listing_is_not_stored(env):
    rfi = _files_env(env, attachmentsCount=2)
    env.acc.files = []
    r = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"files": []}
    # still "not synced", not "no files" (the upsert keeps a derived row: involvement)
    from backend.attachments import display_files
    assert display_files(env.store.get_rfi_derived(P, [rfi["id"]]).get(rfi["id"])) is None


UUID_PDF = "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf"


def _response_file_env(env):
    """05369: the response file sits in the folder under ACC's internal name."""
    rfi = _files_env(env)
    env.acc.files = [("L2 HSS support.pdf", b"one"), (UUID_PDF, b"two"),
                     (UUID_PDF.replace("5c84", "7e00"), b"three")]
    env.acc.attachment_records[rfi["id"]] = [
        {"attachmentType": "rfiResponse", "displayName": "RFI-5369-NYA SSK.pdf",
         "domainEntityId": "resp-1", "fileName": UUID_PDF, "createdBy": "U1",
         "createdAt": None, "deletedAt": None}]
    return rfi


def test_attachments_listing_uses_real_names_and_stores_records(env):
    rfi = _response_file_env(env)
    r = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH)
    assert r.status_code == 200
    files = r.json()["files"]
    assert [f["name"] for f in files] == ["L2 HSS support.pdf", "RFI-5369-NYA SSK.pdf",
                                          "Attachment 3.pdf"]
    assert "5c84c8fa" not in str([f["name"] for f in files])
    detail = env.http.get(f"{BASE}/rfis/{rfi['id']}", headers=AUTH).json()
    assert detail["attachments"][1]["responseId"] == "resp-1"
    assert [a["ref"] for a in detail["attachments"]] == [f["ref"] for f in files]
    # the download resolves the ref to the real file and names it by its real name
    got = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                        json={"ref": files[1]["ref"]})
    assert got.status_code == 200 and got.content == b"two"
    assert "RFI-5369-NYA%20SSK.pdf" in got.headers["content-disposition"]
    got = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                        json={"ref": files[2]["ref"]})
    assert "Attachment%203.pdf" in got.headers["content-disposition"]


def test_attachments_zip_uses_stored_real_names(env):
    rfi = _response_file_env(env)
    env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH)  # stores the records
    env.acc.calls.clear()
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert {n: zf.read(n) for n in zf.namelist()} == {
            "05887/L2 HSS support.pdf": b"one", "05887/RFI-5369-NYA SSK.pdf": b"two",
            "05887/Attachment 3.pdf": b"three"}
    assert not [c for c in env.acc.calls if c[0] == "rfi_attachments"]  # DB names only


def test_attachments_listing_records_failure_falls_back(env):
    rfi = _response_file_env(env)
    env.acc.attachment_records[rfi["id"]] = AccError(500, "boom")
    r = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH)
    assert r.status_code == 200
    assert [f["name"] for f in r.json()["files"]] == [
        "L2 HSS support.pdf", "Attachment 2.pdf", "Attachment 3.pdf"]


def test_attachment_file_has_a_deadline(env, monkeypatch):
    """One file stops at its server deadline (counted from before the folder listing, as the
    zip's): 502 acc_error with no ACC text, the download slot given back, nothing audited."""
    from backend import attachments
    rfi = _files_env(env)
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments",
                       headers=AUTH).json()["files"][0]["ref"]
    monkeypatch.setattr(attachments, "FILE_DEADLINE_SECONDS", -1.0)  # already past
    audits = len(env.store.list_audit(P, 50))
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                      json={"ref": ref})
    assert r.status_code == 502 and r.json() == {"error": "acc_error", "status": 0}
    assert len(env.store.list_audit(P, 50)) == audits
    monkeypatch.setattr(attachments, "FILE_DEADLINE_SECONDS", 100.0)
    for _ in range(attachments.DOWNLOAD_SLOTS + 1):  # every slot was given back
        assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                             json={"ref": ref}).status_code == 200


def test_attachment_file_deadline_reaches_every_acc_call(env, monkeypatch):
    """The one-file deadline goes to the folder listing and to the file's fetch (the same
    time, set before the listing), and a listing that runs out of time is the same 502 with
    the slot given back."""
    from backend import attachments
    from backend.errors import AccError
    rfi = _files_env(env)
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments",
                       headers=AUTH).json()["files"][0]["ref"]
    env.acc.deadlines = []
    before = time.monotonic()
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                         json={"ref": ref}).status_code == 200
    (k1, d1), (k2, d2) = env.acc.deadlines
    assert (k1, k2) == ("list", "file") and d1 == d2
    assert before < d1 <= time.monotonic() + attachments.FILE_DEADLINE_SECONDS
    env.acc.download_error = AccError(0, "GET https://x: out of time")
    for _ in range(attachments.DOWNLOAD_SLOTS + 1):
        r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                          json={"ref": ref})
        assert r.status_code == 502 and r.json() == {"error": "acc_error", "status": 0}
    assert attachments._SLOTS._value == attachments.DOWNLOAD_SLOTS


def test_attachment_file_name_header_is_safe(env):
    rfi = _files_env(env)
    env.acc.files = [("Plan\r\nX: y é.pdf", b"x")]
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][0]["ref"]
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH, json={"ref": ref})
    assert r.status_code == 200 and r.content == b"x"
    cd = r.headers["content-disposition"]
    assert "\r" not in cd and "\n" not in cd
    assert cd == "attachment; filename=\"Plan__X_ y _.pdf\"; filename*=UTF-8''Plan__X_%20y%20%C3%A9.pdf"


def test_rfi_attributes_route(env):
    attrs = env.http.get(f"{BASE}/rfis/attributes", headers=AUTH).json()
    assert isinstance(attrs["attributes"], list) and attrs["attributes"]


def test_custom_search_view_is_404(env):
    """The views are INC 1-6 only: the retired "Custom Search" view is a plain 404."""
    assert env.http.get(f"{BASE}/views/INC%203", headers=AUTH).status_code == 200
    for method, path, body in [
        ("GET", f"{BASE}/views/Custom%20Search", None),
        ("POST", f"{BASE}/views/Custom%20Search/decisions", DECISION),
        ("POST", f"{BASE}/views/Custom%20Search/seen", {"cutoff": "2026-11-25T12:00:00+00:00"}),
    ]:
        r = env.http.request(method, path, headers=PM_AUTH, json=body)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}, (method, path, r.text)


def test_cors_preflight_post_allowed_and_foreign_origin_blocked(env):
    pre = {"Access-Control-Request-Method": "POST",
           "Access-Control-Request-Headers": "authorization,content-type"}
    r = env.http.options(f"{BASE}/views/INC%203/decisions", headers={"Origin": FRONT, **pre})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == FRONT
    assert "POST" in r.headers["access-control-allow-methods"]
    assert "authorization" in r.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in r.headers
    assert r.headers["access-control-max-age"] == "7200"  # preflight cached by the browser

    r = env.http.options(f"{BASE}/views/INC%203/decisions",
                         headers={"Origin": "https://evil.example", **pre})
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers
    r = env.http.get("/api/me", headers={"Origin": "https://evil.example", **AUTH})
    assert "access-control-allow-origin" not in r.headers
    # error responses still carry CORS headers for the allowed origin
    r = env.http.get("/api/me", headers={"Origin": FRONT})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == FRONT


# ====================================================================== sync endpoint

class BlockingClient(FakeClient):
    """search_rfis blocks until `release` is set (signals `entered` first)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = True

    def search_rfis(self, body):
        if self.block:
            self.entered.set()
            assert self.release.wait(10), "test never released the blocked search"
        return super().search_rfis(body)


def test_sync_endpoint_lock_handoff(clock):
    env = make(clock, client_cls=BlockingClient)
    r = env.http.post(f"{BASE}/sync", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"started": True}
    assert env.acc.entered.wait(5)
    assert P in env.store.sync_locks_held  # the route's lock is held by the worker thread
    assert env.http.post(f"{BASE}/sync", headers=AUTH).json() == {"started": False}
    env.acc.release.set()
    job = env.coord.last_job
    assert job.done.wait(5) and job.result["status"] in ("ok", "warning")
    assert P not in env.store.sync_locks_held  # unlocked in the worker's finally
    with env.store.try_sync_lock(P) as lock:
        assert lock is not None

    # another process holds the lock -> not started (an Admin: Staff would get the
    # debounced answer, see test_sync_now_debounced_without_connect)
    env.acc.block = False
    with env.store.try_sync_lock(P):
        assert env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH).json() == {"started": False}
    # full mode is admin-only
    assert env.http.post(f"{BASE}/sync", headers=AUTH, json={"mode": "full"}).status_code == 403
    r = env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH, json={"mode": "full"})
    assert r.json() == {"started": True}
    assert env.coord.last_job.done.wait(5) and env.coord.last_job.result["mode"] == "full"


# ====================================================================== lifespan / DB

class FakePool:
    def __init__(self):
        self.opened = self.closed = False

    def open(self, *a, **kw):
        self.opened = True

    def close(self, *a, **kw):
        self.closed = True


def test_lifespan_skips_migrate_with_injected_store(env, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("must not build a pool or migrate with an injected store")

    monkeypatch.setattr(app_mod.db, "make_pool", boom)
    monkeypatch.setattr(app_mod.db, "migrate", boom)
    with TestClient(env.app) as c:
        h = c.get("/api/health").json()
        assert h["db"] is True and "version" in h
        assert c.get(f"{BASE}/views/INC%203", headers=AUTH).status_code == 200


class DownStore(InMemoryStore):
    """Every DB-backed call raises OperationalError while `down` is set."""

    down = True

    def __getattribute__(self, name):
        attr = super().__getattribute__(name)
        if (callable(attr) and not name.startswith("_") and name != "now"
                and type(self).down):
            def fail(*a, **kw):
                raise psycopg.OperationalError("connection refused")
            return fail
        return attr


def test_lifespan_starts_when_migrate_fails(monkeypatch, clock):
    pool = FakePool()
    migrations: list[int] = []
    sleeps: list[float] = []
    stores: list = []

    def migrate(p):
        migrations.append(1)
        if DownStore.down:
            raise psycopg.OperationalError("db unreachable")

    def make_store(p, now=None, box=None, **kw):
        assert box is not None and box.encrypting  # both stores seal ACC tokens
        s = DownStore(now=clock)
        stores.append((s, kw))
        return s

    DownStore.down = True
    monkeypatch.setattr(app_mod.live, "PgListener", _NoListener)
    monkeypatch.setattr(app_mod.db, "make_pool", lambda settings, **kw: pool)
    monkeypatch.setattr(app_mod.db, "migrate", migrate)
    monkeypatch.setattr(app_mod, "PostgresStore", make_store)
    app = create_app(settings=SETTINGS, validator=FakeValidator(), sync_every=0,
                     sleep=sleeps.append, migrate_retry_seconds=0)
    try:
        with TestClient(app) as c:
            assert pool.opened and len(migrations) == 3 and sleeps == [2, 4]
            h = c.get("/api/health")
            assert h.status_code == 200 and h.json()["db"] is False
            r = c.get(f"{BASE}/views/INC%203", headers=AUTH)
            assert r.status_code == 503 and r.json() == {"error": "db_unavailable"}
            # request store fails fast, the sync store keeps the pool defaults
            kws = [kw for _, kw in stores]
            # (its statement timeout is set per connection by the request pool)
            assert {"checkout_timeout": 3.0} in kws and {} in kws

            DownStore.down = False  # the database comes back
            deadline = time.monotonic() + 5
            while c.get("/api/health").json()["db"] is not True:
                assert time.monotonic() < deadline, "never recovered"
                time.sleep(0.02)
            request_store = next(st for st, kw in stores if kw)
            setup_project(request_store)
            assert c.get(f"{BASE}/views/INC%203", headers=AUTH).status_code == 200
        assert pool.closed
    finally:
        DownStore.down = True


class _NoListener:
    """A PgListener stand-in: no LISTEN connection (the pools here are fakes)."""

    def __init__(self, *a, **kw):
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self, timeout=None):
        self.stopped = True


def test_lifespan_uses_separate_sync_pool(monkeypatch, clock):
    pools: list[tuple[FakePool, dict]] = []
    stores: list = []
    boxes: list = []

    def make_pool(settings, **kw):
        p = FakePool()
        pools.append((p, kw))
        return p

    def make_store(p, now=None, box=None, **kw):
        boxes.append(box)
        stores.append((p, kw))
        return InMemoryStore(now=clock)

    monkeypatch.setattr(app_mod.db, "make_pool", make_pool)
    monkeypatch.setattr(app_mod.db, "migrate", lambda p: None)
    monkeypatch.setattr(app_mod, "PostgresStore", make_store)
    monkeypatch.setattr(app_mod.live, "PgListener", _NoListener)
    app = create_app(settings=SETTINGS, validator=FakeValidator(), sync_every=0)
    with TestClient(app):
        assert len(pools) == 4 and all(p.opened for p, _ in pools)
        (req_pool, req_kw), (sync_pool, sync_kw), (warm_pool, warm_kw), (live_pool, live_kw)             = pools
        # live updates: their own small pool with a statement timeout (never request ones)
        assert live_kw == {"max_size": app_mod.LIVE_POOL_SIZE, "min_size": 0,
                           "statement_timeout_ms": app_mod.LIVE_STATEMENT_TIMEOUT_MS,
                           "max_idle": app_mod.IDLE_POOL_MAX_IDLE}
        # fewer idle connections: request 2 warm, sync 1, pre-warm / live none; idle close 2 min
        assert req_kw["min_size"] == 2 and "max_idle" not in req_kw
        assert app_mod.IDLE_POOL_MAX_IDLE == 120.0
        assert sync_kw["min_size"] == 1 and sync_kw["max_idle"] == 120.0
        assert warm_kw["min_size"] == 0 and warm_kw["max_idle"] == 120.0
        assert app.state.pools["live"] is live_pool and app.state.live.enabled
        assert "max_size" not in req_kw  # requests keep the existing pool (default size)
        # request connections carry the statement timeout from connect; the others none
        assert req_kw["statement_timeout_ms"] == app_mod.REQUEST_STATEMENT_TIMEOUT_MS == 5000
        assert "statement_timeout_ms" not in sync_kw and "statement_timeout_ms" not in warm_kw
        assert sync_kw["max_size"] == 2 * app_mod.MAX_CONCURRENT_SYNCS + 1 == 3
        # the view pre-warm never takes a request connection: its own small pool
        assert warm_kw["max_size"] == app_mod.PREWARM_POOL_SIZE == 2
        by_pool = {id(p): kw for p, kw in stores}
        assert by_pool[id(req_pool)] == {"checkout_timeout": 3.0}  # no SET LOCAL per tx
        assert by_pool[id(sync_pool)] == {}  # the sync store is on the sync pool
        assert by_pool[id(warm_pool)] == {}
        # the live hub's store is on the live pool, failing fast when both are busy
        assert by_pool[id(live_pool)] == {"checkout_timeout": app_mod.LIVE_CHECKOUT_TIMEOUT}
        assert app.state.live.listening is False  # until the listener LISTENs
        assert len(boxes) == 4 and all(b is boxes[0] for b in boxes) and boxes[0].encrypting
        assert app.state.registry.prewarm_store is not app.state.store
    assert req_pool.closed and sync_pool.closed and warm_pool.closed and live_pool.closed


def test_create_app_refuses_prod_without_token_keys():
    """No key, prod: the app is never built (so never binds), whatever the escape hatch."""
    import dataclasses
    from backend.secrets_box import TokenCryptoError
    bad = dataclasses.replace(SETTINGS, app_env="prod", token_enc_keys=(),
                              token_plaintext_allowed=True)
    with pytest.raises(TokenCryptoError, match="TOKEN_ENC_KEYS"):
        create_app(settings=bad, validator=FakeValidator(), sync_every=0)


class FlakyStore(InMemoryStore):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fail_next: list[Exception] = []

    def get_acc_identity(self, project_id):
        if self.fail_next:
            raise self.fail_next.pop(0)
        return super().get_acc_identity(project_id)


@pytest.mark.parametrize("exc", [psycopg.OperationalError("down"),
                                 psycopg_pool.PoolTimeout("no connection in 3 s"),
                                 ServiceUnavailable()])
def test_db_down_returns_503_and_recovers(clock, exc):
    env = make(clock, store=FlakyStore(now=clock))
    env.store.fail_next.append(exc)
    r = env.http.get(f"{BASE}/views/INC%203", headers=AUTH)
    assert r.status_code == 503 and r.json() == {"error": "db_unavailable"}
    assert env.http.get(f"{BASE}/views/INC%203", headers=AUTH).status_code == 200


@pytest.mark.parametrize("backend", ["memory", "pg"])
def test_view_statement_timeout_returns_503_fast(clock, backend, request):
    if backend == "memory":
        class SlowStore(InMemoryStore):
            def get_view_decisions(self, project_id, view_id):
                raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

        env = make(clock, store=SlowStore(now=clock))
        t0 = time.monotonic()
        r = env.http.get(f"{BASE}/views/INC%203", headers=AUTH)
        assert r.status_code == 503 and r.json() == {"error": "db_unavailable"}
        assert time.monotonic() - t0 < 1
        return

    pg = request.getfixturevalue("pg_store")  # skips without PG_TEST_DB
    from backend.pg_store import PostgresStore

    class SlowPg(PostgresStore):
        def get_view_decisions(self, project_id, view_id):
            with self._tx() as conn:
                conn.execute("SELECT pg_sleep(10)")
            return {}

    pool = pg._pool
    store = SlowPg(pool, now=clock, checkout_timeout=0.5, statement_timeout_ms=300,
                   box=pg._box)
    setup_project(store)
    client = FakeClient(store, now=clock)
    app = create_app(settings=SETTINGS, store=store, client_factory=lambda *a: client,
                     validator=FakeValidator(), sync_every=0, now=clock)
    http = TestClient(app)
    t0 = time.monotonic()
    r = http.get(f"{BASE}/views/INC%203", headers=AUTH)  # statement timeout
    assert r.status_code == 503 and r.json() == {"error": "db_unavailable"}
    # well under the 10 s sleep; 3 s was flaky from a laptop to Azure (~2.5-3 s of round trips)
    assert time.monotonic() - t0 < 5

    held = [pool.getconn() for _ in range(pool.max_size)]  # exhaust the pool
    try:
        t0 = time.monotonic()
        r = http.get(f"{BASE}/views/INC%203", headers=AUTH)  # checkout timeout
        assert r.status_code == 503 and r.json() == {"error": "db_unavailable"}
        assert time.monotonic() - t0 < 3
    finally:
        for conn in held:
            pool.putconn(conn)


# ====================================================================== Task 8b: refresh

def test_refresh_debounced(env, clock):
    full_sync(env, clock)
    clock.advance(minutes=5)
    r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    assert r.status_code == 200
    first = r.json()
    assert first["done"] is True and first["changed"] == 0 and first["syncedAt"]
    assert len(window_passes(env.acc)) == 1

    clock.advance(seconds=5)
    env.acc.edit(fx.RFI_05887["id"], title="NC3 - ALL - MC13x31.8 edited")
    calls = len(env.acc.calls)
    again = env.http.post(f"{BASE}/views/refresh", headers=ADMIN_AUTH).json()
    assert again == first  # within the debounce of the last start: no ACC calls
    assert len(env.acc.calls) == calls

    clock.advance(seconds=app_mod.REFRESH_DEBOUNCE_SECONDS)
    third = env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()
    assert len(window_passes(env.acc)) == 2
    assert third["done"] is True and third["changed"] >= 1
    assert env.store.get_rfi(P, fx.RFI_05887["id"]).data["title"].endswith("edited")


def test_refresh_joins_running_sync(clock):
    env = make(clock, client_cls=BlockingClient)
    env.acc.block = False
    full_sync(env, clock)
    env.acc.block = True
    clock.advance(minutes=5)
    env.acc.edit(fx.RFI_05891["id"], title="INC 3 - Seq 34 - changed")

    results = [None, None]

    def call(i):
        results[i] = env.coord.refresh(max_wait=10)

    t1 = threading.Thread(target=call, args=(0,))
    t1.start()
    assert env.acc.entered.wait(5)
    # Signal (instead of a fixed sleep) once t2 has read the running job under the
    # coordinator's lock: only t2 takes it while the sync is blocked, and once it holds the
    # job it is served that job's result even if the job finishes before it waits.
    t2_joined = threading.Event()
    inner = env.coord._mu

    class _SignalingLock:
        def __enter__(self):
            return inner.__enter__()

        def __exit__(self, *exc):
            inner.__exit__(*exc)
            t2_joined.set()

    env.coord._mu = _SignalingLock()
    t2 = threading.Thread(target=call, args=(1,))
    t2.start()
    assert t2_joined.wait(10)
    env.acc.release.set()
    t1.join(10)
    t2.join(10)
    assert results[0] == results[1]
    assert results[0]["done"] is True and results[0]["changed"] >= 1
    assert len(window_passes(env.acc)) == 1  # one sync served both


def test_refresh_other_process_polls_state(clock):
    store = InMemoryStore(now=clock)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    acc = FakeAcc(types=fx.RFI_TYPES, now=clock)
    fake_t = [0.0]
    sleeps: list[float] = []

    def sleep(s):
        sleeps.append(s)
        fake_t[0] += s
        if finish_after is not None and len(sleeps) == finish_after:
            store.finish_sync(P, "incremental", "ok", {"changed": 4}, [], None, clock())

    coord = RefreshCoordinator(store, acc, P, now=clock, sleep=sleep,
                               monotonic=lambda: fake_t[0], platform_id=NO_PICK_CHECK)
    with store.try_sync_lock(P):  # "another process" holds the lock and is running
        store.start_sync(P, "incremental")
        finish_after = 2
        res = coord.refresh(max_wait=12)
        assert res["done"] is True and res["changed"] == 4
        assert res["syncedAt"] == clock().isoformat()
        assert sleeps == [0.5, 0.5]

        # never finishes -> gives up at max_wait with done=False
        store.start_sync(P, "incremental")
        finish_after, sleeps[:] = None, []
        res = coord.refresh(max_wait=2)
        assert res["done"] is False and res["changed"] == 0
        assert sum(sleeps) == pytest.approx(2.0)
    assert acc.calls == []


def test_refresh_never_raises(env, clock):
    full_sync(env, clock)
    clock.advance(minutes=5)
    env.acc.fail_with = AccError(500, "acc down")
    res = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    assert res.status_code == 200
    body = res.json()
    # raw ACC text is Admin-only: staff get the stable code
    assert body["done"] is True and body["changed"] == 0 and body["error"] == "sync_failed"
    body = env.http.post(f"{BASE}/views/refresh", headers=ADMIN_AUTH).json()  # debounced
    assert "acc down" in body["error"]

    clock.advance(seconds=app_mod.REFRESH_DEBOUNCE_SECONDS)
    env.acc.fail_with = AccAuthExpired()
    body = env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()
    assert body["done"] is True and body["error"] == "acc_disconnected"

    clock.advance(seconds=app_mod.REFRESH_DEBOUNCE_SECONDS)
    broken = FlakyStore(now=clock)
    coord = RefreshCoordinator(broken, env.acc, P, now=clock, platform_id=NO_PICK_CHECK)
    broken.get_sync_state = lambda *a: (_ for _ in ()).throw(psycopg.OperationalError("x"))
    res = coord.refresh(max_wait=1)
    assert res["done"] is True and res["changed"] == 0 and res["error"] == "db_unavailable"


def test_refresh_capped_wall_time(clock):
    env = make(clock, client_cls=BlockingClient)
    env.acc.block = False
    full_sync(env, clock)
    env.acc.block = True
    clock.advance(minutes=5)
    t0 = time.monotonic()
    res = env.coord.refresh(max_wait=0.3)
    assert time.monotonic() - t0 < 2
    assert res["done"] is False and res["changed"] == 0
    env.acc.release.set()
    assert env.coord.last_job.done.wait(5)


def test_refresh_never_runs_full(env, clock):
    # no successful full sync yet: the refresh does not fall back to a full sync
    res = env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()
    assert res["done"] is True and res["changed"] == 0 and res["error"] == "full_sync_required"
    assert all_searches(env.acc) == []
    assert env.store.get_sync_state(P, "full") is None

    # last full is old: the refresh still runs only an incremental delta
    full_sync(env, clock)
    full_started = env.store.get_sync_state(P, "full")["last_started_at"]
    clock.advance(hours=30)
    res = env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()
    assert res["done"] is True and "error" not in res
    assert env.store.get_sync_state(P, "full")["last_started_at"] == full_started
    assert env.store.get_sync_state(P, "incremental")["last_started_at"] == clock()
    assert env.coord.last_job.result["mode"] == "incremental"


# ====================================================================== Task 8b: scheduler

def test_scheduler_disabled_with_zero(clock, monkeypatch):
    env = make(clock, sync_every=0)
    with TestClient(env.app):
        assert env.app.state.scheduler is None
    assert env.acc.calls == []

    monkeypatch.setenv("SYNC_EVERY_SECONDS", "0")
    env = make(clock, sync_every=None)
    with TestClient(env.app):
        assert env.app.state.scheduler is None

    monkeypatch.delenv("SYNC_EVERY_SECONDS")
    monkeypatch.delenv("FULL_SYNC_EVERY_SECONDS", raising=False)
    env = make(clock, sync_every=None)
    with TestClient(env.app):
        sch = env.app.state.scheduler
        assert sch is not None and sch.every == 600 and sch.full_every == 86400
        assert sch.thread.is_alive()
        assert sch.projects == env.app.state.registry.syncable  # every syncable project
    assert not sch.thread.is_alive()  # stopped on shutdown, without waiting 600 s
    assert env.acc.calls == []  # first tick only after one interval


def _app_scheduler(env, clock, **kw):
    """A scheduler over the app's registry, like the lifespan's (projects = syncable)."""
    kw.setdefault("incremental_hours", None)  # hour gate tested on its own
    return Scheduler(env.app.state.registry.syncable, env.store, every=600, full_every=86400,
                     now=clock, **kw)


def _tick_and_join(sch, coord) -> dict | None:
    """One tick; waits for the job it started and returns its result (None if none started)."""
    out = sch.tick()
    if out.get(P) != "started":
        return None
    coord.last_job.done.wait(5)
    return coord.last_job.result


def test_scheduler_runs_on_interval(env, clock):
    full_sync(env, clock)
    waits: list[float] = []

    def wait(timeout):
        job = env.coord.last_job
        if job is not None:
            job.done.wait(5)  # ticks are non-blocking; let the job finish before time moves
        waits.append(timeout)
        clock.advance(seconds=timeout)
        return len(waits) > 3  # stop after 3 ticks

    sch = _app_scheduler(env, clock, wait=wait)
    sch.run()
    env.coord.last_job.done.wait(5)
    # first tick soon after start (a deploy/restart must not postpone sync a full interval)
    assert waits == [60, 600, 600, 600]
    assert len(window_passes(env.acc)) == 3  # one incremental per tick, no users needed
    assert env.store.get_sync_state(P, "incremental")["last_started_at"] == clock() - timedelta(
        seconds=600)

    # a sync already running (lock held elsewhere) -> reported as running, nothing started
    env.acc.calls.clear()
    with env.store.try_sync_lock(P):
        assert sch.tick() == {P: "running"}
    assert env.acc.calls == []

    # a failing sync never kills the loop
    env.acc.fail_with = RuntimeError("boom")
    waits.clear()
    sch.run()
    assert len(waits) == 4


def test_scheduler_full_only_in_offhours_window(env, clock):
    """Daily full sync waits for 01:00-05:00 PT so on-open refreshes are not blocked during
    the working day (user goal: speed + latest data when viewed)."""
    sch = _app_scheduler(env, clock, wait=lambda t: True)
    assert _tick_and_join(sch, env.coord)["mode"] == "full"  # first ever: immediately (04:00 PT)
    clock.advance(hours=30)  # 10:00 PT next day, 30 h old
    assert _tick_and_join(sch, env.coord)["mode"] == "incremental"


def test_scheduler_full_overdue_waits_for_next_window(env, clock):
    sch = _app_scheduler(env, clock, wait=lambda t: True)
    _tick_and_join(sch, env.coord)  # first full at 04:00 PT
    clock.advance(hours=49)  # 05:00 PT, window missed (e.g. host asleep): never outside 01-05
    assert _tick_and_join(sch, env.coord)["mode"] == "incremental"
    clock.advance(hours=20)  # 01:00 PT next night: the missed full sync catches up
    assert _tick_and_join(sch, env.coord)["mode"] == "full"


def _full_sch(clock, last_pt=None):
    """Scheduler whose project A had its last full success at `last_pt` (Pacific wall time)."""
    from backend.scheduler import FULL_SYNC_TZ
    rts = _runtimes("A")
    sch, store = _multi(clock, rts)
    if last_pt is not None:
        at = clock()
        clock.set(last_pt.replace(tzinfo=FULL_SYNC_TZ).astimezone(timezone.utc))
        store.start_sync("A", "full")
        store.finish_sync("A", "full", "ok", {}, [], None, None)
        clock.set(at)
    return sch


def _pt(*a):
    from backend.scheduler import FULL_SYNC_TZ
    return datetime(*a, tzinfo=FULL_SYNC_TZ).astimezone(timezone.utc)


def test_full_due_anchored_to_window_not_age():
    """A full sync that finished late (04:30 PT) is due again at 01:00 PT the next night, not
    24 h later (the start time used to drift later each day and slip past 05 PT)."""
    from tests.fakes import FakeClock
    clock = FakeClock(_pt(2026, 12, 4, 1, 0))
    sch = _full_sch(clock, datetime(2026, 12, 3, 4, 30))
    assert sch.full_due("A") is True
    # already ran inside today's window: not due again today
    sch = _full_sch(clock, datetime(2026, 12, 4, 1, 0))
    clock.set(_pt(2026, 12, 4, 4, 59))
    assert sch.full_due("A") is False
    # outside the window never, however old
    clock.set(_pt(2026, 12, 9, 5, 0))
    assert sch.full_due("A") is False
    clock.set(_pt(2026, 12, 9, 0, 59))
    assert sch.full_due("A") is False
    clock.set(_pt(2026, 12, 9, 1, 0))
    assert sch.full_due("A") is True


def test_full_due_dst_safe():
    from tests.fakes import FakeClock
    # spring forward 2027-03-14: last full 01:30 PT the night before, 23.5 h old
    clock = FakeClock(_pt(2027, 3, 14, 1, 0))
    assert _full_sch(clock, datetime(2027, 3, 13, 1, 30)).full_due("A") is True
    clock.set(_pt(2027, 3, 14, 4, 59))  # 04:59 PDT, still inside the window
    assert _full_sch(clock, datetime(2027, 3, 14, 1, 10)).full_due("A") is False
    # fall back 2026-11-01 (25 h day): 01:30 PDT ran, 01:30 PST (same wall day) is not due
    clock = FakeClock(datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc))  # 01:30 PST
    assert _full_sch(clock, datetime(2026, 11, 1, 1, 10)).full_due("A") is False
    clock.set(datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc))  # 01:00 PST next day
    assert _full_sch(clock, datetime(2026, 11, 1, 1, 10)).full_due("A") is True


def test_full_every_counts_whole_days():
    """FULL_SYNC_EVERY_SECONDS keeps its meaning in whole days: 172800 = every other night."""
    from tests.fakes import FakeClock
    clock = FakeClock(_pt(2026, 12, 4, 1, 0))
    rts = _runtimes("A")
    store = InMemoryStore(now=clock)
    sch = Scheduler(lambda: list(rts.values()), store, every=600, full_every=2 * 86400,
                    now=clock, incremental_hours=None)
    clock.set(_pt(2026, 12, 3, 4, 30))
    store.start_sync("A", "full")
    store.finish_sync("A", "full", "ok", {}, [], None, None)
    clock.set(_pt(2026, 12, 4, 1, 0))
    assert sch.full_due("A") is False
    clock.set(_pt(2026, 12, 5, 1, 0))
    assert sch.full_due("A") is True


def test_scheduler_full_when_older_than_interval(env, clock):
    sch = _app_scheduler(env, clock, wait=lambda t: True)
    res = _tick_and_join(sch, env.coord)  # never had a full sync -> full
    assert res["mode"] == "full" and res["status"] == "ok"

    clock.advance(hours=1)
    assert _tick_and_join(sch, env.coord)["mode"] == "incremental"

    clock.advance(hours=24)  # 25 h old, but 05:00 PT is outside the 01-05 PT window
    assert _tick_and_join(sch, env.coord)["mode"] == "incremental"

    clock.advance(hours=20)  # 01:00 PT next night, inside the window
    res = _tick_and_join(sch, env.coord)
    assert res["mode"] == "full"
    assert env.store.get_sync_state(P, "full")["last_success_at"] == clock()
    clock.advance(minutes=10)
    assert _tick_and_join(sch, env.coord)["mode"] == "incremental"


# ---------------------------------------------------------------- Task 7: multi-project ticks

class FakeSync:
    """Coordinator stand-in: `start` never blocks; the test finishes jobs explicitly."""

    def __init__(self):
        self.running = False
        self.started: list[str] = []
        self.job = None
        self.start_error: Exception | None = None

    def is_running(self) -> bool:
        return self.running

    def start(self, mode: str, trigger: str = "manual"):
        if self.start_error is not None:
            raise self.start_error
        self.started.append(mode)
        self.triggers = [*getattr(self, "triggers", []), trigger]
        self.running = True
        self.job = app_mod.SyncJob(mode)
        return self.job

    def finish(self, status: str = "ok") -> None:
        if self.running:
            self.job.result = {"status": status, "mode": self.job.mode, "changed": 0,
                               "error": "boom" if status == "error" else None}
            self.running = False
            self.job.done.set()


def _runtimes(*pids):
    return {pid: ProjectRuntime({"id": pid}, None, None, FakeSync()) for pid in pids}


def _multi(clock, rts, **kw):
    store = InMemoryStore(now=clock)
    kw.setdefault("incremental_hours", None)  # hour gate tested on its own
    kw.setdefault("max_concurrent", 2)  # per-project independence; the cap is tested on its own
    return Scheduler(lambda: list(rts.values()), store, every=600, full_every=86400, now=clock,
                     **kw), store


def test_tick_starts_each_syncable_project(clock):
    rts = _runtimes("A", "B")
    sch, _ = _multi(clock, rts)
    assert sch.tick() == {"A": "started", "B": "started"}
    assert rts["A"].sync.started == ["full"] and rts["B"].sync.started == ["full"]
    assert sch.tick() == {"A": "running", "B": "running"}  # not started twice
    assert rts["A"].sync.started == ["full"]


def test_slow_project_does_not_delay_others(clock):
    rts = _runtimes("A", "B")
    sch, _ = _multi(clock, rts)
    sch.tick()
    rts["B"].sync.finish("ok")  # A's job is still running (slow)
    t0 = time.monotonic()
    assert sch.tick() == {"A": "running", "B": "started"}
    assert time.monotonic() - t0 < 1.0  # the tick never waits for a job
    assert len(rts["B"].sync.started) == 2 and len(rts["A"].sync.started) == 1


def test_failure_backs_off_per_project(clock):
    rts = _runtimes("A", "B")
    sch, _ = _multi(clock, rts)
    seq_a: list[str] = []
    for _ in range(36):
        out = sch.tick()
        seq_a.append(out["A"])
        assert out["B"] == "started"  # B is never held back by A's failures
        rts["A"].sync.finish("error")
        rts["B"].sync.finish("ok")
    s, b = "started", "backoff"
    expected = ([s] + [b] * 1 + [s] + [b] * 2 + [s] + [b] * 4 + [s] + [b] * 8
                + [s] + [b] * 8 + [s])  # 1, 2, 4, 8, capped at 8
    assert seq_a[:len(expected)] == expected

    # a start that raises counts as a failure; a success resets the count
    sch2, _ = _multi(clock, rts)
    rts["A"].sync.start_error = RuntimeError("cannot start")
    assert sch2.tick()["A"] == "error"  # 1 failure
    assert sch2.tick()["A"] == "backoff"
    rts["A"].sync.start_error = None
    assert sch2.tick()["A"] == "started"
    rts["A"].sync.finish("ok")
    assert sch2.tick()["A"] == "started"  # no back-off after a success
    rts["A"].sync.finish("error")
    assert sch2.tick()["A"] == "backoff"  # 1 failure again (count was reset)
    assert sch2.tick()["A"] == "started"


def test_cap_limits_concurrent_starts(clock):
    rts = _runtimes("A", "B", "C")
    sch, _ = _multi(clock, rts, max_concurrent=2)
    rts["A"].sync.running = True  # e.g. a user refresh is running for A
    assert sch.tick() == {"A": "running", "B": "started", "C": "capped"}
    rts["A"].sync.running = False
    rts["B"].sync.finish("ok")
    out = sch.tick()
    assert out["C"] == "started"  # the capped project goes first next time (no starvation)
    assert list(out.values()).count("started") == 2 and "capped" in out.values()


def test_full_due_is_per_project(clock):
    rts = _runtimes("A", "B")
    sch, store = _multi(clock, rts)
    store.start_sync("A", "full")
    store.finish_sync("A", "full", "ok", {}, [], None, None)
    assert sch.full_due("A") is False and sch.full_due("B") is True
    sch.tick()
    assert rts["A"].sync.started == ["incremental"] and rts["B"].sync.started == ["full"]


class SlowLockStore(InMemoryStore):
    """Project A's sync-lock checkout blocks until its timeout (exhausted pool), then gives up."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.lock_timeouts: list = []

    def try_sync_lock(self, project_id, *, timeout=None):
        if project_id == "A":
            self.lock_timeouts.append(timeout)
            time.sleep(timeout if timeout is not None else 10)
            return contextlib.nullcontext(None)
        return super().try_sync_lock(project_id, timeout=timeout)


def test_lock_checkout_timeout_does_not_delay_other_projects(clock, monkeypatch):
    from backend import runtime
    monkeypatch.setattr(runtime, "SYNC_LOCK_CHECKOUT_TIMEOUT", 0.3)
    store = SlowLockStore(now=clock)
    coord_a = RefreshCoordinator(store, FakeAcc(types=fx.RFI_TYPES, now=clock), "A", now=clock,
                                 platform_id=NO_PICK_CHECK)
    rts = {"A": ProjectRuntime({"id": "A"}, None, None, coord_a),
           "B": ProjectRuntime({"id": "B"}, None, None, FakeSync())}
    sch = Scheduler(lambda: list(rts.values()), store, every=600, full_every=86400, now=clock)
    t0 = time.monotonic()
    out = sch.tick()
    assert time.monotonic() - t0 < 2.0  # gave up on A after the short checkout timeout
    assert out["A"] != "started" and out["B"] == "started"
    assert store.lock_timeouts == [0.3]
    assert coord_a.is_running() is False


def test_scheduler_loop_survives_unexpected_tick_errors(clock):
    broken = SimpleNamespace(project={}, sync=FakeSync())  # no "id": tick itself blows up
    waits: list[float] = []

    def wait(timeout):
        waits.append(timeout)
        return len(waits) > 3

    sch = Scheduler(lambda: [broken], InMemoryStore(now=clock), every=600, full_every=86400,
                    now=clock, wait=wait)
    sch.run()  # must not raise
    assert len(waits) == 4  # kept ticking


def test_sync_slots_bound_user_refreshes(clock):
    """With every sync slot taken, an on-open refresh starts nothing and answers from the
    stored state (done, cached view); once a slot frees it syncs again."""
    env = make(clock)
    full_sync(env, clock)
    slots = env.app.state.sync_slots
    for _ in range(app_mod.MAX_CONCURRENT_SYNCS):
        assert slots.acquire(blocking=False)
    try:
        t0 = time.monotonic()
        r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
        assert time.monotonic() - t0 < 5.0
        assert r.status_code == 200 and r.json()["done"] is True
        assert env.coord.last_job is None and all_searches(env.acc) == []
        assert env.http.post(f"{BASE}/sync", headers=AUTH).json() == {"started": False}
    finally:
        for _ in range(app_mod.MAX_CONCURRENT_SYNCS):
            slots.release()
    r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    assert r.status_code == 200 and env.coord.last_job is not None
    env.coord.last_job.done.wait(5)
    assert len(window_passes(env.acc)) == 1
    assert slots.acquire(blocking=False)  # the finished job gave its slot back
    slots.release()


def test_access_log_redacts_oauth_query_values():
    import logging
    from backend.app import RedactOAuthQuery
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:1", "GET",
                            "/callback?code=SECRET1&state=SECRET2", "1.1", 302), None)
    assert RedactOAuthQuery().filter(rec) is True
    line = rec.getMessage()
    assert "SECRET" not in line and "/callback?code=***&state=***" in line
    start = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                              ("127.0.0.1:1", "GET", "/api/acc/connect/start?state=S&nonce=N", "1.1", 302), None)
    RedactOAuthQuery().filter(start)
    assert "state=***&nonce=***" in start.getMessage()


# ====================================================================== RFI detail

def test_rfi_detail_route(env):
    rfi = fx.make_rfi(question="Full question " + "q" * 800, attachmentsCount=1,
                      virtualFolderUrn="urn:f1",
                      customAttributes=[fx.increment_attr(3),
                                        {"id": "11111111-2222-4333-8444-555555555555",
                                         "values": ["hidden"]}])
    env.store.upsert_detail_rows(P, [rfi])
    fx.seed_increment_catalog(env.store, P)
    env.store.set_attachment_names(P, {rfi["id"]: ["A-101.pdf"]})
    r = env.http.get(f"{BASE}/rfis/{rfi['id']}", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"rfi", "typeName", "customFields", "receivedByNyaAt", "nyaReviewDue",
                         "respondedByNyaAt", "nyaAwaiting", "attachmentNames", "attachments", "hasDetail", "activity",
                         "comments", "involvement"}
    assert body["activity"] is None and body["comments"] is None  # not read by a sync yet
    assert body["rfi"]["question"] == rfi["question"]
    assert body["customFields"] == [{"label": "Increment", "value": "INC 3"}]
    assert body["attachmentNames"] == ["A-101.pdf"]
    assert [a["name"] for a in body["attachments"]] == ["A-101.pdf"]
    assert "urn:" not in str(body["attachments"])
    assert "hidden" not in r.text and "11111111-2222" not in r.text
    assert env.acc.calls == []  # database only, never ACC
    # the sibling route still resolves to the field catalog
    assert "attributes" in env.http.get(f"{BASE}/rfis/attributes", headers=AUTH).json()


def test_rfi_detail_route_access(env):
    mine = fx.make_rfi()
    env.store.upsert_detail_rows(P, [mine])
    other = _second_project(env.store, "other-1", members=[(OUTSIDER.upn, "staff")])
    theirs = fx.make_rfi()
    env.store.upsert_detail_rows(other, [theirs])
    # every role with "view" reads it
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH, ADMIN_AUTH):
        assert env.http.get(f"{BASE}/rfis/{mine['id']}", headers=headers).status_code == 200
    # not a member of P: no "view" (project_access -> 403, as for every project route)
    r = env.http.get(f"{BASE}/rfis/{mine['id']}", headers=OUTSIDER_AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    # an RFI of another project is never readable through P, even by an admin
    for headers in (AUTH, ADMIN_AUTH):
        r = env.http.get(f"{BASE}/rfis/{theirs['id']}", headers=headers)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}
    # unknown id and an RFI deleted in ACC
    env.store.mark_deleted(P, {mine["id"]})
    for rid in (mine["id"], "no-such-rfi"):
        r = env.http.get(f"{BASE}/rfis/{rid}", headers=AUTH)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}
    # the outsider reads their own project's RFI there
    assert env.http.get(f"/api/projects/{other}/rfis/{theirs['id']}",
                        headers=OUTSIDER_AUTH).status_code == 200


def test_find_rfi_route(env):
    closed = fx.make_rfi(customIdentifier="02027", title="Door hardware", status="closed",
                         assignedTo=[{"id": fx.OTHER_USER_ID, "type": "user"}])
    rev = fx.make_rfi(customIdentifier="02027.1", status="open")
    gone = fx.make_rfi(customIdentifier="02029")
    env.store.upsert_detail_rows(P, [closed, rev, gone])
    env.store.mark_deleted(P, {gone["id"]})
    other = _second_project(env.store, "other-1", members=[(OUTSIDER.upn, "staff")])
    theirs = fx.make_rfi(customIdentifier="02029")
    env.store.upsert_detail_rows(other, [theirs])
    r = env.http.get(f"{BASE}/rfis/find", params={"number": "2027"}, headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"rfis": [
        {"id": closed["id"], "number": "02027", "title": "Door hardware", "status": "Closed",
         "match": "exact"},
        {"id": rev["id"], "number": "02027.1", "title": rev["title"], "status": "Open",
         "match": "suffix"}]}
    # deleted in ACC, or another project's RFI: never found through P (even by an admin)
    for headers in (AUTH, ADMIN_AUTH):
        r = env.http.get(f"{BASE}/rfis/find", params={"number": "02029"}, headers=headers)
        assert r.status_code == 200 and r.json() == {"rfis": []}
    assert env.http.get(f"/api/projects/{other}/rfis/find", params={"number": "2029"},
                        headers=OUTSIDER_AUTH).json()["rfis"][0]["id"] == theirs["id"]
    # "view" is enough; an outsider of P is refused
    for headers in (PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.get(f"{BASE}/rfis/find?number=2027", headers=headers).status_code == 200
    r = env.http.get(f"{BASE}/rfis/find?number=2027", headers=OUTSIDER_AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    # bad or missing text -> 400 in the API's error shape
    for query in ("", "?number=", "?number=%20%20", "?number=20%25", f"?number={'9' * 41}"):
        r = env.http.get(f"{BASE}/rfis/find{query}", headers=AUTH)
        assert r.status_code == 400 and r.json() == {"error": "bad_number"}, query
    assert env.acc.calls == []  # database only, never ACC


# ====================================================================== lookups

def test_lookups_db_only(env):
    env.store.merge_people(P, {"U1": "Ann Lee"}, "attachment")
    env.store.set_locations(P, {"l1": "Level 1"})
    fx.seed_increment_catalog(env.store, P)
    r = env.http.get(f"{BASE}/lookups", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"people", "locations", "options", "attributes", "companies"}
    assert body["people"] == {"U1": "Ann Lee"}  # stored names only (no names in code)
    assert body["locations"] == {"l1": "Level 1"}
    inc = "ba7a05f1-6973-45f6-afbd-62d30cf79979"
    assert body["options"][inc]["33eff84b-60ec-4e1b-95a2-4082f0e602ad"] == "INC 3"
    assert body["attributes"][inc] == "Increment"
    assert "743dfa2d-01d5-405c-ac06-56636ca2ec4f" not in body["attributes"]
    assert env.acc.calls == []


def test_lookups_stored_name_beats_seed(env):
    env.store.merge_people(P, {"SEEDUSER0001": "Seed One"}, "seed")
    env.store.merge_people(P, {"SEEDUSER0001": "Seed One (export)"}, "export")
    assert env.http.get(f"{BASE}/lookups", headers=AUTH).json()["people"]["SEEDUSER0001"] ==         "Seed One (export)"


def test_view_maps_location_ids(clock):
    rfi = fx.make_rfi(title="INC 3 - located", rfiTypeId=fx.TYPE_INC3,
                      locations=["l1", "unknown-loc"])
    env = make(clock, rfis=[rfi])
    env.store.set_locations(P, {"l1": "Level 1 › Area A"})
    r = env.http.get(f"{BASE}/views/INC%203?fields=locations", headers=AUTH)
    assert r.status_code == 200
    row = next(x for x in r.json()["items"] if x["id"] == rfi["id"])
    assert row["locations"] == ["Level 1 › Area A", "Unknown location"]


# ====================================================================== learned labels

def test_catalog_names_in_lookups_and_attribute_catalog(env):
    impact = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
    env.store.set_catalog_names(P, "rfi", "import", {impact: "14 - Impact To Ongoing Work"},
                                {impact: {"o1": "Rebar"}}, "test")
    env.store.merge_people(P, {"U1": "Ann Lee"}, "activity", companies={"U1": "HBW"})
    body = env.http.get(f"{BASE}/lookups", headers=AUTH).json()
    assert body["attributes"][impact] == "14 - Impact To Ongoing Work"
    assert body["options"][impact] == {"o1": "Rebar"}
    assert body["companies"] == {"U1": "HBW"}
    attrs = env.http.get(f"{BASE}/rfis/attributes", headers=AUTH).json()["attributes"]
    by_key = {a["key"]: a for a in attrs}
    assert by_key[impact]["label"] == "14 - Impact To Ongoing Work"
    assert by_key["receivedByNyaAt"]["type"] == "datetime"
    assert env.acc.calls == []


# ====================================================================== registry wiring

def test_default_client_factory_uses_project_connection(clock):
    """Without `client_factory` each project gets the real AccClient on its own connection and
    platform project (here on a fake transport)."""
    from tests.fakes import FakeHttp

    store = InMemoryStore(now=clock)
    setup_project(store)
    store.upsert_detail_rows(P, fx.real_rfis())
    app = create_app(settings=SETTINGS, store=store, validator=FakeValidator(), sync_every=0,
                     now=clock)
    client = app.state.registry.get(P).client
    client.http = FakeHttp().route(
        "GET", "/rfis/", lambda m, url, headers, *a: (200, {"auth": headers["Authorization"],
                                                            "url": url}))
    got = client.rfi_detail("r1")
    assert got["auth"] == "Bearer at" and f"/projects/{P}/rfis/r1" in got["url"]
    http = TestClient(app)
    assert http.get(f"{BASE}/views/INC%203", headers=AUTH).status_code == 200


def test_no_projects_starts_with_idle_scheduler(clock):
    app = create_app(settings=SETTINGS, store=InMemoryStore(now=clock),
                     validator=FakeValidator(), sync_every=60, now=clock)
    with TestClient(app) as http:  # runs the lifespan
        assert app.state.scheduler is not None and app.state.scheduler.tick() == {}
        assert http.get("/api/me", headers=AUTH).status_code == 200
        assert http.get("/api/projects", headers=ADMIN_AUTH).json() == {"projects": []}
        health = http.get("/api/health")
        assert health.status_code == 200 and health.json()["db"] is True
        assert health.json()["running"] is False
        assert http.get(BASE, headers=ADMIN_AUTH).status_code == 404


def test_syncable_needs_platform_project_and_connection(env):
    other = _second_project(env.store, "other-1")
    env.store.replace_connection(other, "at", "rt", 3600, "U9", "Someone")
    assert [rt.project["id"] for rt in env.app.state.registry.syncable()] == [P]


# ====================================================================== field catalog (Task 10)

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
IMPACT = "743dfa2d-01d5-405c-ac06-56636ca2ec4f"
REBAR = "00000000-0000-4000-8000-00000000a001"
STAIRS = "00000000-0000-4000-8000-00000000a002"
EXPORT_CSV = Path(__file__).parent / "data" / "acc_rfi_export_sample.csv"


def _named_custom(store):
    """IMPACT named by an import with two options (STAIRS unnamed)."""
    store.set_catalog_names(P, "rfi", "import", {IMPACT: "Impact"},
                            {IMPACT: {REBAR: "Rebar"}}, "import")
    store.record_discovered(P, "rfi", {IMPACT: DiscoveredField({"options"}, {REBAR, STAIRS})},
                            store.now())
    return store.get_catalog(P, "rfi")["version"]


def _fields(env, headers=AUTH, query="kind=rfi"):
    return env.http.get(f"{BASE}/fields?{query}", headers=headers)


def test_fields_visible_only_for_staff(env):
    _named_custom(env.store)
    r = _fields(env)
    assert r.status_code == 200
    body = r.json()
    assert body["projectId"] == P and body["itemKind"] == "rfi"
    by_key = {f["key"]: f for f in body["fields"]}
    assert by_key[IMPACT]["name"] == "Impact"
    # an unnamed option is listed under its neutral label (never hidden for lack of a name)
    assert [o["label"] for o in by_key[IMPACT]["options"]] == ["Rebar", "Unnamed option 2"]
    assert all(f["label"] for f in body["fields"]) and all("usage" not in f for f in body["fields"])
    assert _fields(env, query="").status_code == 200  # kind defaults to rfi
    r = _fields(env, query="kind=submittal")
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    r = _fields(env, query="kind=bogus")
    assert r.status_code == 400 and r.json()["error"] == "bad_request"


def test_fields_all_requires_edit_settings(env):
    _named_custom(env.store)
    r = _fields(env, query="kind=rfi&all=1")
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    r = _fields(env, PM_AUTH, "kind=rfi&all=1")
    assert r.status_code == 200
    impact = next(f for f in r.json()["fields"] if f["key"] == IMPACT)
    assert "usage" in impact and {o["id"] for o in impact["options"]} == {REBAR, STAIRS}
    assert next(o for o in impact["options"] if o["id"] == STAIRS)["name"] is None
    assert _fields(env, ADMIN_AUTH, "all=1").status_code == 200


def test_fields_other_project_404(env):
    """The existing project_access pattern: unknown or archived -> 404, not a member -> 403."""
    other = _second_project(env.store, "other-1", members=[("out@nya.com", "staff")])
    r = env.http.get(f"/api/projects/{other}/fields", headers=AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    archived = _second_project(env.store, "other-2", status="archived",
                               members=[("user@nya.com", "staff")])
    for pid in (archived, "no-such"):
        r = env.http.get(f"/api/projects/{pid}/fields", headers=AUTH)
        assert r.status_code == 404 and r.json()["error"] == "not_found", pid
        r = env.http.patch(f"/api/projects/{pid}/fields/status", headers=ADMIN_AUTH
                           if pid == "no-such" else AUTH, json={"hidden": True, "version": 0})
        assert r.status_code == 404 and r.json()["error"] == "not_found", pid


def _patch(env, path, body, headers=PM_AUTH):
    return env.http.patch(f"{BASE}/fields/{path}", json=body, headers=headers)


def test_patch_field_name_and_audit(env):
    v = _named_custom(env.store)
    r = _patch(env, IMPACT, {"name": "  Impact to work ", "version": v})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == v + 1
    impact = next(f for f in body["fields"] if f["key"] == IMPACT)
    assert impact["name"] == "Impact to work" and impact["nameSource"] == "manual"
    assert "usage" in impact
    entry = env.store.list_audit(P, 5)[0]
    assert entry["action"] == "field_updated" and entry["by"] == PM.upn
    assert entry["detail"]["after"]["name"] == "Impact to work"
    # an empty name clears the manual name (back to the import name); hiding works
    r = _patch(env, IMPACT, {"name": "", "hidden": True, "version": v + 1})
    assert r.status_code == 200, r.text
    impact = next(f for f in r.json()["fields"] if f["key"] == IMPACT)
    assert impact["name"] == "Impact" and impact["hidden"] is True
    assert IMPACT not in {f["key"] for f in _fields(env).json()["fields"]}
    # a built-in can be hidden, an option named
    r = _patch(env, "priority", {"hidden": True, "version": v + 2})
    assert r.status_code == 200, r.text
    r = _patch(env, f"{IMPACT}/options/{STAIRS}", {"name": "Stairs", "version": v + 3})
    assert r.status_code == 200, r.text
    assert env.store.list_audit(P, 1)[0]["action"] == "option_updated"


def test_patch_stale_version_409_with_catalog(env):
    v = _named_custom(env.store)
    r = _patch(env, IMPACT, {"name": "X", "version": v - 1})
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "stale_catalog" and body["code"] == "stale_catalog"
    assert body["catalog"]["version"] == v
    assert "usage" in next(f for f in body["catalog"]["fields"] if f["key"] == IMPACT)
    assert env.store.get_catalog(P, "rfi")["version"] == v


def test_patch_duplicate_name_409(env):
    v = _named_custom(env.store)
    r = _patch(env, IMPACT, {"name": "  title ", "version": v})
    assert r.status_code == 409
    assert r.json() == {"error": "duplicate_name", "code": "duplicate_name",
                        "what": "field", "name": "title"}
    r = _patch(env, f"{IMPACT}/options/{STAIRS}", {"name": "REBAR", "version": v})
    assert r.status_code == 409 and r.json()["what"] == "option"


def test_patch_invalid_name_400(env):
    v = _named_custom(env.store)
    for path, body in ((IMPACT, {"name": "x" * 121, "version": v}),
                       (IMPACT, {"name": "bad\x07", "version": v}),
                       (IMPACT, {"name": 5, "version": v}),
                       ("status", {"name": "Status", "version": v})):
        r = _patch(env, path, body)
        assert r.status_code == 400 and r.json()["error"] == "invalid_name", body
        assert r.json()["code"] == "invalid_name"
    for body in ({"name": "X"}, {"version": v}, {"hidden": "yes", "version": v},
                 {"name": "X", "version": "1"}, {"name": "X", "version": True}, ["x"]):
        r = _patch(env, IMPACT, body)
        assert r.status_code == 400 and r.json()["error"] == "bad_request", body
    assert env.store.get_catalog(P, "rfi")["version"] == v


def test_patch_unknown_key_404(env):
    v = _named_custom(env.store)
    for path in ("00000000-0000-4000-8000-0000000000ff", f"{IMPACT}/options/nope"):
        r = _patch(env, path, {"name": "X", "version": v})
        assert r.status_code == 404 and r.json()["error"] == "not_found", path
        assert r.json()["code"] == "not_found"


def test_patch_option_on_builtin_404(env):
    v = _named_custom(env.store)
    r = _patch(env, "status/options/open", {"name": "Opened", "version": v})
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_patch_staff_403(env):
    v = _named_custom(env.store)
    r = _patch(env, IMPACT, {"name": "X", "version": v}, headers=AUTH)
    assert r.status_code == 403
    r = _patch(env, f"{IMPACT}/options/{REBAR}", {"name": "X", "version": v}, headers=AUTH)
    assert r.status_code == 403
    assert env.store.get_catalog(P, "rfi")["version"] == v


def _import_env(clock):
    from tests.test_import_acc_export import stored_rfis
    return make(clock, rfis=stored_rfis())


def _upload(env, name, data, dry=None, headers=PM_AUTH):
    form = {} if dry is None else {"dryRun": dry}
    return env.http.post(f"{BASE}/fields/import", files={"file": (name, data, "text/csv")},
                         data=form, headers=headers)


def test_import_upload_dry_run_and_apply(clock):
    env = _import_env(clock)
    data = EXPORT_CSV.read_bytes()
    v0 = env.store.get_catalog(P, "rfi")["version"]
    r = _upload(env, "log.csv", data, dry="true")
    assert r.status_code == 200, r.text
    ui = r.json()
    assert ui["dryRun"] is True and ui["fieldsNamed"] > 0
    assert not UUID_RE.search(r.text)
    assert env.store.get_catalog(P, "rfi")["version"] == v0
    assert not [a for a in env.store.list_audit(P) if a["action"] == "fields_imported"]
    r = _upload(env, "log.csv", data)
    assert r.status_code == 200, r.text
    assert r.json()["dryRun"] is False and not UUID_RE.search(r.text)
    names = {f["field_key"]: f["name_import"] for f in env.store.get_catalog(P, "rfi")["fields"]}
    assert names[IMPACT] == "14 - Impact To Ongoing Work"


def test_import_upload_xlsx(clock):
    import csv
    from openpyxl import Workbook
    env = _import_env(clock)
    wb = Workbook()
    with open(EXPORT_CSV, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    r = _upload(env, "RFI Log.XLSX", buf.getvalue(), dry="1")
    assert r.status_code == 200, r.text
    assert r.json()["fieldsNamed"] > 0 and not UUID_RE.search(r.text)


def test_import_audit_fields_imported(clock):
    env = _import_env(clock)
    r = _upload(env, "log.csv", EXPORT_CSV.read_bytes(), dry="0")
    assert r.status_code == 200, r.text
    entry = env.store.list_audit(P, 1)[0]
    assert entry["action"] == "fields_imported" and entry["by"] == PM.upn
    assert entry["detail"]["fieldsNamed"] == r.json()["fieldsNamed"]
    assert not UUID_RE.search(str(entry["detail"]))


def test_import_rejects_extension_and_size(clock, monkeypatch):
    env = _import_env(clock)
    v0 = env.store.get_catalog(P, "rfi")["version"]
    r = _upload(env, "log.pdf", b"%PDF")
    assert r.status_code == 400 and r.json()["error"] == "unsupported_file"
    assert r.json()["code"] == "unsupported_file"
    r = env.http.post(f"{BASE}/fields/import", data={"dryRun": "1"}, headers=PM_AUTH)
    assert r.status_code == 400 and r.json()["error"] == "unsupported_file"
    r = _upload(env, "log.xlsx", b"not a workbook")
    assert r.status_code == 400 and r.json()["error"] == "unreadable_file"
    r = _upload(env, "log.csv", b"just,some\ncells,here\n")
    assert r.status_code == 400 and r.json()["error"] == "unreadable_file"
    from backend import app_fields
    monkeypatch.setattr(app_fields, "IMPORT_MAX_BYTES", 1024)
    r = _upload(env, "log.csv", b"x" * 2048)
    assert r.status_code == 413
    assert r.json() == {"error": "file_too_large", "code": "file_too_large", "maxMb": 10}
    assert _upload(env, "log.csv", EXPORT_CSV.read_bytes(), headers=AUTH).status_code == 403
    assert env.store.get_catalog(P, "rfi")["version"] == v0
    assert not [a for a in env.store.list_audit(P) if a["action"] == "fields_imported"]


def test_import_export_too_large_has_its_own_code(clock, monkeypatch):
    """R2: a readable export over the row/cell caps is 413 export_too_large (with the caps),
    not 400 unreadable_file; nothing is learned."""
    from backend import import_acc_export
    env = _import_env(clock)
    v0 = env.store.get_catalog(P, "rfi")["version"]
    monkeypatch.setattr(import_acc_export, "MAX_CELLS", 10)
    r = _upload(env, "log.csv", EXPORT_CSV.read_bytes(), dry="0")
    assert r.status_code == 413
    assert r.json() == {"error": "export_too_large", "code": "export_too_large",
                        "maxRows": import_acc_export.MAX_ROWS, "maxCells": app_mod.IMPORT_MAX_CELLS}
    assert env.store.get_catalog(P, "rfi")["version"] == v0


def test_rfi_attributes_alias_shape_unchanged(env):
    env.store.set_catalog_names(P, "rfi", "import", {IMPACT: "14 - Impact To Ongoing Work"},
                                {IMPACT: {REBAR: "Rebar"}}, "test")
    attrs = env.http.get(f"{BASE}/rfis/attributes", headers=AUTH).json()["attributes"]
    assert all(set(a) <= {"key", "label", "type", "category", "options"} for a in attrs)
    from backend.acc.fields import BUILTIN_RFI_FIELDS
    builtins = {(f["key"], f["name"], f["type"], f["category"]) for f in BUILTIN_RFI_FIELDS}
    assert builtins <= {(a["key"], a["label"], a["type"], a["category"]) for a in attrs}
    by_key = {a["key"]: a for a in attrs}
    assert by_key[IMPACT]["options"] == [{"key": REBAR, "label": "Rebar"}]
    assert "options" not in by_key["status"]  # legacy shape: options on custom fields only


def test_rfi_attributes_db_down_builtins_only(env, monkeypatch):
    def down(*a, **k):
        raise ServiceUnavailable()

    monkeypatch.setattr(env.store, "get_catalog", down)
    r = env.http.get(f"{BASE}/rfis/attributes", headers=AUTH)
    assert r.status_code == 200
    keys = [a["key"] for a in r.json()["attributes"]]
    assert "status" in keys and not any(UUID_RE.fullmatch(k) for k in keys)


def test_app_version_carries_build_commit(tmp_path, monkeypatch):
    """The deploy package stamps backend/BUILD with the commit; /api/health's `version` shows it
    so the deploy workflow can wait for the NEW container, not the old one still serving."""
    from backend.app import _app_version
    monkeypatch.delenv("APP_VERSION", raising=False)
    build = tmp_path / "BUILD"
    no_release = tmp_path / "VERSION"  # absent
    assert _app_version(build, no_release) == "2.0.0-dev"  # no stamp (local runs)
    build.write_text("019e028abcdef0123456789abcdef0123456789a\n")
    assert _app_version(build, no_release) == "2.0.0-dev+019e028abcde"
    build.write_text("not a sha <script>")
    assert _app_version(build, no_release) == "2.0.0-dev"  # junk is ignored, never echoed
    monkeypatch.setenv("APP_VERSION", "2.1.0")
    build.write_text("019e028abcdef")
    assert _app_version(build, no_release) == "2.1.0+019e028abcde"


def test_app_version_reads_release_file(tmp_path, monkeypatch):
    """backend/VERSION carries the release (bumped per PR); APP_VERSION still wins; junk ignored."""
    from backend.version import _app_version
    monkeypatch.delenv("APP_VERSION", raising=False)
    build, release = tmp_path / "BUILD", tmp_path / "VERSION"
    release.write_text("2.1.1\n")
    assert _app_version(build, release) == "2.1.1"
    build.write_text("019e028abcdef")
    assert _app_version(build, release) == "2.1.1+019e028abcde"
    release.write_text("v2.1.1 <b>")
    assert _app_version(build, release) == "2.0.0-dev+019e028abcde"
    release.write_text("2.1.1")
    monkeypatch.setenv("APP_VERSION", "9.9.9")
    assert _app_version(build, release) == "9.9.9+019e028abcde"


def test_release_file_is_a_version():
    """The committed backend/VERSION is a plain X.Y.Z (a typo would silently report 2.0.0-dev)."""
    import re
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "backend" / "VERSION").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", text), text


# ====================================================================== highlight rules (piece 4)

HL = f"{BASE}/highlight-rules"
IMPORTED_BY = "Set up from the previous highlight settings"
RULE_KEYS = {"id", "name", "color", "enabled", "position", "version", "condition", "summary",
             "warnings", "createdBy", "createdAt", "updatedBy", "updatedAt"}


def hl_cond(*words) -> dict:
    return {"v": 1, "kind": "rfi", "root": {"field": "title", "op": "contains",
                                            "values": list(words) or ["x"]}}


def hl_body(name="Impact", color="orange", condition=None, enabled=True) -> dict:
    return {"kind": "rfi", "name": name, "color": color,
            "condition": condition if condition is not None else hl_cond(),
            "enabled": enabled}


def hl_seed(store, name="Seeded", *, pid=P, by="pm@nya.com", condition=None, color="red",
            **kw) -> dict:
    return store.create_highlight_rule(pid, "rfi", name=name, color=color,
                                       condition=condition or hl_cond(), by=by, **kw)


def hl_rules(env, headers=AUTH) -> list[dict]:
    r = env.http.get(HL, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["rules"]


def test_highlight_rules_get_staff_and_unassigned_principal_200(env):
    hl_seed(env.store)
    staff = env.http.get(HL, headers=AUTH)
    assert staff.status_code == 200
    body = staff.json()
    assert body["canEdit"] is True
    assert [p["id"] for p in body["palette"]] == ["red", "orange", "amber", "green", "teal",
                                                 "blue", "purple", "gray"]
    assert body["palette"][0] == {"id": "red", "name": "Red"}
    (rule,) = body["rules"]
    assert set(rule) == RULE_KEYS
    assert rule["name"] == "Seeded" and rule["warnings"] == [] and rule["summary"]
    pr = env.http.get(HL, headers=PRINCIPAL_AUTH)
    assert pr.status_code == 200 and pr.json()["canEdit"] is False
    assert pr.json()["rules"][0]["id"] == rule["id"]
    r = env.http.get(f"{HL}?kind=submittal", headers=AUTH)
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    assert env.http.get(f"{HL}?kind=bogus", headers=AUTH).status_code == 400


def test_highlight_rules_kind_rule(env):
    """Highlight rules per kind (submittals plan, Task 8): an unknown kind 400, a kind the
    project has not switched on 404, an enabled one has its own rules."""
    rfi_rule = hl_seed(env.store)
    assert env.http.get(f"{HL}?kind=bogus", headers=AUTH).status_code == 400
    r = env.http.get(f"{HL}?kind=submittal", headers=AUTH)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")
    rfi_before = env.http.get(HL, headers=AUTH).json()["rules"]
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    cond = {"v": 1, "kind": "submittal",
            "root": {"field": "state", "op": "in", "values": ["open"]}}
    r = env.http.post(HL, headers=AUTH, json={**hl_body(name="Open subs", condition=cond),
                                              "kind": "submittal"})
    assert r.status_code == 201, r.text
    sub_rule = r.json()
    assert sub_rule["warnings"] == [] and sub_rule["summary"]
    listed = env.http.get(f"{HL}?kind=submittal", headers=AUTH).json()["rules"]
    assert [x["id"] for x in listed] == [sub_rule["id"]]
    assert env.http.get(HL, headers=AUTH).json()["rules"] == rfi_before
    # an RFI condition on the submittal route, and the reverse: refused
    r = env.http.post(HL, headers=AUTH, json={**hl_body(name="X"), "kind": "submittal"})
    assert r.status_code == 422
    # a rule is reached only through its own kind
    r = env.http.put(f"{HL}/{rfi_rule['id']}", headers=AUTH,
                     json={"kind": "submittal", "version": 1, "name": "Y"})
    assert r.status_code == 404


def test_highlight_rules_write_unassigned_principal_403(env):
    rule = hl_seed(env.store)
    h = PRINCIPAL_AUTH
    assert env.http.post(HL, headers=h, json=hl_body()).status_code == 403
    assert env.http.put(f"{HL}/order", headers=h,
                        json={"kind": "rfi", "ids": [rule["id"]]}).status_code == 403
    assert env.http.put(f"{HL}/{rule['id']}", headers=h,
                        json={"version": 1, "name": "Y"}).status_code == 403
    assert env.http.delete(f"{HL}/{rule['id']}?version=1", headers=h).status_code == 403
    assert [r["name"] for r in env.store.list_highlight_rules(P, "rfi")] == ["Seeded"]


def test_staff_can_create_update_reorder_delete(env):
    a = env.http.post(HL, headers=AUTH, json=hl_body("A"))
    b = env.http.post(HL, headers=AUTH, json=hl_body("B", "blue"))
    assert a.status_code == 201 and b.status_code == 201, a.text
    a, b = a.json(), b.json()
    assert set(a) == RULE_KEYS and a["createdBy"] == "Ursula"
    u = env.http.put(f"{HL}/{a['id']}", headers=AUTH,
                     json={"version": 1, "name": "A2", "color": "green", "enabled": False})
    assert u.status_code == 200, u.text
    assert (u.json()["name"], u.json()["color"], u.json()["enabled"],
            u.json()["version"]) == ("A2", "green", False, 2)
    o = env.http.put(f"{HL}/order", headers=AUTH, json={"kind": "rfi",
                                                       "ids": [b["id"], a["id"]]})
    assert o.status_code == 200, o.text
    assert [r["id"] for r in o.json()["rules"]] == [b["id"], a["id"]]
    assert set(o.json()["rules"][0]) == RULE_KEYS
    d = env.http.delete(f"{HL}/{a['id']}?version=2", headers=AUTH)
    assert d.status_code == 204
    assert [r["id"] for r in hl_rules(env)] == [b["id"]]


def test_create_returns_201_at_bottom(env):
    first = hl_seed(env.store, "First")
    r = env.http.post(HL, headers=PM_AUTH, json=hl_body("  Second  ", "teal"))
    assert r.status_code == 201
    rule = r.json()
    assert rule["name"] == "Second" and rule["position"] == 1 and rule["version"] == 1
    assert rule["id"].startswith("hr_") and rule["color"] == "teal"
    assert [x["id"] for x in hl_rules(env)] == [first["id"], rule["id"]]


def test_update_stale_409_with_current_rule_and_author_name(env):
    rid = env.http.post(HL, headers=PM_AUTH, json=hl_body("Mine")).json()["id"]
    assert env.http.put(f"{HL}/{rid}", headers=PM_AUTH,
                        json={"version": 1, "name": "Mine v2"}).status_code == 200
    r = env.http.put(f"{HL}/{rid}", headers=AUTH, json={"version": 1, "name": "Theirs"})
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "stale_rule"
    assert body["rule"]["version"] == 2 and body["rule"]["name"] == "Mine v2"
    assert body["rule"]["updatedBy"] == "Pam"
    assert env.store.list_highlight_rules(P, "rfi")[0]["name"] == "Mine v2"


def test_delete_stale_409(env):
    rule = hl_seed(env.store)
    env.store.update_highlight_rule(P, "rfi", rule["id"], expected_version=1,
                                    by="pm@nya.com", name="Renamed")
    r = env.http.delete(f"{HL}/{rule['id']}?version=1", headers=AUTH)
    assert r.status_code == 409
    assert r.json()["error"] == "stale_rule" and r.json()["rule"]["name"] == "Renamed"
    assert len(env.store.list_highlight_rules(P, "rfi")) == 1
    assert env.http.delete(f"{HL}/{rule['id']}", headers=AUTH).status_code == 400


def test_reorder_changed_set_409(env):
    a, b = hl_seed(env.store, "A"), hl_seed(env.store, "B")
    r = env.http.put(f"{HL}/order", headers=AUTH, json={"kind": "rfi", "ids": [b["id"]]})
    assert r.status_code == 409
    assert r.json()["error"] == "rules_changed"
    assert [x["id"] for x in r.json()["rules"]] == [a["id"], b["id"]]
    assert set(r.json()["rules"][0]) == RULE_KEYS
    assert [x["id"] for x in env.store.list_highlight_rules(P, "rfi")] == [a["id"], b["id"]]


def test_reorder_route_not_shadowed_by_id_route(env):
    a, b = hl_seed(env.store, "A"), hl_seed(env.store, "B")
    r = env.http.put(f"{HL}/order", headers=AUTH,
                     json={"kind": "rfi", "ids": [b["id"], a["id"]]})
    assert r.status_code == 200 and "rules" in r.json()
    for bad in ([["x"]], [{"id": a["id"]}], [1, 2], "abc", None, {"a": 1}):
        r = env.http.put(f"{HL}/order", headers=AUTH, json={"kind": "rfi", "ids": bad})
        assert r.status_code == 422 and r.json()["error"] == "invalid_order", (bad, r.text)
    r = env.http.put(f"{HL}/order", headers=AUTH, json={"kind": "submittal", "ids": []})
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    assert env.http.put(f"{HL}/order", headers=AUTH,
                        json={"kind": "bogus", "ids": []}).status_code == 400


def test_invalid_condition_422_messages(env):
    no_leaves = hl_body(condition={"v": 1, "kind": "rfi", "root": {"all": []}})
    r = env.http.post(HL, headers=AUTH, json=no_leaves)
    assert r.status_code == 422
    assert r.json() == {"error": "invalid_rule", "messages": ["Add at least one condition"]}
    r = env.http.post(HL, headers=AUTH, json=hl_body(condition={**hl_cond(), "v": 9}))
    assert r.status_code == 422 and r.json()["error"] == "invalid_rule"
    assert r.json()["messages"] and all(isinstance(m, str) and m for m in r.json()["messages"])
    r = env.http.post(HL, headers=AUTH,
                      json=hl_body(condition={**hl_cond(), "kind": "submittal"}))
    assert r.status_code == 422 and r.json()["messages"]
    for body in (hl_body(name="   "), hl_body(name="x" * 61), hl_body(name="a\x07b"),
                 hl_body(name=5), hl_body(color="pink"), hl_body(color=None)):
        r = env.http.post(HL, headers=AUTH, json=body)
        assert r.status_code == 422 and r.json()["error"] == "invalid_rule", body
        assert r.json()["messages"]
    rule = hl_seed(env.store)
    r = env.http.put(f"{HL}/{rule['id']}", headers=AUTH, json={
        "version": 1, "condition": {"v": 1, "kind": "rfi", "root": {"any": []}}})
    assert r.status_code == 422 and r.json()["messages"] == ["Add at least one condition"]
    assert env.http.post(HL, headers=AUTH, json=[1]).status_code == 400
    assert env.http.post(HL, headers=AUTH,
                         json={**hl_body(), "enabled": "yes"}).status_code == 400
    r = env.http.post(HL, headers=AUTH, json={**hl_body(), "kind": "submittal"})
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    assert env.http.post(HL, headers=AUTH,
                         json={**hl_body(), "kind": "bogus"}).status_code == 400
    assert env.http.put(f"{HL}/{rule['id']}", headers=AUTH,
                        json={"version": 1}).status_code == 400
    assert env.http.put(f"{HL}/{rule['id']}", headers=AUTH,
                        json={"name": "No version"}).status_code == 400
    assert [r["name"] for r in env.store.list_highlight_rules(P, "rfi")] == ["Seeded"]
    assert env.store.list_highlight_rules(P, "rfi")[0]["version"] == 1


def test_duplicate_name_422(env):
    hl_seed(env.store, "Impact")
    r = env.http.post(HL, headers=AUTH, json=hl_body("  impact "))
    assert r.status_code == 422
    assert r.json() == {"error": "invalid_rule",
                        "messages": ['Another rule is already called "impact"']}
    other = hl_seed(env.store, "Other")
    r = env.http.put(f"{HL}/{other['id']}", headers=AUTH, json={"version": 1, "name": "IMPACT"})
    assert r.status_code == 422
    assert r.json()["messages"] == ['Another rule is already called "IMPACT"']


def test_31st_rule_422(env):
    for i in range(30):
        hl_seed(env.store, f"Rule {i}")
    r = env.http.post(HL, headers=AUTH, json=hl_body("One more"))
    assert r.status_code == 422 and r.json() == {"error": "rule_limit", "limit": 30}
    assert len(env.store.list_highlight_rules(P, "rfi")) == 30


def test_other_project_rule_id_404(env):
    other = _second_project(env.store, "other-1")
    theirs = hl_seed(env.store, "Theirs", pid=other)
    for headers in (AUTH, ADMIN_AUTH):
        assert env.http.put(f"{HL}/{theirs['id']}", headers=headers,
                            json={"version": 1, "name": "Mine"}).status_code == 404
        assert env.http.delete(f"{HL}/{theirs['id']}?version=1",
                               headers=headers).status_code == 404
        assert env.http.put(f"{HL}/hr_ffffff", headers=headers,
                            json={"version": 1, "name": "Mine"}).status_code == 404
    assert env.store.list_highlight_rules(other, "rfi")[0]["name"] == "Theirs"


def test_audit_row_per_write(env):
    rid = env.http.post(HL, headers=AUTH, json=hl_body("A")).json()["id"]
    env.http.put(f"{HL}/{rid}", headers=AUTH, json={"version": 1, "name": "A2"})
    env.http.put(f"{HL}/{rid}", headers=AUTH, json={"version": 2, "enabled": False})
    env.http.put(f"{HL}/{rid}", headers=AUTH, json={"version": 3, "enabled": True})
    other = env.http.post(HL, headers=AUTH, json=hl_body("B")).json()["id"]
    env.http.put(f"{HL}/order", headers=AUTH, json={"kind": "rfi", "ids": [other, rid]})
    env.http.delete(f"{HL}/{rid}?version=4", headers=AUTH)
    rows = [a for a in env.store.list_audit(P) if a["action"].startswith("highlight_")]
    assert [a["action"] for a in reversed(rows)] == [
        "highlight_rule_created", "highlight_rule_updated", "highlight_rule_disabled",
        "highlight_rule_enabled", "highlight_rule_created", "highlight_rule_reordered",
        "highlight_rule_deleted"]
    assert {a["by"] for a in rows} == {USER.upn}


def test_noop_put_and_same_order_reorder_not_audited(env):
    a = env.http.post(HL, headers=AUTH, json=hl_body("A")).json()
    b = env.http.post(HL, headers=AUTH, json=hl_body("B")).json()
    n = len(env.store.list_audit(P))
    same = env.http.put(f"{HL}/{a['id']}", headers=AUTH, json={
        "version": 1, "name": "A", "color": a["color"], "condition": a["condition"],
        "enabled": True})
    assert same.status_code == 200 and same.json()["version"] == 1
    order = env.http.put(f"{HL}/order", headers=AUTH,
                         json={"kind": "rfi", "ids": [a["id"], b["id"]]})
    assert order.status_code == 200
    assert [r["id"] for r in order.json()["rules"]] == [a["id"], b["id"]]
    assert len(env.store.list_audit(P)) == n
    assert [r["version"] for r in hl_rules(env)] == [1, 1]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_get_has_no_raw_ids_except_rule_and_condition(env):
    attr = "0f7c2a3e-1b2c-4d5e-8f90-123456789abc"  # a custom attribute nobody named
    env.http.get(BASE, headers=PM_AUTH)  # signs in: the member row gets "Pam"
    hl_seed(env.store, "Unknown field", condition={
        "v": 1, "kind": "rfi", "root": {"field": attr, "op": "in", "values": [attr]}})
    hl_seed(env.store, "Broken", condition={**hl_cond(), "v": 9})
    hl_seed(env.store, "Imported", by="import:flags.json", rule_id="impacting_field")
    hl_seed(env.store, "Outsider made", by="someone@else.com")
    body = env.http.get(HL, headers=AUTH).json()
    by_name = {r["name"]: r for r in body["rules"]}
    assert by_name["Unknown field"]["createdBy"] == "Pam"
    assert by_name["Imported"]["createdBy"] == IMPORTED_BY
    assert by_name["Imported"]["updatedBy"] == IMPORTED_BY
    assert by_name["Outsider made"]["createdBy"] == "someone@else.com"  # not a member: the upn
    assert by_name["Broken"]["warnings"] and by_name["Broken"]["summary"]
    for rule in body["rules"]:
        texts = list(_strings([rule["summary"], rule["warnings"], rule["createdBy"],
                               rule["updatedBy"]]))
        assert all(texts[:1]), rule  # a summary is always there
        if rule["name"] != "Outsider made":
            assert not any("@" in t for t in texts), rule
        assert not any(UUID_RE.search(t) or "import:" in t for t in texts), rule
    assert not any(UUID_RE.search(t) for t in _strings(body["palette"]))


def test_get_reads_every_rfi_only_for_value_list_rules(env, monkeypatch):
    calls = []
    for name in ("list_rfis", "rfi_rows_versioned"):  # either reads every RFI
        real = getattr(env.store, name)
        monkeypatch.setattr(env.store, name,
                            lambda *a, _real=real, **k: calls.append(1) or _real(*a, **k))
    hl_seed(env.store)
    assert hl_rules(env) and calls == []
    r = env.http.post(HL, headers=AUTH, json=hl_body("Two"))
    assert r.status_code == 201 and calls == []


def test_admin_health_shows_a_retired_highlight_source(env):
    """A row still on the retired `legacy` source stays visible to admins (served its rules);
    the shadow counters are gone."""
    force_highlight_source(env.store, P, "legacy")
    other = _second_project(env.store, "other-1")
    body = env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()
    proj = {p["id"]: p for p in body["projects"]}
    assert proj[P]["highlightSource"] == "legacy"
    assert proj[other]["highlightSource"] == "rules"
    assert not any(k.startswith("highlightShadow") for p in proj.values() for k in p)
    public = env.http.get("/api/health").json()
    assert not any(k.startswith("highlight") for k in public)


def test_try_highlight_requires_edit_rules(env):
    body = {"kind": "rfi", "target": "highlight", "condition": hl_cond("x")}
    for headers in (PRINCIPAL_AUTH, OUTSIDER_AUTH):
        assert env.http.post(f"{BASE}/conditions/try", headers=headers,
                             json=body).status_code == 403
    for headers in (AUTH, PM_AUTH, ADMIN_AUTH):
        r = env.http.post(f"{BASE}/conditions/try", headers=headers, json=body)
        assert r.status_code == 200, r.text


def test_highlight_rule_warnings_name_a_deleted_tag_set_or_unknown_field(env):
    from backend import highlights

    hl_seed(env.store, "Tags", condition={"v": 1, "kind": "rfi", "root": {
        "field": "title", "op": "has_tag", "tag": "gone", "match": "any", "values": [4]}})
    hl_seed(env.store, "Lost", condition={"v": 1, "kind": "rfi", "root": {
        "field": "0b7e9d1c-1111-4222-8333-944455556666", "op": "in", "values": ["x"]}})
    tags, lost = hl_rules(env)
    assert any("tag set no longer exists" in w for w in tags["warnings"])
    assert lost["warnings"] == [highlights.FIELD_GONE]


def test_put_and_delete_enforce_kind(env):
    rule = hl_seed(env.store)
    r = env.http.put(f"{HL}/{rule['id']}", headers=AUTH,
                     json={"kind": "submittal", "version": 1, "name": "Y"})
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    r = env.http.put(f"{HL}/{rule['id']}", headers=AUTH,
                     json={"kind": "bogus", "version": 1, "name": "Y"})
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    r = env.http.delete(f"{HL}/{rule['id']}?version=1&kind=submittal", headers=AUTH)
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    r = env.http.delete(f"{HL}/{rule['id']}?version=1&kind=bogus", headers=AUTH)
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    assert hl_rules(env)[0]["name"] == "Seeded"
    ok = env.http.put(f"{HL}/{rule['id']}", headers=AUTH,
                      json={"kind": "rfi", "version": 1, "name": "Y"})
    assert ok.status_code == 200
    assert env.http.delete(f"{HL}/{rule['id']}?version=2&kind=rfi",
                           headers=AUTH).status_code == 204


def test_delete_bad_version_uses_the_api_error_shape(env):
    rule = hl_seed(env.store)
    for bad in ("abc", "1.5", "", "true"):
        r = env.http.delete(f"{HL}/{rule['id']}?version={bad}", headers=AUTH)
        assert r.status_code == 400, bad
        assert r.json()["error"] == "bad_request" and "detail" in r.json(), bad
    assert len(env.store.list_highlight_rules(P, "rfi")) == 1


def test_highlight_rules_get_survives_a_context_failure(env, monkeypatch):
    """The failure the view survives: GET still lists the rules, each unreadable; the raw
    error text only for admins."""
    from backend.highlights import RULE_UNREADABLE
    from backend.views import ViewService

    hl_seed(env.store, "A")
    hl_seed(env.store, "B")

    def boom(*a, **k):
        raise RuntimeError("catalog read failed")
    monkeypatch.setattr(ViewService, "rules_context", boom)
    staff = hl_rules(env)
    assert [r["name"] for r in staff] == ["A", "B"]
    assert all(r["warnings"] == [RULE_UNREADABLE] and r["summary"] == RULE_UNREADABLE
               for r in staff)
    admin = hl_rules(env, ADMIN_AUTH)
    assert all(RULE_UNREADABLE in r["warnings"][0] and "catalog read failed" in r["warnings"][0]
               for r in admin)
    assert not any("catalog read failed" in w for r in staff for w in r["warnings"])


def test_delete_huge_version_is_the_api_400(env):
    rule = hl_seed(env.store)
    r = env.http.delete(f"{HL}/{rule['id']}?version={'9' * 400}", headers=AUTH)
    assert r.status_code == 400 and r.json()["error"] == "bad_request"
    assert len(env.store.list_highlight_rules(P, "rfi")) == 1


def test_scheduled_incrementals_only_in_pacific_working_hours():
    from datetime import datetime, timezone

    from tests.fakes import FakeClock
    # 2026-12-03 is PST (UTC-8): 14:00 UTC = 06:00 PT, 04:00 UTC = 20:00 PT the day before
    clock = FakeClock(datetime(2026, 12, 3, 13, 59, tzinfo=timezone.utc))  # 05:59 PT
    rts = _runtimes("A")
    sch, store = _multi(clock, rts, incremental_hours=(6, 20))
    store.finish_sync("A", "full", "ok", {}, [], None, None)  # no full sync due
    assert sch.tick() == {"A": "off_hours"}
    assert rts["A"].sync.started == []
    clock.set(datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc))  # 06:00 PT
    assert sch.tick() == {"A": "started"}
    assert rts["A"].sync.started == ["incremental"]
    rts["A"].sync.finish()
    rts["A"].sync.started.clear()
    clock.set(datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc))  # 20:00 PT
    assert sch.tick() == {"A": "off_hours"}
    # summer time (PDT, UTC-7): 13:00 UTC = 06:00 PT
    clock.set(datetime(2026, 7, 1, 13, 0, tzinfo=timezone.utc))
    store.finish_sync("A", "full", "ok", {}, [], None, None)
    assert sch.incremental_due() is True


def test_full_sync_still_runs_at_night_when_incrementals_are_off():
    from datetime import datetime, timezone

    from tests.fakes import FakeClock
    clock = FakeClock(datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc))  # 02:00 PT
    rts = _runtimes("A")
    sch, _store = _multi(clock, rts, incremental_hours=(6, 20))
    assert sch.tick() == {"A": "started"}  # never had a full sync: due
    assert rts["A"].sync.started == ["full"]


def test_app_scheduler_defaults_to_working_hours():
    assert app_mod.DEFAULT_INCREMENTAL_SYNC_HOURS == (6, 20)
    sch = Scheduler(lambda: [], InMemoryStore(), every=600, full_every=86400)
    assert sch.incremental_hours == (6, 20)


# ====================================================================== round trips

class CountingStore(InMemoryStore):
    """Counts reads of the project row."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.project_reads = 0

    def get_project(self, project_id):
        self.project_reads += 1
        return super().get_project(project_id)


def test_project_row_read_once_per_project_request(clock):
    env = make(clock, store=CountingStore(now=clock))
    rfi = fx.make_rfi()
    env.store.upsert_detail_rows(P, [rfi])
    env.http.get(f"{BASE}/rfis/{rfi['id']}", headers=AUTH)  # runtime built (first get)

    def reads(method, path, body=None):
        env.store.project_reads = 0
        r = env.http.request(method, path, headers=AUTH, json=body)
        assert r.status_code < 500, r.text
        return env.store.project_reads

    # project_access reads the row once and hands it to the registry and the route
    assert reads("GET", f"{BASE}/rfis/{rfi['id']}") == 1
    assert reads("GET", f"{BASE}/views") == 1
    assert reads("POST", f"{BASE}/views/INC%203/seen",
                 {"cutoff": "2026-11-25T12:00:00+00:00"}) == 1
    # the view build reads it again after the view generation (cache ordering), by design
    assert reads("GET", f"{BASE}/views/INC%203") == 2


def test_registry_rebuilds_from_a_passed_changed_row(env):
    reg = env.app.state.registry
    rt = reg.get(P)
    row = env.store.get_project(P)
    assert reg.get(P, project=row) is rt  # unchanged row: same runtime
    changed = {**row, "updated_at": "later"}
    assert reg.get(P, project=changed) is not rt  # a changed row still rebuilds


class ReadSpy(InMemoryStore):
    """Records every public store call (name, args) while `calls` is a list."""

    calls = None

    def __getattribute__(self, name):
        attr = super().__getattribute__(name)
        calls = super().__getattribute__("calls")
        if calls is None or name.startswith("_") or name == "now" or not callable(attr):
            return attr

        def spy(*a, **kw):
            calls.append(repr((name, a, sorted(kw.items()))))
            return attr(*a, **kw)
        return spy


@pytest.mark.parametrize("mode", ["legacy", "conditions"])
def test_rfi_detail_reads_each_thing_once(clock, mode):
    """Also for a row still on the retired `legacy` mode (served as conditions)."""
    from tests.fakes import force_conditions_mode
    env = make(clock, store=ReadSpy(now=clock))
    force_conditions_mode(env.store, P, mode)
    rfi = fx.make_rfi()
    env.store.upsert_detail_rows(P, [rfi])
    path = f"{BASE}/rfis/{rfi['id']}"
    first = env.http.get(path, headers=AUTH).json()
    env.store.calls = []
    r = env.http.get(path, headers=AUTH)
    calls, env.store.calls = env.store.calls, None
    assert r.status_code == 200 and r.json() == first
    names = [c.split("'")[1] for c in calls]
    assert len(calls) == len(set(calls)), names  # no read repeated with the same arguments
    assert names.count("get_project") == 1 and names.count("get_people") == 1


def test_admin_metrics_requires_admin_and_reports_counters(env, clock):
    full_sync(env, clock)
    for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
        assert env.http.get("/api/admin/metrics", headers=headers).status_code == 403
    env.http.get(f"{BASE}/views", headers=AUTH)
    r = env.http.get("/api/admin/metrics", headers=ADMIN_AUTH)
    assert r.status_code == 200 and r.headers["x-request-id"]
    body = r.json()
    routes = {x["route"] for x in body["process"]["routes"]}
    assert "/api/projects/{pid}/views" in routes
    assert not any(P in x for x in routes)  # templates, never ids
    assert set(body) >= {"version", "process", "acc", "pools", "threads"}
    assert body["threads"]["limit"] >= 1


def test_admin_metrics_includes_percentiles_views_and_client(env, clock):
    from backend import obs
    obs.reset()
    full_sync(env, clock)
    env.http.get(f"{BASE}/views", headers=AUTH)
    env.http.get(f"{BASE}/views/INC%203", headers=AUTH)
    body = env.http.get("/api/admin/metrics", headers=ADMIN_AUTH).json()["process"]
    (views,) = [x for x in body["routes"] if x["route"] == "/api/projects/{pid}/views"]
    assert {"p50_ms", "p95_ms", "p99_ms"} <= set(views) and views["hour"]["n"] >= 1
    assert [p["project"] for p in body["projects"]] == [P]
    assert isinstance(body["views"], dict)
    assert set(body["client"]) >= {"errors", "dropped", "view_load"}


def test_cors_exposes_server_timing_and_request_id(env):
    r = env.http.get("/api/health", headers={"Origin": FRONT})
    exposed = {h.strip().lower() for h in r.headers["access-control-expose-headers"].split(",")}
    assert {"server-timing", "x-request-id"} <= exposed


def test_sync_done_line_has_durations_and_acc_calls(env, clock, caplog):
    import json as _json
    import logging as _logging
    full_sync(env, clock)
    clock.advance(minutes=5)
    with caplog.at_level(_logging.INFO, logger="backend.runtime"):
        env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    lines = [r.data for r in caplog.records if r.getMessage() == "sync done"]
    assert lines
    rec = _json.loads(_json.dumps(lines[-1]))
    assert rec["project"] == P and rec["mode"] == "incremental"
    assert rec["status"] in ("ok", "warning") and "total" in rec["durations_ms"]
    assert isinstance(rec["acc"], dict) and rec["acc_calls"] == sum(rec["acc"].values())


class StatsClient(FakeClient):
    """Each search counts as an ACC call, as the real client's http layer records it."""

    def search_rfis(self, body):
        from backend.acc import stats as _stats
        _stats.record_call(self.project_id, "POST", "https://x/construction/rfis/v3/search", 200)
        return super().search_rfis(body)


def test_coordinator_sets_trigger_and_acc_calls_on_run(clock):
    env = make(clock, client_cls=StatsClient)
    full_sync(env, clock)
    clock.advance(minutes=5)
    assert env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()["done"] is True
    res = env.coord.last_job.result
    run = env.store.get_sync_run(res["runId"])
    assert (run["trigger"], run["kind"]) == ("on_open", "incremental")
    assert run["acc_calls"] >= 1 and run["acc_calls"] == sum(run["acc"].values())
    job = env.coord.start("incremental")  # a Sync now / direct start
    assert job.done.wait(5)
    assert env.store.get_sync_run(job.result["runId"])["trigger"] == "manual"
    job = env.coord.start_soon("incremental")  # reconnect default
    assert job.done.wait(5)
    assert env.store.get_sync_run(job.result["runId"])["trigger"] == "reconnect"


def test_sync_thread_log_lines_carry_run_id(env, clock, caplog):
    import logging as _logging
    full_sync(env, clock)
    clock.advance(minutes=5)
    with caplog.at_level(_logging.INFO):
        env.http.post(f"{BASE}/views/refresh", headers=AUTH)
    run_id = env.coord.last_job.result["runId"]
    assert isinstance(run_id, int)
    (done,) = [r for r in caplog.records if r.getMessage() == "sync done"]
    assert done.run == run_id and done.data["run_id"] == run_id
    sync_lines = [r for r in caplog.records
                  if r.name in ("backend.sync", "backend.runtime") and r.threadName != "MainThread"
                  and r.threadName.startswith("sync-")]
    assert sync_lines and all(r.run == run_id for r in sync_lines)


def test_full_sync_prunes_old_runs_once(env, clock, monkeypatch):
    old = env.store.begin_sync_run(P, "incremental", "scheduled", None)
    env.store.finish_sync_run(old, "ok", 0, {}, [], None, {})
    clock.advance(days=91)
    calls = []
    real = env.store.prune_sync_runs
    monkeypatch.setattr(env.store, "prune_sync_runs",
                        lambda *a: calls.append(a) or real(*a))
    job = env.coord.start("full")
    assert job.done.wait(5) and job.result["status"] in ("ok", "warning")
    assert calls == [(P, clock())] and env.store.get_sync_run(old) is None
    job = env.coord.start("incremental")
    assert job.done.wait(5)
    assert len(calls) == 1  # incremental runs never prune


def test_scheduler_passes_scheduled_trigger(env, clock):
    full_sync(env, clock)
    sch = _app_scheduler(env, clock)
    res = _tick_and_join(sch, env.coord)
    assert env.store.get_sync_run(res["runId"])["trigger"] == "scheduled"
    rts = _runtimes("A")
    sch2, _ = _multi(clock, rts)
    sch2.tick()
    assert rts["A"].sync.triggers == ["scheduled"]


def test_acc_error_on_a_route_is_logged_without_body(env, caplog):
    import logging as _logging
    rfi = fx.make_rfi(virtualFolderUrn="urn:f")
    env.store.upsert_detail_rows(P, [rfi])
    env.acc.download_error = AccError(503, "SECRET-BODY")
    with caplog.at_level(_logging.WARNING, logger="backend.app"):
        r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 502
    assert "SECRET-BODY" not in caplog.text
    assert "/attachments/zip -> 502: AccError (ACC 503)" in caplog.text


def _view_like_payload(rows: int = 300) -> dict:
    """A view-shaped body: rows of strings, None, floats, ints, unicode, nested lists and
    datetimes (aware, naive, with and without microseconds), plus int keys."""
    from datetime import date, datetime, timezone
    at = datetime(2026, 11, 30, 17, 4, 5, 123456, tzinfo=timezone.utc)
    out = []
    for i in range(rows):
        out.append({
            "id": f"rfi-{i}", "customIdentifier": f"{i:05d}", "title": f"INC 3 – façade 東 {i} ✓",
            "question": "line one\nline two \u2028 \"quoted\" back\\slash\t", "answer": None,
            "score": i / 7, "tiny": 1e-05, "big": 1.5e20, "neg": -0.0, "n": i, "ok": i % 2 == 0,
            "assignedTo": [{"id": "u1", "name": "Ana Núñez"}, {"id": "u2", "name": None}],
            "updatedAt": at, "naive": datetime(2026, 1, 2, 3, 4, 5), "day": date(2026, 2, 3),
            "custom": {"ca1": ["INC 3", "INC 4"], "ca2": 12.5}})
    return {"rows": out, "counts": {1: 3, 2: 0, "all": rows}, "sync": {"lastError": None},
            "generatedAt": at.replace(microsecond=0), "emoji": "🏗️"}


def test_json_response_orjson_parses_as_the_encoder_path():
    """L1: json_response renders with orjson; the parsed JSON equals the previous path's
    (`JSONResponse(jsonable_encoder(body))`), headers and status kept."""
    import json as _json

    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    body = _view_like_payload()
    got = app_mod.json_response(body, 201, {"X-A": "1"})
    want = JSONResponse(jsonable_encoder(body), status_code=201, headers={"X-A": "1"})
    assert isinstance(got, app_mod._OrjsonResponse)
    assert _json.loads(got.body) == _json.loads(want.body)
    assert (got.status_code, got.headers["x-a"], got.media_type) == (201, "1", want.media_type)
    assert int(got.headers["content-length"]) == len(got.body)


def test_json_response_falls_back_on_values_orjson_refuses():
    """A set, a pydantic model or an int past 64 bits: the encoder path, same JSON as before."""
    import json as _json

    from fastapi.encoders import jsonable_encoder
    body = {"s": {1}, "m": app_mod.MemberBody(email="a@b.c"), "huge": 2 ** 70, "t": (1, "x")}
    got = app_mod.json_response(body)
    assert not isinstance(got, app_mod._OrjsonResponse)
    assert _json.loads(got.body) == jsonable_encoder(body)


def test_lookups_views_list_and_detail_render_through_json_response(env, monkeypatch):
    """L8: the big read routes skip FastAPI's encoder walk (orjson via json_response)."""
    from backend import app_conditions
    seen = []
    real = app_mod.json_response

    def spy(body, *a, **kw):
        out = real(body, *a, **kw)
        seen.append(type(out))
        return out
    monkeypatch.setattr(app_mod, "json_response", spy)
    monkeypatch.setattr(app_conditions, "json_response", spy)
    rfi = fx.make_rfi()
    env.store.upsert_detail_rows(P, [rfi])
    for path in (f"{BASE}/lookups", f"{BASE}/views", f"{BASE}/rfis/{rfi['id']}"):
        seen.clear()
        r = env.http.get(path, headers=AUTH)
        assert r.status_code == 200, path
        assert seen == [app_mod._OrjsonResponse], path


def test_downloads_busy_when_slots_full_or_acc_paused(env, monkeypatch):
    """R3 / C2: a download over the process-wide slots, or during a long ACC 429 pause, is
    refused at once with 503 busy + Retry-After (never queued, nothing read from ACC)."""
    from backend import attachments
    from backend.acc.client import RATE_PAUSE
    rfi = _files_env(env)
    zip_path = f"{BASE}/rfis/{rfi['id']}/attachments/zip"
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][0]["ref"]
    file_req = (f"{BASE}/rfis/{rfi['id']}/attachments/file", {"ref": ref})
    taken = [attachments._SLOTS.acquire(blocking=False) for _ in range(attachments.DOWNLOAD_SLOTS)]
    assert all(taken)
    try:
        calls = len(env.acc.calls)
        for r in (env.http.post(zip_path, headers=AUTH),
                  env.http.post(file_req[0], headers=AUTH, json=file_req[1])):
            assert r.status_code == 503
            assert r.json() == {"error": "busy", "retryAfter": attachments.BUSY_RETRY_SECONDS}
            assert r.headers["retry-after"] == str(attachments.BUSY_RETRY_SECONDS)
        assert len(env.acc.calls) == calls
    finally:
        for _ in taken:
            attachments._SLOTS.release()
    RATE_PAUSE.reset()
    try:
        RATE_PAUSE.extend(time.monotonic() + 30)
        r = env.http.post(zip_path, headers=AUTH)
        assert r.status_code == 503 and r.json()["error"] == "busy"
        assert 28 <= r.json()["retryAfter"] <= 30
        assert 28 <= int(r.headers["retry-after"]) <= 30
    finally:
        RATE_PAUSE.reset()
    assert env.http.post(zip_path, headers=AUTH).status_code == 200
    assert env.http.post(file_req[0], headers=AUTH, json=file_req[1]).status_code == 200


@pytest.mark.parametrize("headers", [AUTH, PM_AUTH, PRINCIPAL_AUTH])
def test_sync_now_debounced_without_connect(clock, headers):
    """R6: a caller without `connect` cannot start incremental syncs back to back: within the
    refresh debounce of the last start nothing new runs ({"recent": true}); after it one
    does. An Admin (connect) still starts one at once."""
    env = make(clock)
    full_sync(env, clock)  # else the first incremental falls back to a full one
    r = env.http.post(f"{BASE}/sync", headers=headers)
    assert r.json() == {"started": True}
    first = env.coord.last_job
    assert first.done.wait(5)
    clock.advance(seconds=app_mod.REFRESH_DEBOUNCE_SECONDS - 5)
    assert env.http.post(f"{BASE}/sync", headers=headers).json() == {"started": False,
                                                                     "recent": True}
    assert env.coord.last_job is first  # nothing launched
    assert env.http.post(f"{BASE}/sync", headers=ADMIN_AUTH).json() == {"started": True}
    assert env.coord.last_job.done.wait(5)
    clock.advance(seconds=app_mod.REFRESH_DEBOUNCE_SECONDS + 1)
    assert env.http.post(f"{BASE}/sync", headers=headers).json() == {"started": True}
    assert env.coord.last_job.done.wait(5)


def test_auth_keys_outage_is_auth_unavailable_not_db(env, caplog):
    """R5: Entra's keys unreachable -> 503 auth_unavailable (Retry-After), logged as such,
    never "db_unavailable" or "database"."""
    from backend.errors import AuthUnavailable

    class Down:
        def validate(self, raw):
            raise AuthUnavailable()
    env.app.state.validator = Down()
    with caplog.at_level("WARNING", logger="backend.app"):
        r = env.http.get(f"{BASE}/lookups", headers=AUTH)
    assert r.status_code == 503 and r.json() == {"error": "auth_unavailable"}
    assert r.headers["retry-after"] == "30"
    text = caplog.text.lower()
    assert "sign-in keys unavailable" in text and "database" not in text


def test_attachment_downloads_are_audited(env):
    """P4: each zip / single-file download is audited server-side: RFI id, kind, file count
    and shown names; no URL, folder urn or version id."""
    rfi = _files_env(env)
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip",
                         headers=PRINCIPAL_AUTH).status_code == 200
    entry = env.store.list_audit(P, 1)[0]
    assert (entry["action"], entry["by"]) == ("attachments_downloaded", PRINCIPAL.upn)
    assert entry["detail"] == {"rfiId": rfi["id"], "kind": "zip", "files": 3,
                               "names": ["Sheet.pdf", "Photo.jpg", "Sheet.pdf"], "failed": 0}
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][1]["ref"]
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                         json={"ref": ref}).status_code == 200
    entry = env.store.list_audit(P, 1)[0]
    assert (entry["action"], entry["by"]) == ("attachments_downloaded", USER.upn)
    assert entry["detail"] == {"rfiId": rfi["id"], "kind": "file", "files": 1,
                               "names": ["Photo.jpg"]}
    assert "urn:" not in str(env.store.list_audit(P)) and "http" not in str(env.store.list_audit(P))


def test_export_audit_route(env):
    """P4: the browser reports a client-side export; audited `rfis_exported`; `export` only."""
    body = {"kind": "excel", "view": "INC 3", "group": "with_nya", "rows": 42}
    r = env.http.post(f"{BASE}/audit/export", headers=AUTH, json=body)
    assert r.status_code == 200 and r.json() == {"ok": True}
    entry = env.store.list_audit(P, 1)[0]
    assert (entry["action"], entry["by"], entry["detail"]) == ("rfis_exported", USER.upn, body)
    r = env.http.post(f"{BASE}/audit/export", headers=AUTH,
                      json={"kind": "inc3_log", "view": "INC 3", "rows": 7})
    assert r.status_code == 200
    assert env.store.list_audit(P, 1)[0]["detail"] == {"kind": "inc3_log", "view": "INC 3",
                                                       "group": None, "rows": 7}
    for bad in ({"kind": "pdf", "view": "x", "rows": 1}, {"kind": "excel", "rows": -1},
                {"kind": "excel", "view": "v" * 201, "rows": 1}):
        assert env.http.post(f"{BASE}/audit/export", headers=AUTH, json=bad).status_code == 422
    assert env.http.post(f"{BASE}/audit/export", headers=OUTSIDER_AUTH,
                         json=body).status_code in (403, 404)


def test_download_slot_is_held_until_the_body_is_sent(env, monkeypatch):
    """The 2-slot download permit covers the streamed body, not just the build: it is still
    held when the response starts sending, and given back once it is over."""
    from backend import attachments
    rfi = _files_env(env)
    held_while_sending = []
    real = app_mod._file_response

    def spy(*args, **kwargs):
        resp = real(*args, **kwargs)
        base = type(resp)

        class Spy(base):
            async def __call__(self, scope, receive, send):
                held_while_sending.append(attachments._SLOTS._value)
                await base.__call__(self, scope, receive, send)
        resp.__class__ = Spy
        return resp

    monkeypatch.setattr(app_mod, "_file_response", spy)
    ref = env.http.get(f"{BASE}/rfis/{rfi['id']}/attachments", headers=AUTH).json()["files"][0]["ref"]
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip",
                         headers=AUTH).status_code == 200
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/file", headers=AUTH,
                         json={"ref": ref}).status_code == 200
    free = attachments.DOWNLOAD_SLOTS - 1
    assert held_while_sending == [free, free]
    assert attachments._SLOTS._value == attachments.DOWNLOAD_SLOTS  # given back after


def test_download_slot_released_on_client_disconnect_and_on_failure(env, monkeypatch):
    import asyncio
    import io

    from backend import attachments
    released = []
    fileobj = io.BytesIO(b"x" * 10)
    resp = app_mod._file_response(fileobj, "application/zip", "a.zip",
                                  lambda: released.append(1))
    assert released == []

    async def gone(message):
        raise OSError("client went away")

    async def receive():
        return {"type": "http.disconnect"}

    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    with pytest.raises(Exception):
        asyncio.run(resp(scope, receive, gone))
    assert released == [1] and fileobj.closed  # background task skipped, slot still freed

    rfi = _files_env(env)

    def boom(*a, **k):
        raise RuntimeError("zip failed")
    monkeypatch.setattr(attachments, "build_zip", boom)
    with pytest.raises(RuntimeError):
        env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert attachments._SLOTS._value == attachments.DOWNLOAD_SLOTS


def test_zip_audit_lists_only_the_files_included(env, monkeypatch):
    """A zip with a file ACC failed to send is still delivered (with "missing files.txt");
    its audit row names only the files actually in it and counts the one left out."""
    from backend.errors import AccError
    rfi = _files_env(env)
    real = env.acc.iter_version

    def flaky(version_id, **kw):
        if version_id == "v1":
            raise AccError(503, "down")
        return real(version_id, **kw)
    monkeypatch.setattr(env.acc, "iter_version", flaky)
    r = env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip", headers=AUTH)
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert "05887/missing files.txt" in zf.namelist()
    entry = env.store.list_audit(P, 1)[0]
    assert entry["detail"] == {"rfiId": rfi["id"], "kind": "zip", "files": 2,
                               "names": ["Sheet.pdf", "Sheet.pdf"], "failed": 1}


def test_zip_deadline_counts_the_folder_listing(env, monkeypatch):
    """The zip's time limit starts before the folder listing (an ACC call that can sit out a
    429 pause), so a slow listing leaves less time for the files, not more."""
    from backend import attachments
    rfi = _files_env(env)
    listed_at = []
    real_list, real_zip = env.acc.folder_files, attachments.build_zip

    def slow_listing(urn, **kw):
        listed_at.append(time.monotonic())
        time.sleep(0.05)
        return real_list(urn, **kw)
    seen = {}

    def spy(*args, **kwargs):
        seen["deadline"] = kwargs.get("deadline")
        seen["at"] = time.monotonic()
        return real_zip(*args, **kwargs)
    monkeypatch.setattr(env.acc, "folder_files", slow_listing)
    monkeypatch.setattr(attachments, "build_zip", spy)
    assert env.http.post(f"{BASE}/rfis/{rfi['id']}/attachments/zip",
                         headers=AUTH).status_code == 200
    assert seen["deadline"] is not None
    assert seen["deadline"] <= listed_at[0] + attachments.DEADLINE_SECONDS
    assert seen["deadline"] < seen["at"] + attachments.DEADLINE_SECONDS
