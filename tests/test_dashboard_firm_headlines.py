"""Firm response numbers (admin portal Task 4b): `admin_portal` firm helpers,
`dashboard.FIRM_HEADLINES` / `FIRM_BUILDER` and `GET /api/admin/responses`."""
from __future__ import annotations

import json
import threading

import pytest

from backend import admin_portal as ap
from backend import app_admin
from backend import views as views_mod
from backend.dashboard import (FIRM_BUILDER, FIRM_HEADLINES, WARN_EARLIER_ACCOUNT,
                               DashboardService)
from backend.views import (WARN_DISCONNECTED, WARN_GROUPS_BROKEN, WARN_GROUPS_UPDATING,
                           WARN_SCOPE_BROKEN)
from tests.test_app import (ADMIN_AUTH, AUTH, OUTSIDER_AUTH, PM_AUTH, PRINCIPAL_AUTH, P,
                            make)
from tests.test_views_conditions import migrate

URL = "/api/admin/responses"
KEYS = ("awaitingNya", "answeredWaitingOnOthers", "withNyaNow", "overdue", "dueToday",
        "oldestAgeDays", "onTime", "medianDays", "responses", "received")


@pytest.fixture(autouse=True)
def _fresh_pms():
    app_admin.PM_NAMES.clear()
    yield
    app_admin.PM_NAMES.clear()


@pytest.fixture
def env(clock):
    e = make(clock, views=False)
    migrate(e.store)
    return e


def _summary(**over) -> dict:
    s = {"now": {"awaitingNya": 3, "answeredWaitingOnOthers": {"count": 2, "numbers": ["1", "2"],
                                                               "more": 0},
                 "withNyaNow": 5, "overdue": 1, "dueToday": 0, "oldestAgeDays": 9},
         "window": {"received": 40, "onTime": {"onTime": 4, "late": 1, "noDueDate": 2,
                                               "rate": 0.8}, "answeredRate": 0.5},
         "responseTime": {"medianDays": 2, "responses": 5},
         "byInitials": {"rows": []}, "warnings": [], "generatedAt": "x", "today": "y"}
    s.update(over)
    return s


# ---------------------------------------------------------------- pure helpers

def test_firm_headline_keys():
    h = ap.firm_headline(_summary())
    assert set(KEYS) <= set(h) and h["answeredWaitingOnOthers"] == 2
    assert "answeredRate" not in h and "byInitials" not in h and len(json.dumps(h)) < 1024


def test_firm_headline_drops_admin_only_warnings():
    h = ap.firm_headline(_summary(warnings=[WARN_SCOPE_BROKEN, WARN_GROUPS_BROKEN,
                                            WARN_GROUPS_UPDATING, "something new",
                                            WARN_DISCONNECTED, WARN_EARLIER_ACCOUNT]))
    assert h["warnings"] == [WARN_GROUPS_UPDATING, WARN_DISCONNECTED, WARN_EARLIER_ACCOUNT]


def test_firm_headline_eligible_disconnected_kept():
    p = {"status": "active", "connector_settings": {"project_id": "b.1"}}
    assert ap.firm_headline_eligible(p, {"user_id": "U", "connected": False}) is None
    assert ap.firm_headline_eligible(dict(p, status="archived"), {"user_id": "U"}) == "archived"
    assert ap.firm_headline_eligible({"status": "active"}, {"user_id": "U"}) \
        == "no_platform_project"
    assert ap.firm_headline_eligible(p, None) == "never_connected"
    assert ap.firm_headline_eligible(p, {"user_id": None}) == "never_connected"


def test_firm_response_row_states():
    p = {"id": "p1", "name": "One"}
    assert ap.firm_response_row(p, None, not_available="archived")["notAvailable"] == "archived"
    assert ap.firm_response_row(p, None, error="unavailable")["error"] == "unavailable"
    assert ap.firm_response_row(p, None)["pending"] is True
    h = ap.firm_headline(_summary(window={"received": 0, "onTime": None}))
    row = ap.firm_response_row(p, h, fresh=False)
    assert row["updating"] is True and row["onTime"] is None and row["asOf"] == "x"


def test_sort_firm_responses_overdue_then_awaiting():
    rows = [{"project": {"name": "a"}, "overdue": 0, "awaitingNya": 5, "oldestAgeDays": 1},
            {"project": {"name": "b"}, "overdue": 2, "awaitingNya": 1, "oldestAgeDays": None},
            {"project": {"name": "c"}, "pending": True},
            {"project": {"name": "d"}, "overdue": 0, "awaitingNya": 5, "oldestAgeDays": 7}]
    assert [r["project"]["name"] for r in ap.sort_firm_responses(rows)] == ["b", "d", "a", "c"]


# ---------------------------------------------------------------- route + builder

def _row(body, pid=P):
    return next(r for r in body["projects"] if r["project"]["id"] == pid)


