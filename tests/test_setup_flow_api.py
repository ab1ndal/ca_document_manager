"""Setup flow, Task 3 (docs/superpowers/plans/2026-12-08-setup-flow.md): project creation with
a source and both document kinds, `PUT /item-kinds` (any kind off, at least one on, the
not-syncable path, a full sync on re-enable of any kind) and `POST /item-kinds/check`."""
from __future__ import annotations

import pytest

from backend import app as app_module
from backend import sync_submittals as ss
from backend.errors import AccAuthExpired, AccError
from backend.sources.submittals import SourceError
from tests.test_app import ADMIN_AUTH, AUTH, BASE, PM_AUTH, P
from tests.test_runtime_kinds import (GatedRun, _ok, enable_env, put_kinds, sub_coord_of,
                                      wait_idle)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(ss, "_ON_OPEN_CURSOR", {})


def check(env, kind, headers=ADMIN_AUTH):
    return env.http.post(f"{BASE}/item-kinds/check?kind={kind}", headers=headers)


def audits(env, action, pid=P):
    return [a for a in env.store.list_audit(pid) if a["action"] == action]


def subject(env, pid=P):
    """The read check's stored subject: the platform project and the ACC account."""
    project = env.store.get_project(pid)
    return {"platformProjectId": project["connector_settings"]["project_id"],
            "accountId": env.store.get_acc_identity(pid)["user_id"]}


# ====================================================================== creation

def test_create_project_source_defaults_to_acc_and_both_kinds_on(clock):
    env = enable_env(clock, enable=False)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": "N"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["connector"] == "acc" and body["source"] == "acc"
    assert body["itemKinds"] == ["rfi", "submittal"]
    assert "notices" not in body
    assert env.store.get_project("new-1")["item_kinds"] == ["rfi", "submittal"]
    (rfi_view,) = env.store.list_views("new-1", "rfi", None)
    assert rfi_view["name"] == "All RFIs"
    (sub_view,) = env.store.list_views("new-1", "submittal", None)
    assert (sub_view["name"], sub_view["visibility"]) == ("All submittals", "shared")
    # the detail answers the source too
    r = env.http.get("/api/projects/new-1", headers=ADMIN_AUTH)
    assert r.json()["source"] == "acc" and r.json()["itemKinds"] == ["rfi", "submittal"]


def test_project_list_carries_enabled_kinds(clock):
    """The list answers each project's enabled kinds, so a first visit knows its landing kind."""
    env = enable_env(clock)
    assert put_kinds(env, ["submittal"]).status_code == 200
    (entry,) = [p for p in env.http.get("/api/projects", headers=PM_AUTH).json()["projects"]
                if p["id"] == P]
    assert entry["itemKinds"] == ["submittal"]


def test_create_project_explicit_acc_source(clock):
    env = enable_env(clock, enable=False)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH,
                      json={"id": "new-1", "name": "N", "source": "acc"})
    assert r.status_code == 201 and r.json()["source"] == "acc"


@pytest.mark.parametrize("source", ["procore", "email", "excel", "ACC", "", " acc"])
def test_create_project_other_source_refused(clock, source):
    env = enable_env(clock, enable=False)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH,
                      json={"id": "new-1", "name": "N", "source": source})
    assert r.status_code == 400 and r.json() == {"error": "source_not_available"}
    assert env.store.get_project("new-1") is None
    assert audits(env, "project_created", "new-1") == []


def test_create_project_notices_each_failed_view(clock, monkeypatch):
    env = enable_env(clock, enable=False)
    real = env.store.create_views_atomic

    def broken(pid, kind, *a, **k):
        if kind == "submittal":
            raise RuntimeError("boom")
        return real(pid, kind, *a, **k)

    monkeypatch.setattr(env.store, "create_views_atomic", broken)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-1", "name": "N"})
    assert r.status_code == 201, r.text
    assert r.json()["notices"] == [app_module.STARTER_SUBMITTALS_VIEW_FAILED]
    assert env.store.get_project("new-1")["item_kinds"] == ["rfi", "submittal"]

    def boom(*a, **k):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(env.store, "create_views_atomic", boom)
    r = env.http.post("/api/projects", headers=ADMIN_AUTH, json={"id": "new-2", "name": "N"})
    assert r.status_code == 201
    assert r.json()["notices"] == [app_module.STARTER_VIEW_FAILED,
                                   app_module.STARTER_SUBMITTALS_VIEW_FAILED]


# ====================================================================== PUT /item-kinds

def test_last_kind_off_refused(clock):
    env = enable_env(clock)
    r = put_kinds(env, [])
    assert r.status_code == 400 and r.json() == {"error": "no_kind_on"}
    assert env.store.get_project(P)["item_kinds"] == ["rfi", "submittal"]
    r = put_kinds(env, ["bogus"])
    assert r.status_code == 400 and r.json() == {"error": "invalid_kind"}


