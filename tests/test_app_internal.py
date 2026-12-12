"""NYA internal columns API (backend/app_internal.py) and the view guards in app_conditions
(InMemoryStore + the FakeAcc-based client; plan Task 5)."""
from __future__ import annotations

import copy
import json
import re

import pytest

from backend import internal_columns as ic
from backend import runtime
from tests import fixtures as fx
from tests.test_app import (ADMIN_AUTH, AUTH, BASE, PM_AUTH, PRINCIPAL, PRINCIPAL_AUTH, P,
                            make)
from tests.test_app_conditions import EMPTY, UUID_RE, conditions, new_view

R1 = fx.RFI_05887["id"]
R3 = "00000000-0000-0000-0000-00005eed0003"  # RFI 05819, in INC 3's review pile


def _extra(n: int, number: str, **changes) -> dict:
    return {**copy.deepcopy(fx.RFI_05887), "id": f"00000000-0000-0000-0000-0000e00e000{n}",
            "customIdentifier": number, **changes}


VOID = _extra(1, "07001", status="void")
DRAFT = _extra(2, "07002", status="draft")
PRIVATE = _extra(3, "07003")
UNMARKED = _extra(4, "07004", assignedTo=[{"id": "OTHERUSER001", "type": "user"}])
DELETED = _extra(5, "07005")
OUTSIDE = [VOID, DRAFT, PRIVATE, UNMARKED, DELETED]


@pytest.fixture
def env(clock):
    e = conditions(make(clock, views=False, rfis=[*fx.real_rfis(), *OUTSIDE]))
    e.store.set_history_inaccessible(P, [PRIVATE["id"]])
    e.store.mark_deleted(P, {DELETED["id"]})
    return e


# ====================================================================== helpers

def create(env, headers=PM_AUTH, **body):
    body = {"name": "Hot", "type": "text", "scope": "project", **body}
    return env.http.post(f"{BASE}/internal-columns", headers=headers, json=body)


def col(env, headers=PM_AUTH, **body) -> dict:
    r = create(env, headers, **body)
    assert r.status_code == 201, r.text
    return r.json()["column"]


def list_on(env, view_id, *keys, enabled=True):
    v = env.store.get_view_def(P, view_id)
    cols = [*v["columns"], *({"key": k, "enabled": enabled} for k in keys)]
    return env.store.update_view(P, view_id, {"columns": cols}, v["version"], "admin@nya.com")


def put(env, value, *, view="inc-3", rfi=R1, column="hot", expected=None, headers=AUTH):
    return env.http.put(f"{BASE}/views/{view}/internal-values", headers=headers, json={
        "rfiId": rfi, "columnId": column, "value": value, "expectedVersion": expected})


def rows(env, view="inc-3", fields="title,nya:hot", headers=AUTH, **params):
    q = "&".join(f"{k}={v}" for k, v in {"group": "all", **params}.items())
    r = env.http.get(f"{BASE}/views/{view}/rows?fields={fields}&{q}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def row_of(body, rfi=R1) -> dict:
    return next(x for b in ("items", "review", "rejected") for x in body[b] if x["id"] == rfi)


def shared_view(env, headers=AUTH, name="Team view", **body) -> dict:
    r = new_view(env, headers, name=name, visibility="shared", **body)
    assert r.status_code == 201, r.text
    return r.json()


def audits(env, action):
    return [a for a in env.store.list_audit(P, limit=1000) if a["action"] == action]


def walk_by(obj, out=None):
    """Every value of a key ending in "By" (people) in a JSON body."""
    out = [] if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.endswith("By") and v is not None:
                out.append(v)
            walk_by(v, out)
    elif isinstance(obj, list):
        for v in obj:
            walk_by(v, out)
    return out


# ====================================================================== columns

def test_list_columns_view_role_and_all_needs_edit_settings(env):
    c = col(env)
    for headers in (AUTH, PRINCIPAL_AUTH, PM_AUTH):
        r = env.http.get(f"{BASE}/internal-columns", headers=headers)
        assert r.status_code == 200 and [x["key"] for x in r.json()["columns"]] == ["nya:hot"]
    for headers in (AUTH, PRINCIPAL_AUTH):
        assert env.http.get(f"{BASE}/internal-columns?all=1",
                            headers=headers).status_code == 403
    got = env.http.get(f"{BASE}/internal-columns?all=1", headers=PM_AUTH).json()["columns"]
    assert got[0]["id"] == c["id"] and got[0]["valueCount"] == 0 and got[0]["viewName"] is None
    assert c["createdBy"] == "Pam" and c["archivedBy"] is None


def test_create_view_scope_requires_shared_view_edit(env):
    mine = shared_view(env)
    theirs = shared_view(env, PM_AUTH, name="PM view")
    private = new_view(env, AUTH, name="Mine only").json()
    assert create(env, AUTH, scope="view", viewId=mine["id"]).status_code == 201
    assert create(env, AUTH, scope="view", viewId=theirs["id"], name="X").status_code == 403
    r = create(env, AUTH, scope="view", viewId=private["id"], name="Y")
    assert r.status_code == 400 and r.json()["error"] == "view_not_shared"
    assert create(env, AUTH, scope="view", viewId="nope", name="Z").status_code == 404
    assert create(env, PM_AUTH, scope="view", viewId="inc-3", name="Q").status_code == 201
    assert create(env, PRINCIPAL_AUTH, scope="view", viewId="inc-3",
                  name="R").status_code == 403


def test_create_project_scope_requires_edit_settings(env):
    assert create(env, AUTH).status_code == 403
    assert create(env, PRINCIPAL_AUTH).status_code == 403
    assert create(env, PM_AUTH).status_code == 201
    assert create(env, ADMIN_AUTH, name="Other").status_code == 201


def test_create_person_column_allowed_now(env):
    r = create(env, name="Engr", type="person", scope="view", viewId="inc-3")
    assert r.status_code == 400 and r.json()["error"] == "person_project_scope"
    for body, code in (({"type": "bogus"}, "invalid_type"), ({"name": " "}, "invalid_name"),
                       ({"scope": "x"}, "invalid_scope"),
                       ({"type": "text", "options": [{"label": "A"}]}, "invalid_options")):
        r = create(env, **body)
        assert r.status_code == 400 and r.json()["error"] == code, body
    assert env.store.list_internal_columns(P) == []
    r = create(env, name="Engr", type="person")  # project scope: allowed now
    assert r.status_code == 201 and r.json()["column"]["type"] == "person"


def test_create_add_to_view_appends_column_and_returns_view(env):
    v = env.store.get_view_def(P, "inc-3")
    draft = [*v["columns"], {"key": "status", "enabled": True}]
    r = create(env, scope="view", viewId="inc-3",
               addTo={"viewId": "inc-3", "version": v["version"], "columns": draft})
    assert r.status_code == 201, r.text
    out = r.json()
    keys = [c["key"] for c in out["view"]["columns"]]
    assert keys[-2:] == ["status", "nya:hot"] and out["view"]["version"] == v["version"] + 1
    assert env.store.get_view_def(P, "inc-3")["version"] == v["version"] + 1


def test_create_add_to_stale_view_409_nothing_created(env):
    r = create(env, scope="view", viewId="inc-3", addTo={"viewId": "inc-3", "version": 99})
    assert r.status_code == 409 and r.json()["error"] == "stale_view"
    assert r.json()["view"]["id"] == "inc-3"
    assert env.store.list_internal_columns(P, include_archived=True) == []


def test_create_duplicate_name_409_names_clash(env):
    col(env)
    r = create(env, name="  HOT ")
    assert r.status_code == 409 and r.json() == {"error": "duplicate_name", "name": "HOT"}
    r = create(env, scope="view", viewId="inc-3", name="hot")
    assert r.status_code == 409 and r.json()["error"] == "duplicate_name"


def test_patch_options_retire_and_rename_keep_values(env):
    c = col(env, name="Type", type="choice", options=[{"label": "NMA"}, {"label": "ACD"}])
    list_on(env, "inc-3", c["key"])
    assert put(env, "o1", column=c["id"]).status_code == 200
    opts = [{**c["options"][0], "label": "NMA (new)", "retired": True}, c["options"][1]]
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "name": "Kind", "options": opts})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Kind" and r.json()["version"] == 2
    assert row_of(rows(env, fields=f"title,{c['key']}"))[c["key"]] == "o1"
    # a retired choice is kept when unchanged (a retry), refused as a new value
    assert put(env, "o1", column=c["id"], expected=1).status_code == 200
    r = put(env, "o1", rfi=R3, column=c["id"])
    assert r.status_code == 400 and r.json()["error"] == "retired_option"
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "name": "Late"})
    assert r.status_code == 409 and r.json()["error"] == "stale_internal_column"
    assert r.json()["column"]["name"] == "Kind"
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 2, "options": [{"label": "X"}]})  # dropped ids
    assert r.status_code == 400 and r.json()["error"] == "invalid_options"
    assert env.http.patch(f"{BASE}/internal-columns/nope", headers=PM_AUTH,
                          json={"version": 1}).status_code == 404
    assert env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=AUTH,
                          json={"version": 2, "name": "Mine"}).status_code == 403


def test_patch_text_to_notes_only(env):
    c = col(env, name="NYA Draft Response")
    list_on(env, "inc-3", c["key"])
    assert put(env, "first reply", column=c["id"]).status_code == 200
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "type": "notes"})
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "notes" and r.json()["version"] == 2
    assert row_of(rows(env, fields=f"title,{c['key']}"))[c["key"]] == "first reply"
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "type": "notes"})
    assert r.status_code == 409 and r.json()["error"] == "stale_internal_column"
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 2, "type": "text"})
    assert r.status_code == 400 and r.json()["error"] == "type_change_not_allowed"
    ch = col(env, name="Kind", type="choice", options=[{"label": "NMA"}])
    r = env.http.patch(f"{BASE}/internal-columns/{ch['id']}", headers=PM_AUTH,
                       json={"version": 1, "type": "notes"})
    assert r.status_code == 400 and r.json()["error"] == "type_change_not_allowed"
    audit = [a for a in env.store.list_audit(P, 50) if a["action"] == "internal_column_updated"]
    assert audit[0]["detail"]["after"]["type"] == "notes"


# ====================================================================== values

