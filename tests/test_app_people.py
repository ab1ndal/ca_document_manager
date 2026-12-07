"""People routes and left-company access (people-directory plan, Task 4).

InMemoryStore by default; the tests taking `store_kind` also run on Postgres with PG_TEST_DB
(no -n). Graph is never called: the refresher is replaced by a recording stub where a test
starts a refresh.
"""
from __future__ import annotations

import dataclasses
import tempfile
import threading
import time

import pytest
from backend import runtime
from backend.auth import User
from backend.errors import AuthRequired
from tests import test_app as ta

P, BASE = ta.P, ta.BASE
AUTH, PM_AUTH, ADMIN_AUTH, PRINCIPAL_AUTH = (ta.AUTH, ta.PM_AUTH, ta.ADMIN_AUTH,
                                             ta.PRINCIPAL_AUTH)
BOSS = User("oid-boss", "boss@nya.com", "Bo", True, frozenset({"boss@nya.com"}))
BOSS_AUTH = {"Authorization": "Bearer boss-token"}
TOKENS = {**ta.TOKENS, "boss-token": BOSS}
VIEWER_KEYS = {"id", "kind", "name", "initials", "company", "status"}
FULL_KEYS = {"id", "kind", "name", "initials", "initialsOverride", "company", "email",
             "memberEmail", "role", "signIn", "status", "firmStatus", "reviewState",
             "inactiveAt", "inactiveBy", "version", "initialsHistory", "initialsConflict",
             "memberRowMissing", "firmPersonId"}
CSV_HEADER = "id,userPrincipalName,displayName,givenName,surname,mail,accountEnabled,userType\n"
GUID = "{:08x}-0000-4000-8000-000000000000"


class Validator:
    def validate(self, raw: str) -> User:
        user = TOKENS.get(raw)
        if user is None:
            raise AuthRequired()
        return user


@pytest.fixture(params=["memory", "pg"])
def store_kind(request):
    return request.param


def _env(clock, request=None, kind="memory", **settings):
    store = None
    if kind == "pg":
        store = request.getfixturevalue("pg_store")  # skips without PG_TEST_DB
    env = ta.make(clock, store=store, rfis=[])
    env.app.state.validator = Validator()
    if settings:
        env.app.state.settings = dataclasses.replace(env.app.state.settings, **settings)
        env.app.state.firm_refresher.settings = env.app.state.settings
    return env


@pytest.fixture
def env(clock, request, store_kind):
    return _env(clock, request, store_kind)


@pytest.fixture
def menv(clock):
    """In-memory only (route shapes that need no second store run)."""
    return _env(clock)


def _firm_id(store, email: str) -> str:
    return store.find_firm_person(emails=[email])["id"]


def _person(store, email: str) -> dict:
    fid = _firm_id(store, email)
    return next(p for p in store.list_directory(P) if p.get("firmPersonId") == fid)


def _sign_in(env, headers):
    """A request that runs `member_access` (links the token's object id, as a sign-in)."""
    env.http.get(BASE, headers=headers)


def _manual(store, email, name, by="admin@nya.com") -> dict:
    return store.add_firm_person_manual(email=email, name=name, by=by)


def _set_status(store, email, status):
    f = store.find_firm_person(emails=[email])
    return store.set_firm_status(f["id"], status, expected_version=f["version"],
                                 by="boss@nya.com")


# ====================================================================== GET /people