def test_turn_rfis_off_keeps_data_and_on_again_checks_and_syncs(clock, monkeypatch):
    env = enable_env(clock)
    n_rfis = len(env.store.list_views(P, "rfi", None))
    r = put_kinds(env, ["submittal"])
    assert r.status_code == 200, r.text
    assert r.json() == {"kinds": ["submittal"], "syncStarted": False}
    assert env.store.get_project(P)["item_kinds"] == ["submittal"]
    assert len(env.store.list_views(P, "rfi", None)) == n_rfis  # nothing deleted
    (entry,) = audits(env, "item_kinds_set")[:1]
    assert entry["detail"]["after"] == ["submittal"]

    # on again (syncable): the RFI read check, then a full RFI sync
    rt = env.app.state.registry.get(P)
    started = []
    monkeypatch.setattr(type(rt.sync), "start_soon",
                        lambda self, mode, **kw: started.append((self.kind, mode, kw))
                        or object())
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kinds"] == ["rfi", "submittal"] and body["syncStarted"] is True
    assert ("rfi", "full", {"trigger": "manual"}) in started
    assert env.store.get_config(P, "item_kind_check:rfi")["ok"] is True
    req = audits(env, "sync_requested")
    assert req[0]["detail"] == {"mode": "full", "started": True, "itemKind": "rfi"}
    assert audits(env, "item_kind_checked")[0]["detail"] == {
        "itemKind": "rfi", "ok": True, "code": None}


def test_turn_rfis_on_refused_by_acc(clock):
    env = enable_env(clock)
    put_kinds(env, ["submittal"])

    def refuse(access_token=None):
        raise AccError(403, "nope")

    env.app.state.registry.get(P).client.identify = refuse
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 409 and r.json() == {"error": "rfis_forbidden"}
    assert env.store.get_project(P)["item_kinds"] == ["submittal"]  # nothing switched on
    assert env.store.get_config(P, "item_kind_check:rfi") == {
        "ok": False, "code": "rfis_forbidden", "at": clock().isoformat(), **subject(env)}