def test_staff_can_set_value_unassigned_principal_cannot(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    r = put(env, "Glen")
    assert r.status_code == 200, r.text
    assert r.json() == {"value": "Glen", "version": 1, "updatedAt": r.json()["updatedAt"],
                        "updatedBy": "Ursula", "internalPeople": {}}
    assert put(env, "Nope", expected=1, headers=PRINCIPAL_AUTH).status_code == 403
    env.store.upsert_member(P, PRINCIPAL.upn, "staff", "admin@nya.com", create_firm_person=True)
    assert put(env, "Pria", expected=1, headers=PRINCIPAL_AUTH).status_code == 200
    a = audits(env, "internal_value_set")[0]["detail"]
    assert (a["column"], a["columnName"], a["view"], a["viewName"]) == (
        "hot", "Hot", "inc-3", "INC 3")
    assert a["rfi"] == R1 and a["rfiNumber"] == "05887"


def test_value_refused_when_view_does_not_list_column(env):
    col(env)
    other = col(env, name="Other", scope="view", viewId="inc-2")
    # the store refuses another view's key on a view: written around it for the test
    env.store._views[P]["inc-3"]["columns"].append({"key": other["key"], "enabled": True})
    r = put(env, "x")
    assert r.status_code == 403 and r.json()["error"] == "column_not_in_view"
    r = put(env, "x", column=other["id"])  # inc-3 lists it, but it belongs to inc-2
    assert r.status_code == 403 and r.json()["error"] == "column_not_in_view"
    assert put(env, "x", column="nope").status_code == 404
    assert put(env, "x", view="nope").status_code == 404
    env.store._views[P]["inc-3"]["columns"].append({"key": "nya:hot", "enabled": False})
    assert put(env, "x").status_code == 200  # listed but hidden: writable


def test_value_refused_for_rfi_outside_all_group_and_ignored(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    for rfi in OUTSIDE:
        r = put(env, "x", rfi=rfi["id"])
        assert r.status_code == 409 and r.json() == {"error": "not_in_view"}, rfi["status"]
    assert put(env, "x", rfi="no-such-rfi").status_code == 404
    assert env.store.count_internal_values(P) == {}
    body = rows(env, fields="title")
    row = row_of(body)
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": R1, "decision": "rejected", "expectedVersion": row["decisionVersion"],
        "signature": row["signature"]})
    assert r.status_code == 200, r.text
    assert put(env, "rejected still counts").status_code == 200


def test_value_refused_on_archived_column(env):
    c = col(env)
    list_on(env, "inc-3", "nya:hot")
    assert env.http.post(f"{BASE}/internal-columns/hot/archive", headers=PM_AUTH,
                         json={"version": c["version"]}).status_code == 200
    r = put(env, "x")
    assert r.status_code == 409 and r.json() == {"error": "column_archived"}


def test_value_invalid_400_codes(env):
    for name, type_ in (("T", "text"), ("D", "date"), ("N", "number"), ("Y", "yesno"),
                        ("C", "choice")):
        c = col(env, name=name, type=type_,
                **({"options": [{"label": "A"}]} if type_ == "choice" else {}))
        list_on(env, "inc-3", c["key"])
    for column, value, code in (("t", "x" * 501, "too_long"), ("d", "2026-02-30", "bad_date"),
                                ("n", True, "bad_number"), ("y", "yes", "bad_yesno"),
                                ("c", "o9", "unknown_option"), ("t", 5, "bad_text")):
        r = put(env, value, column=column)
        assert r.status_code == 400 and r.json() == {"error": code}, (column, value)
    assert env.store.count_internal_values(P) == {}


def test_value_conflict_409_returns_current(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    assert put(env, "Glen").status_code == 200
    r = put(env, "Mine", headers=PM_AUTH)  # read before Ursula's save: expected None
    assert r.status_code == 409
    body = r.json()
    assert (body["error"], body["value"], body["version"], body["updatedBy"]) == (
        "conflict", "Glen", 1, "Ursula")
    assert row_of(rows(env))["nya:hot"] == "Glen"


def test_value_retry_same_value_200(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    first = put(env, "Glen")
    again = put(env, "Glen")  # the first response was lost: still expected None
    assert again.status_code == 200 and again.json() == first.json()
    assert len(audits(env, "internal_value_set")) == 1


def test_value_body_rejects_bool_version_and_oversize_ids(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    assert put(env, "x", expected=True).status_code == 422
    assert put(env, "x", expected=0).status_code == 422
    assert put(env, "x", rfi="r" * 97).status_code == 422  # ids up to 96 (row keys)
    assert put(env, "x", column="Bad Id").status_code == 422
    r = put(env, "x" * 70_000)
    assert r.status_code == 413 and r.json() == {"error": "too_large"}
    assert env.store.count_internal_values(P) == {}


def test_value_via_private_view_audit_has_no_view_name(env):
    col(env)
    mine = new_view(env, AUTH, name="Ursula only", columns=["title", "nya:hot"]).json()
    r = put(env, "x", view=mine["id"])
    assert r.status_code == 200, r.text
    a = audits(env, "internal_value_set")[0]["detail"]
    assert a["view"] is None and a["viewName"] is None and a["columnName"] == "Hot"
    assert "Ursula only" not in json.dumps(env.store.list_audit(P, limit=1000), default=str)


def test_rows_with_internal_keys_roundtrip(env):
    col(env)
    n = col(env, name="Notes", type="notes")
    list_on(env, "inc-3", "nya:hot", n["key"])
    assert put(env, "Glen").status_code == 200
    long = "word " * 100
    assert put(env, long, column=n["id"]).status_code == 200
    row = row_of(rows(env, fields=f"title,nya:hot,{n['key']}"))
    assert row["nya:hot"] == "Glen" and row["_internal"] == {"nya:hot": 1, n["key"]: 1}
    assert len(row[n["key"]]) == ic.NOTES_PREVIEW and row["_internalTrunc"] == [n["key"]]
    full = row_of(rows(env, fields=f"title,nya:hot,{n['key']}", nyaFull="true"))
    assert full[n["key"]] == long.rstrip() and "_internalTrunc" not in full
    assert put(env, None, expected=1).status_code == 200  # cleared: no key, version kept
    row = row_of(rows(env))
    assert "nya:hot" not in row and row["_internal"] == {"nya:hot": 2}


def test_detail_internal_values_lists_disabled_columns(env):
    col(env)
    hidden = col(env, name="Hidden", type="yesno")
    other = col(env, name="Elsewhere", scope="view", viewId="inc-2")
    list_on(env, "inc-3", "nya:hot")
    list_on(env, "inc-3", hidden["key"], enabled=False)
    assert put(env, True, column=hidden["id"]).status_code == 200
    r = env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={R1}", headers=PRINCIPAL_AUTH)
    assert r.status_code == 200, r.text
    fields = r.json()["fields"]
    assert [f["key"] for f in fields] == ["nya:hot", hidden["key"]]
    assert other["key"] not in [f["key"] for f in fields]
    assert fields[0] == {"key": "nya:hot", "name": "Hot", "type": "text", "options": [],
                         "value": None, "version": None, "updatedAt": None, "updatedBy": None}
    assert (fields[1]["value"], fields[1]["version"], fields[1]["updatedBy"]) == (
        True, 1, "Ursula")
    assert env.http.get(f"{BASE}/views/nope/internal-values?rfiId={R1}",
                        headers=AUTH).status_code == 404


def test_detail_internal_values_refuses_unknown_or_unlisted_rfi(env):
    """As the PUT: unknown RFI 404, an RFI the view does not list 409 not_in_view."""
    col(env)
    list_on(env, "inc-3", "nya:hot")
    url = f"{BASE}/views/inc-3/internal-values?rfiId="
    assert env.http.get(url + "no-such-rfi", headers=AUTH).status_code == 404
    for rfi in OUTSIDE:
        r = env.http.get(url + rfi["id"], headers=AUTH)
        assert r.status_code == 409 and r.json() == {"error": "not_in_view"}, rfi["status"]
    assert env.http.get(url + R1, headers=AUTH).status_code == 200


def test_decide_on_view_with_nya_value_returns_value(env):
    col(env)
    c = col(env, name="Type", type="choice", options=[{"label": "NMA"}])
    list_on(env, "inc-3", "nya:hot", c["key"])
    assert put(env, "Glen").status_code == 200
    assert put(env, "o1", column=c["id"]).status_code == 200
    row = row_of(rows(env, fields="title"))
    body = {"rfiId": R1, "decision": "accepted", "expectedVersion": row["decisionVersion"],
            "signature": row["signature"]}
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["row"]["nya:hot"] == "Glen" and r.json()["row"][c["key"]] == "o1"
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json=body)  # stale
    assert r.status_code == 409 and r.json()["error"] == "conflict"
    assert r.json()["row"]["nya:hot"] == "Glen" and r.json()["row"][c["key"]] == "o1"


def test_value_write_does_not_kick_prewarm_or_forget_generation(env, monkeypatch):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    kicks, forgot = [], []
    monkeypatch.setattr(runtime, "forget_generation", forgot.append)
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm",
                        lambda pid, **kw: kicks.append(pid))
    assert put(env, "Glen").status_code == 200
    assert env.http.patch(f"{BASE}/internal-columns/hot", headers=PM_AUTH,
                          json={"version": 1, "name": "Hotter"}).status_code == 200
    assert env.http.post(f"{BASE}/internal-columns/hot/archive", headers=PM_AUTH,
                         json={"version": 2}).status_code == 200
    assert env.http.put(f"{BASE}/log-layouts", headers=PM_AUTH,
                        json={"layouts": []}).status_code == 200
    assert kicks == [] and forgot == []


def test_create_with_add_to_kicks_prewarm(env, monkeypatch):
    forgot = []
    monkeypatch.setattr(runtime, "forget_generation", forgot.append)
    v = env.store.get_view_def(P, "inc-3")
    assert create(env, scope="view", viewId="inc-3",
                  addTo={"viewId": "inc-3", "version": v["version"]}).status_code == 201
    assert forgot == [P]


# ====================================================================== view guards

def test_view_delete_and_make_private_blocked_while_owning_columns(env):
    mine = shared_view(env)
    c = col(env, AUTH, scope="view", viewId=mine["id"])
    r = env.http.delete(f"{BASE}/views/{mine['id']}?version={mine['version']}", headers=AUTH)
    assert r.status_code == 409 and r.json() == {"error": "view_has_internal_columns",
                                                 "columns": ["Hot"]}
    r = env.http.put(f"{BASE}/views/{mine['id']}", headers=AUTH,
                     json={"version": mine["version"], "visibility": "private"})
    assert r.status_code == 409 and r.json()["error"] == "view_has_internal_columns"
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=AUTH,
                         json={"version": 1}).status_code == 200
    assert env.http.delete(f"{BASE}/views/{mine['id']}?version={mine['version']}",
                           headers=AUTH).status_code == 204


def test_view_save_refuses_foreign_and_unknown_internal_keys(env):
    other = col(env, scope="view", viewId="inc-2")
    mine = shared_view(env)
    for key, code in ((other["key"], "foreign_internal_column"),
                      ("nya:nope", "unknown_internal_column")):
        cols = [{"key": "title", "enabled": True}, {"key": key, "enabled": True}]
        r = env.http.put(f"{BASE}/views/{mine['id']}", headers=AUTH,
                         json={"version": mine["version"], "columns": cols})
        assert r.status_code == 400 and r.json() == {"error": code}
        r = new_view(env, AUTH, name=f"New {code}", columns=["title", key])
        assert r.status_code == 400 and r.json() == {"error": code}
    project = col(env, name="Proj")
    r = new_view(env, AUTH, name="Fine", columns=["title", project["key"]])
    assert r.status_code == 201


