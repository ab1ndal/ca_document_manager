"""Conditions routes per document kind (submittals plan, Task 8): `?kind=` on views, schema,
Try it, tags, the scope / tag-set settings, the NYA-parties picker (options, preview, save,
undo) and the store-only re-derive under the submittal sync lock (class 4, never class 1).
InMemoryStore + FakeSource (tests.test_sync_submittals); never live ACC. RFI routes are pinned
by the existing tests and the golden file."""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from datetime import date

import pytest

import backend.app_conditions as ac
from backend import conditions_cli as cli
from backend import submittal_fields, sync_submittals as ss
from backend.conditions import presets
from backend.conditions import project as cproject
from backend.conditions.engine import compile as compile_condition
from backend.conditions.model import CompileError
from backend.errors import NotFound
from backend.submittal_rows import SubmittalNames, engine_data
from backend.sync import NO_PICK_CHECK
from tests import fixtures as fx
from tests.test_app import AUTH, BASE, PM_AUTH, P, USER, make
from tests.test_sync_submittals import T0, FakeSource, rec, rev, task
from tests.test_views_conditions import migrate

BY = "admin@nya.com"
NYA_U = fx.NYA_USER_ID
OTHER_U = "U-OTHER"
SUB = "kind=submittal"


def scond(root) -> dict:
    return {"v": 1, "kind": "submittal", "root": root}


def rcond(root) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def _env(clock, store=None):
    env = make(clock, views=False, store=store)
    if not env.store.list_views(P, "rfi", None):
        migrate(env.store)  # INC 1-6 RFI views, conditions mode
    env.store.set_item_kinds(P, ["rfi", "submittal"], BY)
    env.clock = clock
    return env


@pytest.fixture
def senv(clock):
    return _env(clock)


def seed(env, records, revisions=None, *, parties=None, lookups=None):
    src = FakeSource(records, revisions=revisions, parties=parties)
    if lookups is not None:
        src.lk = lookups
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=env.clock)
    assert res["status"] in ("ok", "warning"), res
    return src


def no_source(env):
    """Any source call fails the test: the settings routes are store only."""
    class Refuse:  # built with the runtime; any use fails the test
        def __getattr__(self, name):
            raise AssertionError(f"a settings route used the source ({name})")
    env.app.state.registry.source_factory = lambda _client: Refuse()


def sub(env, sid):
    return env.store.get_submittal(P, sid)


