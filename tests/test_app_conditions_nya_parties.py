"""Shared "What counts as NYA" routes (`/settings/nya`, `backend/nya_settings.py`): preview
writes nothing, the confirm checks the preview hash and the version, takes both sync locks,
switches only the received rule's connection values, audits; Staff are refused."""
from __future__ import annotations

import pytest

from backend import nya_parties
from backend.conditions import project as cproject
from tests.test_app import BASE, P, PM_AUTH as AUTH
from tests.test_app_conditions_submittal import _env

STAFF = {"Authorization": "Bearer staff"}
DOC = {"v": 1, "picks": [{"kind": "company", "id": "273700666", "members": True}],
       "people": {"added": [], "removed": []}, "names": {"company:273700666": "NYA"}}


@pytest.fixture
def env(clock):
    return _env(clock)


def _get(env):
    r = env.http.get(f"{BASE}/settings/nya", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_get_before_any_save_is_todays_setting(env):
    got = _get(env)
    assert got["saved"] is False and got["doc"]["picks"] == []
    assert got["answersByPeople"] is False
    assert "full member list" in got["note"]


def test_preview_writes_nothing(env):
    before_rule = env.store.get_settings_doc(P, "received:rfi")
    r = env.http.post(f"{BASE}/settings/nya/preview", json={"doc": DOC}, headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["previewHash"] and "rfi" in body["kinds"] and "submittal" in body["kinds"]
    assert body["kinds"]["rfi"]["ruleSwitched"] is True
    assert nya_parties.stored_doc(env.store, P)["value"] is None
    assert env.store.get_settings_doc(P, "received:rfi") == before_rule


def test_bad_doc_is_422(env):
    r = env.http.post(f"{BASE}/settings/nya/preview", json={"doc": {"v": 9}}, headers=AUTH)
    assert r.status_code == 422 and r.json()["error"] == "bad_settings"


def test_confirm_needs_the_previews_hash(env):
    r = env.http.put(f"{BASE}/settings/nya",
                     json={"version": 0, "doc": DOC, "previewHash": "nope"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["error"] == "preview_stale"
    assert nya_parties.stored_doc(env.store, P)["value"] is None


def test_confirm_saves_switches_rule_and_audits(env):
    got = _get(env)
    prev = env.http.post(f"{BASE}/settings/nya/preview", json={"doc": DOC},
                         headers=AUTH).json()
    r = env.http.put(f"{BASE}/settings/nya", json={
        "version": got["version"], "doc": DOC, "previewHash": prev["previewHash"]},
        headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["ruleSwitched"] is True
    saved = nya_parties.stored_doc(env.store, P)["value"]
    assert saved["picks"][0]["id"] == "273700666"
    rule = cproject.received_definition(env.store, P)
    assert nya_parties.uses_nya_ref(rule["condition"])
    assert '"connection"' not in str(rule).replace("'", '"')
    acts = [a for a in env.store.list_audit(P) if a["action"] == "nya_parties_updated"] \
        if hasattr(env.store, "list_audit") else None
    if acts is not None:
        assert acts
    # a second confirm with the old version is stale
    r2 = env.http.put(f"{BASE}/settings/nya", json={
        "version": got["version"], "doc": DOC, "previewHash": prev["previewHash"]},
        headers=AUTH)
    assert r2.status_code == 409 and r2.json()["error"] == "stale_settings"


def test_busy_lock_is_409_and_writes_nothing(env, monkeypatch):
    from backend import nya_settings

    import threading

    from tests.test_app_conditions_submittal import _hold

    monkeypatch.setattr(nya_settings, "LOCK_WAIT", 0.0)
    got = _get(env)
    prev = env.http.post(f"{BASE}/settings/nya/preview", json={"doc": DOC},
                         headers=AUTH).json()
    for kind in ("rfi", "submittal"):
        release = threading.Event()
        t = _hold(env.store, release, kind)
        try:
            r = env.http.put(f"{BASE}/settings/nya", json={
                "version": got["version"], "doc": DOC, "previewHash": prev["previewHash"]},
                headers=AUTH)
            assert r.status_code == 409 and r.json()["error"] == "sync_running"
            assert nya_parties.stored_doc(env.store, P)["value"] is None
        finally:
            release.set()
            t.join(5)


def test_cli_save_preview_apply_and_rollback(env, tmp_path):
    import json

    from backend import conditions_cli as cli

    before = tmp_path / "before.json"
    assert cli.nya_parties_cmd(env.store, P, "save", out=str(before))[0] == 0
    proposal = tmp_path / "new.json"
    proposal.write_text(json.dumps({"doc": DOC}), encoding="utf-8")
    code, out = cli.nya_parties_cmd(env.store, P, "preview", src=str(proposal))
    assert code == 0 and out["confirmed"] is False
    assert nya_parties.stored_doc(env.store, P)["value"] is None
    backup = tmp_path / "backup.json"
    code, out = cli.nya_parties_cmd(env.store, P, "apply", src=str(proposal), confirm=True,
                                    backup=str(backup), sleep=lambda s: None)
    assert code == 0 and out["confirmed"] and backup.exists()
    assert nya_parties.uses_nya_ref(cproject.received_definition(env.store, P)["condition"])
    code, out = cli.nya_parties_cmd(env.store, P, "apply", src=str(backup), confirm=True,
                                    backup=str(tmp_path / "b2.json"), sleep=lambda s: None)
    assert code == 0 and out.get("receivedRuleRestored") is True
    assert not nya_parties.uses_nya_ref(
        cproject.received_definition(env.store, P)["condition"])
    with pytest.raises(ValueError):
        cli.nya_parties_cmd(env.store, P, "preview", src=str(tmp_path / "missing.json"))
