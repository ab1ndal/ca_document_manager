"""`GET /api/projects/{pid}/dashboard`: access per role, people numbers, errors, timing header
and the `dashboard` export audit kind."""
from __future__ import annotations

import pytest

from tests.test_app import (ADMIN_AUTH, AUTH, BASE, OUTSIDER_AUTH, PM_AUTH, PRINCIPAL_AUTH, P,
                            make)
from tests.test_views_conditions import migrate

URL = f"{BASE}/dashboard"


@pytest.fixture
def env(clock):
    e = make(clock, views=False)
    migrate(e.store)
    return e


def _get(env, headers=AUTH, **params):
    return env.http.get(URL, headers=headers, params=params)


def test_dashboard_staff_can_read(env):
    r = _get(env)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["weeks"] == 26 and body["scope"] == {"view": None}
    assert {"window", "now", "series", "dataQuality", "warnings", "today"} <= set(body)


@pytest.mark.parametrize("headers", [ADMIN_AUTH, PRINCIPAL_AUTH, PM_AUTH])
def test_dashboard_admin_and_principal_can_read(env, headers):
    assert _get(env, headers).status_code == 200


def test_dashboard_non_member_403(env):
    assert _get(env, OUTSIDER_AUTH).status_code in (403, 404)


def test_dashboard_unknown_view_404(env):
    assert _get(env, view="no-such-view").status_code == 404


def test_dashboard_others_private_view_404(env):
    r = env.http.post(f"{BASE}/views", headers=PM_AUTH,
                      json={"name": "PM only", "visibility": "private",
                            "filter": {"v": 1, "kind": "rfi", "root": {"all": []}},
                            "query": "", "columns": ["title"]})
    assert r.status_code in (200, 201), r.text
    vid = r.json()["id"]
    assert _get(env, PM_AUTH, view=vid).status_code == 200
    assert _get(env, AUTH, view=vid).status_code == 404


def test_dashboard_view_scope(env):
    r = _get(env, view="inc-3")
    assert r.status_code == 200 and r.json()["scope"]["view"] == "inc-3"


def test_dashboard_invalid_weeks_400(env):
    r = _get(env, weeks=7)
    assert r.status_code == 400 and r.json() == {"error": "invalid_weeks"}


def test_dashboard_detail_rows_only_on_request(env):
    assert "rfis" not in _get(env).json()
    assert isinstance(_get(env, detail=1).json()["rfis"], list)


def test_dashboard_staff_has_no_by_initials(env):
    body = _get(env, AUTH).json()
    assert "byInitials" not in body and "byEngineer" not in body


def test_dashboard_pm_has_by_initials(env):
    body = _get(env, PM_AUTH).json()
    assert "byInitials" in body
    assert body["byEngineer"] == {"column": None, "reason": "no_person_column"}


def test_dashboard_unassigned_principal_has_people_numbers(env):
    body = _get(env, PRINCIPAL_AUTH).json()
    assert "byInitials" in body and "byEngineer" in body


def test_dashboard_server_timing_header(env):
    r = _get(env)
    assert "dashboard;dur=" in r.headers.get("server-timing", "")


def test_dashboard_never_calls_acc(env):
    env.acc.calls.clear()
    assert _get(env).status_code == 200
    assert env.acc.calls == []


def test_audit_export_accepts_dashboard_kind(env):
    body = {"kind": "dashboard", "view": "Project", "rows": 12}
    r = env.http.post(f"{BASE}/audit/export", headers=AUTH, json=body)
    assert r.status_code == 200
    entry = env.store.list_audit(P, 1)[0]
    assert entry["action"] == "rfis_exported" and entry["detail"]["kind"] == "dashboard"


# ---------------------------------------------------------------- per engineer (people 9c)

def _column(env, **body):
    body = {"name": "Engr", "type": "person", "scope": "project", **body}
    r = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH, json=body)
    assert r.status_code == 201, r.text
    return r.json()["column"]


def test_dashboard_invalid_person_column_400(env):
    engr = _column(env)
    archived = _column(env, name="Old engr")
    text = _column(env, name="Notes", type="text")
    view_text = _column(env, name="Mine", type="text", scope="view", viewId="inc-3")
    r = env.http.post(f"{BASE}/internal-columns/{archived['id']}/archive", headers=PM_AUTH,
                      json={"version": archived["version"]})
    assert r.status_code == 200, r.text
    assert _get(env, PM_AUTH, person=engr["id"]).status_code == 200
    for bad in ("no-such-column", archived["id"], text["id"], view_text["id"]):
        r = _get(env, PM_AUTH, person=bad)
        assert r.status_code == 400 and r.json() == {"error": "invalid_person_column"}, bad
    body = _get(env, PM_AUTH).json()
    assert body["personColumns"] == [{"id": engr["id"], "name": "Engr"}]
    assert body["byEngineer"]["column"] == {"id": engr["id"], "name": "Engr"}


def test_dashboard_person_columns_hidden_without_can_see_people(env):
    _column(env)
    body = _get(env).json()  # Staff
    assert "personColumns" not in body and "byEngineer" not in body
    assert "personColumns" in _get(env, PRINCIPAL_AUTH).json()