def parties_doc(env, headers=PM_AUTH):
    r = env.http.get(f"{BASE}/settings/nya-parties?{SUB}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def ref_of(doc, name):
    return next(o["ref"] for o in doc["options"] if o["name"] == name)


def put_parties(env, refs, version=None, headers=PM_AUTH):
    if version is None:
        version = parties_doc(env)["version"]
    return env.http.put(f"{BASE}/settings/nya-parties?{SUB}", headers=headers,
                        json={"version": version, "refs": refs})


# ====================================================================== NYA parties

def test_nya_parties_route(senv):
    seed(senv, [rec("1", ball=[("company", "C1")]), rec("2", ball=[("company", "C2"),
                                                                     ("user", OTHER_U)])])
    no_source(senv)
    doc = parties_doc(senv)
    assert doc["version"] == 0 and doc["parties"] == []
    text = json.dumps(doc)
    for raw in ("C1", "C2", OTHER_U, NYA_U):
        assert f'"{raw}"' not in text and f":{raw}" not in text
    names = [o["name"] for o in doc["options"]]
    assert "Company One" in names  # the Admin read named C1
    r = put_parties(senv, [ref_of(doc, "Company One")], doc["version"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 1 and body["marked"] == 1
    assert [p["name"] for p in body["parties"]] == ["Company One"]
    assert senv.store.get_settings_doc(P, "nya_parties:submittal")["value"] == [
        {"kind": "company", "id": "C1"}]
    assert "C1" not in json.dumps(body)
    # a bad index -> 422; another options version -> 409; a stale doc version -> 409
    doc = parties_doc(senv)
    version = doc["options"][0]["ref"].split(".", 1)[1]
    assert put_parties(senv, [f"99.{version}"]).status_code == 422
    r = put_parties(senv, ["0.000000000000"])
    assert (r.status_code, r.json()["error"]) == (409, "stale_options")
    r = put_parties(senv, [], version=0)
    assert (r.status_code, r.json()["error"]) == (409, "stale_settings")
    assert put_parties(senv, ["junk"]).status_code == 422
    # Staff: 403 on both; the doc is unchanged
    assert senv.http.get(f"{BASE}/settings/nya-parties?{SUB}", headers=AUTH).status_code == 403
    assert put_parties(senv, [], version=1, headers=AUTH).status_code == 403
    assert senv.store.get_settings_doc(P, "nya_parties:submittal")["version"] == 1
    # audited with the names the picker showed
    audit = next(a for a in senv.store.list_audit(P) if a["action"] == "nya_parties_updated")
    assert audit["detail"]["addedNames"] == ["Company One"]


def test_nya_parties_kind_rule(senv):
    assert senv.http.get(f"{BASE}/settings/nya-parties?kind=bogus",
                         headers=PM_AUTH).status_code == 400
    assert senv.http.get(f"{BASE}/settings/nya-parties?kind=rfi",
                         headers=PM_AUTH).status_code == 404
    senv.store.set_item_kinds(P, ["rfi"], BY)
    r = senv.http.get(f"{BASE}/settings/nya-parties?{SUB}", headers=PM_AUTH)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")


def test_nya_parties_save_marks_closed_item_at_once(senv):
    seed(senv, [rec("9", state="closed", ball=[("user", OTHER_U)])],
         revisions={"9": (rev(1, [task("company", "C1")]),)})
    assert sub(senv, "9").nya_first_seen_at is None
    no_source(senv)
    r = put_parties(senv, [ref_of(parties_doc(senv), "Company One")])
    assert r.status_code == 200, r.text
    assert r.json()["marked"] == 1
    item = sub(senv, "9")
    assert item.nya_first_seen_at is not None and item.view_group == 3


def test_nya_parties_preview_counts(senv):
    seed(senv, [rec("9", state="closed", ball=[("user", OTHER_U)])],
         revisions={"9": (rev(1, [task("company", "C1")]),)})
    no_source(senv)
    gen = senv.store.view_generation(P, "submittal")
    ref = ref_of(parties_doc(senv), "Company One")
    r = senv.http.get(f"{BASE}/settings/nya-parties/preview?{SUB}&refs={ref}",
                      headers=PM_AUTH)
    assert r.status_code == 200, r.text
    assert (r.json()["marked"], r.json()["unmarked"]) == (1, 0)
    assert senv.store.view_generation(P, "submittal") == gen
    assert sub(senv, "9").nya_first_seen_at is None
    assert senv.http.get(f"{BASE}/settings/nya-parties/preview?{SUB}&refs={ref}",
                         headers=AUTH).status_code == 403


def test_removing_setup_party_unmarks_only_its_marks(senv):
    seed(senv, [rec("X", ball=[("company", "C1")]),
                rec("Y", ball=[("company", "C1"), ("user", NYA_U)])])
    assert sub(senv, "X").nya_first_seen_at is None
    assert sub(senv, "Y").nya_first_seen_at is not None
    r = put_parties(senv, [ref_of(parties_doc(senv), "Company One")])
    assert r.json()["marked"] == 1
    assert sub(senv, "X").nya_first_seen_at is not None
    r = put_parties(senv, [])
    assert r.status_code == 200, r.text
    assert r.json()["unmarked"] == 1
    assert sub(senv, "X").nya_first_seen_at is None
    assert sub(senv, "Y").nya_first_seen_at is not None  # the account's own mark is sticky
    audit = [a for a in senv.store.list_audit(P) if a["action"] == "nya_parties_updated"]
    assert audit[0]["detail"]["removedNames"] == ["Company One"]


def test_setup_save_after_restart_keeps_account_ball(clock):
    env = _env(clock)
    seed(env, [rec("Z", ball=[("user", NYA_U)]), rec("W", ball=[("company", "C1")])])
    assert sub(env, "Z").view_group == 1
    fresh = _env(clock, store=env.store)  # a new app, registry and (unused) source
    no_source(fresh)
    doc = parties_doc(fresh)
    ref = ref_of(doc, "Company One")
    r = fresh.http.get(f"{BASE}/settings/nya-parties/preview?{SUB}&refs={ref}",
                       headers=PM_AUTH)
    assert r.json()["unmarked"] == 0
    assert r.json()["regrouped"] == 1  # W only (now NYA's ball); never Z
    r = put_parties(fresh, [ref], doc["version"])
    assert r.status_code == 200, r.text
    assert r.json()["regrouped"] == 1
    assert sub(fresh, "Z").view_group == 1 and sub(fresh, "W").view_group == 1


def test_nya_parties_options_context(senv):
    for uid in ("UA", "UB", "UC"):
        senv.store.merge_people(P, {uid: f"Person {uid}"}, "seed")
    records = []
    for i, (cid, uid) in enumerate((("CA", "UA"), ("CB", "UB"), ("CC", "UC")), start=1):
        for j in range(3):
            records.append(rec(f"{i}{j}", ball=[("company", cid), ("user", uid)],
                               number=f"S-{i}{j:02d}"))
    from backend.sources.submittals import SubmittalLookups
    seed(senv, records, lookups=SubmittalLookups())
    doc = parties_doc(senv)
    companies = [o for o in doc["options"] if o["name"].startswith("Unnamed company")]
    assert [o["name"] for o in companies] == [f"Unnamed company {n}" for n in (1, 2, 3)]
    for o in companies:
        assert o["kind"] == "company"
        assert len(o["seenWith"]) == 1 and o["seenWith"][0].startswith("Person ")
        assert len(o["examples"]) == 2
    # every option carries its party kind (the picker's kind chips)
    assert {o["kind"] for o in doc["options"]} == {"company", "user"}
    assert all(o["kind"] == "user" for o in doc["options"] if o["name"].startswith("Person "))
    text = json.dumps(doc)
    for raw in ("CA", "CB", "CC", "UA", "UB", "UC"):
        assert f'"{raw}"' not in text


def test_nya_parties_sync_to_put_end_to_end(senv):
    from backend.sources.submittals import SubmittalLookups
    seed(senv, [rec("1", ball=[("company", "C1")]), rec("2", ball=[("company", "C2")])],
         lookups=SubmittalLookups())
    doc = parties_doc(senv)
    assert len(doc["options"]) >= 2
    pick = next(o for o in doc["options"] if o["name"].startswith("Unnamed company"))
    r = put_parties(senv, [pick["ref"]], doc["version"])
    assert r.status_code == 200 and r.json()["marked"] > 0
    audit = next(a for a in senv.store.list_audit(P) if a["action"] == "nya_parties_updated")
    assert audit["detail"]["addedNames"] == [pick["name"]]
    # a new company synced in between: the old ref's options version no longer matches
    stale = parties_doc(senv)
    seed(senv, [rec("1", ball=[("company", "C1")]), rec("2", ball=[("company", "C2")]),
                rec("3", ball=[("company", "C3")])], lookups=SubmittalLookups())
    r = put_parties(senv, [stale["options"][0]["ref"]], stale["version"])
    assert (r.status_code, r.json()["error"]) == (409, "stale_options")


# ====================================================================== settings lock

def _hold(store, release, kind="rfi"):
    held = threading.Event()

    def run():
        lock_cm = (store.try_sync_lock(P) if kind == "rfi"
                   else store.try_sync_lock(P, kind=kind))
        with lock_cm as lock:
            assert lock is not None
            held.set()
            release.wait(10)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert held.wait(5)
    return t


def test_submittal_settings_save_during_rfi_sync(senv, monkeypatch):
    seed(senv, [rec("1", ball=[("company", "C1")])])
    monkeypatch.setattr(ac, "SUBMITTAL_SETTINGS_LOCK_RETRY", 0.02)
    monkeypatch.setattr(ac, "SUBMITTAL_SETTINGS_LOCK_WAIT", 0.1)
    ref = ref_of(parties_doc(senv), "Company One")
    release = threading.Event()
    t = _hold(senv.store, release, "rfi")  # an RFI sync (class 1) never blocks it
    try:
        r = put_parties(senv, [ref])
        assert r.status_code == 200, r.text
    finally:
        release.set()
        t.join(5)
    release = threading.Event()
    t = _hold(senv.store, release, "submittal")  # held for the whole wait: refused
    try:
        doc = parties_doc(senv)
        r = put_parties(senv, [], doc["version"])
        assert (r.status_code, r.json()) == (409, {"error": "sync_running"})
        assert senv.store.get_settings_doc(P, "nya_parties:submittal")["version"] == \
            doc["version"]
        scope = senv.http.get(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH).json()
        r = senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH, json=scope)
        assert (r.status_code, r.json()) == (409, {"error": "sync_running"})
    finally:
        release.set()
        t.join(5)
    # held, then released within the wait: the save waits and goes through
    monkeypatch.setattr(ac, "SUBMITTAL_SETTINGS_LOCK_WAIT", 5.0)
    release = threading.Event()
    t = _hold(senv.store, release, "submittal")
    threading.Timer(0.2, release.set).start()
    r = put_parties(senv, [])
    t.join(5)
    assert r.status_code == 200, r.text
    assert r.json()["unmarked"] == 1


def test_submittal_save_lock_released_near_limit(senv, monkeypatch):
    seed(senv, [rec("1", ball=[("company", "C1")])])
    ref = ref_of(parties_doc(senv), "Company One")
    virtual = [0.0]
    release = threading.Event()
    t = _hold(senv.store, release, "submittal")

    def fake_sleep(seconds):
        virtual[0] += seconds
        if virtual[0] >= 58.0 and not release.is_set():
            release.set()
            t.join(5)
    monkeypatch.setattr(ac, "_settings_sleep", fake_sleep)
    monkeypatch.setattr(ac, "SUBMITTAL_SETTINGS_LOCK_RETRY", 1.0)
    started = time.perf_counter()
    r = put_parties(senv, [ref])
    assert r.status_code == 200, r.text
    assert r.json()["marked"] == 1
    assert 58.0 <= virtual[0] <= ac.SUBMITTAL_SETTINGS_LOCK_WAIT
    assert virtual[0] + (time.perf_counter() - started) < 100


# ====================================================================== scope

def _scope_doc(env):
    r = env.http.get(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def _with_packages(env):
    records = [dataclasses.replace(rec(s, ball=[("user", NYA_U)]), package=pk)
               for s, pk in (("1", "Steel"), ("2", "Steel"), ("3", "Concrete"))]
    seed(env, records)


NOT_STEEL = scond({"none": [{"field": "package", "op": "in", "values": ["Steel"]}]})


def test_submittal_scope_save_rescopes_at_once(senv):
    _with_packages(senv)
    assert all(sub(senv, s).in_scope for s in "123")
    doc = _scope_doc(senv)
    assert doc["value"] == {"submittal": {"v": 1, "kind": "submittal", "root": {"all": []}}}
    no_source(senv)
    r = senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH,
                      json={"version": doc["version"], "value": {"submittal": NOT_STEEL}})
    assert r.status_code == 200, r.text
    assert r.json()["rescoped"] == 2
    assert [sub(senv, s).in_scope for s in "123"] == [False, False, True]
    assert _scope_doc(senv)["value"] == {"submittal": NOT_STEEL}


def test_submittal_scope_hash_separate(senv):
    _with_packages(senv)
    before = senv.store.get_project(P)
    gen = senv.store.view_generation(P)
    doc = _scope_doc(senv)
    r = senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH,
                      json={"version": doc["version"], "value": NOT_STEEL})
    assert r.status_code == 200, r.text
    after = senv.store.get_project(P)
    for key in ("scope", "scope_version", "scope_hash"):
        assert after[key] == before[key], key
    assert senv.store.view_generation(P) == gen
    state = senv.store.get_kind_state(P, "submittal")
    assert state["scope_hash"] and state["scope_version"] == doc["version"] + 1
    # a scope that reads people / NYA's dates is refused, nothing written
    bad = scond({"field": "ballInCourt", "op": "contains", "values": ["x"]})
    r = senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH,
                      json={"version": doc["version"] + 1, "value": bad})
    assert r.status_code == 422 and r.json()["messages"] == [cproject.SCOPE_RECORD_ONLY]
    # an RFI-kind condition is refused for the submittal scope
    r = senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH,
                      json={"version": doc["version"] + 1, "value": rcond({"all": []})})
    assert r.status_code == 422