def test_responses_admin_and_principal_ok_others_403(env):
    for h in (ADMIN_AUTH, PRINCIPAL_AUTH):
        assert env.http.get(URL, headers=h).status_code == 200
    for h in (AUTH, PM_AUTH, OUTSIDER_AUTH):
        assert env.http.get(URL, headers=h).status_code == 403


def test_responses_missing_rows_pending_then_built(env):
    body = env.http.get(URL, headers=PRINCIPAL_AUTH).json()
    assert body["weeks"] == 26 and _row(body).get("pending") is True
    assert FIRM_BUILDER.wait(10)
    body = env.http.get(URL, headers=PRINCIPAL_AUTH).json()
    row = _row(body)
    assert row["updating"] is False and "pending" not in row
    dash = env.http.get(f"/api/projects/{P}/dashboard", headers=PRINCIPAL_AUTH).json()
    for k in ("awaitingNya", "withNyaNow", "overdue", "dueToday", "oldestAgeDays"):
        assert row[k] == dash["now"][k], k
    assert row["answeredWaitingOnOthers"] == dash["now"]["answeredWaitingOnOthers"]["count"]
    assert row["onTime"] == dash["window"]["onTime"]
    assert row["medianDays"] == dash["responseTime"]["medianDays"]


def test_responses_second_click_no_builder_request(env, monkeypatch):
    env.http.get(URL, headers=ADMIN_AUTH)
    assert FIRM_BUILDER.wait(10)
    asked = []
    monkeypatch.setattr(FIRM_BUILDER, "request", lambda reg, pids: asked.append(pids))
    calls = []
    real = env.store.view_rows
    monkeypatch.setattr(env.store, "view_rows", lambda *a, **k: calls.append(1) or real(*a, **k))
    env.http.get(URL, headers=ADMIN_AUTH)
    assert asked == [] and calls == []


def test_responses_stale_row_shown_updating(env, monkeypatch):
    env.http.get(URL, headers=ADMIN_AUTH)
    assert FIRM_BUILDER.wait(10)
    got = FIRM_HEADLINES.get(env.store, P)
    with FIRM_HEADLINES._mu:
        FIRM_HEADLINES._items[(id(env.store), P)] = dict(got, gen="older")
    asked = []
    monkeypatch.setattr(FIRM_BUILDER, "request", lambda reg, pids: asked.append(list(pids)))
    row = _row(env.http.get(URL, headers=ADMIN_AUTH).json())
    assert row["updating"] is True and row["asOf"] and asked == [[P]]