def test_save_as_drops_foreign_internal_columns_and_reports_names(env):
    owned = col(env, scope="view", viewId="inc-3")
    proj = col(env, name="Proj")
    list_on(env, "inc-3", owned["key"], proj["key"])
    r = new_view(env, AUTH, name="My copy", fromViewId="inc-3", filter=None, columns=None)
    assert r.status_code == 201, r.text
    out = r.json()
    keys = [c["key"] for c in out["columns"]]
    assert owned["key"] not in keys and proj["key"] in keys
    assert out["droppedInternalColumns"] == ["Hot"] and "copiedInternalColumns" not in out
    r = new_view(env, AUTH, name="Unknown", fromViewId="inc-3", columns=["nya:nope"])
    assert r.status_code == 400 and r.json() == {"error": "unknown_internal_column"}


def test_save_as_copy_internal_columns(env):
    owned = col(env, scope="view", viewId="inc-3", name="Type", type="choice",
                options=[{"label": "NMA"}])
    list_on(env, "inc-3", owned["key"])
    put(env, "o1", column=owned["id"])
    r = new_view(env, AUTH, name="Shared copy", visibility="shared", fromViewId="inc-3",
                 filter=None, columns=None, copyInternalColumns=True)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["copiedInternalColumns"] == ["Type"] and out["droppedInternalColumns"] == []
    new_keys = [c["key"] for c in out["columns"] if c["key"].startswith("nya:")]
    assert len(new_keys) == 1 and new_keys[0] != owned["key"]
    copied = next(c for c in env.store.list_internal_columns(P) if c["key"] == new_keys[0])
    assert copied["viewId"] == out["id"] and copied["options"] == owned["options"]
    assert env.store.count_internal_values(P) == {owned["id"]: 1}  # no values copied
    r = new_view(env, AUTH, name="Private copy", fromViewId="inc-3", columns=None,
                 filter=None, copyInternalColumns=True)
    assert r.status_code == 400 and r.json() == {"error": "view_not_shared"}
    r = new_view(env, PRINCIPAL_AUTH, name="P copy", fromViewId="inc-3", columns=None,
                 filter=None, copyInternalColumns=True)
    assert r.status_code == 403


# ====================================================================== archive / restore

def test_archived_list_value_counts_and_missing_view(env):
    mine = shared_view(env)
    c = col(env, AUTH, scope="view", viewId=mine["id"])
    list_on(env, mine["id"], c["key"])
    assert put(env, "Glen", view=mine["id"]).status_code == 200
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=AUTH,
                         json={"version": 1}).status_code == 200
    got = env.http.get(f"{BASE}/internal-columns?all=1", headers=PM_AUTH).json()["columns"]
    one = next(x for x in got if x["id"] == c["id"])
    assert (one["valueCount"], one["viewName"], one["archivedBy"]) == (1, "Team view", "Ursula")
    assert c["id"] not in [x["id"] for x in env.http.get(
        f"{BASE}/internal-columns", headers=PM_AUTH).json()["columns"]]
    v = env.store.get_view_def(P, mine["id"])
    assert env.http.delete(f"{BASE}/views/{mine['id']}?version={v['version']}",
                           headers=AUTH).status_code == 204
    got = env.http.get(f"{BASE}/internal-columns?all=1", headers=PM_AUTH).json()["columns"]
    assert next(x for x in got if x["id"] == c["id"])["viewName"] is None


def test_restore_view_scope_column_of_deleted_view_409(env):
    mine = shared_view(env)
    c = col(env, AUTH, scope="view", viewId=mine["id"])
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=AUTH,
                         json={"version": 1}).status_code == 200
    assert env.http.delete(f"{BASE}/views/{mine['id']}?version={mine['version']}",
                           headers=AUTH).status_code == 204
    r = env.http.post(f"{BASE}/internal-columns/{c['id']}/restore", headers=PM_AUTH,
                      json={"version": 2})
    assert r.status_code == 409 and r.json() == {"error": "view_missing"}
    r = env.http.post(f"{BASE}/internal-columns/{c['id']}/restore", headers=PM_AUTH,
                      json={"version": 1})
    assert r.status_code == 409 and r.json()["error"] == "stale_internal_column"


def _orphan(env, view_id):
    """A live view-scope column left without its view (a path around the store guard)."""
    env.store._views[P].pop(view_id)
    env.store._moved()


def test_patch_archive_column_of_deleted_view_needs_edit_settings(env, clock):
    mine = shared_view(env)
    c = col(env, AUTH, scope="view", viewId=mine["id"])
    _orphan(env, mine["id"])
    assert env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=AUTH,
                          json={"version": 1, "name": "Mine"}).status_code == 403
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "name": "Renamed"})
    assert r.status_code == 200, r.text
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=AUTH,
                         json={"version": 2}).status_code == 403
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=PM_AUTH,
                         json={"version": 2}).status_code == 200
    r = env.http.post(f"{BASE}/internal-columns/{c['id']}/restore", headers=PM_AUTH,
                      json={"version": 3})
    assert r.status_code == 409 and r.json() == {"error": "view_missing"}
    # recreated under the same id: another view, still not the owner
    clock.advance(seconds=5)
    env.store.create_view(P, "rfi", {"id": mine["id"], "name": "Team view again",
                                     "visibility": "shared", "filter": EMPTY, "query": "",
                                     "columns": [], "owner_key": None}, "admin@nya.com")
    r = env.http.post(f"{BASE}/internal-columns/{c['id']}/restore", headers=PM_AUTH,
                      json={"version": 3})
    assert r.status_code == 409 and r.json() == {"error": "view_missing"}
    assert env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=AUTH,
                          json={"version": 3, "name": "X"}).status_code == 403


def test_all_lists_orphaned_view_columns_as_view_deleted(env):
    mine = shared_view(env)
    c = col(env, AUTH, scope="view", viewId=mine["id"])
    _orphan(env, mine["id"])
    plain = env.http.get(f"{BASE}/internal-columns", headers=PM_AUTH).json()["columns"]
    assert c["id"] not in [x["id"] for x in plain]
    got = env.http.get(f"{BASE}/internal-columns?all=1", headers=PM_AUTH).json()["columns"]
    one = next(x for x in got if x["id"] == c["id"])
    assert one["orphaned"] is True and one["viewName"] is None and one["archivedAt"] is None
    assert env.http.post(f"{BASE}/internal-columns/{c['id']}/archive", headers=PM_AUTH,
                         json={"version": 1}).status_code == 200


# ====================================================================== whole-column read

def test_column_values_export_has_numbers_not_ids(env):
    c = col(env, name="Type", type="choice", options=[{"label": "NMA"}])
    list_on(env, "inc-3", c["key"])
    assert put(env, "o1", column=c["id"]).status_code == 200
    r = env.http.get(f"{BASE}/internal-columns/{c['id']}/values", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["values"] == [{"rfiNumber": "05887", "title": fx.RFI_05887["title"],
                               "viewName": None, "value": "o1", "display": "NMA",
                               "updatedAt": body["values"][0]["updatedAt"],
                               "updatedBy": "Ursula"}]
    assert not UUID_RE.search(r.text)
    assert env.http.get(f"{BASE}/internal-columns/{c['id']}/values",
                        headers=AUTH).status_code == 403
    assert env.http.get(f"{BASE}/internal-columns/nope/values",
                        headers=PM_AUTH).status_code == 404


def test_column_values_read_is_audited(env):
    c = col(env)
    list_on(env, "inc-3", c["key"])
    put(env, "Glen")
    env.http.get(f"{BASE}/internal-columns/{c['id']}/values", headers=PM_AUTH)
    a = audits(env, "internal_values_read")
    assert len(a) == 1 and a[0]["detail"] == {"column": "hot", "columnName": "Hot",
                                              "count": 1}


# ====================================================================== who

def test_internal_responses_carry_no_email_or_id(env):
    c = col(env)
    list_on(env, "inc-3", "nya:hot")
    bodies = [put(env, "Glen").json(), put(env, "Late", headers=PM_AUTH).json(),
              env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={R1}",
                           headers=PRINCIPAL_AUTH).json(),
              rows(env, headers=PRINCIPAL_AUTH)]
    for headers in (AUTH, PRINCIPAL_AUTH):
        bodies.append(env.http.get(f"{BASE}/internal-columns", headers=headers).json())
    people = walk_by(bodies)
    assert people and all(isinstance(p, str) for p in people)
    for p in people:
        assert "@" not in p and "|" not in p and not UUID_RE.search(p), p
    # a writer without a display name
    env.store.set_internal_value(P, column_id=c["id"], rfi_id=R1, value="Anon",
                                 expected_version=1, by="oid-x|x@nya.com", by_name=None,
                                 audit={})
    got = env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={R1}", headers=AUTH).json()
    assert got["fields"][0]["updatedBy"] == "A teammate"


# ====================================================================== stamps