def test_people_list_viewer_allowlist(env):
    """Staff (no manage_members) see only id, kind, name, initials, company, status; no
    email, member email, role, firm id or who deactivated whom."""
    env.http.post(f"{BASE}/people", headers=PM_AUTH,
                  json={"kind": "outside_person", "name": "Ann Brown", "company": "HDR",
                        "email": "ann@hdr.com"})
    r = env.http.get(f"{BASE}/people", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["canManage"] is False and body["canSeeInactive"] is False
    assert body["people"] and all(set(p) == VIEWER_KEYS for p in body["people"])
    assert "nya.com" not in r.text and "hdr.com" not in r.text
    full = env.http.get(f"{BASE}/people", headers=PM_AUTH).json()
    assert full["canManage"] is True and full["canSeeInactive"] is True
    assert all(set(p) == FULL_KEYS for p in full["people"])
    assert {p["email"] for p in full["people"]} >= {"user@nya.com", "ann@hdr.com"}


def test_people_list_hides_emails_and_firm_ids_from_staff(menv):
    fid = _firm_id(menv.store, "user@nya.com")
    r = menv.http.get(f"{BASE}/people", headers=ta.PRINCIPAL_AUTH)
    assert r.status_code == 200
    assert fid not in r.text and "@" not in r.text


def test_people_list_includes_inactive_firm_inactive_former_with_status(env):
    store = env.store
    for email, name in (("a1@nya.com", "Amy One"), ("a2@nya.com", "Ben Two"),
                        ("a3@nya.com", "Cal Three")):
        store.upsert_member(P, email, "staff", "admin@nya.com", name=name,
                            create_firm_person=True)
    p1 = _person(store, "a1@nya.com")
    store.set_directory_active(P, p1["id"], False, expected_version=p1["version"],
                               by="pm@nya.com")
    _set_status(store, "a2@nya.com", "inactive")
    _set_status(store, "a3@nya.com", "left")
    full = {p["name"]: p["status"] for p in
            env.http.get(f"{BASE}/people", headers=PM_AUTH).json()["people"]}
    assert (full["Amy One"], full["Ben Two"], full["Cal Three"]) == (
        "inactive", "firm_inactive", "former")
    viewer = {p["name"]: p["status"] for p in
              env.http.get(f"{BASE}/people", headers=AUTH).json()["people"]}
    assert (viewer["Amy One"], viewer["Ben Two"], viewer["Cal Three"]) == (
        "inactive", "inactive", "former")


def test_people_list_no_store_header(menv):
    for path, headers in ((f"{BASE}/people", AUTH),
                          (f"{BASE}/people/candidates?q=a", PM_AUTH),
                          ("/api/firm/people", ADMIN_AUTH),
                          ("/api/firm/people/refresh", ADMIN_AUTH)):
        r = menv.http.get(path, headers=headers)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "no-store", path


# ====================================================================== candidates

def _firm_people(store):
    kept = _manual(store, "kim.kept@nya.com", "Kim Kept")
    store.set_firm_review([{"id": kept["id"], "state": "kept", "version": kept["version"]}],
                          by="admin@nya.com")
    new = _manual(store, "ned.new@nya.com", "Ned New")
    store.set_firm_review([{"id": new["id"], "state": "new", "version": new["version"]}],
                          by="admin@nya.com")
    out = _manual(store, "olga.out@nya.com", "Olga Out")
    store.set_firm_review([{"id": out["id"], "state": "excluded", "version": out["version"]}],
                          by="admin@nya.com")
    _manual(store, "ivy.inactive@nya.com", "Ivy Inactive")
    _set_status(store, "ivy.inactive@nya.com", "inactive")
    _manual(store, "lea.left@nya.com", "Lea Left")
    _set_status(store, "lea.left@nya.com", "left")
    return store.firm_person(kept["id"]), store.firm_person(new["id"])


def test_candidates_groups_kept_and_new_excludes_left_out_inactive_left(env):
    kept, new = _firm_people(env.store)
    r = env.http.get(f"{BASE}/people/candidates", headers=PM_AUTH)
    assert r.status_code == 200
    body = r.json()
    names = {g: [c["name"] for c in body[g]] for g in ("kept", "new")}
    assert "Kim Kept" in names["kept"] and "Ned New" in names["new"]
    every = names["kept"] + names["new"]
    for gone in ("Olga Out", "Ivy Inactive", "Lea Left", "Ursula", "Pam"):
        assert gone not in every  # left out / inactive / left / already active here
    entry = next(c for c in body["kept"] if c["name"] == "Kim Kept")
    assert set(entry) == {"firmPersonId", "name", "initials", "email", "jobTitle",
                          "onProject"}
    assert entry["onProject"] is None and body["truncated"] is False
    by_q = env.http.get(f"{BASE}/people/candidates?q=kim", headers=PM_AUTH).json()
    assert [c["name"] for c in by_q["kept"]] == ["Kim Kept"] and by_q["new"] == []
    by_mail = env.http.get(f"{BASE}/people/candidates?q=ned.n", headers=PM_AUTH).json()
    assert [c["name"] for c in by_mail["new"]] == ["Ned New"]
    assert env.http.get(f"{BASE}/people/candidates", headers=AUTH).status_code == 403


def test_candidates_offer_reactivate_for_inactive_assignment(env):
    p = _person(env.store, "user@nya.com")
    env.store.set_directory_active(P, p["id"], False, expected_version=p["version"],
                                   by="pm@nya.com")
    body = env.http.get(f"{BASE}/people/candidates?q=user", headers=PM_AUTH).json()
    entry = next(c for c in body["kept"] + body["new"]
                 if c["firmPersonId"] == p["firmPersonId"])
    assert entry["onProject"] == "inactive"


def test_candidates_capped_at_50_per_group(menv):
    for i in range(60):
        _manual(menv.store, f"many{i:02d}@nya.com", f"Many {i:02d}")
    body = menv.http.get(f"{BASE}/people/candidates?q=many", headers=PM_AUTH).json()
    assert len(body["kept"]) == 50 and body["truncated"] is True  # manual = kept


# ====================================================================== POST /people

def test_assign_staff_201_audited(env):
    kept, _new = _firm_people(env.store)
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "staff", "firmPersonId": kept["id"], "role": "staff"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["kind"] == "staff" and p["name"] == "Kim Kept" and p["status"] == "active"
    audit = env.store.list_audit(P, 5)
    assert audit[0]["action"] == "member_added" and audit[0]["by"] == "pm@nya.com"
    assert audit[0]["detail"]["person"] == p["id"]
    # an unknown firm person -> 404; a left-out one -> 409 with the person's label
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "staff", "firmPersonId": "nope", "role": "staff"})
    assert r.status_code == 404
    out = _firm_id(env.store, "olga.out@nya.com")
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "staff", "firmPersonId": out, "role": "staff"})
    assert r.status_code == 409 and r.json()["error"] == "person_left_out"
    assert r.json()["person"]["label"].startswith("Olga Out")
    assert out not in r.text


def test_assign_inactive_assignment_needs_reactivate(env):
    p = _person(env.store, "user@nya.com")
    env.store.set_directory_active(P, p["id"], False, expected_version=p["version"],
                                   by="pm@nya.com")
    body = {"kind": "staff", "firmPersonId": p["firmPersonId"], "role": "staff"}
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH, json=body)
    assert r.status_code == 409 and r.json()["error"] == "person_inactive"
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH, json={**body, "reactivate": True})
    assert r.status_code == 201 and r.json()["status"] == "active"


def test_assign_staff_initials_taken_409_names_holder(env):
    kept, _new = _firm_people(env.store)
    env.http.post(f"{BASE}/people", headers=PM_AUTH,
                  json={"kind": "outside_person", "name": "Quin Zed", "initials": "QZ"})
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "staff", "firmPersonId": kept["id"], "role": "staff",
                            "initials": "QZ"})
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "initials_taken"
    assert r.json()["holder"] == "Quin Zed (QZ)"


def test_firm_alias_held_by_another_project_person_is_not_theirs_there(env):
    """An outside person holds ES in the project; a staff member has firm initials ES and the
    project override EX. In this project ES names the outside person only: the staff row's
    history leaves the firm alias out, so text "ES" converts to the reserved holder (never
    `ambiguous`)."""
    from backend.people_directory import match_person_cell

    out = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                        json={"kind": "outside_person", "name": "Ed Sun", "initials": "ES"})
    assert out.status_code == 201, out.text
    firm = env.store.add_firm_person_manual(email="esme.stone@nya.com", name="Esme Stone",
                                            initials="ES", by="admin@nya.com")
    staff = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                          json={"kind": "staff", "firmPersonId": firm["id"], "role": "staff",
                                "initials": "EX"})
    assert staff.status_code == 201, staff.text
    people = env.store.list_directory(P)
    row = next(p for p in people if p["id"] == staff.json()["id"])
    assert row["initials"] == "EX" and "ES" not in row["initialsHistory"]
    m = match_person_cell(people, "ES")
    assert (m.result, m.ids) == ("matched", [out.json()["id"]])
    assert match_person_cell(people, "EX").ids == [row["id"]]
    # the firm list still shows ES as the person's firm initials
    assert env.store.firm_person(firm["id"])["initials"] == "ES"