def test_rfi_scope_save_keeps_submittal_scope(senv, tmp_path):
    _with_packages(senv)
    doc = _scope_doc(senv)
    assert senv.http.put(f"{BASE}/settings/scope?{SUB}", headers=PM_AUTH, json={
        "version": doc["version"], "value": NOT_STEEL}).status_code == 200
    saved = senv.store.get_settings_doc(P, "scope:submittal")
    rfi = senv.http.get(f"{BASE}/settings/scope", headers=PM_AUTH).json()
    r = senv.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                      json={"version": rfi["version"], "value": rfi["value"]})
    assert r.status_code == 200, r.text
    assert senv.store.get_settings_doc(P, "scope:submittal") == saved
    backup = tmp_path / "rules.json"
    code, _ = cli.switch_rules(senv.store, P, cli.rules_template(), confirm=True,
                               backup=str(backup))
    assert code == 0
    code, _ = cli.switch_rules(senv.store, P, json.loads(backup.read_text("utf-8")),
                               confirm=True, backup=str(tmp_path / "rules2.json"))
    assert code == 0
    assert senv.store.get_settings_doc(P, "scope:submittal") == saved
    # the submittal save never sees the RFI version (no StaleSettings across kinds)
    doc = _scope_doc(senv)
    assert doc["version"] == saved["version"]