def test_refresh_reports_internal_stamp(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")

    def stamp():
        r = env.http.post(f"{BASE}/views/refresh", headers=AUTH)
        assert r.status_code == 200, r.text
        return r.json()["internalStamp"]

    s0 = stamp()
    assert isinstance(s0, str) and s0
    rows(env)
    assert stamp() == s0
    assert put(env, "Glen").status_code == 200
    s1 = stamp()
    assert s1 != s0
    assert put(env, "Glen").status_code == 200  # same-value retry: no write
    assert stamp() == s1
    assert env.http.patch(f"{BASE}/internal-columns/hot", headers=PM_AUTH,
                          json={"version": 1, "name": "Hotter"}).status_code == 200
    assert stamp() != s1


def test_rows_response_carries_internal_stamp(env):
    col(env)
    list_on(env, "inc-3", "nya:hot")
    put(env, "Glen")
    body = rows(env)
    refresh = env.http.post(f"{BASE}/views/refresh", headers=AUTH).json()
    assert body["internalStamp"] == refresh["internalStamp"]
    assert "internalStamp" not in rows(env, fields="title")


# ====================================================================== copy / preset

def test_copy_columns_route(env):
    src = col(env, scope="view", viewId="inc-2", name="Type", type="choice",
              options=[{"label": "NMA"}])
    proj = col(env, name="Proj")
    mine = shared_view(env)
    clash = col(env, AUTH, scope="view", viewId=mine["id"], name="type")
    v = env.store.get_view_def(P, mine["id"])
    url = f"{BASE}/views/{mine['id']}/internal-columns/copy"
    r = env.http.post(url, headers=AUTH, json={"sourceIds": [src["id"]],
                                               "version": v["version"]})
    assert r.status_code == 201 and r.json()["created"] == [] \
        and r.json()["skipped"] == ["Type"]
    assert env.http.post(f"{BASE}/internal-columns/{clash['id']}/archive", headers=AUTH,
                         json={"version": 1}).status_code == 200
    r = env.http.post(url, headers=AUTH, json={"sourceIds": [src["id"], proj["id"]],
                                               "version": v["version"]})
    assert r.status_code == 201, r.text
    out = r.json()
    # a project-scope name is taken on every view: skipped, named
    assert [c["name"] for c in out["created"]] == ["Type"] and out["skipped"] == ["Proj"]
    assert out["created"][0]["options"] == src["options"]
    assert out["view"]["version"] == v["version"] + 1
    # stale, someone else's shared view, an unreadable source
    r = env.http.post(url, headers=AUTH, json={"sourceIds": [src["id"]],
                                               "version": v["version"]})
    assert r.status_code == 409 and r.json()["error"] == "stale_view"
    assert env.http.post(f"{BASE}/views/inc-3/internal-columns/copy", headers=AUTH, json={
        "sourceIds": [src["id"]], "version": 1}).status_code == 403
    assert env.http.post(url, headers=AUTH, json={"sourceIds": ["nope"],
                                                  "version": v["version"] + 1}
                         ).status_code == 404


def test_copy_columns_too_many_409(env, monkeypatch):
    src = col(env, scope="view", viewId="inc-2")
    monkeypatch.setattr(ic, "MAX_COLUMNS", 1)
    v = env.store.get_view_def(P, "inc-3")
    r = env.http.post(f"{BASE}/views/inc-3/internal-columns/copy", headers=PM_AUTH,
                      json={"sourceIds": [src["id"]], "version": v["version"]})
    assert r.status_code == 409 and r.json() == {"error": "too_many_columns"}


def test_preset_route_creates_log_columns_in_one_write(env):
    from backend import log_layouts as LL

    mine = shared_view(env)
    col(env, AUTH, scope="view", viewId=mine["id"], name="hot rfis")
    v = env.store.get_view_def(P, mine["id"])
    url = f"{BASE}/views/{mine['id']}/internal-columns/preset"
    before = len(audits(env, "view_updated"))
    r = env.http.post(url, headers=AUTH, json={"layout": "inc3-log", "version": v["version"]})
    assert r.status_code == 201, r.text
    out = r.json()
    names = [c["name"] for c in LL.preset_columns(LL.INC3_LOG)]
    assert out["skipped"] == ["Hot RFIs"]
    assert [c["name"] for c in out["created"]] == names[1:]
    assert len(audits(env, "view_updated")) == before + 1
    assert out["view"]["version"] == v["version"] + 1
    r = env.http.post(url, headers=AUTH, json={"layout": "inc3-log", "version": v["version"]})
    assert r.status_code == 409 and r.json()["error"] == "stale_view"
    assert env.http.post(f"{BASE}/views/inc-3/internal-columns/preset", headers=AUTH,
                         json={"layout": "inc3-log", "version": 1}).status_code == 403


def test_preset_skips_engr_when_engineer_assigned_exists(env):
    """A project's "Engineer assigned" column fills the log's Engr: adding the log's columns
    never creates an "Engr" next to it, and the layouts list maps Engr to it."""
    ea = col(env, scope="project", name="Engineer assigned")
    mine = shared_view(env)
    url = f"{BASE}/views/{mine['id']}/log-layouts"

    def engr_preset():
        lay = env.http.get(url, headers=AUTH).json()["layouts"][0]
        return lay, next(c for c in lay["presetColumns"] if c["name"] == "Engr")

    # not shown on the view: the export would not read it, so Engr is not covered
    lay, engr = engr_preset()
    assert "Engr" not in lay["mapping"] and engr["onView"] is False
    list_on(env, mine["id"], ea["key"])
    lay, engr = engr_preset()
    assert lay["mapping"]["Engr"] == {"key": ea["key"]} and engr["onView"] is True
    v = env.store.get_view_def(P, mine["id"])
    r = env.http.post(f"{BASE}/views/{mine['id']}/internal-columns/preset", headers=AUTH,
                      json={"layout": "inc3-log", "version": v["version"]})
    assert r.status_code == 201, r.text
    assert "Engr" not in [c["name"] for c in r.json()["created"]]


def test_preset_refused_when_layout_not_enabled(env):
    env.store.set_config(P, "log_layouts", [])
    v = env.store.get_view_def(P, "inc-3")
    for layout in ("inc3-log", "nope"):
        r = env.http.post(f"{BASE}/views/inc-3/internal-columns/preset", headers=PM_AUTH,
                          json={"layout": layout, "version": v["version"]})
        assert r.status_code == 400 and r.json() == {"error": "layout_not_enabled"}
    assert env.store.list_internal_columns(P) == []


# ====================================================================== log layouts

def test_log_layouts_route_only_enabled(env):
    c = col(env, name="Hot RFIs")
    t = col(env, name="Type", type="choice", options=[{"label": "NMA"}])
    s = col(env, name="NYA status")
    list_on(env, "inc-3", c["key"], s["key"])
    list_on(env, "inc-3", t["key"], enabled=False)
    r = env.http.get(f"{BASE}/views/inc-3/log-layouts", headers=AUTH)
    assert r.status_code == 200, r.text
    (lay,) = r.json()["layouts"]
    assert lay["id"] == "inc3-log" and lay["headers"][0] == "Hot RFIs"
    assert lay["mapping"] == {"Hot RFIs": {"key": c["key"]}}
    assert lay["notInLayout"] == ["NYA status", "Type"]
    assert "Engr" in lay["overridable"] and "Hot RFIs" in lay["team"]
    on = {p["name"]: p["onView"] for p in lay["presetColumns"]}
    assert on["Hot RFIs"] is True and on["Addl Notes"] is False
    assert "o1" not in json.dumps(lay)  # option ids never in the layout answer
    env.store.set_config(P, "log_layouts", [])
    assert env.http.get(f"{BASE}/views/inc-3/log-layouts",
                        headers=AUTH).json() == {"layouts": []}
    assert env.http.get(f"{BASE}/views/nope/log-layouts", headers=AUTH).status_code == 404


def test_put_log_layouts_needs_edit_settings_and_audits(env):
    got = env.http.get(f"{BASE}/log-layouts", headers=AUTH).json()
    assert got == {"layouts": [{"id": "inc3-log", "name": "INC 3 log",
                                "description": "UCSF's INC 3 RFI log format",
                                "enabled": True}]}
    gen = env.store.view_generation(P)
    assert env.http.put(f"{BASE}/log-layouts", headers=AUTH,
                        json={"layouts": []}).status_code == 403
    r = env.http.put(f"{BASE}/log-layouts", headers=PM_AUTH, json={"layouts": ["nope"]})
    assert r.status_code == 400 and r.json() == {"error": "unknown_layout"}
    r = env.http.put(f"{BASE}/log-layouts", headers=PM_AUTH, json={"layouts": []})
    assert r.status_code == 200 and r.json()["layouts"][0]["enabled"] is False
    assert env.store.get_config(P, "log_layouts") == []
    (a,) = audits(env, "log_layouts_set")
    assert a["detail"] == {"before": ["inc3-log"], "after": []}
    assert env.store.view_generation(P) == gen


def test_new_project_starts_without_layouts(env):
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": "New"})
    assert r.status_code == 201, r.text
    assert env.store.get_config("new-1", "log_layouts") == []
    assert env.store.get_config(P, "log_layouts") is None  # existing: the INC 3 log


def test_route_errors_name_no_ids(env):
    """Error bodies carry codes and names only (the request's own ids aside)."""
    col(env)
    r = create(env)
    assert r.status_code == 409 and not re.search(r"nya:|oid-", r.text)


# ====================================================================== log layouts per kind (Task 13)

@pytest.fixture
def subenv(clock):
    """A project with Submittals on, a few synced submittals and the seeded submittal views."""
    from tests.test_app_conditions_submittal import _env
    from tests.test_app_submittals import boot
    e = _env(clock)
    boot(e)
    return e


def _audits(env, action):
    return [x for x in env.store.list_audit(P, limit=1000) if x["action"] == action]


def test_rfi_view_never_lists_submittal_layout(subenv):
    subenv.store.set_config(P, "log_layouts", ["inc3-log", "inc3-submittals"])
    rfi = subenv.http.get(f"{BASE}/views/inc-3/log-layouts", headers=AUTH).json()
    sub = subenv.http.get(f"{BASE}/views/sub-inc-3/log-layouts", headers=AUTH).json()
    assert [x["id"] for x in rfi["layouts"]] == ["inc3-log"]
    assert [x["id"] for x in sub["layouts"]] == ["inc3-submittals"]
    assert sub["layouts"][0]["reviewBusinessDays"] == 21
    assert "reviewDays" not in rfi["layouts"][0]
    subenv.store.set_config(P, "log_layouts", None)
    rfi = subenv.http.get(f"{BASE}/views/inc-3/log-layouts", headers=AUTH).json()
    sub = subenv.http.get(f"{BASE}/views/sub-inc-3/log-layouts", headers=AUTH).json()
    assert [x["id"] for x in rfi["layouts"]] == ["inc3-log"]
    assert sub == {"layouts": []}


def test_submittal_preset_columns_kind(subenv):
    subenv.store.set_config(P, "log_layouts", ["inc3-log", "inc3-submittals"])
    v = subenv.store.get_view_def(P, "sub-inc-3")
    r = subenv.http.post(f"{BASE}/views/sub-inc-3/internal-columns/preset", headers=PM_AUTH,
                         json={"layout": "inc3-submittals", "version": v["version"]})
    assert r.status_code == 201, r.text
    created = r.json()["created"]
    assert created and all(c["itemKind"] == "submittal" for c in created)
    v = subenv.store.get_view_def(P, "inc-3")
    r = subenv.http.post(f"{BASE}/views/inc-3/internal-columns/preset", headers=PM_AUTH,
                         json={"layout": "inc3-submittals", "version": v["version"]})
    assert r.status_code == 400 and r.json()["error"] == "layout_other_kind"
    v = subenv.store.get_view_def(P, "sub-inc-3")
    r = subenv.http.post(f"{BASE}/views/sub-inc-3/internal-columns/preset", headers=PM_AUTH,
                         json={"layout": "inc3-log", "version": v["version"]})
    assert r.status_code == 400 and r.json()["error"] == "layout_other_kind"


def test_review_days_setting(subenv):
    """The old `log_review_days` is RFI-layout only: the submittal layout uses the project's
    NYA review time (`/settings/review-days`) and is not listed here."""
    got = subenv.http.get(f"{BASE}/log-review-days?kind=submittal", headers=AUTH).json()
    assert got == {"reviewDays": {}}
    r = subenv.http.put(f"{BASE}/log-review-days?kind=submittal", headers=PM_AUTH,
                        json={"inc3-submittals": 14})
    assert r.status_code == 400 and r.json()["error"] == "unknown_layout"
    assert subenv.store.get_config(P, "log_review_days") is None


def test_old_log_review_days_not_listed_for_submittal_layout(subenv):
    from backend.app_internal import _review_days_json
    assert _review_days_json(subenv.store, P, "submittal") == {"reviewDays": {}}
    assert _review_days_json(subenv.store, P, "rfi") == {"reviewDays": {}}


def test_view_layouts_send_review_business_days(subenv):
    subenv.store.set_config(P, "log_layouts", ["inc3-log", "inc3-submittals"])
    sub = subenv.http.get(f"{BASE}/views/sub-inc-3/log-layouts", headers=AUTH).json()
    assert sub["layouts"][0]["reviewBusinessDays"] == 21
    assert "reviewDays" not in sub["layouts"][0]
    assert subenv.http.put(f"{BASE}/settings/review-days?kind=submittal", headers=PM_AUTH,
                           json={"reviewBusinessDays": 15}).status_code == 200
    sub = subenv.http.get(f"{BASE}/views/sub-inc-3/log-layouts", headers=AUTH).json()
    assert sub["layouts"][0]["reviewBusinessDays"] == 15
    rfi = subenv.http.get(f"{BASE}/views/inc-3/log-layouts", headers=AUTH).json()
    assert "reviewBusinessDays" not in rfi["layouts"][0]
    assert "reviewDays" not in rfi["layouts"][0]


def test_review_days_kind_checks(env):
    assert env.http.get(f"{BASE}/log-review-days?kind=submittal",
                        headers=AUTH).status_code == 404
    assert env.http.get(f"{BASE}/log-review-days?kind=bogus", headers=AUTH).status_code == 400


def test_log_layouts_stays_plain_list(subenv):
    r = subenv.http.put(f"{BASE}/log-layouts?kind=submittal", headers=PM_AUTH,
                        json={"layouts": ["inc3-submittals"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"layouts": [{"id": "inc3-submittals", "name": "Submittals log",
                                     "description": "UCSF's INC 3 Submittals log format",
                                     "enabled": True}]}
    subenv.http.put(f"{BASE}/log-review-days?kind=submittal", headers=PM_AUTH,
                    json={"inc3-submittals": 14})
    stored = subenv.store.get_config(P, "log_layouts")
    assert stored == ["inc3-log", "inc3-submittals"]
    from tests.test_log_layouts import _previous_release_project_layouts
    assert _previous_release_project_layouts(stored) == ["inc3-log"]
    (a,) = _audits(subenv, "log_layouts_set")
    assert a["detail"] == {"before": ["inc3-log"], "after": ["inc3-log", "inc3-submittals"],
                           "itemKind": "submittal"}
    # a layout of the other kind is not accepted on this kind's list
    r = subenv.http.put(f"{BASE}/log-layouts?kind=submittal", headers=PM_AUTH,
                        json={"layouts": ["inc3-log"]})
    assert r.status_code == 400 and r.json() == {"error": "unknown_layout"}


def test_rfi_log_layouts_route_unchanged(subenv):
    subenv.store.set_config(P, "log_layouts", ["inc3-log", "inc3-submittals"])
    got = subenv.http.get(f"{BASE}/log-layouts", headers=AUTH).json()
    assert got == {"layouts": [{"id": "inc3-log", "name": "INC 3 log",
                                "description": "UCSF's INC 3 RFI log format",
                                "enabled": True}]}
    r = subenv.http.put(f"{BASE}/log-layouts", headers=PM_AUTH, json={"layouts": []})
    assert r.status_code == 200
    assert subenv.store.get_config(P, "log_layouts") == ["inc3-submittals"]
    (a,) = _audits(subenv, "log_layouts_set")
    assert a["detail"] == {"before": ["inc3-log", "inc3-submittals"],
                           "after": ["inc3-submittals"]}
    r = subenv.http.put(f"{BASE}/log-layouts", headers=PM_AUTH,
                        json={"layouts": ["inc3-submittals"]})
    assert r.status_code == 400 and r.json() == {"error": "unknown_layout"}


def test_log_layouts_kind_checks(env):
    assert env.http.get(f"{BASE}/log-layouts?kind=submittal", headers=AUTH).status_code == 404
    assert env.http.get(f"{BASE}/log-layouts?kind=bogus", headers=AUTH).status_code == 400


# ====================================================================== Person columns
# people-directory plan Task 5: a Person value is an ordered team of directory ids (first =
# lead); every response carrying one carries `internalPeople` (id -> {label, initials, status}).

DIR_BY = "admin@nya.com"


def _outside(env, name, initials):
    return env.store.add_directory_person(P, "outside_person", name=name, initials=initials,
                                          by=DIR_BY)["id"]


def _inactive(env, pid_):
    env.store.set_directory_active(P, pid_, False, expected_version=None, by=DIR_BY)
    return pid_


def _staff(env, email, name, firm_status=None):
    """A staff person of the project from the NYA list (`firm_status`: inactive | left)."""
    f = env.store.add_firm_person_manual(email=email, name=name, by=DIR_BY)
    env.store.assign_firm_person(P, f["id"], "staff", by=DIR_BY)
    if firm_status is not None:
        env.store.set_firm_status(f["id"], firm_status, expected_version=None, by=DIR_BY)
    return next(p["id"] for p in env.store.list_directory(P) if p.get("firmPersonId") == f["id"])


@pytest.fixture
def penv(env):
    """`env` with a project-scope Person column "Engr" listed on INC 3, three outside people
    (Eleanor Siow ES, Ana Zhou AZ, Jane Doe JD inactive) and HDR, a company."""
    col(env, name="Engr", type="person")
    list_on(env, "inc-3", "nya:engr")
    env.es = _outside(env, "Eleanor Siow", "ES")
    env.az = _outside(env, "Ana Zhou", "AZ")
    env.jane = _inactive(env, _outside(env, "Jane Doe", "JD"))
    env.hdr = env.store.add_directory_person(P, "company", name="HDR", by=DIR_BY)["id"]
    return env


def put_team(env, value, *, expected=None, headers=AUTH, allow=None, rfi=R1):
    body = {"rfiId": rfi, "columnId": "engr", "value": value, "expectedVersion": expected}
    if allow is not None:
        body["allowInactive"] = allow
    return env.http.put(f"{BASE}/views/inc-3/internal-values", headers=headers, json=body)


def _labels(body) -> dict:
    return {k: v["label"] for k, v in body["internalPeople"].items()}


def test_staff_assigns_active_person(penv):
    r = put_team(penv, [penv.es])
    assert r.status_code == 200, r.text
    assert r.json()["value"] == [penv.es] and r.json()["version"] == 1
    assert audits(penv, "inactive_person_assigned") == []
    a = audits(penv, "internal_value_set")[0]["detail"]
    assert (a["before"], a["after"]) == (None, [penv.es])


def test_person_value_must_be_directory_id_of_project(penv):
    other = "other-1"
    penv.store.create_project(other, "Other", "acc", DIR_BY)
    theirs = penv.store.add_directory_person(other, "outside_person", name="Olga Other",
                                             initials="OO", by=DIR_BY)["id"]
    for value in ([theirs], [penv.es, "ffffffffffff"]):
        r = put_team(penv, value)
        assert r.status_code == 400 and r.json() == {"error": "unknown_person"}, value
    r = put_team(penv, ["Eleanor"])
    assert r.status_code == 400 and r.json() == {"error": "unknown_person"}
    assert penv.store.count_internal_values(P) == {}


def test_person_value_is_ordered_list(penv):
    r = put_team(penv, [penv.es, penv.az])
    assert r.json()["value"] == [penv.es, penv.az]
    row = row_of(rows(penv, fields="title,nya:engr"))
    assert row["nya:engr"] == [penv.es, penv.az]
    r = put_team(penv, [penv.az, penv.es], expected=1)  # the lead moved: a change
    assert r.status_code == 200 and r.json()["version"] == 2
    assert r.json()["value"] == [penv.az, penv.es]


def test_bare_string_person_value_normalised_to_list(penv):
    r = put_team(penv, penv.es)
    assert r.status_code == 200 and r.json()["value"] == [penv.es]


def test_person_value_duplicate_and_too_many_refused(penv):
    r = put_team(penv, [penv.es, penv.es])
    assert r.status_code == 400 and r.json() == {"error": "duplicate_person"}
    r = put_team(penv, [f"{i:012x}" for i in range(9)])
    assert r.status_code == 400 and r.json() == {"error": "too_many_people"}


def test_staff_cannot_assign_inactive_even_with_flag(penv):
    for allow in (None, True):
        r = put_team(penv, [penv.jane], allow=allow)
        assert r.status_code == 403, r.text
        assert r.json() == {"error": "person_inactive", "person": {"label": "Jane Doe (JD)"}}
    assert penv.store.count_internal_values(P) == {}
    assert audits(penv, "internal_value_set") == []


def test_pm_without_flag_refused(penv):
    r = put_team(penv, [penv.jane], headers=PM_AUTH)
    assert r.status_code == 403 and r.json()["error"] == "person_inactive"


def test_pm_assigns_inactive_with_flag_audited(penv):
    r = put_team(penv, [penv.es, penv.jane], headers=PM_AUTH, allow=True)
    assert r.status_code == 200, r.text
    assert r.json()["internalPeople"][penv.jane] == {
        "label": "Jane Doe (JD)", "initials": "JD", "status": "inactive"}
    got = audits(penv, "inactive_person_assigned")
    assert len(got) == 1
    d = got[0]["detail"]
    assert (d["person"], d["status"], d["column"], d["rfi"], d["rfiNumber"]) == (
        penv.jane, "inactive", "engr", R1, "05887")


def test_left_and_firm_inactive_people_refused_without_flag(penv):
    former = _staff(penv, "fred.former@nya.com", "Fred Former", "left")
    resting = _staff(penv, "ida.idle@nya.com", "Ida Idle", "inactive")
    r = put_team(penv, [former], headers=PM_AUTH)
    assert r.status_code == 403 and r.json()["error"] == "person_former"
    r = put_team(penv, [resting], headers=PM_AUTH)
    assert r.status_code == 403
    assert r.json()["error"] == "person_inactive" and r.json()["scope"] == "firm"
    r = put_team(penv, [former, resting], headers=PM_AUTH, allow=True)
    assert r.status_code == 200, r.text
    assert {a["detail"]["status"] for a in audits(penv, "inactive_person_assigned")} == {
        "former", "firm_inactive"}
    assert r.json()["internalPeople"][former]["status"] == "former"


def test_anyone_can_clear_inactive_value(penv):
    assert put_team(penv, [penv.jane], headers=PM_AUTH, allow=True).status_code == 200
    r = put_team(penv, [], expected=1)  # Staff, no flag
    assert r.status_code == 200 and r.json()["value"] is None
    assert r.json()["internalPeople"] == {}


def test_resave_same_inactive_value_no_audit(penv):
    assert put_team(penv, [penv.jane], headers=PM_AUTH, allow=True).status_code == 200
    n = (len(audits(penv, "internal_value_set")), len(audits(penv, "inactive_person_assigned")))
    r = put_team(penv, [penv.jane], expected=1)  # Staff re-saves the stored team: no-op
    assert r.status_code == 200 and r.json()["version"] == 1
    assert (len(audits(penv, "internal_value_set")),
            len(audits(penv, "inactive_person_assigned"))) == n


def test_staff_keeps_existing_inactive_person_when_adding_active(penv):
    assert put_team(penv, [penv.jane], headers=PM_AUTH, allow=True).status_code == 200
    r = put_team(penv, [penv.jane, penv.es], expected=1)
    assert r.status_code == 200, r.text
    assert r.json()["value"] == [penv.jane, penv.es]
    assert len(audits(penv, "inactive_person_assigned")) == 1  # only the PM's


def test_staff_cannot_add_inactive_to_team(penv):
    assert put_team(penv, [penv.es]).status_code == 200
    r = put_team(penv, [penv.es, penv.jane], expected=1)
    assert r.status_code == 403 and r.json()["error"] == "person_inactive"
    assert penv.store.get_internal_cell(P, ["engr"], R1)["engr"]["value"] == [penv.es]


def test_person_cell_respects_the_cell_lock(penv):
    from tests.test_app_live import S3, acquire

    assert acquire(penv, column="engr", session=S3, headers=PM_AUTH).status_code == 200
    r = put_team(penv, [penv.es])
    assert r.status_code == 423 and r.json()["error"] == "locked"
    assert penv.store.count_internal_values(P) == {}


# ---------------------------------------------------------------- carriers of internalPeople

def test_rows_response_has_internal_people(penv):
    assert put_team(penv, [penv.es, penv.hdr]).status_code == 200
    body = rows(penv, fields="title,nya:engr,nya:hot")
    assert row_of(body)["nya:engr"] == [penv.es, penv.hdr]
    assert _labels(body) == {penv.es: "Eleanor Siow (ES)", penv.hdr: "HDR"}
    assert body["internalPeople"][penv.es]["status"] == "active"
    assert rows(penv, fields="title,nya:hot")["internalPeople"] == {}


def test_decision_response_has_internal_people(penv):
    assert put_team(penv, [penv.az]).status_code == 200
    row = row_of(rows(penv, fields="title"))
    body = {"rfiId": R1, "decision": "accepted", "expectedVersion": row["decisionVersion"],
            "signature": row["signature"]}
    r = penv.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["row"]["nya:engr"] == [penv.az]
    assert _labels(r.json()) == {penv.az: "Ana Zhou (AZ)"}
    r = penv.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json=body)  # stale
    assert r.status_code == 409 and _labels(r.json()) == {penv.az: "Ana Zhou (AZ)"}


def test_detail_read_has_internal_people(penv):
    assert put_team(penv, [penv.es]).status_code == 200
    r = penv.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={R1}", headers=AUTH)
    assert r.status_code == 200, r.text
    field = next(f for f in r.json()["fields"] if f["key"] == "nya:engr")
    assert field["type"] == "person" and field["value"] == [penv.es]
    assert _labels(r.json()) == {penv.es: "Eleanor Siow (ES)"}


def test_put_200_has_internal_people(penv):
    r = put_team(penv, [penv.az, penv.es])
    assert _labels(r.json()) == {penv.az: "Ana Zhou (AZ)", penv.es: "Eleanor Siow (ES)"}


def test_put_409_has_internal_people_for_theirs(penv):
    assert put_team(penv, [penv.az], headers=PM_AUTH).status_code == 200
    r = put_team(penv, [penv.es])  # expected None: the PM wrote first
    assert r.status_code == 409 and r.json()["error"] == "conflict"
    assert r.json()["value"] == [penv.az] and r.json()["updatedBy"] == "Pam"
    assert _labels(r.json()) == {penv.az: "Ana Zhou (AZ)"}


def test_archived_values_export_display_is_name_initials_with_status(penv):
    assert put_team(penv, [penv.es, penv.jane], headers=PM_AUTH, allow=True).status_code == 200
    r = penv.http.get(f"{BASE}/internal-columns/engr/values", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    v = body["values"][0]
    assert v["value"] == [penv.es, penv.jane]
    assert v["display"] == "Eleanor Siow (ES); Jane Doe (JD) (inactive)"
    assert set(body["internalPeople"]) == {penv.es, penv.jane}
    assert all(i not in v["display"] for i in (penv.es, penv.jane))


# ====================================================================== Text -> Person (5b)
# Same-name Text "Engr" columns (one per INC view) become one project-wide Person column.

R2 = fx.RFI_05891["id"]
CONVERT = f"{BASE}/internal-columns/convert-to-person"


def _text(env, column, rfi, text):
    env.store.set_internal_value(P, column_id=column, rfi_id=rfi, value=text,
                                 expected_version=None, by="pm|pm@nya.com", by_name="Pam",
                                 audit={"column": column, "rfi": rfi}, ignore_locks=True)


@pytest.fixture
def cenv(env):
    """View-scope Text "Engr" in INC 2 and INC 3 (listed there), people ES, AZ, AG."""
    env.c2 = col(env, name="Engr", scope="view", viewId="inc-2")
    env.c3 = col(env, name="Engr", scope="view", viewId="inc-3")
    list_on(env, "inc-2", env.c2["key"])
    list_on(env, "inc-3", env.c3["key"], enabled=False)
    env.es = _outside(env, "Eleanor Siow", "ES")
    env.az = _outside(env, "Ana Zhou", "AZ")
    env.ag = _outside(env, "Al Green", "AG")
    return env


def convert(env, cols=None, headers=PM_AUTH, **body):
    cols = cols if cols is not None else [env.c2, env.c3]
    current = {c["id"]: c for c in env.store.list_internal_columns(P, include_archived=True)}
    return env.http.post(CONVERT, headers=headers, json={
        "columnIds": [c["id"] for c in cols],
        "versions": {c["id"]: current[c["id"]]["version"] for c in cols}, **body})


def test_convert_preview_writes_and_audits_nothing(cenv):
    _text(cenv, cenv.c2["id"], R1, "AG, AZ")
    _text(cenv, cenv.c3["id"], R1, "ag,az")
    _text(cenv, cenv.c2["id"], R2, "JB w/ XQ")
    _text(cenv, cenv.c2["id"], R3, "ES")
    _text(cenv, cenv.c3["id"], R3, "AZ")
    before = len(cenv.store.list_audit(P, limit=10_000))
    cols_before = cenv.store.list_internal_columns(P, include_archived=True)
    r = convert(cenv)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Engr"
    assert body["sources"] == [{"viewName": "INC 2", "values": 3},
                               {"viewName": "INC 3", "values": 2}]
    assert body["counts"]["matched"] == 1 and body["counts"]["unmatched"] == 1
    assert body["counts"]["conflicting"] == 1
    by_number = {row["rfiNumber"]: row for row in body["rows"]}
    assert by_number["05891"]["result"] == "unmatched"
    assert {p["text"] for p in by_number["05891"]["failedParts"]} == {"JB", "XQ"}
    assert by_number["05819"]["texts"] == [{"viewName": "INC 2", "text": "ES"},
                                           {"viewName": "INC 3", "text": "AZ"}]
    assert [t["text"] for t in body["unmatchedTexts"]] == ["JB", "XQ"]
    assert set(body["internalPeople"]) == {cenv.ag, cenv.az}
    assert len(cenv.store.list_audit(P, limit=10_000)) == before
    assert cenv.store.list_internal_columns(P, include_archived=True) == cols_before


def test_convert_writes_one_person_column(cenv):
    _text(cenv, cenv.c2["id"], R1, "AG, AZ")
    _text(cenv, cenv.c3["id"], R1, "AG, AZ")
    _text(cenv, cenv.c2["id"], R2, "XQ")
    preview = convert(cenv).json()
    r = convert(cenv, valuesHash=preview["valuesHash"], confirm=True)
    assert r.status_code == 201, r.text
    body = r.json()
    column = body["column"]
    assert column["type"] == "person" and column["scope"] == "project"
    assert column["name"] == "Engr"
    assert column["convertedFrom"] == [{"columnId": cenv.c2["id"], "viewName": "INC 2"},
                                       {"columnId": cenv.c3["id"], "viewName": "INC 3"}]
    cell = cenv.store.get_internal_cell(P, [column["id"]], R1)[column["id"]]
    assert cell["value"] == [cenv.ag, cenv.az]
    assert cenv.store.get_internal_cell(P, [column["id"]], R2) == {}
    cols3 = cenv.store.get_view_def(P, "inc-3")["columns"]
    keys = [c["key"] for c in cols3]
    at = keys.index(cenv.c3["key"])
    assert keys[at + 1] == column["key"] and cols3[at + 1]["enabled"] is False
    listed = cenv.http.get(f"{BASE}/internal-columns?all=1", headers=PM_AUTH).json()["columns"]
    person = next(c for c in listed if c["id"] == column["id"])
    assert person["convertedFrom"][0]["viewName"] == "INC 2"
    assert all(c["archivedAt"] for c in listed if c["id"] in (cenv.c2["id"], cenv.c3["id"]))
    plain = cenv.http.get(f"{BASE}/internal-columns", headers=AUTH).json()["columns"]
    assert next(c for c in plain if c["id"] == column["id"])["convertedFrom"]
    summary = audits(cenv, "internal_column_converted")[0]["detail"]
    assert summary["matched"] == 1
    assert summary["unmatched"] == [{"rfiNumber": "05891", "text": "XQ"}]


def test_convert_needs_edit_settings_and_manage_members(cenv):
    for headers in (AUTH, PRINCIPAL_AUTH):
        assert convert(cenv, headers=headers).status_code == 403
    assert convert(cenv, headers=ADMIN_AUTH).status_code == 200


def test_convert_refused_for_non_text(cenv):
    num = col(cenv, name="Count", type="number")
    r = convert(cenv, [num])
    assert r.status_code == 400
    assert r.json() == {"error": "not_text_column", "column": {"name": "Count"}}


def test_convert_names_differ_400(cenv):
    other = col(cenv, name="Owner", scope="view", viewId="inc-4")
    r = convert(cenv, [cenv.c2, other])
    assert r.status_code == 400 and r.json()["error"] == "names_differ"


def test_convert_left_out_column_409_named(cenv):
    col(cenv, name="engr", type="choice", scope="view", viewId="inc-4")
    r = convert(cenv)
    assert r.status_code == 409
    assert r.json() == {"error": "same_name_column_left_out",
                        "columns": [{"name": "engr", "type": "choice", "viewName": "INC 4"}]}


def test_convert_refused_without_people(env, monkeypatch):
    c = col(env, name="Engr")
    monkeypatch.setattr(env.store, "list_directory", lambda pid: [])
    r = convert(env, [c])
    assert r.status_code == 400 and r.json()["error"] == "no_people"


def test_convert_stale_preview_409(cenv):
    _text(cenv, cenv.c2["id"], R1, "ES")
    preview = convert(cenv).json()
    _text(cenv, cenv.c2["id"], R2, "AZ")
    r = convert(cenv, valuesHash=preview["valuesHash"], confirm=True)
    assert r.status_code == 409 and r.json() == {"error": "stale_preview"}
    assert all(c["archivedAt"] is None
               for c in cenv.store.list_internal_columns(P, include_archived=True))


def test_convert_stale_column_version_409_names_view(cenv):
    r = cenv.http.post(CONVERT, headers=PM_AUTH, json={
        "columnIds": [cenv.c2["id"], cenv.c3["id"]],
        "versions": {cenv.c2["id"]: 1, cenv.c3["id"]: 7}})
    assert r.status_code == 409 and r.json()["error"] == "stale_internal_column"
    assert r.json()["viewName"] == "INC 3"


def test_convert_needs_values_hash(cenv):
    assert convert(cenv, confirm=True).status_code == 400


def test_convert_response_has_no_ids(cenv):
    _text(cenv, cenv.c2["id"], R1, "ES")
    _text(cenv, cenv.c3["id"], R1, "AZ")
    _text(cenv, cenv.c2["id"], R2, "AG")
    preview = convert(cenv).json()
    done = convert(cenv, valuesHash=preview["valuesHash"], confirm=True).json()
    for body in (preview, done):
        text = json.dumps({k: v for k, v in body.items()
                           if k not in ("internalPeople", "column", "valuesHash")})
        for secret in (cenv.es, cenv.az, cenv.ag, R1, R2, cenv.c2["id"], cenv.c3["id"]):
            assert secret not in text, secret


def test_convert_prewarms_only_on_confirm():
    assert runtime._NO_PREWARM.match("internal-columns/hot")
    assert not runtime._NO_PREWARM.match("internal-columns/convert-to-person")
    assert not runtime._adds_to_view(b'{"confirm": false}', "confirm")
    assert runtime._adds_to_view(b'{"confirm": true}', "confirm")
    assert runtime._BODY_DECIDES["internal-columns/convert-to-person"] == "confirm"


# ====================================================================== converted texts (Task 9)
# The INC 3 log's "Engr" for RFIs left unassigned by the convert: the old Text values.

def converted_texts(env, column_id, view="inc-3", headers=AUTH):
    q = f"?view={view}" if view is not None else ""
    return env.http.get(f"{BASE}/internal-columns/{column_id}/converted-texts{q}",
                        headers=headers)


def _converted(cenv):
    preview = convert(cenv).json()
    r = convert(cenv, valuesHash=preview["valuesHash"], confirm=True)
    assert r.status_code == 201, r.text
    return r.json()["column"]


def test_converted_texts_only_unassigned_rfis(cenv):
    _text(cenv, cenv.c2["id"], R1, "AG, AZ")       # matched: gets a team, no old text
    _text(cenv, cenv.c2["id"], R2, "JB w/ XQ")     # unmatched: keeps its old text
    _text(cenv, cenv.c2["id"], R3, "ES")           # conflicting: one text per view
    _text(cenv, cenv.c3["id"], R3, "AZ")
    person = _converted(cenv)
    r = converted_texts(cenv, person["id"], view="inc-3")
    assert r.status_code == 200, r.text
    texts = r.json()["texts"]
    assert set(texts) == {R2, R3}
    assert texts[R2] == [{"viewName": "INC 2", "text": "JB w/ XQ", "thisView": False}]
    # this view's source first
    assert texts[R3] == [{"viewName": "INC 3", "text": "AZ", "thisView": True},
                         {"viewName": "INC 2", "text": "ES", "thisView": False}]
    # once a team is assigned the old text is no longer answered
    cenv.store.set_internal_value(P, column_id=person["id"], rfi_id=R2, value=[cenv.es],
                                  expected_version=None, by="pm|pm@nya.com", by_name="Pam",
                                  audit={"column": person["id"], "rfi": R2}, ignore_locks=True)
    again = converted_texts(cenv, person["id"]).json()["texts"]
    assert set(again) == {R3}
    # no person, column or email in the body beyond the RFI id keys
    text = json.dumps([v for v in again.values()])
    for secret in (cenv.es, cenv.az, cenv.c2["id"], cenv.c3["id"], "@nya.com"):
        assert secret not in text


def test_converted_texts_not_converted_column_400(cenv):
    plain = col(cenv, name="Owner", type="person")
    r = converted_texts(cenv, plain["id"])
    assert r.status_code == 400 and r.json() == {"error": "not_converted_column"}
    r = converted_texts(cenv, cenv.c2["id"])
    assert r.status_code == 400 and r.json() == {"error": "not_converted_column"}
    assert converted_texts(cenv, "nope").status_code == 404


def test_converted_texts_needs_view(cenv):
    _text(cenv, cenv.c2["id"], R2, "XQ")
    person = _converted(cenv)
    r = converted_texts(cenv, person["id"], view=None)
    assert r.status_code == 400 and r.json() == {"error": "view_required"}
    assert converted_texts(cenv, person["id"], view="no-such-view").status_code == 404


# ====================================================================== column tally (Task 9b)
# GET /views/{v}/column-tally: the "Engr" strip over the view's "With NYA now" group.

def tally(env, view="inc-3", headers=AUTH, **params):
    return env.http.get(f"{BASE}/views/{view}/column-tally", headers=headers, params=params)


def _with_nya(env, view="inc-3") -> dict:
    return rows(env, view=view, fields="title", group="with_nya")


def _status_col(env) -> dict:
    c = col(env, name="NYA status", type="choice",
            options=[{"label": "Ready for PM review"}, {"label": "DPOR reviewed"},
                     {"label": "Old"}])
    list_on(env, "inc-3", c["key"])
    return c


def test_column_tally_route_permissions(penv):
    from tests.test_app import OUTSIDER_AUTH

    r = tally(penv, person="engr")
    assert r.status_code == 200, r.text
    assert r.json()["person"]["column"] == {"name": "Engr"}
    assert tally(penv, headers=OUTSIDER_AUTH, person="engr").status_code in (403, 404)
    assert tally(penv, view="no-such-view", person="engr").status_code == 404


def test_column_tally_wrong_type_400(penv):
    col(penv)  # "hot", a Text column
    status = _status_col(penv)
    assert tally(penv).json() == {"error": "column_required"}
    for params, code in (({"person": "hot"}, "not_person_column"),
                         ({"person": status["id"]}, "not_person_column"),
                         ({"person": "nope"}, "not_person_column"),
                         ({"status": "engr"}, "not_choice_column"),
                         ({"status": "hot"}, "not_choice_column"),
                         ({"person": "engr", "status": "hot"}, "not_choice_column")):
        r = tally(penv, **params)
        assert r.status_code == 400 and r.json() == {"error": code}, params
    # a view-scope Choice column of another view is not listable on INC 3
    other = col(penv, name="Own", type="choice", scope="view", viewId="inc-2",
                options=[{"label": "A"}])
    r = tally(penv, status=other["id"])
    assert r.status_code == 400 and r.json() == {"error": "not_choice_column"}
    r = penv.http.post(f"{BASE}/internal-columns/{status['id']}/archive", headers=PM_AUTH,
                       json={"version": status["version"]})
    assert r.status_code == 200, r.text
    assert tally(penv, status=status["id"]).json() == {"error": "not_choice_column"}


def test_column_tally_preparing_202(penv, monkeypatch):
    from backend.views import ViewService

    monkeypatch.setattr(ViewService, "group_items", lambda self, view, user, group=None: None)
    r = tally(penv, person="engr")
    assert r.status_code == 202 and r.json() == {"preparing": True}


def _decide_reject(env, view="inc-3") -> str:
    body = _with_nya(env, view)
    row = body["review"][0]
    r = env.http.post(f"{BASE}/views/{view}/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "rejected",
        "expectedVersion": row.get("decisionVersion"), "signature": row["signature"]})
    assert r.status_code == 200, r.text
    return row["id"]


def test_column_tally_counts_match_group(penv):
    status = _status_col(penv)
    rejected = _decide_reject(penv)
    body = _with_nya(penv)
    listed = [r["id"] for b in ("items", "review") for r in body[b]]
    assert rejected in {r["id"] for r in body["rejected"]} and len(listed) >= 2
    badge = body["groupCounts"]["with_nya"]
    a, b = listed[0], listed[1]
    assert put_team(penv, [penv.es, penv.az], rfi=a).status_code == 200
    assert put_team(penv, [penv.az], rfi=b).status_code == 200
    assert put(penv, "o1", rfi=a, column=status["id"]).status_code == 200
    assert put(penv, "o2", rfi=rejected, column=status["id"]).status_code == 200  # not listed
    out = tally(penv, person="engr", status=status["id"]).json()
    assert out["groupTotal"] == len(set(listed)) != badge
    p = out["person"]
    by_name = {x["label"]: x for x in p["people"]}
    es, az = by_name["Eleanor Siow (ES)"], by_name["Ana Zhou (AZ)"]
    assert a in es["rfiIds"] + es["answeredIds"]  # a team of two: under both
    assert a in az["rfiIds"] + az["answeredIds"] and b in az["rfiIds"] + az["answeredIds"]
    union = set(p["unassigned"]["rfiIds"] + p["unassigned"]["answeredIds"])
    for x in p["people"] + ([p["unknown"]] if "unknown" in p else []):
        union |= set(x["rfiIds"] + x["answeredIds"])
    assert union == set(listed) and rejected not in union
    s = out["status"]
    assert [o["label"] for o in s["options"]] == ["Ready for PM review", "DPOR reviewed", "Old"]
    total = (sum(o["count"] for o in s["options"]) + s["noValue"]["count"]
             + s.get("unknown", {}).get("count", 0))
    assert total == out["groupTotal"]
    assert s["options"][0]["rfiIds"] == [a] and s["options"][1]["count"] == 0
    assert "internalPeople" not in out  # labels are on the entries; no identity map


def test_column_tally_overdue_summary(penv):
    stored = next(r for r in fx.real_rfis() if r["id"] == R1)
    penv.store.upsert_detail_rows(P, [{**stored, "dueDate": "2020-01-01"}])
    listed = [r["id"] for b in ("items", "review") for r in _with_nya(penv)[b]]
    assert R1 in listed
    assert put_team(penv, [penv.es, penv.az], rfi=R1).status_code == 200
    out = tally(penv, person="engr").json()
    od = out["person"]["overdue"]
    assert od["count"] == 1 and od["rfiIds"] == [R1]  # a team of two: counted once
    assert od["daysLate"][R1] >= 1 and od["oldestDays"] == od["daysLate"][R1]
    text = json.dumps(out)
    for secret in (penv.es, penv.az, penv.hdr, "engr", "2020-01-01"):
        assert secret not in text


def test_column_tally_no_ids_outside_rfi_lists(penv):
    status = _status_col(penv)
    listed = [r["id"] for b in ("items", "review") for r in _with_nya(penv)[b]]
    assert put_team(penv, [penv.es, penv.hdr], rfi=listed[0]).status_code == 200
    assert put(penv, "o2", rfi=listed[0], column=status["id"]).status_code == 200
    out = tally(penv, person="engr", status=status["id"]).json()
    ids = set(listed) | {penv.es, penv.hdr, "o1", "o2", "o3", "engr", status["id"]}
    allowed_lists = {"rfiIds", "overdueIds", "answeredIds"}

    def walk(obj, key=None):
        if isinstance(obj, dict):
            for k, v in obj.items():
                assert k not in ids, k  # no id as a key either
                walk(v, k)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, key)
        elif isinstance(obj, str):
            assert obj not in ids or key in allowed_lists, (key, obj)

    walk(out)
    assert [p["key"] for p in out["person"]["people"]] == ["p1", "p2"]  # response-local
    assert "internalPeople" not in out


def test_column_tally_status_without_person_column(env):
    status = _status_col(env)
    listed = [r["id"] for b in ("items", "review") for r in _with_nya(env)[b]]
    assert put(env, "o1", rfi=listed[0], column=status["id"]).status_code == 200
    out = tally(env, status=status["id"]).json()
    assert "person" not in out and "internalPeople" not in out
    assert out["status"]["column"] == {"name": "NYA status"}
    assert out["status"]["options"][0]["count"] == 1
    assert out["status"]["noValue"]["count"] == out["groupTotal"] - 1


def test_column_tally_no_account_warns(penv, monkeypatch):
    from backend.app_internal import TALLY_NO_ACCOUNT
    from backend.people_tally import Ball
    from backend.views import ViewService

    real = ViewService.group_items

    def no_account(self, view, user, group="with_nya"):
        got = real(self, view, user, group)
        return type(got)(got.items, got.built, got.warnings, Ball(user_id=None))

    monkeypatch.setattr(ViewService, "group_items", no_account)
    out = tally(penv, person="engr").json()
    assert TALLY_NO_ACCOUNT in out["warnings"]
    assert out["person"]["answeredWaiting"]["count"] == 0


def test_item_id_max_96(env):
    """Submittal table rows are keyed `<id>~<revision>`: item ids up to 96 characters pass
    the body and the detail query (then answered as any unknown item), 97 is refused."""
    col(env)
    list_on(env, "inc-3", "nya:hot")
    key = "s" * 88 + "~12"  # 91 characters
    assert put(env, "x", rfi=key).status_code not in (422,)
    assert put(env, "x", rfi="s" * 97).status_code == 422
    ok = env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={key}", headers=AUTH)
    assert ok.status_code != 422
    long = env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={'s' * 97}", headers=AUTH)
    assert long.status_code == 422


def test_internal_value_audit_names_revision(clock):
    """A value written on an earlier revision row names that row in the audit:
    "03 30 00-12 rev 2", never the row key."""
    import dataclasses

    from backend import sync_submittals as ss
    from backend.submittal_revisions import row_key
    from backend.sync import NO_PICK_CHECK
    from tests.test_app_submittals import SID, _two_revisions, create, list_on, put
    from tests.test_sync_submittals import NYA_U, rev, task
    env = _two_revisions(clock)
    # a third round, the item numbered as ACC spec-section numbers look
    src = env.src
    src.records[SID] = dataclasses.replace(src.records[SID], number="03 30 00-12", revision=3)
    src.revs[SID] = (rev(1, [task("user", NYA_U, "completed")]),
                     rev(2, [task("user", NYA_U, "completed")]),
                     rev(3, [task("user", NYA_U, "in_progress")]))
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=env.clock)
    assert res["status"] in ("ok", "warning"), res
    assert create(env, itemKind="submittal").status_code == 201
    list_on(env, "sub-inc-3", "nya:engr")
    key = row_key(SID, 2)
    w = put(env, "AB", item=key)
    assert w.status_code == 200, w.text
    [audit] = _audits(env, "internal_value_set")
    assert audit["detail"]["rfi"] == key
    assert audit["detail"]["itemNumber"] == "03 30 00-12 rev 2"