def test_responses_one_project_failure_is_loud(env, monkeypatch):
    def boom(self, *a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(DashboardService, "summary", boom)
    env.http.get(URL, headers=ADMIN_AUTH)
    assert FIRM_BUILDER.wait(10)
    r = env.http.get(URL, headers=ADMIN_AUTH)
    assert r.status_code == 200 and _row(r.json())["error"] == "unavailable"
    assert "secret" not in r.text


def test_responses_archived_or_never_connected_not_available(env):
    env.store.create_project("p-new", "New one", "acc", "a@nya.com")
    body = env.http.get(URL, headers=ADMIN_AUTH).json()
    assert _row(body, "p-new")["notAvailable"] in ("no_platform_project", "never_connected")
    assert "p-new" not in FIRM_BUILDER.queued()


def test_project_dashboard_fills_firm_headline(env):
    base = f"/api/projects/{P}/dashboard"
    env.http.get(base, headers=ADMIN_AUTH)
    assert FIRM_HEADLINES.get(env.store, P) is None  # an admin's call never fills it
    env.http.get(base, headers=PM_AUTH, params={"weeks": 52})
    env.http.get(base, headers=PM_AUTH, params={"view": "inc-3"})
    assert FIRM_HEADLINES.get(env.store, P) is None
    env.http.get(base, headers=AUTH)
    assert FIRM_HEADLINES.get(env.store, P)["headline"] is not None


def test_firm_builder_bypasses_view_caches(env):
    env.http.get(URL, headers=ADMIN_AUTH)
    assert FIRM_BUILDER.wait(10)
    from backend.dashboard import DASHBOARD_FACTS, DASHBOARD_MEMOS

    assert len(DASHBOARD_FACTS._items) == 0 and len(DASHBOARD_MEMOS._items) == 0
    assert len(views_mod.GROUP_CACHE._items) == 0


def test_firm_builder_single_flight(env, monkeypatch):
    gate = threading.Event()
    seen = []
    real = DashboardService.summary

    def slow(self, *a, **k):
        seen.append(1)
        gate.wait(5)
        return real(self, *a, **k)

    monkeypatch.setattr(DashboardService, "summary", slow)
    env.http.get(URL, headers=ADMIN_AUTH)
    env.http.get(URL, headers=ADMIN_AUTH)
    assert env.http.get(URL, headers=ADMIN_AUTH).json()["building"] is True
    gate.set()
    assert FIRM_BUILDER.wait(10) and len(seen) == 1


def test_firm_builder_daily_once_per_pt_day(env, clock):
    reg = env.app.state.registry
    today = clock().date()
    assert FIRM_BUILDER.daily(reg, P, today) is True
    assert FIRM_BUILDER.daily(reg, P, today) is False
    assert FIRM_BUILDER.wait(10)
    assert FIRM_BUILDER.daily(reg, P, "next day") is True


def test_firm_builder_uses_dashboard_fallback_when_runtime_has_none(env):
    from backend.projects import ProjectRuntime

    views = views_mod.ViewService(env.store, P)

    class Reg:
        store = env.store

        def get(self, pid):
            return ProjectRuntime({"id": pid}, None, views, None)

    FIRM_BUILDER.request(Reg(), [P])
    assert FIRM_BUILDER.wait(10)
    assert FIRM_HEADLINES.get(env.store, P)["headline"] is not None


def test_responses_lists_pm_names(env):
    row = _row(env.http.get(URL, headers=ADMIN_AUTH).json())
    assert isinstance(row["pms"], list)
    assert all("@" in n or n for n in row["pms"]) and not any("oid-" in n for n in row["pms"])


def test_after_sync_hook_never_raises(env, monkeypatch):
    reg = env.app.state.registry
    kicked = []
    monkeypatch.setattr(reg, "kick_prewarm", lambda pid, **k: kicked.append(pid))
    monkeypatch.setattr(reg, "_firm_daily", lambda pid: 1 / 0)
    reg.after_sync(P)
    assert kicked == [P]


def test_firm_daily_after_successful_sync_only(env, monkeypatch):
    from types import SimpleNamespace

    reg = env.app.state.registry
    queued = []
    monkeypatch.setattr(FIRM_BUILDER, "daily", lambda r, pid, day: queued.append(pid) or True)
    assert reg._firm_daily(P) is False  # pre-warm off (tests): no background builds
    monkeypatch.setattr(reg, "prewarm", object())
    for status, want in (("error", []), ("skipped", []), ("ok", [P]), ("warning", [P, P])):
        job = SimpleNamespace(result={"status": status})
        monkeypatch.setattr(reg, "peek", lambda pid, j=job: SimpleNamespace(
            sync=SimpleNamespace(last_finished=j)))
        reg._firm_daily(P)
        assert queued == want, status


def test_firm_builder_request_after_loop_exit_starts_new_thread(monkeypatch):
    """The worker left its loop (queue empty, `_current` cleared) but its thread is still
    alive for a moment: a request then must start a new worker, never queue into nothing."""
    from types import SimpleNamespace

    from backend.dashboard import FirmBuilder

    b = FirmBuilder()
    built = []
    monkeypatch.setattr(b, "_build_one", lambda reg, pid: built.append(pid))
    b.request(None, ["a"])
    assert b.wait(5) and built == ["a"]
    exiting = threading.Event()
    b._thread = SimpleNamespace(is_alive=lambda: not exiting.is_set())  # still alive
    b.request(None, ["b"])
    assert b.wait(5) and built == ["a", "b"]
    exiting.set()


def test_responses_failed_first_build_requeued_after_cooldown(env, monkeypatch):
    """A failed first build (error, no headline) is retried once the cooldown has passed,
    never on every poll before it."""
    FIRM_HEADLINES.put_error(env.store, P, "unavailable")
    asked = []
    monkeypatch.setattr(FIRM_BUILDER, "request", lambda reg, pids: asked.append(list(pids)))
    row = _row(env.http.get(URL, headers=ADMIN_AUTH).json())
    assert row["error"] == "unavailable" and asked == []
    with FIRM_HEADLINES._mu:
        FIRM_HEADLINES._items[(id(env.store), P)]["at"] -= app_admin.FIRM_ERROR_RETRY_SECONDS + 1
    env.http.get(URL, headers=ADMIN_AUTH)
    assert asked == [[P]]


def test_admin_responses_pms_skip_inactive_pm(env):
    """people-directory Task 9b: the PM list comes from the project's directory, active staff
    only (a project-inactive and a firm-inactive PM are left out)."""
    s = env.store
    for email, name in (("ana.pm@nyase.com", "Ana Active"), ("ivo.pm@nyase.com", "Ivo Idle"),
                        ("fay.pm@nyase.com", "Fay Firm")):
        s.upsert_member(P, email, "pm", "admin@nya.com", name, create_firm_person=True)
    by_name = {p["name"]: p for p in s.list_directory(P)}
    s.set_directory_active(P, by_name["Ivo Idle"]["id"], False, expected_version=None,
                           by="admin@nya.com")
    s.set_firm_status(by_name["Fay Firm"]["firmPersonId"], "inactive", expected_version=None,
                      by="admin@nya.com")
    pms = _row(env.http.get(URL, headers=ADMIN_AUTH).json())["pms"]
    assert "Ana Active" in pms
    assert "Ivo Idle" not in pms and "Fay Firm" not in pms