# ====================================================================== tag sets

def test_submittal_tag_sets_separate(senv):
    rfi_tags = senv.http.get(f"{BASE}/settings/tags", headers=PM_AUTH).json()
    doc = senv.http.get(f"{BASE}/settings/tags?{SUB}", headers=PM_AUTH).json()
    assert doc == {"version": 0, "value": []}
    r = senv.http.put(f"{BASE}/settings/tags?{SUB}", headers=PM_AUTH, json={
        "version": 0, "value": [presets.inline_tag_set("INC", 1, 6)]})
    assert r.status_code == 200, r.text
    assert senv.http.get(f"{BASE}/settings/tags", headers=PM_AUTH).json() == rfi_tags
    assert [t["id"] for t in senv.store.get_settings_doc(
        P, "tag_sets:submittal")["value"]] == ["inc"]


# ====================================================================== views

def _sub_view(env, **body):
    body = {"name": "Mine", "visibility": "private", "kind": "submittal",
            "filter": scond({"all": []}), "columns": ["title"], **body}
    return env.http.post(f"{BASE}/views", headers=PM_AUTH, json=body)


def test_view_save_refuses_other_kind_condition(senv):
    r = _sub_view(senv, filter=rcond({"field": "title", "op": "contains", "values": ["x"]}))
    assert (r.status_code, r.json()["error"]) == (400, "condition_other_kind")
    r = _sub_view(senv, filter=scond({"field": "question", "op": "is_empty"}))
    assert (r.status_code, r.json()["error"]) == (400, "unknown_field")
    r = _sub_view(senv, filter=scond({"field": "title", "op": "contains", "values": ["x"]}))
    assert r.status_code == 201, r.text
    view = r.json()
    assert senv.store.get_view_def(P, view["id"])["item_kind"] == "submittal"
    r = senv.http.put(f"{BASE}/views/{view['id']}", headers=PM_AUTH, json={
        "version": view["version"],
        "filter": rcond({"field": "title", "op": "contains", "values": ["y"]})})
    assert (r.status_code, r.json()["error"]) == (400, "condition_other_kind")
    shared = _sub_view(senv, name="Shared", visibility="shared", baseFilter={
        "include": scond({"field": "title", "op": "contains", "values": ["INC"]}),
        "review": rcond({"field": "title", "op": "contains", "values": ["I NC"]})})
    assert (shared.status_code, shared.json()["error"]) == (400, "condition_other_kind")
    # listed per kind: the RFI list never shows it, the submittal list does
    assert view["id"] not in [v["id"] for v in senv.http.get(
        f"{BASE}/views?kind=rfi", headers=PM_AUTH).json()["views"]]
    assert view["id"] in [v["id"] for v in senv.http.get(
        f"{BASE}/views?{SUB}", headers=PM_AUTH).json()["views"]]
    # the RFI path is unchanged
    r = senv.http.post(f"{BASE}/views", headers=PM_AUTH, json={
        "name": "R", "visibility": "private", "filter": rcond({"all": []})})
    assert r.status_code == 201, r.text


