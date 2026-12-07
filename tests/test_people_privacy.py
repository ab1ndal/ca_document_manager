"""People-directory privacy (R2.7 S1): a caller without `manage_members` never learns that a
person is inactive at NYA, neither through `internalPeople` nor through a refused Person write.
InMemoryStore only (route shapes). Fixture people are invented."""
from __future__ import annotations

from tests.test_app import AUTH, PM_AUTH, P
from tests.test_app_internal import (_staff, env, penv, put_team, row_of,  # noqa: F401
                                     rows)


def test_internal_people_never_firm_inactive_for_viewer(penv):  # noqa: F811
    resting = _staff(penv, "ida.idle@nya.com", "Ida Idle", "inactive")
    r = put_team(penv, [penv.es, resting], headers=PM_AUTH, allow=True)
    assert r.status_code == 200, r.text
    # the write's own answer, the rows answer and the detail row: "inactive", never
    # "firm_inactive", whoever asks
    assert r.json()["internalPeople"][resting]["status"] == "inactive"
    for headers in (AUTH, PM_AUTH):
        body = rows(penv, fields="title,nya:engr", headers=headers)
        assert row_of(body)["nya:engr"] == [penv.es, resting]
        assert body["internalPeople"][resting]["status"] == "inactive"
        assert "firm_inactive" not in str(body)
    # the people routes keep the firm status for managers
    full = penv.http.get(f"/api/projects/{P}/people", headers=PM_AUTH).json()
    assert any(p.get("status") == "firm_inactive" for p in full["people"])
    shown = penv.http.get(f"/api/projects/{P}/people", headers=AUTH).json()
    assert all(p.get("status") != "firm_inactive" for p in shown["people"])


def test_person_inactive_body_scope_managers_only(penv):  # noqa: F811
    resting = _staff(penv, "ida.idle@nya.com", "Ida Idle", "inactive")
    staff = put_team(penv, [resting])  # Staff: no manage_members
    assert staff.status_code == 403
    assert staff.json() == {"error": "person_inactive", "person": {"label": "Ida Idle (II)"}}
    pm = put_team(penv, [resting], headers=PM_AUTH)
    assert pm.status_code == 403
    assert pm.json()["error"] == "person_inactive" and pm.json()["scope"] == "firm"