def test_turn_on_when_not_syncable_stores_with_check_pending(clock):
    env = enable_env(clock, enable=False)
    assert env.http.post(f"{BASE}/connection/disconnect", headers=ADMIN_AUTH).status_code == 200
    r = put_kinds(env, ["rfi", "submittal"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kinds"] == ["rfi", "submittal"] and body["checkPending"] is True
    assert body["syncStarted"] is False and body["presetCreated"] is True
    assert env.src.calls == 0  # no read check
    assert env.store.get_project(P)["item_kinds"] == ["rfi", "submittal"]
    assert [v["name"] for v in env.store.list_views(P, "submittal", None)] == ["All submittals"]


# ====================================================================== POST /item-kinds/check

def test_check_requires_manage_project(clock):
    env = enable_env(clock)
    for headers in (AUTH, PM_AUTH):
        assert check(env, "rfi", headers).status_code == 403
    assert env.src.calls == 0


def test_check_bad_kind(clock):
    env = enable_env(clock)
    for k in ("bogus", ""):
        r = check(env, k)
        assert r.status_code == 400 and r.json() == {"error": "invalid_kind"}


def test_check_not_syncable(clock):
    env = enable_env(clock)
    env.http.post(f"{BASE}/connection/disconnect", headers=ADMIN_AUTH)
    r = check(env, "submittal")
    assert r.status_code == 409 and r.json() == {"error": "not_syncable"}
    assert env.store.get_config(P, "item_kind_check:submittal") is None


def test_check_rfi_ok_stores_and_audits(clock):
    env = enable_env(clock)
    r = check(env, "rfi")
    assert r.status_code == 200, r.text
    assert r.json() == {"kind": "rfi", "ok": True, "code": None, "at": clock().isoformat(),
                        "enabled": True, "canTurnOff": True}
    assert env.store.get_config(P, "item_kind_check:rfi") == {
        "ok": True, "code": None, "at": clock().isoformat(), **subject(env)}
    (entry,) = audits(env, "item_kind_checked")
    assert entry["detail"] == {"itemKind": "rfi", "ok": True, "code": None}
    # the setup page reads the stored answers from the project detail
    detail = env.http.get(BASE, headers=ADMIN_AUTH).json()
    assert detail["itemKindChecks"] == {
        "rfi": {"ok": True, "code": None, "at": clock().isoformat()}, "submittal": None}
    assert "itemKindChecks" not in env.http.get(BASE, headers=AUTH).json()


def test_check_same_answer_keeps_the_stored_time(clock):
    """A repeat with the same answer writes no config (the view generation stays) and no
    audit row; a changed answer writes and audits again."""
    env = enable_env(clock)
    first = clock().isoformat()
    check(env, "rfi")
    clock.advance(hours=1)
    r = check(env, "rfi")
    assert r.json()["at"] == first
    assert env.store.get_config(P, "item_kind_check:rfi")["at"] == first
    assert len(audits(env, "item_kind_checked")) == 1
    env.src.list_error = SourceError("forbidden", status=403)
    check(env, "submittal")
    check(env, "submittal")
    env.src.list_error = None
    check(env, "submittal")
    details = [a["detail"] for a in audits(env, "item_kind_checked")]
    # newest first
    assert [d["ok"] for d in details if d["itemKind"] == "submittal"] == [True, False]


def test_check_answer_for_another_pick_or_account_is_no_answer(clock):
    """An answer kept for another platform project or ACC account reads as never checked
    (`itemKindChecks` null); the next check stores and audits again."""
    env = enable_env(clock)
    check(env, "rfi")
    detail = env.http.get(BASE, headers=ADMIN_AUTH).json()
    assert detail["itemKindChecks"]["rfi"]["ok"] is True
    stored = env.store.get_config(P, "item_kind_check:rfi")
    env.store.set_config(P, "item_kind_check:rfi", {**stored, "accountId": "other-user"})
    assert env.http.get(BASE, headers=ADMIN_AUTH).json()["itemKindChecks"]["rfi"] is None
    env.store.set_config(P, "item_kind_check:rfi",
                         {**stored, "platformProjectId": "other-project"})
    assert env.http.get(BASE, headers=ADMIN_AUTH).json()["itemKindChecks"]["rfi"] is None
    # an answer stored before the subject was kept: never checked
    env.store.set_config(P, "item_kind_check:rfi", {"ok": True, "code": None, "at": "t"})
    assert env.http.get(BASE, headers=ADMIN_AUTH).json()["itemKindChecks"]["rfi"] is None
    check(env, "rfi")
    assert env.store.get_config(P, "item_kind_check:rfi") == {
        "ok": True, "code": None, "at": clock().isoformat(), **subject(env)}
    assert len(audits(env, "item_kind_checked")) == 2


def test_put_kinds_changed_meanwhile_is_409(clock, monkeypatch):
    """Compare-and-set: the kinds stored under the row lock differ from the ones the request
    read -> 409 `kinds_changed`, nothing written."""
    env = enable_env(clock)
    real = env.store.set_item_kinds

    def racing(pid, kinds, by, **kw):
        real(pid, ["rfi"], "other@nya.com")  # another admin, between the read and the write
        return real(pid, kinds, by, **kw)

    monkeypatch.setattr(env.store, "set_item_kinds", racing)
    r = put_kinds(env, ["submittal"])
    assert r.status_code == 409 and r.json() == {"error": "kinds_changed"}
    assert env.store.get_project(P)["item_kinds"] == ["rfi"]


def test_check_submittal_refusal_keeps_kind_on_with_prompt(clock):
    env = enable_env(clock)
    env.src.list_error = SourceError("forbidden", status=403)
    r = check(env, "submittal")
    assert r.status_code == 200, r.text
    assert r.json() == {"kind": "submittal", "ok": False, "code": "submittals_forbidden",
                        "at": clock().isoformat(), "enabled": True, "canTurnOff": True}
    assert env.store.get_project(P)["item_kinds"] == ["rfi", "submittal"]  # still on
    env.src.list_error = SourceError("not_supported", status=404)
    assert check(env, "submittal").json()["code"] == "submittals_unavailable"
    env.src.list_error = None
    body = check(env, "submittal").json()
    assert body["ok"] is True and body["companyKnown"] is True


def test_check_last_kind_cannot_turn_off(clock):
    env = enable_env(clock, enable=False)
    assert check(env, "rfi").json()["canTurnOff"] is False
    body = check(env, "submittal").json()  # a kind not on: checked, not turned off
    assert body["enabled"] is False and body["canTurnOff"] is False


def test_check_transient_failures_not_stored(clock):
    env = enable_env(clock)
    env.src.list_error = SourceError("failed", status=500)
    r = check(env, "submittal")
    assert r.status_code == 502 and r.json() == {"error": "submittals_check_failed"}
    client = env.app.state.registry.get(P).client

    def boom(access_token=None):
        raise AccError(500, "x")

    client.identify = boom
    r = check(env, "rfi")
    assert r.status_code == 502 and r.json() == {"error": "rfis_check_failed"}

    def expired(access_token=None):
        raise AccAuthExpired()

    client.identify = expired
    r = check(env, "rfi")
    assert r.status_code == 409 and r.json() == {"error": "acc_disconnected"}
    assert env.store.get_config(P, "item_kind_check:rfi") is None
    assert env.store.get_config(P, "item_kind_check:submittal") is None
    assert audits(env, "item_kind_checked") == []


def test_enable_submittals_stores_its_check(clock, monkeypatch):
    run = GatedRun(_ok("full"))
    run.release()
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env = enable_env(clock, enable=False)
    assert put_kinds(env, ["rfi", "submittal"]).status_code == 200
    assert env.store.get_config(P, "item_kind_check:submittal")["ok"] is True
    wait_idle(sub_coord_of(env))