def test_views_kind_rule(senv):
    assert senv.http.get(f"{BASE}/views?kind=bogus", headers=PM_AUTH).status_code == 400
    senv.store.set_item_kinds(P, ["rfi"], BY)
    r = senv.http.get(f"{BASE}/views?{SUB}", headers=PM_AUTH)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")
    r = _sub_view(senv)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")


def test_stored_view_other_kind(senv, monkeypatch):
    view = {**presets.all_submittals_view(submittal_fields.default_columns()),
            "id": "sub-all", "owner_key": None}
    senv.store.create_views_atomic(P, "submittal", [view], BY, require_no_shared=False)
    assert ac.stored_view(senv.store, P, "sub-all", USER)["item_kind"] == "submittal"
    senv.store.set_item_kinds(P, ["rfi"], BY)
    with pytest.raises(NotFound):
        ac.stored_view(senv.store, P, "sub-all", USER)
    calls = []
    from backend.views import ViewService
    monkeypatch.setattr(ViewService, "decide", lambda *a, **k: calls.append("decide"))
    monkeypatch.setattr(ViewService, "mark_seen", lambda *a, **k: calls.append("seen"))
    r = senv.http.post(f"{BASE}/views/sub-all/decisions", headers=PM_AUTH, json={
        "rfiId": "x", "decision": "accepted", "expectedVersion": None, "signature": "s"})
    assert r.status_code == 404
    r = senv.http.post(f"{BASE}/views/sub-all/seen", headers=PM_AUTH,
                       json={"cutoff": "2026-11-25T12:00:00+00:00"})
    assert r.status_code == 404
    assert calls == []


def test_increment_rules_route_rfi_only(senv):
    r = senv.http.post(f"{BASE}/views/increment-rules?{SUB}", headers=PM_AUTH,
                       json={"views": [{"id": "x", "version": 1}]})
    assert r.status_code == 404
    r = senv.http.post(f"{BASE}/views/starter?{SUB}", headers=PM_AUTH,
                       json={"preset": "all"})
    assert r.status_code == 404
    r = senv.http.post(f"{BASE}/views/starter", headers=PM_AUTH,
                       json={"preset": "all", "kind": "submittal"})
    assert r.status_code == 404
    assert senv.http.get(f"{BASE}/settings/received?{SUB}",
                         headers=PM_AUTH).status_code == 404


# ====================================================================== schema, fields, try