def test_add_outside_person_201_audited(env):
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "outside_person", "name": "Ann Brown", "company": "HDR"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["kind"], p["name"], p["company"], p["initials"]) == (
        "outside_person", "Ann Brown", "HDR", "AB")
    a = env.store.list_audit(P, 1)[0]
    assert a["action"] == "person_added" and a["detail"]["person"] == p["id"]
    assert "Ann" not in str(a["detail"])
    dup = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                        json={"kind": "outside_person", "name": "ann  brown",
                              "company": "hdr"})
    assert dup.status_code == 409 and dup.json()["error"] == "person_exists"
    assert dup.json()["person"]["label"] == "Ann Brown (AB)"
    ok = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                       json={"kind": "outside_person", "name": "ann  brown",
                             "company": "hdr", "confirmDuplicate": True})
    assert ok.status_code == 201 and ok.json()["initials"] != "AB"


def test_add_company_initials_default_label(env):
    r = env.http.post(f"{BASE}/people", headers=PM_AUTH, json={"kind": "company", "name": "HDR"})
    assert r.status_code == 201
    assert r.json()["initials"] == "HDR"
    labels = env.store.directory_labels(P, [r.json()["id"]])
    assert labels[r.json()["id"]]["label"] == "HDR"
    bad = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                        json={"kind": "company", "name": "HDR Inc", "email": "x@hdr.com"})
    assert bad.status_code == 400 and bad.json()["error"] == "field_not_allowed"


def test_add_person_input_refusals(menv):
    for body, status, code in (
            ({"kind": "outside_person", "name": ""}, 400, "name_required"),
            ({"kind": "outside_person", "name": "X", "email": "nope"}, 400, "bad_email"),
            ({"kind": "outside_person", "name": "X", "initials": "1"}, 400, "bad_initials"),
            ({"kind": "staff"}, 400, "firm_person_required")):
        r = menv.http.post(f"{BASE}/people", headers=PM_AUTH, json=body)
        assert (r.status_code, r.json()["error"]) == (status, code), body
    # oversize -> 422 before the store
    r = menv.http.post(f"{BASE}/people", headers=PM_AUTH,
                       json={"kind": "outside_person", "name": "x" * 201})
    assert r.status_code == 422
    r = menv.http.post(f"{BASE}/people", headers=PM_AUTH, json={"kind": "member", "name": "x"})
    assert r.status_code == 422


# ====================================================================== PATCH / active

def test_patch_person_stale_409(env):
    p = env.http.post(f"{BASE}/people", headers=PM_AUTH,
                      json={"kind": "outside_person", "name": "Ann Brown"}).json()
    url = f"{BASE}/people/{p['id']}"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": p["version"], "name": "Ann B"})
    assert r.status_code == 200 and r.json()["name"] == "Ann B"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": p["version"], "name": "Ann C"})
    assert r.status_code == 409 and r.json()["error"] == "stale_person"
    assert r.json()["current"]["name"] == "Ann B"
    v = env.store.directory_person(P, p["id"])["version"]
    r = env.http.patch(url, headers=PM_AUTH, json={"version": v, "initials": "anb"})
    assert r.status_code == 200 and r.json()["initials"] == "ANB"
    assert env.http.patch(f"{BASE}/people/nope", headers=PM_AUTH,
                          json={"version": 1, "name": "x"}).status_code == 404
    assert env.http.patch(url, headers=AUTH, json={"version": v, "name": "x"}).status_code == 403


def test_patch_staff_name_refused(env):
    p = _person(env.store, "user@nya.com")
    url = f"{BASE}/people/{p['id']}"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": p["version"], "name": "Ursa"})
    assert r.status_code == 400 and r.json()["error"] == "staff_fields_on_firm_list"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": p["version"], "initials": "urs"})
    assert r.status_code == 200, r.text
    assert r.json()["initials"] == "URS" and r.json()["initialsOverride"] is True


def test_mark_member_inactive_via_people_route(env):
    p = _person(env.store, "user@nya.com")
    assert env.http.get(BASE, headers=AUTH).status_code == 200
    r = env.http.post(f"{BASE}/people/{p['id']}/inactive", headers=PM_AUTH,
                      json={"version": p["version"]})
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    assert env.store.list_audit(P, 1)[0]["action"] == "person_inactivated"
    assert env.http.get(BASE, headers=AUTH).status_code == 403  # next request: no role
    r = env.http.post(f"{BASE}/people/{p['id']}/active", headers=PM_AUTH,
                      json={"version": r.json()["version"]})
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert env.http.get(BASE, headers=AUTH).status_code == 200


def test_delete_member_route_marks_inactive(env):
    r = env.http.delete(f"{BASE}/members/user%40nya.com", headers=PM_AUTH)
    assert r.status_code == 200 and r.json() == {"removed": True, "inactive": True}
    members = {m["email"]: m for m in env.store.list_members(P)}
    assert members["user@nya.com"]["projectStatus"] == "inactive"  # never deleted
    assert _person(env.store, "user@nya.com")["status"] == "inactive"


def test_post_members_unknown_email_pm_409_admin_creates(env):
    body = {"email": "fresh@nya.com", "role": "staff", "name": "Fresh Face"}
    r = env.http.post(f"{BASE}/members", headers=PM_AUTH, json=body)
    assert r.status_code == 409 and r.json() == {"error": "not_in_firm_list"}
    r = env.http.post(f"{BASE}/members", headers=ADMIN_AUTH, json=body)
    assert r.status_code == 200 and r.json()["email"] == "fresh@nya.com"
    assert env.store.find_firm_person(emails=["fresh@nya.com"])["source"] == "manual"
    # a left person through the old route: 409 with the person
    _set_status(env.store, "fresh@nya.com", "left")
    _manual(env.store, "gone@nya.com", "Gone Person")
    _set_status(env.store, "gone@nya.com", "left")
    r = env.http.post(f"{BASE}/members", headers=PM_AUTH,
                      json={"email": "gone@nya.com", "role": "staff"})
    assert r.status_code == 409 and r.json()["error"] == "person_former"
    assert r.json()["person"]["label"].startswith("Gone Person")