def test_patch_autofill_rule(env, monkeypatch):
    from backend import autofill

    started = []
    monkeypatch.setattr(autofill, "start_background", lambda *a: started.append(a))
    c = col(env, name="Reference detail", scope="project", viewId=None)
    url = f"{BASE}/internal-columns/{c['id']}"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": 1,
                                                   "autofill": {"rule": "detail_refs"}})
    assert r.status_code == 200, r.text
    assert r.json()["autofill"] == {"rule": "detail_refs", "v": 1}
    assert len(started) == 1 and started[0][2] == c["id"]  # the pass runs at once
    assert started[0][0] is env.store  # in-memory: one store serves requests and syncs
    r = env.http.patch(url, headers=PM_AUTH, json={"version": 2, "name": "Ref detail"})
    assert len(started) == 1
    assert r.json()["autofill"] == {"rule": "detail_refs", "v": 1}  # absent = unchanged
    r = env.http.patch(url, headers=PM_AUTH, json={"version": 3,
                                                   "autofill": {"rule": "attachments"}})
    assert r.status_code == 400 and r.json()["error"] == "autofill_wrong_type"
    r = env.http.patch(url, headers=PM_AUTH, json={"version": 3, "autofill": None})
    assert r.status_code == 200 and r.json()["autofill"] is None