def _schema(env, query=SUB):
    r = env.http.get(f"{BASE}/conditions/schema?{query}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_schema_route_submittal_fields(senv):
    seed(senv, [rec("1", ball=[("user", NYA_U)])])
    senv.store.set_submittal_lookups(P, {"specs": {"s1": "05 12 00 - Steel"},
                                         "packages": {"p1": "Steel package"}},
                                     now=senv.clock())
    by_name = {f["name"]: f for f in _schema(senv)["fields"]}
    assert [o["name"] for o in by_name["Spec section"]["options"]] == ["05 12 00 - Steel"]
    assert [o["name"] for o in by_name["Package"]["options"]] == ["Steel package"]
    state = next(f for f in _schema(senv)["fields"] if f["key"] == "state")
    assert state["valueKind"] == "status"
    assert "In review" in [o["name"] for o in state["options"]]
    groups = _schema(senv)["statusGroups"]
    assert groups[0]["name"] == "Open"
    assert {"id": "void", "name": "Void", "ignored": True} in [
        s for g in groups for s in g["statuses"]]


def test_submittal_schema_has_no_rfi_fields(senv):
    keys = {f["key"] for f in _schema(senv)["fields"]}
    assert not keys & {"status", "question", "rfiTypeId", "customIdentifier", "daysOpen"}
    r = senv.http.get(f"{BASE}/fields?{SUB}", headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["itemKind"] == "submittal"
    assert {f["key"]: f["name"] for f in body["fields"]}["specSection"] == "Spec section"
    # the RFI schema is unchanged by the kind parameter
    assert "status" in {f["key"] for f in _schema(senv, "kind=rfi")["fields"]}


def test_submittal_schema_pseudo_fields(senv):
    seed(senv, [rec("1", ball=[("user", OTHER_U)])],
         revisions={"1": (rev(1, [task("user", NYA_U, "in_progress")]),)})
    fields = {f["key"]: f for f in _schema(senv)["fields"]}
    names = {f["name"] for f in fields.values()}
    assert "Days open" not in names and {"Days held", "Received by NYA"} <= names
    assert fields["daysHeld"]["valueKind"] == "number"
    assert fields["receivedByNyaAt"]["valueKind"] == "date"
    ids = list(senv.store.item_versions(P, "submittal"))
    rows = [r for _, r, _ in senv.store.item_rows_versioned(P, "submittal", ids).values()]
    nm = SubmittalNames.from_store(senv.store, P, today=date(2026, 12, 1))
    data = [engine_data(r, nm) for r in rows]
    ctx = cproject.context(senv.store, P, kind="submittal")
    held = compile_condition(scond({"field": "daysHeld", "op": "more_than", "value": 3}), ctx)
    got = compile_condition(scond({"field": "receivedByNyaAt", "op": "after",
                                   "value": "2026-11-01"}), ctx)
    assert not isinstance(held, CompileError) and not isinstance(got, CompileError)
    assert [d["id"] for d in data if held.matches(d)] == ["1"]
    assert [d["id"] for d in data if got.matches(d)] == ["1"]


def test_fields_kind_rule(senv):
    assert senv.http.get(f"{BASE}/fields?kind=bogus", headers=AUTH).status_code == 400
    senv.store.set_item_kinds(P, ["rfi"], BY)
    r = senv.http.get(f"{BASE}/fields?{SUB}", headers=AUTH)
    assert (r.status_code, r.json()["error"]) == (404, "kind_not_enabled")


def test_hide_submittal_builtin_field_route(senv):
    fields = senv.http.get(f"{BASE}/fields?{SUB}&all=1", headers=PM_AUTH).json()
    rfi_before = senv.http.get(f"{BASE}/fields?kind=rfi&all=1", headers=PM_AUTH).json()
    r = senv.http.patch(f"{BASE}/fields/specTitle?{SUB}", headers=PM_AUTH,
                        json={"version": fields["version"], "hidden": True})
    assert r.status_code == 200, r.text
    hidden = {f["key"]: f["hidden"] for f in r.json()["fields"]}
    assert hidden["specTitle"] is True
    r = senv.http.patch(f"{BASE}/fields/title?{SUB}", headers=PM_AUTH,
                        json={"version": r.json()["version"], "name": "Name"})
    assert r.status_code == 400
    assert senv.http.get(f"{BASE}/fields?kind=rfi&all=1", headers=PM_AUTH).json() == rfi_before


def test_try_submittal_filter(senv):
    _with_packages(senv)
    r = senv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        "kind": "submittal", "target": "filter",
        "condition": scond({"field": "package", "op": "in", "values": ["Steel"]})})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 2 and r.json()["errors"] == []
    assert {e["number"] for e in r.json()["examples"]} == {"S-1", "S-2"}
    r = senv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        "kind": "submittal", "target": "received", "definition": {}})
    assert r.status_code == 400
    r = senv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        "kind": "bogus", "target": "filter", "condition": scond({"all": []})})
    assert r.status_code == 400


def test_tags_parse_reads_the_kind_tag_sets(senv):
    senv.http.put(f"{BASE}/settings/tags?{SUB}", headers=PM_AUTH, json={
        "version": 0, "value": [presets.inline_tag_set("SEQ", 1, 9)]})
    r = senv.http.post(f"{BASE}/conditions/tags/parse?{SUB}", headers=AUTH,
                       json={"text": "SEQ 4 steel", "tagSet": "seq"})
    assert r.status_code == 200, r.text
    assert r.json()["findings"][0]["values"] == [4]
    r = senv.http.post(f"{BASE}/conditions/tags/parse", headers=AUTH,
                       json={"text": "SEQ 4 steel", "tagSet": "seq"})
    assert r.status_code == 422  # not an RFI tag set


