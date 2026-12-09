"""Task 3b: the Tags settings save preview (dry run, `moves_pending`, confirm, audit)."""
from __future__ import annotations

import pytest

from backend.conditions import project as cp
from tests import fixtures as fx
from tests.test_app import BASE, PM_AUTH, P, make
from tests.test_app_conditions import (INC_BODY, _starter,
                                       _synced_project_with_increment_field)


@pytest.fixture
def senv(clock):
    return _synced_project_with_increment_field(make(clock, views=False))


def _put(env, value, version, **extra):
    return env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                        json={"version": version, "value": value, **extra})


def _tags(env):
    return env.http.get(f"{BASE}/settings/tags", headers=PM_AUTH).json()


def _audits(env):
    return [a for a in env.store.list_audit(P) if a["action"] == "tag_set_moves_confirmed"]


def _inc8_project(env):
    """INC 1-6 starter views; an RFI titled INC 8 with the field on INC 3 (INC 8 exists in
    real data outside the 1-6 range) and a plain INC 2 RFI."""
    inc8 = fx.make_rfi(title="INC 8 - Pile caps", customAttributes=[fx.increment_attr(3)])
    inc2 = fx.make_rfi(title="INC 2 - Plates", customAttributes=[fx.increment_attr(2)])
    env.store.upsert_detail_rows(P, [inc8, inc2])
    cp.apply_rules(env.store, P, rederive_limit=None)
    r = _starter(env, {**INC_BODY, "withAll": False})
    assert r.status_code == 201, r.text
    env.coord.start_soon = lambda mode, **kw: None
    return inc8


def test_tag_save_without_moves_saves_directly(senv):
    _inc8_project(senv)
    tags = _tags(senv)
    phase = {"id": "phase", "name": "Phase", "word": "PH", "values": {"from": 1, "to": 3},
             "misspellings": []}
    r = _put(senv, tags["value"] + [phase], tags["version"])
    assert r.status_code == 200, r.text
    assert "moved" not in r.json()
    assert _audits(senv) == []


def test_tag_save_with_moves_needs_confirm(senv):
    inc8 = _inc8_project(senv)
    tags = _tags(senv)
    wider = [dict(ts, values={"from": 1, "to": 8}) if ts["id"] == "inc" else ts
             for ts in tags["value"]]
    r = _put(senv, wider, tags["version"])
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "moves_pending" and body["rfis"] == 1, body
    assert body["views"] == len(body["moves"]) >= 1
    inc3 = {m["view"]: m for m in body["moves"]}["INC 3"]
    assert inc3["count"] == 1 and inc3["more"] == 0
    assert inc3["rfis"] == [{"number": inc8["customIdentifier"], "from": "included",
                             "to": "review"}]
    assert inc8["id"] not in r.text  # numbers only, never ids
    assert _tags(senv) == tags  # nothing saved
    r = _put(senv, wider, tags["version"], confirm=True)
    assert r.status_code == 200, r.text
    assert r.json()["moved"] == {"rfis": 1, "views": body["views"]}
    (audit,) = _audits(senv)
    assert audit["detail"] == {"rfis": 1, "views": body["views"]}


def test_tag_save_counts_scope_changes(senv):
    """Codex review: the project scope can name tags too; an RFI leaving (or entering) the
    scope with the new tag sets is a move that needs confirming."""
    inc3 = fx.make_rfi(title="INC 3 - Walls")
    senv.store.upsert_detail_rows(P, [inc3])
    cp.apply_rules(senv.store, P, rederive_limit=None)
    r = _starter(senv, INC_BODY)
    assert r.status_code == 201, r.text
    senv.coord.start_soon = lambda mode, **kw: None
    scope = senv.http.get(f"{BASE}/settings/scope", headers=PM_AUTH).json()
    r = senv.http.put(f"{BASE}/settings/scope", headers=PM_AUTH, json={
        "version": scope["version"], "value": {"rfi": {"v": 1, "kind": "rfi", "root": {
            "field": "title", "op": "has_tag", "tag": "inc", "match": "any",
            "values": [3]}}}})
    assert r.status_code == 200, r.text
    cp.apply_rules(senv.store, P, rederive_limit=None)
    tags = _tags(senv)
    renamed = [dict(ts, word="PH") if ts["id"] == "inc" else ts for ts in tags["value"]]
    r = _put(senv, renamed, tags["version"])
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "moves_pending", body
    move = {m["view"]: m for m in body["moves"]}["All RFIs"]  # no tag rule: scope only
    assert {"number": inc3["customIdentifier"], "from": "included",
            "to": "not listed"} in move["rfis"]
    # back again: the RFI enters the scope
    assert _put(senv, renamed, tags["version"], confirm=True).status_code == 200
    cp.apply_rules(senv.store, P, rederive_limit=None)
    tags = _tags(senv)
    r = _put(senv, [dict(ts, word="INC") if ts["id"] == "inc" else ts
                    for ts in tags["value"]], tags["version"])
    assert r.status_code == 409, r.text
    back = {m["view"]: m for m in r.json()["moves"]}["All RFIs"]["rfis"]
    assert {"number": inc3["customIdentifier"], "from": "not listed", "to": "included"} in back