def test_cannot_mark_self_inactive_unless_admin(env):
    _sign_in(env, PM_AUTH)
    me = _person(env.store, "pm@nya.com")
    r = env.http.post(f"{BASE}/people/{me['id']}/inactive", headers=PM_AUTH,
                      json={"version": me["version"]})
    assert r.status_code == 400 and r.json() == {"error": "cannot_mark_self"}
    r = env.http.delete(f"{BASE}/members/pm%40nya.com", headers=PM_AUTH)
    assert r.status_code == 400 and r.json() == {"error": "cannot_mark_self"}
    assert _person(env.store, "pm@nya.com")["status"] == "active"
    # an Admin who is a member of the project may (they keep access as Admins)
    env.store.upsert_member(P, "admin@nya.com", "pm", "boss@nya.com", create_firm_person=True)
    _sign_in(env, ADMIN_AUTH)
    ad = _person(env.store, "admin@nya.com")
    r = env.http.post(f"{BASE}/people/{ad['id']}/inactive", headers=ADMIN_AUTH,
                      json={"version": ad["version"]})
    assert r.status_code == 200 and r.json()["status"] == "inactive"


def test_cannot_mark_self_matches_unsigned_row_by_email(menv):
    """A PM who never signed in (no object id on their firm row) is matched by email."""
    store = menv.store
    me = _person(store, "pm@nya.com")
    assert store.find_firm_person(oid="oid-pm") is None
    from backend.app_people import _is_caller
    assert _is_caller(store, ta.PM, store.firm_person(me["firmPersonId"]))
    assert not _is_caller(store, ta.USER, store.firm_person(me["firmPersonId"]))


# ====================================================================== access

def test_inactive_member_refused_next_request(env):
    """Inactive on the project = no project role (`resolve_access` unchanged): the
    non-member answer (403), from the next request on."""
    assert env.http.get(f"{BASE}/views", headers=AUTH).status_code == 200
    env.store.remove_member(P, "user@nya.com", "pm@nya.com")
    r = env.http.get(f"{BASE}/views", headers=AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    assert P not in ta._ids(env.http.get("/api/projects", headers=AUTH))


def test_firm_inactive_member_refused_but_env_principal_keeps_view(env):
    env.store.upsert_member(P, "pr@nya.com", "pm", "admin@nya.com", create_firm_person=True)
    _set_status(env.store, "user@nya.com", "inactive")
    _set_status(env.store, "pr@nya.com", "inactive")
    assert env.http.get(BASE, headers=AUTH).status_code == 403
    r = env.http.get(BASE, headers=PRINCIPAL_AUTH)
    assert r.status_code == 200 and r.json()["permissions"] == ["view", "export"]


def test_inactive_principal_member_keeps_firm_view_export(env):
    env.store.upsert_member(P, "pr@nya.com", "pm", "admin@nya.com", create_firm_person=True)
    assert "manage_members" in env.http.get(BASE, headers=PRINCIPAL_AUTH).json()["permissions"]
    env.store.remove_member(P, "pr@nya.com", "admin@nya.com")
    r = env.http.get(BASE, headers=PRINCIPAL_AUTH)
    assert r.status_code == 200 and r.json()["permissions"] == ["view", "export"]


def test_inactive_admin_member_keeps_admin(env):
    env.store.upsert_member(P, "admin@nya.com", "staff", "boss@nya.com",
                            create_firm_person=True)
    env.store.remove_member(P, "admin@nya.com", "boss@nya.com")
    _set_status(env.store, "admin@nya.com", "inactive")
    r = env.http.get(BASE, headers=ADMIN_AUTH)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert env.http.get("/api/admin/settings", headers=ADMIN_AUTH).status_code == 200


def _left_admin(env, email="admin@nya.com", name="Ada"):
    _manual(env.store, email, name, by="boss@nya.com")
    _set_status(env.store, email, "left")


def test_left_admin_gets_no_projects(env):
    _left_admin(env)
    r = env.http.get("/api/projects", headers=ADMIN_AUTH)
    assert r.status_code == 403 and r.json() == {"error": "left_company"}


def test_left_user_me_reports_left(env):
    _set_status(env.store, "user@nya.com", "left")
    r = env.http.get("/api/me", headers=AUTH)
    assert r.status_code == 403 and r.json() == {"error": "left_company"}
    assert env.http.get("/api/me", headers=PM_AUTH).status_code == 200


def test_left_admin_me_hides_admin(env):
    _left_admin(env)
    r = env.http.get("/api/me", headers=ADMIN_AUTH)
    assert r.status_code == 403 and "isAdmin" not in r.text


def test_left_admin_cannot_create_project(env):
    _left_admin(env)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": "N"})
    assert r.status_code == 403 and r.json() == {"error": "left_company"}
    assert env.store.get_project("new-1") is None


def test_left_nonmember_admin_gets_404_on_project_routes(env):
    _left_admin(env)
    for path in (BASE, f"{BASE}/views", f"{BASE}/people"):
        r = env.http.get(path, headers=ADMIN_AUTH)
        assert r.status_code == 404 and r.json() == {"error": "not_found"}, path


def test_left_nonmember_principal_gets_404(env):
    _manual(env.store, "pr@nya.com", "Pria")
    _set_status(env.store, "pr@nya.com", "left")
    assert env.http.get(BASE, headers=PRINCIPAL_AUTH).status_code == 404
    r = env.http.get("/api/admin/overview", headers=PRINCIPAL_AUTH)
    assert r.status_code == 403 and r.json() == {"error": "left_company"}


def _admin_and_firm_routes(app):
    return [(m, r.path) for r in app.routes if hasattr(r, "methods")
            for m in sorted(r.methods - {"HEAD"})
            if r.path.startswith(("/api/admin/", "/api/firm/"))]


@pytest.mark.parametrize("who", ["admin", "principal"])
def test_left_firm_user_refused_on_firm_routes(clock, who):
    env = _env(clock)
    routes = _admin_and_firm_routes(env.app)
    assert any(p.startswith("/api/firm/") for _, p in routes)
    if who == "admin":
        _left_admin(env)
        headers = ADMIN_AUTH
    else:
        _manual(env.store, "pr@nya.com", "Pria")
        _set_status(env.store, "pr@nya.com", "left")
        headers = PRINCIPAL_AUTH
    for method, path in routes:
        url = path.replace("{pid}", P).replace("{person_id}", "x").replace("{run_id}", "1")
        r = env.http.request(method, url, headers=headers)
        assert r.status_code == 403 and r.json() == {"error": "left_company"}, (method, url)


@pytest.mark.parametrize("who", ["admin", "staff"])
def test_every_api_route_refuses_left_user(clock, who):
    """Every route of the auth sweep (test_app.PROTECTED, kept equal to the app's routes by
    test_requires_bearer_except_oauth_routes): project routes 404 (`project_access` ran: the
    deferral never skips the check), every other one 403 `left_company`."""
    env = _env(clock)
    if who == "admin":
        _left_admin(env)
        headers = ADMIN_AUTH
    else:
        _set_status(env.store, "user@nya.com", "left")
        headers = AUTH
    for method, path, body, _action in ta.PROTECTED:
        r = env.http.request(method, path, json=body, headers=headers)
        if path.startswith(BASE):
            assert r.status_code == 404 and r.json() == {"error": "not_found"}, (method, path)
        else:
            assert r.status_code == 403 and r.json() == {"error": "left_company"}, (method,
                                                                                    path)
    assert env.store.get_project("new-1") is None


def test_callback_refused_for_admin_marked_left(menv):
    """The OAuth callback re-checks the Admin who started the connect: an Admin marked "Left
    NYA" since then is refused (400 page, nothing stored); the same flow works before."""
    def callback(code):
        state, nonce = menv.store.create_oauth_state(P, "oid-admin", "admin@nya.com",
                                                     ["admin@nya.com"])
        return menv.http.get(f"/callback?code={code}&state={state}",
                             headers={"Cookie": f"acc_oauth_nonce={nonce}"},
                             follow_redirects=False)

    assert callback("c1").status_code == 302
    assert menv.acc.connect_codes == ["c1"]
    _left_admin(menv)
    r = callback("c2")
    assert r.status_code == 400
    assert menv.acc.connect_codes == ["c1"]


# ====================================================================== firm routes

FIRM_ROUTES = [("GET", "/api/firm/people", None),
               ("GET", "/api/firm/people/refresh", None),
               ("POST", "/api/firm/people/refresh", None),
               ("POST", "/api/firm/people/import-csv", None),
               ("POST", "/api/firm/people/review", {"changes": [{"id": "x", "state": "kept",
                                                                 "version": 1}]}),
               ("POST", "/api/firm/people", {"email": "z@nya.com", "name": "Z"}),
               ("PATCH", "/api/firm/people/x", {"version": 1, "name": "Z"}),
               ("POST", "/api/firm/people/x/status", {"version": 1, "status": "left"}),
               ("POST", "/api/firm/people/x/link", {"version": 1, "decision": "same"})]


def test_firm_routes_admin_only(menv):
    for method, path, body in FIRM_ROUTES:
        for headers in (AUTH, PM_AUTH, PRINCIPAL_AUTH):
            r = menv.http.request(method, path, json=body, headers=headers)
            assert r.status_code == 403 and r.json() == {"error": "forbidden"}, (path, headers)
    assert menv.store.find_firm_person(emails=["z@nya.com"]) is None
    for method, path, body in FIRM_ROUTES:  # an Admin: never 403 (unknown ids 404)
        r = menv.http.request(method, path, json=body, headers=ADMIN_AUTH)
        assert r.status_code != 403, (path, r.text)


def test_firm_people_list_shape_has_no_object_id(env):
    _sign_in(env, AUTH)
    r = env.http.get("/api/firm/people", headers=ADMIN_AUTH)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"people", "refresh", "source", "domainsSet", "domains"}
    assert body["source"] == "off" and body["domainsSet"] is False
    assert body["domains"] == []
    user = next(p for p in body["people"] if "user@nya.com" in (p["upn"], p["email"]))
    assert user["linked"] is True and "oid-user" not in r.text
    assert {pr["projectId"] for pr in user["projects"]} == {P}