def test_try_submittal_days_held_counts_to_today(senv):
    """Try it counts an unanswered item's days held to the context's Pacific date, as the
    view does (not None)."""
    seed(senv, [rec("1", ball=[("user", NYA_U)], received=T0)],
         revisions={"1": (rev(1, [task("user", NYA_U, "in_progress")]),)})
    r = senv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        "kind": "submittal", "target": "filter",
        "condition": scond({"field": "daysHeld", "op": "more_than", "value": 0})})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 1, r.json()


def test_rederive_counts_keep_revision_rows():
    import backend.app_conditions as ac

    out = ac._rederive_counts({"marked": 1, "revisionRows": 7, "items": 3})
    assert out == {"marked": 1, "unmarked": 0, "regrouped": 0, "rescoped": 0,
                   "revisionRows": 7, "revisionsMarked": 0, "revisionsUnmarked": 0}


def test_try_kind_counts_revision_rows(senv):
    """Scope counts submittals (a second revision adds none); filter / base count the revision
    rows NYA took part in; examples name each row by its key and revision label."""
    nya = task("user", NYA_U, "completed")
    seed(senv, [rec("1", revision=2, ball=[("user", NYA_U)], received=T0),
                rec("2", revision=1, ball=[("user", NYA_U)], received=T0)],
         revisions={"1": (rev(1, [nya]), rev(2, [task("user", NYA_U, "in_progress")])),
                    "2": (rev(1, [task("user", NYA_U, "in_progress")]),)})
    every = scond({"all": []})
    r = senv.http.post(f"{BASE}/conditions/try", headers=PM_AUTH, json={
        "kind": "submittal", "target": "scope", "condition": every})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 2
    r = senv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        "kind": "submittal", "target": "filter", "condition": every})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 3, body
    keys = [e["id"] for e in body["examples"]]
    assert len(keys) == len(set(keys)) == 3
    from backend.submittal_revisions import row_key
    assert set(keys) == {row_key("1", 1), row_key("1", 2), row_key("2", 1)}
    assert {e["revisionLabel"] for e in body["examples"]} == {
        "S-1 rev 1", "S-1 rev 2", "S-2 rev 1"}


# ====================================================================== NYA review time

def _review_days(env, headers=PM_AUTH, query=SUB):
    return env.http.get(f"{BASE}/settings/review-days?{query}", headers=headers)


def _put_review_days(env, value, headers=PM_AUTH, query=SUB):
    return env.http.put(f"{BASE}/settings/review-days?{query}", headers=headers,
                        json={"reviewBusinessDays": value})


SUB_DEFAULT = {"days": 21, "unit": "business", "saved": False, "reviewBusinessDays": 21}
RFI_DEFAULT = {"days": 7, "unit": "calendar", "saved": False}


def _audits(env, action="review_time_set"):
    return [x for x in env.store.list_audit(P, limit=100) if x["action"] == action]


def test_review_days_get_defaults(senv):
    r = _review_days(senv, headers=AUTH)
    assert (r.status_code, r.json()) == (200, SUB_DEFAULT)
    # RFIs: today's INC 3 log time, 7 calendar days (the default when no kind is given)
    assert _review_days(senv, query="kind=rfi").json() == RFI_DEFAULT
    assert _review_days(senv, query="").json() == RFI_DEFAULT
    assert _review_days(senv, query="kind=bogus").status_code == 400
    senv.store.set_item_kinds(P, ["rfi"], BY)
    assert _review_days(senv).status_code == 404


def test_review_days_old_submittal_key_is_the_default(senv):
    """A present old key was saved by someone (the previous release's setting): saved."""
    senv.store.set_config(P, "review_business_days:submittal", 15)
    assert _review_days(senv).json() == {**SUB_DEFAULT, "days": 15, "reviewBusinessDays": 15,
                                         "saved": True}


def test_review_days_put_validates(senv):
    for bad in (0, 91, 2.5, "x", True, None):
        r = _put_review_days(senv, bad)
        assert (r.status_code, r.json()["error"]) == (422, "bad_review_days"), bad
    for body in ({"days": 5, "unit": "calendar"}, {"days": 5, "unit": "x"}, {}, [5]):
        r = senv.http.put(f"{BASE}/settings/review-days?{SUB}", headers=PM_AUTH, json=body)
        assert (r.status_code, r.json()["error"]) == (422, "bad_review_days"), body
    assert _put_review_days(senv, 15, headers=AUTH).status_code == 403  # staff
    assert _audits(senv) == [] and senv.store.get_config(P, "review_time:submittal") is None