def test_patch_autofill_rule_runs_on_the_sync_store(env, monkeypatch):
    """The whole-column pass reads every candidate RFI in one query: on Postgres the request
    pool's statement timeout cancels it, so the route hands it the sync store."""
    from backend import autofill

    started = []
    monkeypatch.setattr(autofill, "start_background", lambda *a: started.append(a))
    sync_store = object()
    env.app.state.sync_store = sync_store
    c = col(env, name="Reference detail", scope="project", viewId=None)
    r = env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                       json={"version": 1, "autofill": {"rule": "detail_refs"}})
    assert r.status_code == 200, r.text
    assert [a[0] for a in started] == [sync_store]


def test_autofill_suggestions_and_dismiss(env, monkeypatch):
    from backend import autofill

    monkeypatch.setattr(autofill, "start_background", lambda *a: None)
    c = col(env, name="Reference detail", scope="project", viewId=None)
    list_on(env, "inc-3", c["key"])
    url = f"{BASE}/views/inc-3/internal-values/dismiss"
    body = {"rfiId": R1, "columnId": c["id"], "values": ["1/S1.1"]}
    r = env.http.post(url, headers=AUTH, json=body)
    assert r.status_code == 400 and r.json()["error"] == "no_autofill_rule"
    env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                   json={"version": 1, "autofill": {"rule": "detail_refs"}})
    title = row_of(rows(env, fields=f"title,{c['key']}"))["title"]
    assert put(env, "typed", column=c["id"]).status_code == 200
    monkeypatch.setattr(autofill, "compute", lambda rule, data, view, derived: "1/S1.1; 2/S2.2")
    got = row_of(rows(env, fields=f"title,{c['key']}"))
    assert got["_suggest"] == {c["key"]: ["1/S1.1", "2/S2.2"]}, title
    r = env.http.post(url, headers=AUTH, json=body)
    assert r.status_code == 200 and r.json() == {"dismissed": 1}
    got = row_of(rows(env, fields=f"title,{c['key']}"))
    assert got["_suggest"] == {c["key"]: ["2/S2.2"]}