def test_firm_add_patch_link(env):
    r = env.http.post("/api/firm/people", headers=ADMIN_AUTH,
                      json={"email": "Nora.Ng@nya.com", "name": "Nora Ng"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["name"] == "Nora Ng" and p["source"] == "manual"
    dup = env.http.post("/api/firm/people", headers=ADMIN_AUTH,
                        json={"email": "nora.ng@nya.com", "name": "Nora"})
    assert dup.status_code == 409 and dup.json()["error"] == "person_exists"
    bad = env.http.post("/api/firm/people", headers=ADMIN_AUTH,
                        json={"email": "not-an-email", "name": "X"})
    assert bad.status_code == 400
    url = f"/api/firm/people/{p['id']}"
    r = env.http.patch(url, headers=ADMIN_AUTH, json={"version": p["version"],
                                                       "name": "Nora N."})
    assert r.status_code == 200 and r.json()["name"] == "Nora N."
    stale = env.http.patch(url, headers=ADMIN_AUTH, json={"version": p["version"],
                                                           "name": "Nora X"})
    assert stale.status_code == 409 and stale.json()["error"] == "stale_person"
    # initials held by another NYA person -> 409 naming them
    env.store.add_firm_person_manual(email="kk@nya.com", name="Kim Kay", initials="KK",
                                     by="admin@nya.com")
    r2 = env.http.patch(url, headers=ADMIN_AUTH,
                        json={"version": r.json()["version"], "initials": "KK"})
    assert r2.status_code == 409 and r2.json()["error"] == "initials_taken"
    assert r2.json()["holder"]
    link = env.http.post(f"{url}/link", headers=ADMIN_AUTH,
                         json={"version": r.json()["version"], "decision": "same"})
    assert link.status_code == 409 and link.json()["error"] == "no_link_candidate"
    assert env.http.patch("/api/firm/people/nope", headers=ADMIN_AUTH,
                          json={"version": 1, "name": "x"}).status_code == 404


def test_firm_status_not_self(env):
    _manual(env.store, "admin@nya.com", "Ada", by="boss@nya.com")
    _sign_in(env, ADMIN_AUTH)
    me = env.store.find_firm_person(emails=["admin@nya.com"])
    r = env.http.post(f"/api/firm/people/{me['id']}/status", headers=ADMIN_AUTH,
                      json={"version": me["version"], "status": "left"})
    assert r.status_code == 400 and r.json() == {"error": "cannot_mark_self"}
    r = env.http.post(f"/api/firm/people/{me['id']}/status", headers=ADMIN_AUTH,
                      json={"version": me["version"], "status": "inactive"})
    assert r.status_code == 400
    # another Admin may; the change is audited for the firm
    r = env.http.post(f"/api/firm/people/{me['id']}/status", headers=BOSS_AUTH,
                      json={"version": me["version"], "status": "left"})
    assert r.status_code == 200 and r.json()["firmStatus"] == "left"
    assert env.http.get("/api/me", headers=ADMIN_AUTH).status_code == 403


def test_cannot_mark_last_env_admin_left(env):
    _manual(env.store, "admin@nya.com", "Ada", by="boss@nya.com")
    _manual(env.store, "boss@nya.com", "Bo", by="admin@nya.com")
    ada = env.store.find_firm_person(emails=["admin@nya.com"])
    bo = env.store.find_firm_person(emails=["boss@nya.com"])
    r = env.http.post(f"/api/firm/people/{ada['id']}/status", headers=BOSS_AUTH,
                      json={"version": ada["version"], "status": "left"})
    assert r.status_code == 200
    # Bo is now the only env Admin not left: another Admin cannot mark Bo left (Ada is left
    # and refused anyway); simulate a third Admin
    third = User("oid-third", "third@nya.com", "Tri", True, frozenset({"third@nya.com"}))
    TOKENS["third-token"] = third
    try:
        r = env.http.post(f"/api/firm/people/{bo['id']}/status",
                          headers={"Authorization": "Bearer third-token"},
                          json={"version": bo["version"], "status": "left"})
        assert r.status_code == 409 and r.json() == {"error": "last_admin"}
    finally:
        del TOKENS["third-token"]


def test_status_checks_rerun_under_the_firm_lock(env, monkeypatch):
    """Two Admins marking each other at once: both route pre-checks pass (simulated by
    switching them off), the store's own checks under the firm lock refuse the second write."""
    from backend import app_people

    monkeypatch.setattr(app_people, "_last_admin", lambda *a, **k: False)
    monkeypatch.setattr(app_people, "_is_caller", lambda *a, **k: False)
    _manual(env.store, "admin@nya.com", "Ada", by="boss@nya.com")
    _manual(env.store, "boss@nya.com", "Bo", by="admin@nya.com")
    ada = env.store.find_firm_person(emails=["admin@nya.com"])
    bo = env.store.find_firm_person(emails=["boss@nya.com"])
    # Bo marks Ada left (allowed: Bo stays)
    r = env.http.post(f"/api/firm/people/{ada['id']}/status", headers=BOSS_AUTH,
                      json={"version": ada["version"], "status": "left"})
    assert r.status_code == 200, r.text
    # Ada's request, checked before Bo's write committed, reaches the store now: refused
    r = env.http.post(f"/api/firm/people/{bo['id']}/status", headers=ADMIN_AUTH,
                      json={"version": bo["version"], "status": "left"})
    assert r.status_code in (403, 409)
    assert env.store.firm_person(bo["id"])["firmStatus"] == "active"
    # a third Admin: Bo is the last env Admin not left -> refused in the store
    third = User("oid-third", "third@nya.com", "Tri", True, frozenset({"third@nya.com"}))
    TOKENS["third-token"] = third
    try:
        r = env.http.post(f"/api/firm/people/{bo['id']}/status",
                          headers={"Authorization": "Bearer third-token"},
                          json={"version": bo["version"], "status": "left"})
        assert r.status_code == 409 and r.json() == {"error": "last_admin"}
        # and nobody marks themselves, whatever the pre-check said
        _manual(env.store, "third@nya.com", "Tri", by="boss@nya.com")
        tri = env.store.find_firm_person(emails=["third@nya.com"])
        r = env.http.post(f"/api/firm/people/{tri['id']}/status",
                          headers={"Authorization": "Bearer third-token"},
                          json={"version": tri["version"], "status": "inactive"})
        assert r.status_code == 400 and r.json() == {"error": "cannot_mark_self"}
    finally:
        del TOKENS["third-token"]
    assert env.store.firm_person(bo["id"])["firmStatus"] == "active"


def test_store_status_guard_refuses_a_caller_marked_left_meanwhile(env):
    from backend.store import FirmGuard, FirmStatusRefused

    _manual(env.store, "admin@nya.com", "Ada", by="boss@nya.com")
    _manual(env.store, "boss@nya.com", "Bo", by="admin@nya.com")
    ada = env.store.find_firm_person(emails=["admin@nya.com"])
    bo = env.store.find_firm_person(emails=["boss@nya.com"])
    admins = frozenset({"admin@nya.com", "boss@nya.com"})
    bo_guard = FirmGuard("", frozenset({"boss@nya.com"}), admins)
    ada_guard = FirmGuard("", frozenset({"admin@nya.com"}), admins)
    env.store.set_firm_status(ada["id"], "left", expected_version=ada["version"],
                              by="boss@nya.com", guard=bo_guard)
    with pytest.raises(FirmStatusRefused) as e:
        env.store.set_firm_status(bo["id"], "left", expected_version=bo["version"],
                                  by="admin@nya.com", guard=ada_guard)
    assert e.value.code == "left_company"
    assert env.store.firm_person(bo["id"])["firmStatus"] == "active"
    # no guard (CLIs): unchanged behaviour
    env.store.set_firm_status(bo["id"], "inactive", expected_version=bo["version"],
                              by="cli")
    assert env.store.firm_person(bo["id"])["firmStatus"] == "inactive"


def _with_link_candidate(store, person_id, oid):
    from backend.entra_people import RefreshPlan

    assert store.claim_firm_refresh("h-link", trigger="admin")
    out = store.apply_firm_refresh(RefreshPlan(link_candidates=[(person_id, oid)]),
                                   holder="h-link", source="entra", by="system")
    assert out["status"] == "applied", out
    assert store.finish_firm_refresh("h-link", status="ok", counts={})
    return store.firm_person(person_id)


def test_link_same_refused_on_a_left_row(env):
    """"Same person" on a row marked left would make that account's user left (locked out):
    409 `person_left`, nothing linked; after setting the row active it links."""
    old = _manual(env.store, "old.admin@nya.com", "Old Ada", by="boss@nya.com")
    left = env.store.set_firm_status(old["id"], "left", expected_version=old["version"],
                                     by="boss@nya.com")
    row = _with_link_candidate(env.store, old["id"], "0a1b2c3d-0000-4000-8000-000000000042")
    assert row["linkCheck"] is True and row["version"] >= left["version"]
    r = env.http.post(f"/api/firm/people/{old['id']}/link", headers=ADMIN_AUTH,
                      json={"version": row["version"], "decision": "same"})
    assert r.status_code == 409 and r.json()["error"] == "person_left"
    after = env.store.firm_person(old["id"])
    assert after["linked"] is False and after["linkCheck"] is True
    # "New person" stays possible on a left row
    act = env.http.post(f"/api/firm/people/{old['id']}/status", headers=ADMIN_AUTH,
                        json={"version": after["version"], "status": "active"})
    assert act.status_code == 200, act.text
    r = env.http.post(f"/api/firm/people/{old['id']}/link", headers=ADMIN_AUTH,
                      json={"version": act.json()["version"], "decision": "same"})
    assert r.status_code == 200 and r.json()["linked"] is True


def test_firm_left_event_in_admin_firm_audit(env):
    fid = _firm_id(env.store, "user@nya.com")
    v = env.store.firm_person(fid)["version"]
    r = env.http.post(f"/api/firm/people/{fid}/status", headers=ADMIN_AUTH,
                      json={"version": v, "status": "left"})
    assert r.status_code == 200
    r = env.http.get("/api/admin/audit?project=firm", headers=ADMIN_AUTH)
    assert r.status_code == 200
    entries = r.json()["entries"]
    hit = next(e for e in entries if e["action"] == "firm_person_status_set")
    assert "user@nya.com" not in str(hit) and fid not in str(hit)


def test_firm_review_bulk_and_stale(env):
    a = _manual(env.store, "rev.a@nya.com", "Rev A")
    b = _manual(env.store, "rev.b@nya.com", "Rev B")
    r = env.http.post("/api/firm/people/review", headers=ADMIN_AUTH,
                      json={"changes": [{"id": a["id"], "state": "new", "version": a["version"]},
                                        {"id": b["id"], "state": "excluded",
                                         "version": b["version"]}]})
    assert r.status_code == 200, r.text
    states = {p["name"]: p["reviewState"] for p in r.json()["people"]}
    assert states == {"Rev A": "new", "Rev B": "excluded"}  # manual adds start kept
    r = env.http.post("/api/firm/people/review", headers=ADMIN_AUTH,
                      json={"changes": [{"id": a["id"], "state": "kept",
                                         "version": a["version"]}]})
    assert r.status_code == 409 and r.json()["error"] == "stale_person"
    assert r.json()["current"][0]["reviewState"] == "new"
    on = _firm_id(env.store, "user@nya.com")
    v = env.store.firm_person(on)["version"]
    r = env.http.post("/api/firm/people/review", headers=ADMIN_AUTH,
                      json={"changes": [{"id": on, "state": "excluded", "version": v}]})
    assert r.status_code == 409 and r.json()["error"] == "person_on_projects"
    assert env.http.post("/api/firm/people/review", headers=ADMIN_AUTH,
                         json={"changes": []}).status_code == 422


class _StubRefresher:
    def __init__(self):
        self.calls = []
        self.release = threading.Event()

    def run(self, *, trigger, by):
        self.calls.append((trigger, by))
        self.release.wait(5)
        return {"status": "ok"}


def test_firm_refresh_409_when_off_or_running(clock):
    env = _env(clock)
    r = env.http.post("/api/firm/people/refresh", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "graph_off"}
    env = _env(clock, firm_directory_source="graph")
    stub = _StubRefresher()
    env.app.state.firm_refresher = stub
    r = env.http.post("/api/firm/people/refresh", headers=ADMIN_AUTH)
    assert r.status_code == 202 and r.json() == {"started": True}
    deadline = time.monotonic() + 5
    while not stub.calls and time.monotonic() < deadline:
        time.sleep(0.01)
    assert stub.calls == [("admin", "admin@nya.com")]
    stub.release.set()
    assert env.store.claim_firm_refresh("someone", trigger="schedule")
    r = env.http.post("/api/firm/people/refresh", headers=ADMIN_AUTH)
    assert r.status_code == 409 and r.json() == {"error": "refresh_running"}
    state = env.http.get("/api/firm/people/refresh", headers=ADMIN_AUTH).json()
    assert state["running"] is True


def _csv(*rows) -> bytes:
    return (CSV_HEADER + "".join(rows)).encode()


def _row(i, upn, name):
    given, _, surname = name.partition(" ")
    return f"{GUID.format(i)},{upn},{name},{given},{surname},{upn},true,Member\n"


def test_firm_import_csv_preview_then_confirm(env):
    data = _csv(_row(1, "cara.csv@nya.com", "Cara Csv"), _row(2, "dan.csv@nya.com", "Dan Csv"))
    url = "/api/firm/people/import-csv"
    headers = {**ADMIN_AUTH, "Content-Type": "text/csv"}
    before = env.store.list_firm_people()
    r = env.http.post(url, headers=headers, content=data)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "preview"
    assert sorted(body["preview"]["adds"]) == ["Cara Csv", "Dan Csv"]
    assert body["preview"]["users"] == 2  # people in the file (the preview sentence)
    assert env.store.list_firm_people() == before  # the preview writes nothing
    assert GUID.format(1) not in r.text
    r = env.http.post(f"{url}?confirm=1", headers=headers, content=data)
    assert r.status_code == 200, r.text
    assert r.json()["status"] in ("ok", "warning")
    assert r.json()["applied"]["adds"] == 2
    assert GUID.format(1) not in r.text and "cara.csv@nya.com" not in r.text
    names = {p["name"]: p["reviewState"] for p in env.store.list_firm_people()}
    assert names["Cara Csv"] == "new"
    assert env.store.firm_refresh_state()["lastTrigger"] == "csv"


def test_firm_import_csv_errors_named(menv):
    url = "/api/firm/people/import-csv"
    r = menv.http.post(url, headers={**ADMIN_AUTH, "Content-Type": "text/csv"},
                       content=b"name,email\nA,a@nya.com\n")
    assert r.status_code == 400 and r.json()["error"] == "missing_columns"
    assert r.json()["columns"] and r.json()["found"] == ["name", "email"]
    assert "a@nya.com" not in r.text
    r = menv.http.post(url, headers={**ADMIN_AUTH, "Content-Type": "application/json"},
                       content=b"{}")
    assert r.status_code == 400 and r.json() == {"error": "not_csv"}
    big = b"x" * (5 * 1024 * 1024 + 10)
    r = menv.http.post(url, headers={**ADMIN_AUTH, "Content-Type": "text/csv"}, content=big)
    assert r.status_code == 413 and r.json() == {"error": "too_large"}
    assert menv.store.claim_firm_refresh("someone", trigger="schedule")
    r = menv.http.post(f"{url}?confirm=1",
                       headers={**ADMIN_AUTH, "Content-Type": "application/vnd.ms-excel"},
                       content=_csv(_row(3, "e@nya.com", "E Csv")))
    assert r.status_code == 409 and r.json() == {"error": "refresh_running"}


def test_firm_import_csv_streams_capped_no_tempfile(menv, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("no temporary file")

    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", refuse)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", refuse)

    def chunks():
        for _ in range(6):
            yield b"x" * (1024 * 1024)

    r = menv.http.post("/api/firm/people/import-csv",
                       headers={**ADMIN_AUTH, "Content-Type": "text/csv"}, content=chunks())
    assert r.status_code == 413 and r.json() == {"error": "too_large"}
    ok = menv.http.post("/api/firm/people/import-csv",
                        headers={**ADMIN_AUTH, "Content-Type": "text/csv"},
                        content=_csv(_row(4, "f@nya.com", "F Csv")))
    assert ok.status_code == 200


# ====================================================================== pre-warm

def test_people_writes_do_not_kick_prewarm(menv, monkeypatch):
    for tail in ("people", "people/abc", "people/abc/inactive", "people/abc/active",
                 "members", "members/a%40b.com", "views/v/seen/undo",
                 "views/v/internal-values"):
        assert runtime._NO_PREWARM.match(tail), tail
    for tail in ("views", "views/starter", "peoplex", "settings/scope"):
        assert not runtime._NO_PREWARM.match(tail), tail
    kicked = []
    monkeypatch.setattr(menv.app.state.registry, "kick_prewarm",
                        lambda pid, **k: kicked.append(pid))
    p = menv.http.post(f"{BASE}/people", headers=PM_AUTH,
                       json={"kind": "outside_person", "name": "Ann Brown"}).json()
    menv.http.patch(f"{BASE}/people/{p['id']}", headers=PM_AUTH,
                    json={"version": p["version"], "name": "Ann B"})
    menv.http.post(f"{BASE}/people/{p['id']}/inactive", headers=PM_AUTH,
                   json={"version": p["version"] + 1})
    menv.http.delete(f"{BASE}/members/user%40nya.com", headers=PM_AUTH)
    assert kicked == []


def test_firm_routes_never_prewarm(menv, monkeypatch):
    kicked = []
    monkeypatch.setattr(menv.app.state.registry, "kick_prewarm",
                        lambda pid, **k: kicked.append(pid))
    r = menv.http.post("/api/firm/people", headers=ADMIN_AUTH,
                       json={"email": "w@nya.com", "name": "W"})
    assert r.status_code == 201
    assert not runtime._PROJECT_WRITE.match("/api/firm/people")
    assert kicked == []


# ====================================================================== timing

def _analyze(store):
    """Planner statistics, as autovacuum keeps them on a live database (a freshly filled test
    table without them gets sequential scans in the per-row sub-selects)."""
    with store._tx() as conn:
        conn.execute("ANALYZE directory_people, directory_initials, firm_people,"
                     " firm_initials, project_members")


def _bulk_project(store, n):
    for i in range(n):
        store.add_directory_person(P, "outside_person", name=f"Person {i:04d}",
                                   company="Co", by="pm@nya.com")


@pytest.mark.timing
def test_people_list_300_people_under_50ms(clock, request):
    env = _env(clock, request, "pg")
    _bulk_project(env.store, 300)
    for i in range(2000):  # the NYA list at its expected size
        _manual(env.store, f"p{i:04d}@nya.com", f"Person {i:04d}")
    _analyze(env.store)
    env.http.get(f"{BASE}/people", headers=AUTH)  # warm (heal, imports)
    best = min(_timed(lambda: env.http.get(f"{BASE}/people", headers=AUTH))
               for _ in range(5))
    # measured 2026-12-06 (local Postgres, Windows, run alone): 33-47 ms, of which ~19 ms is the
    # TestClient round trip itself (`/api/health` alone) and ~13 ms `list_directory` (~9 ms of
    # it planning); the directory query was O(people^2) before (correlated reservation /
    # clash subqueries: 40-70 ms here), now hash-joined
    assert best < 0.05, best


@pytest.mark.timing
def test_candidates_2000_firm_people_under_50ms(clock, request):
    env = _env(clock, request, "pg")
    for i in range(2000):
        _manual(env.store, f"p{i:04d}@nya.com", f"Person {i:04d}")
    _bulk_project(env.store, 300)
    _analyze(env.store)
    url = f"{BASE}/people/candidates?q=person"
    env.http.get(url, headers=PM_AUTH)
    best = min(_timed(lambda: env.http.get(url, headers=PM_AUTH)) for _ in range(5))
    # measured 2026-12-06 (local Postgres, Windows, run alone): 33-47 ms, of which ~19 ms is the
    # TestClient round trip itself (`/api/health` alone) and ~13 ms `list_directory` (~9 ms of
    # it planning); the directory query was O(people^2) before (correlated reservation /
    # clash subqueries: 40-70 ms here), now hash-joined
    assert best < 0.05, best


def _timed(fn) -> float:
    t0 = time.perf_counter()
    r = fn()
    assert r.status_code == 200
    return time.perf_counter() - t0


def test_views_refresh_carries_people_stamp_that_moves_on_status(env):
    """R2.9 C19: an open tab sees a people change through the refresh answer's stamp."""
    first = env.http.post(f"{BASE}/views/refresh", headers=PM_AUTH).json()
    assert isinstance(first.get("peopleStamp"), str) and first["peopleStamp"]
    again = env.http.post(f"{BASE}/views/refresh", headers=PM_AUTH).json()
    assert again["peopleStamp"] == first["peopleStamp"]  # nothing changed: same stamp
    p = _person(env.store, "user@nya.com")
    r = env.http.post(f"{BASE}/people/{p['id']}/inactive", headers=PM_AUTH,
                      json={"version": p["version"]})
    assert r.status_code == 200
    moved = env.http.post(f"{BASE}/views/refresh", headers=PM_AUTH).json()
    assert moved["peopleStamp"] != first["peopleStamp"]


def test_views_refresh_survives_a_people_stamp_failure(menv, monkeypatch):
    def boom(_pid):
        raise RuntimeError("down")

    monkeypatch.setattr(menv.store, "people_stamp", boom)
    r = menv.http.post(f"{BASE}/views/refresh", headers=PM_AUTH)
    assert r.status_code == 200 and "peopleStamp" not in r.json()