def test_review_days_put_submittal(senv):
    r = _put_review_days(senv, 15)  # today's frontend body
    want = {"days": 15, "unit": "business", "saved": True, "reviewBusinessDays": 15}
    assert (r.status_code, r.json()) == (200, want)
    assert senv.store.get_config(P, "review_time:submittal") == {"days": 15, "unit": "business"}
    # the old key keeps the value (the previous release reads it during a deploy)
    assert senv.store.get_config(P, "review_business_days:submittal") == 15
    [a] = _audits(senv)
    assert a["detail"] == {"itemKind": "submittal",
                           "before": {"days": 21, "unit": "business", "saved": False},
                           "after": {"days": 15, "unit": "business"}}
    r = senv.http.put(f"{BASE}/settings/review-days?{SUB}", headers=PM_AUTH,
                      json={"days": 15, "unit": "business"})
    assert r.json() == want and len(_audits(senv)) == 1  # the same value: no second audit
    assert _review_days(senv).json() == want
    assert _audits(senv, "review_business_days_set") == []


def test_review_days_put_rfi(senv):
    r = senv.http.put(f"{BASE}/settings/review-days?kind=rfi", headers=PM_AUTH,
                      json={"days": 5, "unit": "business"})
    assert (r.status_code, r.json()) == (200, {"days": 5, "unit": "business", "saved": True})
    assert senv.store.get_config(P, "review_time:rfi") == {"days": 5, "unit": "business"}
    assert senv.store.get_config(P, "review_business_days:submittal") is None
    [a] = _audits(senv)
    assert a["detail"] == {"itemKind": "rfi",
                           "before": {"days": 7, "unit": "calendar", "saved": False},
                           "after": {"days": 5, "unit": "business"}}
    # the submittal time is its own
    assert _review_days(senv).json() == SUB_DEFAULT


def test_review_days_put_rfi_keeps_submittal_generation(senv):
    gen = senv.store.view_generation(P)
    sgen = senv.store.view_generation(P, "submittal")
    r = senv.http.put(f"{BASE}/settings/review-days?kind=rfi", headers=PM_AUTH,
                      json={"days": 5})
    assert r.status_code == 200
    assert senv.store.view_generation(P) != gen
    assert senv.store.view_generation(P, "submittal") == sgen


def test_review_days_put_keeps_rfi_generation(senv):
    gen = senv.store.view_generation(P)
    sgen = senv.store.view_generation(P, "submittal")
    assert _put_review_days(senv, 10).status_code == 200
    assert senv.store.view_generation(P) == gen
    assert senv.store.view_generation(P, "submittal") != sgen


# ====================================================================== picker options cache

def _count_builds(monkeypatch) -> list:
    calls: list = []
    real = ac._build_party_names

    def counting(store, pid):
        calls.append(pid)
        return real(store, pid)
    monkeypatch.setattr(ac, "_build_party_names", counting)
    return calls


def test_nya_parties_options_cached_per_generation(senv, monkeypatch):
    from backend.views import forget_generation
    seed(senv, [rec("1", ball=[("company", "C1")])])
    builds = _count_builds(monkeypatch)
    first = parties_doc(senv)
    assert parties_doc(senv) == first and len(builds) == 1  # hit: no second full read
    # a sync stored a new party: the generation moved (this process forgets it after a run)
    seed(senv, [rec("1", ball=[("company", "C1")]), rec("2", ball=[("company", "C2")])])
    forget_generation(P)
    doc = parties_doc(senv)
    assert len(builds) == 2 and len(doc["options"]) == len(first["options"]) + 1
    assert parties_doc(senv) == doc and len(builds) == 2


def test_nya_parties_options_cache_follows_save(senv, monkeypatch):
    seed(senv, [rec("1", ball=[("company", "C1")]), rec("2", ball=[("company", "C2")])])
    builds = _count_builds(monkeypatch)
    doc = parties_doc(senv)
    r = put_parties(senv, [ref_of(doc, "Company One")], doc["version"])
    assert r.status_code == 200, r.text
    assert [p["name"] for p in r.json()["parties"]] == ["Company One"]
    after = parties_doc(senv)  # no forget by hand: the save is never served stale
    assert after["version"] == doc["version"] + 1
    assert [p["name"] for p in after["parties"]] == ["Company One"]
    assert len(builds) >= 2  # the save's config write moved the generation


def test_nya_parties_options_cache_follows_names(senv, monkeypatch):
    from backend.sources.submittals import SubmittalLookups
    from backend.views import forget_generation
    senv.store.merge_people(P, {"UA": "Person Old"}, "seed")
    seed(senv, [rec("1", ball=[("company", "CA"), ("user", "UA")])],
         lookups=SubmittalLookups())
    builds = _count_builds(monkeypatch)
    company = next(o for o in parties_doc(senv)["options"]
                   if o["name"].startswith("Unnamed company"))
    assert company["seenWith"] == ["Person Old"]
    senv.store.merge_people(P, {"UA": "Person New"}, "seed")
    forget_generation(P)
    company = next(o for o in parties_doc(senv)["options"]
                   if o["name"].startswith("Unnamed company"))
    assert company["seenWith"] == ["Person New"] and len(builds) == 2