def test_detail_values_carry_autofill_suggestions(env, monkeypatch):
    """The detail panel's read lists a person-written cell's suggestions (minus dismissed
    ones) as `suggest`, as the table's `_suggest`; other fields carry none."""
    from backend import autofill

    monkeypatch.setattr(autofill, "start_background", lambda *a: None)
    c = col(env, name="Reference detail", scope="project", viewId=None)
    list_on(env, "inc-3", c["key"])
    env.http.patch(f"{BASE}/internal-columns/{c['id']}", headers=PM_AUTH,
                   json={"version": 1, "autofill": {"rule": "detail_refs"}})
    assert put(env, "typed", column=c["id"]).status_code == 200
    monkeypatch.setattr(autofill, "compute", lambda rule, data, view, derived: "1/S1.1; 2/S2.2")
    url = f"{BASE}/views/inc-3/internal-values?rfiId={R1}"

    def field():
        got = env.http.get(url, headers=AUTH)
        assert got.status_code == 200, got.text
        return next(f for f in got.json()["fields"] if f["key"] == c["key"])

    assert field()["suggest"] == ["1/S1.1", "2/S2.2"]
    env.http.post(f"{BASE}/views/inc-3/internal-values/dismiss", headers=AUTH,
                  json={"rfiId": R1, "columnId": c["id"], "values": ["1/S1.1"]})
    assert field()["suggest"] == ["2/S2.2"]
    env.http.post(f"{BASE}/views/inc-3/internal-values/dismiss", headers=AUTH,
                  json={"rfiId": R1, "columnId": c["id"], "values": ["2/S2.2"]})
    assert "suggest" not in field()


def test_files_put_takes_only_the_rfis_stored_files(env):
    """A Files write may add only refs among the row's RFI's stored ACC files (named as
    stored); a ref of another RFI or a made-up one -> 400 unknown_file. Refs already in the
    cell stay even once ACC no longer lists them."""
    from backend.attachments import file_refs

    c = col(env, name="SSK#", type="files", scope="project")
    list_on(env, "inc-3", c["key"])
    env.store.set_attachment_names(P, {R1: ["SSK-01.pdf", "SSK-02.pdf"],
                                       R3: ["Other.pdf"]})
    mine, theirs = file_refs(["SSK-01.pdf", "SSK-02.pdf"]), file_refs(["Other.pdf"])

    def f(ref, name="typed name"):
        return {"src": "acc", "ref": ref, "name": name}

    r = put(env, [f(theirs[0])], column=c["id"])
    assert r.status_code == 400 and r.json()["error"] == "unknown_file"
    r = put(env, [f("bWFkZSB1cA")], column=c["id"])
    assert r.status_code == 400 and r.json()["error"] == "unknown_file"
    r = put(env, [f(mine[0])], column=c["id"])
    assert r.status_code == 200, r.text
    assert r.json()["value"] == [f(mine[0], "SSK-01.pdf")]  # the stored name, not the sent one
    env.store.set_attachment_names(P, {R1: ["SSK-02.pdf"]})  # SSK-01 left ACC
    r = put(env, [f(mine[0], "SSK-01.pdf"), f(file_refs(["SSK-02.pdf"])[0])],
            column=c["id"], expected=1)
    assert r.status_code == 200, r.text
    assert [x["name"] for x in r.json()["value"]] == ["SSK-01.pdf", "SSK-02.pdf"]
