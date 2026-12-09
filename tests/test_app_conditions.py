"""Task 13: the condition-builder API -- saved views, Try it, the editor schema, tag parsing and
the project's condition settings (InMemoryStore + FakeAcc-based client; never live ACC)."""
from __future__ import annotations

import re
import threading

import pytest

from backend.app_conditions import TRY_TARGETS
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from backend.store import MAX_PRIVATE_VIEWS
from backend.views import LIVE_ROWS, ROW_SNAPSHOTS
from tests import fixtures as fx
from tests.fakes import InMemoryStore, force_conditions_mode
from tests.test_app import (ADMIN_AUTH, AUTH, BASE, OUTSIDER_AUTH, PM_AUTH, PRINCIPAL_AUTH, P,
                            make)
from tests.test_views_conditions import migrate

BY = "admin@nya.com"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
EMPTY = {"v": 1, "kind": "rfi", "root": {"all": []}}
CONNECTION = {"ref": "connection"}


def cond(root) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def _unkeyed(base: dict) -> dict:
    """A stored label preset with the label field ticked, without its stored field key (which
    it must carry)."""
    assert base.get("fieldKey"), base
    return {k: v for k, v in base.items() if k != "fieldKey"}


def title_has(*words) -> dict:
    return cond({"field": "title", "op": "contains", "values": list(words)})


def inc_tag(n, match="clean", field="title") -> dict:
    return {"field": field, "op": "has_tag", "tag": "inc", "match": match, "values": [n]}


def _route_audits(store) -> int:
    """Project audit rows, without the sign-in's own name fill (`member_name_filled`, written
    the first time a nameless invited member signs in, whatever the route)."""
    return sum(1 for a in store.list_audit(P, limit=10_000) if a["action"] != "member_name_filled")


def conditions(env, mode="conditions"):
    """The INC 1-6 views; `mode` other than `conditions`: a row still on a retired mode."""
    migrate(env.store)
    if mode != "conditions":
        force_conditions_mode(env.store, P, mode)
    return env


@pytest.fixture
def env(clock):
    return make(clock, views=False)


@pytest.fixture
def cenv(env):
    return conditions(env)


def new_view(env, headers=AUTH, **body):
    body = {"name": "My view", "visibility": "private", "filter": EMPTY, "query": "",
            "columns": ["title"], **body}
    return env.http.post(f"{BASE}/views", headers=headers, json=body)


def listed(env, headers=AUTH):
    r = env.http.get(f"{BASE}/views?kind=rfi", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def view_of(env, view_id, headers=AUTH):
    return next(v for v in listed(env, headers)["views"] if v["id"] == view_id)


# ====================================================================== access matrix

def test_seen_undo_on_others_private_view_404(cenv):
    vid = new_view(cenv, PM_AUTH, name="PM only").json()["id"]
    r = cenv.http.post(f"{BASE}/views/{vid}/seen", headers=PM_AUTH,
                       json={"cutoff": "2026-11-25T12:00:00+00:00"})
    assert r.status_code == 200 and r.json()["undoable"] is True
    undo = {"cutoff": r.json()["cutoff"], "previous": None}
    for headers in (AUTH, ADMIN_AUTH):  # someone else's private view: as unknown
        assert cenv.http.post(f"{BASE}/views/{vid}/seen/undo", headers=headers,
                              json=undo).status_code == 404
    assert cenv.http.post(f"{BASE}/views/{vid}/seen/undo", headers=PM_AUTH,
                          json=undo).status_code == 200


def test_others_private_view_404_even_for_admin(cenv):
    r = new_view(cenv, name="Ursula only")
    assert r.status_code == 201, r.text
    v = r.json()
    assert (v["visibility"], v["mine"], v["canEdit"], v["canEditBase"]) == (
        "private", True, True, False)
    vid = v["id"]
    assert vid in [x["id"] for x in listed(cenv)["views"]]
    for headers in (ADMIN_AUTH, PM_AUTH):
        assert vid not in [x["id"] for x in listed(cenv, headers)["views"]]
        assert cenv.http.get(f"{BASE}/views/{vid}/rows", headers=headers).status_code == 404
        assert cenv.http.put(f"{BASE}/views/{vid}", headers=headers,
                             json={"version": 1, "name": "Mine now"}).status_code == 404
        assert cenv.http.delete(f"{BASE}/views/{vid}?version=1",
                                headers=headers).status_code == 404
        assert cenv.http.post(f"{BASE}/views/{vid}/seen", headers=headers,
                              json={"cutoff": "2026-11-25T12:00:00+00:00"}).status_code == 404
        assert cenv.http.post(f"{BASE}/views/{vid}/decisions", headers=headers, json={
            "rfiId": "x", "decision": "accepted", "expectedVersion": None,
            "signature": "s"}).status_code == 404
        assert cenv.http.post(f"{BASE}/conditions/try", headers=headers, json={
            "kind": "rfi", "target": "filter", "condition": EMPTY,
            "viewId": vid}).status_code == 404
        assert cenv.http.post(f"{BASE}/views", headers=headers, json={
            "name": "Copy", "visibility": "private", "fromViewId": vid}).status_code == 404
    assert cenv.store.get_view_def(P, vid)["name"] == "Ursula only"
    assert cenv.http.get(f"{BASE}/views/{vid}/rows", headers=AUTH).status_code == 200
    # private views are never audited
    assert not [a for a in cenv.store.list_audit(P) if (a["detail"] or {}).get("id") == vid]


def test_staff_creates_shared_cannot_edit_others_or_base(cenv):
    assert listed(cenv)["canCreateShared"] is True
    mine = new_view(cenv, name="Staff shared", visibility="shared").json()
    assert (mine["visibility"], mine["mine"], mine["canEdit"], mine["canEditBase"]) == (
        "shared", True, True, False)
    theirs = new_view(cenv, PM_AUTH, name="PM shared", visibility="shared").json()
    assert view_of(cenv, theirs["id"])["canEdit"] is False
    assert view_of(cenv, "inc-3")["canEdit"] is False  # migrated: no owner
    base = {"include": cond(inc_tag(3)), "review": None}

    # someone else's shared view, a migrated one, a base filter: refused, nothing written
    assert cenv.http.put(f"{BASE}/views/{theirs['id']}", headers=AUTH,
                         json={"version": 1, "name": "Taken"}).status_code == 403
    assert cenv.http.delete(f"{BASE}/views/{theirs['id']}?version=1",
                            headers=AUTH).status_code == 403
    assert cenv.http.put(f"{BASE}/views/inc-3", headers=AUTH,
                         json={"version": 1, "query": "x"}).status_code == 403
    assert cenv.http.put(f"{BASE}/views/{mine['id']}", headers=AUTH,
                         json={"version": 1, "baseFilter": base}).status_code == 403
    assert new_view(cenv, name="With base", visibility="shared",
                    baseFilter=base).status_code == 403
    assert cenv.http.put(f"{BASE}/views/order", headers=AUTH,
                         json={"ids": [v["id"] for v in listed(cenv)["views"]
                                       if v["visibility"] == "shared"]}).status_code == 403
    assert cenv.store.get_view_def(P, theirs["id"])["version"] == 1

    # own shared view: edit (sending the unchanged base filter is not a base edit) and delete
    r = cenv.http.put(f"{BASE}/views/{mine['id']}", headers=AUTH,
                      json={"version": 1, "name": "Staff shared 2", "baseFilter": None})
    assert r.status_code == 200 and r.json()["version"] == 2, r.text
    assert cenv.http.delete(f"{BASE}/views/{mine['id']}?version=2",
                            headers=AUTH).status_code == 204
    actions = [a["action"] for a in cenv.store.list_audit(P)
               if (a["detail"] or {}).get("id") in (mine["id"], theirs["id"])]
    assert sorted(actions) == ["view_created", "view_created", "view_deleted", "view_updated"]


def test_pm_edits_any_shared_and_base(cenv):
    staff = new_view(cenv, name="Staff shared", visibility="shared").json()
    base = {"include": cond(inc_tag(3)), "review": cond(inc_tag(3, "any"))}
    r = cenv.http.put(f"{BASE}/views/{staff['id']}", headers=PM_AUTH,
                      json={"version": 1, "name": "Renamed by PM", "baseFilter": base})
    assert r.status_code == 200, r.text
    v = r.json()
    assert (v["name"], v["hasReview"], v["baseFilter"], v["canEditBase"]) == (
        "Renamed by PM", True, base, True)
    upd = next(a for a in cenv.store.list_audit(P) if a["action"] == "view_updated")
    assert upd["by"] == "pm@nya.com"
    assert upd["detail"]["before"]["name"] == "Staff shared"
    assert upd["detail"]["after"]["base_filter"] == base
    assert new_view(cenv, PM_AUTH, name="PM with base", visibility="shared",
                    baseFilter=base).status_code == 201
    r = cenv.http.put(f"{BASE}/views/inc-3", headers=PM_AUTH,
                      json={"version": 1, "query": "slab"})
    assert r.status_code == 200 and r.json()["query"] == "slab"
    assert cenv.http.delete(f"{BASE}/views/{staff['id']}?version=2",
                            headers=PM_AUTH).status_code == 204
    # a private view cannot carry a base filter
    r = new_view(cenv, PM_AUTH, name="Private base", baseFilter=base)
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition"


def test_unassigned_principal_read_only(cenv):
    h = PRINCIPAL_AUTH
    out = listed(cenv, h)
    assert out["canCreateShared"] is False
    assert all(not v["canEdit"] and not v["canEditBase"] for v in out["views"])
    assert new_view(cenv, h, name="Shared try", visibility="shared").status_code == 403
    assert cenv.http.put(f"{BASE}/views/inc-3", headers=h,
                         json={"version": 1, "query": "x"}).status_code == 403
    assert cenv.http.delete(f"{BASE}/views/inc-3?version=1", headers=h).status_code == 403
    assert cenv.http.post(f"{BASE}/views/inc-3/decisions", headers=h, json={
        "rfiId": "x", "decision": "accepted", "expectedVersion": None,
        "signature": "s"}).status_code == 403
    for name in ("scope", "received", "tags"):
        cur = cenv.http.get(f"{BASE}/settings/{name}", headers=h)
        assert cur.status_code == 200
        assert cenv.http.put(f"{BASE}/settings/{name}", headers=h,
                             json=cur.json()).status_code == 403
    assert cenv.http.post(f"{BASE}/conditions/try", headers=h, json={
        "kind": "rfi", "target": "highlight", "condition": title_has("x")}).status_code == 403
    # reading stays open: rows, schema, Try it on a filter
    assert cenv.http.get(f"{BASE}/views/inc-3/rows", headers=h).status_code == 200
    assert cenv.http.get(f"{BASE}/conditions/schema?kind=rfi", headers=h).status_code == 200
    assert cenv.http.post(f"{BASE}/conditions/try", headers=h, json={
        "kind": "rfi", "target": "filter", "condition": title_has("x")}).status_code == 200
    # a private view needs only `view` (spec Permissions)
    assert new_view(cenv, h, name="Pria's").status_code == 201
    # non-members see nothing
    assert cenv.http.get(f"{BASE}/views", headers=OUTSIDER_AUTH).status_code == 403


# ====================================================================== list / CRUD

def test_views_list_mode_follows_column_not_views(env):
    """`mode` is the raw column (a row still on a retired mode shows it, so ops sees it); the
    views are listed whatever it says."""
    out = listed(env)
    assert (out["mode"], out["views"]) == ("conditions", [])
    conditions(env)
    out = listed(env)
    assert out["mode"] == "conditions"
    assert [v["id"] for v in out["views"]] == [f"inc-{n}" for n in range(1, 7)]
    for mode in ("shadow", "legacy", "conditions"):
        force_conditions_mode(env.store, P, mode)
        out = listed(env)
        assert out["mode"] == mode and len(out["views"]) == 6


def test_views_list_shape(cenv):
    out = listed(cenv)
    assert set(out) == {"mode", "canCreateShared", "hasLabelField", "views", "notices"}
    assert out["notices"] == []
    v = out["views"][2]
    assert set(v) == {"id", "name", "visibility", "mine", "hasReview", "position", "version",
                      "canEdit", "canEditBase", "createdAt", "filter", "baseFilter", "filterSummary",
                      "query", "columns", "rulesWithoutIncrementField",
                      "decisionsToRecheck", "incrementFieldTooMany", "rulePreset", "ruleConditions",
                      "baseSummary"}
    assert v["rulesWithoutIncrementField"] is False and v["decisionsToRecheck"] == 0
    assert v["incrementFieldTooMany"] is False
    assert (v["id"], v["name"], v["hasReview"], v["mine"]) == ("inc-3", "INC 3", True, False)
    assert v["filterSummary"] == "All RFIs in scope"
    mine = new_view(cenv, name="Fire", filter=title_has("fire")).json()
    assert mine["filterSummary"] and not UUID_RE.search(mine["filterSummary"])
    assert listed(cenv)["views"][-1]["id"] == mine["id"]  # shared first, then own private
    assert cenv.http.get(f"{BASE}/views?kind=issue", headers=AUTH).status_code == 400


def test_create_view_422_messages(cenv):
    bad = cond({"field": "dueDate", "op": "within_next_days"})
    r = new_view(cenv, filter=bad)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_condition"
    [message] = r.json()["messages"]
    assert message.endswith(": 'within next days' needs a number of days")
    r = new_view(cenv, PM_AUTH, visibility="shared",
                 baseFilter={"include": EMPTY, "review": None})
    assert r.status_code == 422 and r.json()["messages"] == ["Add at least one condition"]
    node = title_has("x")["root"]
    for _ in range(5):
        node = {"all": [node]}
    too_deep = cond(node)
    r = new_view(cenv, filter=too_deep)
    assert r.status_code == 422 and "at most 4" in r.json()["messages"][0]
    for name in ("", "x" * 121):
        r = new_view(cenv, name=name)
        assert r.status_code == 422 and r.json()["error"] == "invalid_name"
    assert new_view(cenv, visibility="public").status_code == 400
    assert new_view(cenv, columns="title").status_code == 400
    assert new_view(cenv, columns=[{"label": "no key"}]).status_code == 400
    assert new_view(cenv, columns=[3]).status_code == 400
    for i in range(MAX_PRIVATE_VIEWS):
        cenv.store.create_view(P, "rfi", {"name": f"V{i}", "visibility": "private",
                                          "owner_key": "user@nya.com", "filter": EMPTY}, BY)
    r = new_view(cenv, name="One too many")
    assert r.status_code == 422 and r.json() == {"error": "too_many_private_views"}
    # copy from a visible view: absent parts come from it
    r = new_view(cenv, PM_AUTH, name="From INC 3", columns=None, query=None, filter=None,
                 fromViewId="inc-3")
    src = cenv.store.get_view_def(P, "inc-3")
    assert r.status_code == 201, r.text
    assert (r.json()["columns"], r.json()["query"], r.json()["baseFilter"]) == (
        src["columns"], src["query"], None)


def test_view_columns_are_the_field_objects(cenv):
    """The Views tab sends ConfigTab's {key, label, type, enabled, order} objects; a view saved
    with plain keys (older rows) reads back as objects too."""
    cols = [{"key": "title", "label": "Title", "type": "string", "enabled": True, "order": 1},
            {"key": "status", "label": "Status", "type": "string", "enabled": False,
             "order": 2}]
    r = new_view(cenv, name="Objects", columns=cols)
    assert r.status_code == 201, r.text
    assert r.json()["columns"] == cols
    r = new_view(cenv, name="Keys", columns=["title", "dueDate"])
    assert r.status_code == 201, r.text
    assert r.json()["columns"] == [
        {"key": "title", "type": "string", "label": "Title", "order": 1, "enabled": True},
        {"key": "dueDate", "type": "date", "label": "Due (per ACC)", "order": 2,
         "enabled": True}]

def test_put_view_409_stale_with_current(cenv):
    v = new_view(cenv, name="Mine").json()
    r1 = cenv.http.put(f"{BASE}/views/{v['id']}", headers=AUTH,
                       json={"version": 1, "query": "fire"})
    assert r1.status_code == 200 and r1.json()["version"] == 2
    r2 = cenv.http.put(f"{BASE}/views/{v['id']}", headers=AUTH,
                       json={"version": 1, "query": "slab"})
    assert r2.status_code == 409
    assert r2.json()["error"] == "stale_view"
    assert r2.json()["view"] == r1.json()
    r3 = cenv.http.delete(f"{BASE}/views/{v['id']}?version=1", headers=AUTH)
    assert r3.status_code == 409 and r3.json()["view"]["version"] == 2
    assert cenv.http.put(f"{BASE}/views/{v['id']}", headers=AUTH,
                         json={"query": "x"}).status_code == 400
    assert cenv.http.delete(f"{BASE}/views/{v['id']}", headers=AUTH).status_code == 400
    r = cenv.http.put(f"{BASE}/views/{v['id']}", headers=AUTH,
                      json={"version": 2, "filter": cond({"field": "title", "op": "contains"})})
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition"
    assert cenv.http.put(f"{BASE}/views/nope", headers=AUTH,
                         json={"version": 1, "query": "x"}).status_code == 404


def test_duplicate_view_name_409(cenv):
    assert new_view(cenv, name="Fire").status_code == 201
    r = new_view(cenv, name=" fire ")
    assert r.status_code == 409 and r.json() == {"error": "duplicate_name"}
    assert new_view(cenv, PM_AUTH, name="fire").status_code == 201  # per owner
    r = new_view(cenv, PM_AUTH, name="inc 3", visibility="shared")
    assert r.status_code == 409 and r.json() == {"error": "duplicate_name"}
    other = new_view(cenv, name="Other").json()
    r = cenv.http.put(f"{BASE}/views/{other['id']}", headers=AUTH,
                      json={"version": 1, "name": "FIRE"})
    assert r.status_code == 409 and r.json() == {"error": "duplicate_name"}


def test_put_inc_view_leaves_config_increments(cenv):
    """The retired increments config is never written by a view save (no mirror)."""
    stored = {"INC 2": {"searchTerm": "x", "fields": ["title"]}}
    cenv.store.set_config(P, "increments", stored)
    r = cenv.http.put(f"{BASE}/views/inc-2", headers=PM_AUTH,
                      json={"version": 1, "query": "slab OR edge",
                            "columns": [{"key": "title", "label": "Title", "type": "string",
                                         "enabled": True, "order": 1}]})
    assert r.status_code == 200, r.text
    assert r.json()["query"] == "slab OR edge"
    assert cenv.store.get_config(P, "increments") == stored


def test_delete_keeps_decisions(cenv):
    rows = cenv.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).json()
    row = (rows["items"] + rows["review"])[0]
    r = cenv.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "accepted",
        "expectedVersion": row["decisionVersion"], "signature": row["signature"]})
    assert r.status_code == 200, r.text
    assert cenv.store.get_view_decisions(P, "inc-3")[row["id"]].decision == "accepted"
    assert cenv.http.delete(f"{BASE}/views/inc-3?version=1", headers=AUTH).status_code == 403
    assert cenv.http.delete(f"{BASE}/views/inc-3?version=1", headers=PM_AUTH).status_code == 204
    assert cenv.store.get_view_def(P, "inc-3") is None
    assert cenv.store.get_view_decisions(P, "inc-3")[row["id"]].decision == "accepted"
    deleted = next(a for a in cenv.store.list_audit(P) if a["action"] == "view_deleted")
    assert deleted["detail"]["before"]["name"] == "INC 3" and deleted["detail"]["after"] is None
    assert cenv.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).status_code == 404


def test_reorder_shared_only(cenv):
    mine = new_view(cenv, name="Private").json()
    shared = [v["id"] for v in listed(cenv)["views"] if v["visibility"] == "shared"]
    r = cenv.http.put(f"{BASE}/views/order", headers=PM_AUTH, json={"ids": shared[::-1]})
    assert r.status_code == 200, r.text
    assert [v["id"] for v in r.json()["views"]
            if v["visibility"] == "shared"] == shared[::-1]
    for ids in (shared[::-1] + [mine["id"]], shared[1:], "inc-1"):
        r = cenv.http.put(f"{BASE}/views/order", headers=PM_AUTH, json={"ids": ids})
        assert r.status_code == 422 and r.json() == {"error": "invalid_order"}, ids
    assert [v["id"] for v in listed(cenv)["views"] if v["visibility"] == "shared"] == \
        shared[::-1]
    audit = [a for a in cenv.store.list_audit(P) if a["action"] == "views_reordered"]
    assert len(audit) == 1 and audit[0]["detail"]["after"] == shared[::-1]


# ====================================================================== rows / decisions / seen

def test_rows_payload_shape_and_server_timing(cenv):
    r = cenv.http.get(f"{BASE}/views/inc-3/rows?q=&fields=title,status", headers=AUTH)
    assert r.status_code == 200
    assert re.fullmatch(r"view;dur=\d+\.\d, total;dur=\d+\.\d", r.headers["Server-Timing"])
    body = r.json()
    assert {"view", "viewId", "increment", "hasReview", "items", "review", "rejected",
            "counts", "warnings", "sync", "flagDefs", "generatedAt"} <= set(body)
    assert "durationMs" not in body
    assert (body["viewId"], body["view"], body["increment"]) == ("inc-3", "INC 3", 3)
    assert body["items"] and set(body["items"][0]) >= {"id", "title", "status"}
    assert cenv.http.get(f"{BASE}/views/nope/rows", headers=AUTH).status_code == 404


def test_decisions_on_a_legacy_row_are_view_decisions_by_id_and_name(env):
    """A row still on the retired legacy mode is served in conditions mode: decisions by id
    and by name both write the view's decisions; seen by id and by name share the view id."""
    conditions(env, "legacy")
    view = env.http.get(f"{BASE}/views/INC%203", headers=AUTH).json()
    row = next(x for x in view["items"] if x["id"] == fx.RFI_05887["id"])
    body = {"rfiId": row["id"], "decision": "accepted",
            "expectedVersion": row["decisionVersion"], "signature": row["signature"]}
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json=body)
    assert r.status_code == 200 and r.json()["row"]["decision"] == "accepted"
    r = env.http.post(f"{BASE}/views/INC%203/decisions", headers=AUTH, json={
        **body, "decision": "rejected", "expectedVersion": 1})
    assert r.status_code == 200 and r.json()["row"]["decisionVersion"] == 2
    assert env.store.get_view_decisions(P, "inc-3")[row["id"]].decision == "rejected"
    cutoff = {"cutoff": "2026-11-25T12:00:00+00:00"}
    assert env.http.post(f"{BASE}/views/inc-3/seen", headers=AUTH, json=cutoff).json() == \
        {"ok": True, "previous": None, "cutoff": cutoff["cutoff"], "undoable": True}
    assert env.store.get_last_seen(P, "oid-user", "inc-3") is not None
    r = env.http.post(f"{BASE}/views/INC%203/seen", headers=AUTH, json=cutoff)
    assert r.status_code == 200 and r.json()["undoable"] is False  # the same key


def test_decision_errors_are_409(cenv):
    mine = new_view(cenv, name="No pile").json()
    r = cenv.http.post(f"{BASE}/views/{mine['id']}/decisions", headers=AUTH, json={
        "rfiId": fx.RFI_05887["id"], "decision": "accepted", "expectedVersion": None,
        "signature": "s"})
    assert r.status_code == 409 and r.json() == {"error": "no_review_pile"}
    v = cenv.store.get_view_def(P, "inc-3")
    cenv.store.update_view(P, "inc-3", {"base_filter": {
        "include": cond(inc_tag(3)), "review": cond({"field": "title", "op": "has_tag",
                                                     "tag": "gone", "match": "any",
                                                     "values": [1]})}}, v["version"], BY)
    r = cenv.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": fx.RFI_05887["id"], "decision": "accepted", "expectedVersion": None,
        "signature": "s"})
    assert r.status_code == 409 and r.json() == {"error": "review_rules_unusable"}


# ====================================================================== Try it

class WriteGuard:
    """Forwards to the store; once armed, any call that is not a read raises."""
    READS = ("get_", "list_", "scope_", "member_role", "member_access", "firm_left",
             "memberships", "received_backlog",
             "sync_health", "all_ids", "candidate_ids", "open_", "rfi_versions",
             "rfi_rows_versioned")

    def __init__(self, store):
        self._store = store
        self.armed = False
        self.refused: list[str] = []

    def __getattr__(self, name):
        attr = getattr(self._store, name)
        if not self.armed or not callable(attr) or name.startswith(self.READS):
            return attr

        def refused(*args, **kwargs):
            self.refused.append(name)
            raise RuntimeError(f"write during Try it: {name}")
        return refused


def many_rfis(n=15):
    return [fx.make_rfi(title=f"INC 3 - Item {i}") for i in range(n)]


def test_try_targets_no_writes_no_acc(clock):
    base_store = InMemoryStore(now=clock)
    guard = WriteGuard(base_store)
    env = make(clock, store=guard, rfis=fx.real_rfis() + many_rfis())
    conditions(env)
    assert set(TRY_TARGETS) == {"scope", "base", "filter", "received", "highlight"}
    audit_before = _route_audits(base_store)
    env.acc.calls.clear()
    guard.armed = True
    bodies = [
        {"target": "scope", "condition": fx.legacy_scope()},
        {"target": "scope", "condition": cond({"field": "status", "op": "in",
                                               "values": ["open"]})},
        {"target": "base", "baseFilter": fx.legacy_base_filter(3, fx.INCREMENT_ATTR)},
        {"target": "filter", "condition": title_has("item"), "viewId": "inc-3"},
        {"target": "filter", "condition": title_has("item")},
        {"target": "highlight", "condition": title_has("item"), "viewId": "inc-3"},
        {"target": "received", "definition": fx.legacy_received()},
    ]
    for body in bodies:
        r = env.http.post(f"{BASE}/conditions/try", headers=PM_AUTH, json={"kind": "rfi", **body})
        assert r.status_code == 200, (body, r.text)
        out = r.json()
        assert out["errors"] == [] and isinstance(out["durationMs"], (int, float)), out
        assert len(out["examples"]) <= 10
    assert guard.refused == [] and env.acc.calls == []
    assert _route_audits(base_store) == audit_before


def test_try_results(cenv):
    def tryit(**body):
        r = cenv.http.post(f"{BASE}/conditions/try", headers=PM_AUTH, json={"kind": "rfi", **body})
        assert r.status_code == 200, r.text
        return r.json()

    scope_now = len(cenv.store.scope_ids(P))
    same = tryit(target="scope", condition=fx.legacy_scope())
    assert (same["count"], same["delta"]) == (scope_now, {"added": 0, "removed": 0})
    narrower = tryit(target="scope", condition=cond({"field": "status", "op": "in",
                                                     "values": ["openRev1"]}))
    assert narrower["count"] == 0
    assert narrower["delta"] == {"added": 0, "removed": scope_now}
    timed = tryit(target="scope", condition=cond({"field": "dueDate", "op": "overdue"}))
    assert timed["count"] == 0 and timed["errors"]

    base = tryit(target="base", baseFilter=fx.legacy_base_filter(3, fx.INCREMENT_ATTR))
    rows = cenv.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).json()
    assert base["counts"] == {"items": rows["counts"]["items"],
                              "review": rows["counts"]["review"]}
    assert base["count"] == base["counts"]["items"] + base["counts"]["review"]

    flt = tryit(target="filter", condition=title_has("penthouse"), viewId="inc-3")
    assert flt["count"] == 1 and flt["delta"]["removed"] >= 1
    assert flt["examples"][0]["customIdentifier"] == "05891"

    # the draft replaces the saved filter and query (not stacked on them)
    narrow = new_view(cenv, PM_AUTH, name="Narrow", visibility="shared",
                      filter=title_has("penthouse"), query="seq",
                      baseFilter=fx.legacy_base_filter(3, fx.INCREMENT_ATTR)).json()
    assert cenv.http.get(f"{BASE}/views/{narrow['id']}/rows",
                         headers=AUTH).json()["counts"]["items"] == 1
    broad = tryit(target="filter", condition=title_has("inc", "nc"), viewId=narrow["id"])
    assert broad["count"] > 1 and broad["delta"]["added"] == broad["count"] - 1
    assert broad["delta"]["removed"] == 0
    hl = tryit(target="highlight", condition=title_has("inc", "nc"), viewId=narrow["id"])
    assert hl["count"] == broad["count"] and "delta" not in hl
    base_rows = rows["counts"]["items"] + rows["counts"]["review"]
    assert tryit(target="filter", condition=EMPTY, viewId=narrow["id"])["count"] == base_rows

    bad = tryit(target="filter", condition=cond({"field": "title", "op": "contains"}))
    assert bad["count"] == 0 and bad["examples"] == [] and bad["errors"]

    rec = tryit(target="received", definition=fx.legacy_received())
    assert rec["count"] == 0 and rec["pending"] == scope_now  # nothing crawled yet
    r = cenv.http.post(f"{BASE}/conditions/try", headers=PM_AUTH,
                       json={"kind": "rfi", "target": "nope", "condition": EMPTY})
    assert r.status_code == 400


def test_try_received_counts_changes_from_stored_entries(cenv):
    rid = fx.RFI_05891["id"]
    entries = [{"published": "2026-01-05T10:00:00Z",
                "differences": [{"propertyName": "status", "newValue": "open"}]},
               {"published": "2026-01-09T10:00:00Z",
                "differences": [{"propertyName": "assignedTo",
                                 "newValue": [{"id": fx.NYA_USER_ID}]}]}]
    cenv.store.set_activity_log(P, {rid: ("sig", None, entries)})
    by_status = {**fx.legacy_received(), "condition": {"all": [
        {"field": "status", "op": "in", "values": ["open"]}]}}
    out = cenv.http.post(f"{BASE}/conditions/try", headers=PM_AUTH, json={
        "kind": "rfi", "target": "received", "definition": by_status}).json()
    assert out["errors"] == [] and out["count"] == 1, out
    assert out["examples"][0]["id"] == rid
    assert "2026-01-05" in out["examples"][0]["why"]
    assert out["pending"] == len(cenv.store.scope_ids(P)) - 1


def test_try_examples_max_10_and_why_has_no_ids(clock):
    env = conditions(make(clock, rfis=fx.real_rfis() + many_rfis(15)))
    for body in ({"target": "scope", "condition": fx.legacy_scope()},
                 {"target": "filter", "condition": cond({"all": [
                     {"field": "assignedTo", "op": "in", "values": [CONNECTION]},
                     {"field": "rfiTypeId", "op": "in", "values": [fx.TYPE_DEFAULT]},
                     inc_tag(3, "any")]})},
                 {"target": "base", "baseFilter": fx.legacy_base_filter(3, fx.INCREMENT_ATTR)}):
        out = env.http.post(f"{BASE}/conditions/try", headers=PM_AUTH,
                            json={"kind": "rfi", **body}).json()
        assert out["count"] > 10 and len(out["examples"]) == 10, (body, out)
        ex = out["examples"]
        assert [e["customIdentifier"] for e in ex] == sorted(
            (e["customIdentifier"] for e in ex), reverse=True)
        for e in ex:
            assert set(e) == {"id", "customIdentifier", "title", "why"}
            assert e["why"] and not UUID_RE.search(e["why"])
            assert fx.NYA_USER_ID not in e["why"], e["why"]


def test_deeply_nested_condition_is_a_clean_error_not_a_500(cenv):
    # the live crash was ~400 groups deep; the body is written by hand because json.dumps
    # of something this deep can itself hit the recursion limit under pytest
    depth = 450
    leaf = '{"field": "title", "op": "contains", "values": ["x"]}'
    deep = '{"v": 1, "kind": "rfi", "root": ' + '{"all": [' * depth + leaf + ']}' * depth + '}'
    hdrs = {**PM_AUTH, "Content-Type": "application/json"}
    msg = "Groups can be nested at most 4 deep"
    for target in ("filter", "highlight", "scope"):
        body = f'{{"kind": "rfi", "target": "{target}", "condition": {deep}}}'
        r = cenv.http.post(f"{BASE}/conditions/try", headers=hdrs, content=body)
        assert r.status_code < 500, (target, r.text)
        assert msg in r.json()["errors"], (target, r.json())
    body = ('{"name": "Deep", "visibility": "private", "query": "", "columns": ["title"], '
            f'"filter": {deep}}}')
    r = cenv.http.post(f"{BASE}/views", headers=hdrs, content=body)
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition", r.text
    assert msg in r.json()["messages"]
    cur = cenv.http.get(f"{BASE}/settings/scope", headers=PM_AUTH).json()
    body = f'{{"version": {cur["version"]}, "value": {{"rfi": {deep}}}}}'
    r = cenv.http.put(f"{BASE}/settings/scope", headers=hdrs, content=body)
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition", r.text
    assert msg in r.json()["messages"]


def test_try_highlight_needs_edit_rules(cenv):
    body = {"kind": "rfi", "target": "highlight", "condition": title_has("inc")}
    for headers in (PRINCIPAL_AUTH,):
        assert cenv.http.post(f"{BASE}/conditions/try", headers=headers,
                              json=body).status_code == 403
    for headers in (AUTH, PM_AUTH, ADMIN_AUTH):
        r = cenv.http.post(f"{BASE}/conditions/try", headers=headers, json=body)
        assert r.status_code == 200 and r.json()["count"] >= 1, r.text
    out = cenv.http.post(f"{BASE}/conditions/try", headers=AUTH, json={
        **body, "condition": EMPTY}).json()
    assert out["errors"] == ["Add at least one condition"]


# ====================================================================== schema / tags

def test_schema_unknown_status_code_listed_under_other(cenv, monkeypatch):
    """A status the app does not group (ACC added one) is listed under "Other", never dropped."""
    from backend import app_conditions
    from backend.acc.fields import STATUS_OPTIONS
    monkeypatch.setattr(app_conditions, "STATUS_OPTIONS",
                        STATUS_OPTIONS + (("inReview", "In review"),))
    r = cenv.http.get(f"{BASE}/conditions/schema?kind=rfi", headers=AUTH)
    assert r.status_code == 200
    last = r.json()["statusGroups"][-1]
    assert last == {"name": "Other", "statuses": [{"id": "inReview", "name": "In review"}]}


def test_schema_names_and_ids(cenv):
    r = cenv.http.get(f"{BASE}/conditions/schema?kind=rfi", headers=AUTH)
    assert r.status_code == 200
    s = r.json()
    assert set(s) == {"fields", "statusGroups", "tagSets", "people", "connection",
                      "hasLabelField"}
    by_key = {f["key"]: f for f in s["fields"]}
    assert by_key["status"]["operators"] == ["in"]
    assert by_key["dueDate"]["operators"][0] == "overdue"
    assert "overdue" not in by_key["createdAt"]["operators"]
    assert by_key["daysOpen"] == {"key": "daysOpen", "name": "Days open",
                                  "valueKind": "number", "operators": ["more_than", "at_most"]}
    assert by_key["anyText"]["name"].startswith("Any text")
    assert by_key["receivedByNyaAt"]["valueKind"] == "date"
    assert "respondedByNyaAt" not in by_key  # a table column only
    assert by_key["assignedTo"]["valueKind"] == "people"
    for f in s["fields"]:
        assert f["name"] and not UUID_RE.search(f["name"]) and f["operators"]
        assert set(f) >= {"key", "name", "valueKind", "operators"}
    assert "responses" not in by_key  # complex fields are not filterable
    groups = {g["name"]: [x["id"] for x in g["statuses"]] for g in s["statusGroups"]}
    assert groups["Open"] == ["open", "openRev1", "openRev2"]
    assert groups["Answered"][0] == "answered" and groups["Closed"] == ["closed"]
    assert [g["name"] for g in s["statusGroups"]] == [
        "Open", "Answered", "Closed", "Void", "Draft", "Submitted", "Rejected"]
    assert all(x["name"] for g in s["statusGroups"] for x in g["statuses"])
    ignored = {x["id"] for g in s["statusGroups"] for x in g["statuses"] if x.get("ignored")}
    assert ignored == {"draft", "void"}  # the editor says "Not listed in views" under them
    assert s["tagSets"] == [{"id": "inc", "name": "Increment", "from": 1, "to": 6}]
    assert {"id": fx.NYA_USER_ID, "name": "NYA"} in s["people"] or s["people"] == [] or \
        all(p["name"] for p in s["people"])
    assert s["connection"] == {"ref": "connection", "name": "The connected ACC account"}
    assert cenv.http.get(f"{BASE}/conditions/schema?kind=issue",
                         headers=AUTH).status_code == 400


def test_schema_marks_a_typed_field_name_manual(cenv):
    """The editor shows ACC names in sentence case but an admin's typed name as typed: the
    schema says which is which (`nameSource: "manual"` only)."""
    store = cenv.store
    store.record_discovered(P, "rfi", {fx.INCREMENT_ATTR: DiscoveredField(
        {"options"}, set(fx.INCREMENT_OPTIONS.values()))}, fx.BASE_TIME)
    store.set_catalog_names(P, "rfi", "import", {fx.INCREMENT_ATTR: "Ball In Court"}, {},
                            "test")
    field = lambda: {f["key"]: f for f in cenv.http.get(  # noqa: E731
        f"{BASE}/conditions/schema?kind=rfi", headers=AUTH).json()["fields"]}[fx.INCREMENT_ATTR]
    assert field()["name"] == "Ball In Court" and "nameSource" not in field()
    from backend.catalog import load_catalog
    store.update_catalog_field(P, "rfi", fx.INCREMENT_ATTR, name="Zone Of Work",
                               expected_version=load_catalog(store, P).version, by="test")
    assert field()["name"] == "Zone Of Work" and field()["nameSource"] == "manual"


def test_tags_parse(cenv):
    def parse(tag_set, text):
        return cenv.http.post(f"{BASE}/conditions/tags/parse", headers=AUTH,
                              json={"tagSet": tag_set, "text": text})

    r = parse("inc", "INC 3/4 then NC5, Acme Inc. 3-inch")
    assert r.status_code == 200
    assert r.json() == {"findings": [{"raw": "INC 3/4", "values": [3, 4], "kind": "clean"},
                                     {"raw": "NC5", "values": [5], "kind": "misspelled"}]}
    unsaved = {"name": "Phase", "word": "PH", "values": {"from": 1, "to": 3},
               "misspellings": []}
    r = parse(unsaved, "PH2-3")
    assert r.status_code == 200 and r.json()["findings"][0]["values"] == [2, 3]
    for bad in ("nope", {"name": "X", "word": "", "values": {"from": 1, "to": 2},
                         "misspellings": []}, 7):
        r = parse(bad, "INC 3")
        assert r.status_code == 422 and r.json()["error"] == "invalid_tag_set", bad
    assert parse("inc", None).status_code == 400


# ====================================================================== settings

def test_settings_get_effective_values_never_null(env):
    for name in ("scope", "received", "tags"):
        r = env.http.get(f"{BASE}/settings/{name}", headers=AUTH)
        assert r.status_code == 200 and r.json()["value"] is not None, name
    scope = env.http.get(f"{BASE}/settings/scope", headers=AUTH).json()
    assert scope["value"] == {"rfi": cp.NYA_SCOPE}  # a new project: no extra condition
    rec = env.http.get(f"{BASE}/settings/received", headers=AUTH).json()
    assert rec["version"] == 0
    assert rec["value"]["condition"] == cond(DEFAULT_RECEIVED["condition"])
    assert rec["value"]["fallback"] == ["openedAt", "createdAt"]
    assert env.http.get(f"{BASE}/settings/tags", headers=AUTH).json() == {"version": 0,
                                                                            "value": []}


def test_settings_put_requires_conditions_mode_and_versions(env):
    conditions(env, "legacy")
    cur = env.http.get(f"{BASE}/settings/scope", headers=PM_AUTH).json()
    r = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH, json=cur)
    assert r.status_code == 409 and r.json() == {"error": "conditions_not_enabled"}
    assert env.http.put(f"{BASE}/settings/scope", headers=AUTH, json=cur).status_code == 403
    force_conditions_mode(env.store, P, "conditions")

    started = []
    env.coord.start_soon = lambda mode, **kw: started.append(mode)
    narrower = {"rfi": cond({"all": [{"field": "status", "op": "in", "values": ["open"]},
                                     {"field": "assignedTo", "op": "in",
                                      "values": [CONNECTION]}]})}
    r = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                     json={"version": cur["version"], "value": narrower})
    assert r.status_code == 200, r.text
    assert r.json() == {"version": cur["version"] + 1, "value": narrower}
    assert started == []  # applied in the request under the sync lock
    assert env.store.get_project(P)["scope"] == narrower
    assert env.store.list_audit(P)[0]["action"] == "scope_updated"
    stale = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                         json={"version": cur["version"], "value": cur["value"]})
    assert stale.status_code == 409
    assert stale.json() == {"error": "stale_settings", "version": cur["version"] + 1,
                            "value": narrower}
    # a bare root is accepted and stored as a full condition
    bare = {"rfi": {"all": [{"field": "status", "op": "in", "values": ["open", "openRev1"]}]}}
    r = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                     json={"version": cur["version"] + 1, "value": bare})
    assert r.status_code == 200, r.text
    full = {"rfi": cond(bare["rfi"])}
    assert r.json() == {"version": cur["version"] + 2, "value": full}
    assert env.store.get_project(P)["scope"] == full
    assert env.http.get(f"{BASE}/settings/scope", headers=AUTH).json()["value"] == full
    r = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                     json={"version": cur["version"] + 1, "value": narrower})
    assert r.json() == {"error": "stale_settings", "version": cur["version"] + 2,
                        "value": full}
    cur = {**cur, "version": cur["version"] + 1}
    timed = {"rfi": cond({"field": "dueDate", "op": "overdue"})}
    r = env.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                     json={"version": cur["version"] + 1, "value": timed})
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition"

    # received: both the bare-root and the full condition form are accepted
    rec = env.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    assert rec["value"]["condition"]["root"] == fx.legacy_received()["condition"]
    by_status = {**rec["value"], "condition": {"all": [
        {"field": "status", "op": "in", "values": ["open"]}]}}
    r = env.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                     json={"version": rec["version"], "value": by_status})
    assert r.status_code == 200, r.text
    assert r.json()["value"]["condition"] == cond(by_status["condition"])
    assert r.json()["version"] == rec["version"] + 1
    r = env.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                     json={"version": rec["version"], "value": by_status})
    assert r.status_code == 409 and r.json()["error"] == "stale_settings"
    assert r.json()["value"]["condition"] == cond(by_status["condition"])
    bad = {**by_status, "condition": {"all": [{"field": "dueDate", "op": "overdue"}]}}
    r = env.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                     json={"version": rec["version"] + 1, "value": bad})
    assert r.status_code == 422 and r.json()["error"] == "invalid_condition"

    # tags: add a set, version checked, too many refused
    tags = env.http.get(f"{BASE}/settings/tags", headers=PM_AUTH).json()
    phase = {"id": "phase", "name": "Phase", "word": "PH", "values": {"from": 1, "to": 3},
             "misspellings": []}
    started.clear()
    r = env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                     json={"version": tags["version"], "value": tags["value"] + [phase]})
    assert r.status_code == 200 and r.json()["value"][-1] == phase
    assert started == []
    r = env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                     json={"version": tags["version"], "value": tags["value"]})
    assert r.status_code == 409 and r.json()["error"] == "stale_settings"
    many = [dict(phase, id=f"t{i}", name=f"T{i}") for i in range(21)]
    r = env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                     json={"version": tags["version"] + 1, "value": many})
    assert r.status_code == 422 and r.json() == {"error": "too_many_tag_sets"}
    r = env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                     json={"version": tags["version"] + 1, "value": [dict(phase, word="")]})
    assert r.status_code == 422 and r.json()["error"] == "invalid_tag_set"
    assert env.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                        json={"value": []}).status_code == 400


def test_tag_set_in_use_409(cenv):
    tags = cenv.http.get(f"{BASE}/settings/tags", headers=PM_AUTH).json()
    phase = {"id": "phase", "name": "Phase", "word": "PH", "values": {"from": 1, "to": 3},
             "misspellings": []}
    cenv.coord.start_soon = lambda mode, **kw: None
    r = cenv.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                      json={"version": tags["version"], "value": []})
    assert r.status_code == 409 and r.json() == {"error": "tag_set_in_use", "name": "Increment"}
    r = cenv.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                      json={"version": tags["version"], "value": tags["value"] + [phase]})
    assert r.status_code == 200
    # a private view's use counts too
    v = new_view(cenv, name="By phase", filter=cond({"field": "title", "op": "has_tag",
                                                     "tag": "phase", "match": "any",
                                                     "values": [2]}))
    assert v.status_code == 201, v.text
    r = cenv.http.put(f"{BASE}/settings/tags", headers=PM_AUTH,
                      json={"version": tags["version"] + 1, "value": tags["value"]})
    assert r.status_code == 409 and r.json() == {"error": "tag_set_in_use", "name": "Phase"}
    assert len(cenv.store.get_settings_doc(P, "tag_sets:rfi")["value"]) == 2


# ====================================================================== legacy config / health

def test_admin_health_flags_non_conditions_project(env):
    """A row still on a retired mode keeps showing it (`conditionsMode`), so ops sees it; the
    retired shadow counters are gone."""
    def health():
        r = env.http.get("/api/admin/health", headers=ADMIN_AUTH)
        assert r.status_code == 200
        return next(x for x in r.json()["projects"] if x["id"] == P)

    assert health()["conditionsMode"] == "conditions"
    for mode in ("legacy", "shadow"):
        conditions(env, mode)
        p = health()
        assert p["conditionsMode"] == mode and "conditionsShadow" not in p
    assert env.http.get("/api/admin/health", headers=PM_AUTH).status_code == 403


def test_settings_put_on_legacy_row_after_c2(env):
    """A legacy row (made without the store API, which refuses it): settings PUT and the
    starter views are refused 409 `conditions_not_enabled` with nothing written; the views
    list says `legacy`; a view group is still served through the conditions path."""
    conditions(env, "legacy")
    _synced(env)
    _name_increment_field(env)
    audit = _route_audits(env.store)
    project = env.store.get_project(P)
    for kind in ("scope", "received"):
        cur = env.http.get(f"{BASE}/settings/{kind}", headers=PM_AUTH).json()
        r = env.http.put(f"{BASE}/settings/{kind}", headers=PM_AUTH, json=cur)
        assert (r.status_code, r.json()) == (409, {"error": "conditions_not_enabled"})
    names = _shared_names(env)
    for body in ({"preset": "all"}, INC_BODY):
        r = _starter(env, body)
        assert (r.status_code, r.json()) == (409, {"error": "conditions_not_enabled"})
    assert _shared_names(env) == names
    assert _route_audits(env.store) == audit
    assert env.store.get_project(P)["scope"] == project["scope"]
    assert listed(env)["mode"] == "legacy"
    r = env.http.get(f"{BASE}/views/inc-3/rows?group=all", headers=AUTH)
    assert r.status_code == 200 and r.json()["group"] == "all"
    assert fx.RFI_05887["id"] in {x["id"] for b in ("items", "review") for x in r.json()[b]}


def test_received_stored_normalized_and_unchanged_save_keeps_hash(cenv):
    cenv.coord.start_soon = lambda mode, **kw: None
    ctx = cp.context(cenv.store, P)

    def current_hash():
        return cp.received_hash(cp.received_definition(cenv.store, P), ctx.tag_sets,
                                ctx.catalog.version, ctx.connection_user_id)

    # the stored document holds the bare root (as migrated / the default)
    assert "root" not in cenv.store.get_settings_doc(P, "received:rfi")["value"]["condition"]
    before = current_hash()
    got = cenv.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH, json=got)
    assert r.status_code == 200, r.text
    stored = cenv.store.get_settings_doc(P, "received:rfi")["value"]
    assert stored["condition"] == cond(fx.legacy_received()["condition"])
    assert current_hash() == before
    # a bare root sent by a client is stored in full too
    bare = {**got["value"], "condition": fx.legacy_received()["condition"]}
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                      json={"version": r.json()["version"], "value": bare})
    assert r.status_code == 200
    assert cenv.store.get_settings_doc(P, "received:rfi")["value"] == stored
    assert current_hash() == before
    # scope is stored in full form as well (pinned in the settings test)
    assert "root" in cenv.store.get_project(P)["scope"]["rfi"]


# ====================================================================== final review fixes

def test_views_list_without_views_reads_no_rfis(env, monkeypatch):
    calls = []
    for name in ("list_rfis", "rfi_rows_versioned"):  # either reads every RFI
        real = getattr(env.store, name)
        monkeypatch.setattr(env.store, name,
                            lambda *a, _real=real, **kw: calls.append(a) or _real(*a, **kw))
    LIVE_ROWS.clear()  # a cold cache: a context would read every stored RFI
    ROW_SNAPSHOTS.clear()
    out = listed(env)
    assert (out["mode"], out["views"]) == ("conditions", [])
    assert calls == []
    conditions(env)  # views exist: their summaries need the context
    assert listed(env)["views"] and calls


# ====================================================================== rule saves under the sync lock (R7)

def _co_reviewer_rfi(store, status="open"):
    other = [{"id": "OTHERUSER0001", "type": "user"}]
    rfi = fx.make_rfi(status=status, assignedTo=other,
                      coReviewers=[{"id": fx.NYA_USER_ID, "type": "user"}])
    store.upsert_detail_rows(P, [rfi])
    return rfi["id"]


def _rule_hashes(store):
    ctx = cp.context(store, P)
    rh = cp.received_hash(cp.received_definition(store, P), ctx.tag_sets, ctx.catalog.version,
                          ctx.connection_user_id) + cp.GROUP_RULE_TAG  # involvement hash
    return rh, cp.scope_predicate(store, P, ctx)[1]


def _hold_lock(store, release: threading.Event):
    held = threading.Event()

    def run():
        with store.try_sync_lock(P) as lock:
            assert lock is not None
            held.set()
            release.wait(10)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert held.wait(5)
    return t


def test_put_received_applies_rules_under_lock(cenv, monkeypatch):
    started = []
    cenv.coord.start_soon = lambda mode, **kw: started.append(mode)
    rid = _co_reviewer_rfi(cenv.store)
    assert cenv.store.get_rfi(P, rid).nya_first_seen_at is None  # legacy rule: assignee only
    seen_locked = []

    def held_here() -> bool:
        held = cenv.store.sync_locks_held.get(P)
        return held is not None and held.owner == threading.get_ident()
    for name in ("put_settings_doc", "refresh_involvement"):
        def spy(*a, _r=getattr(cenv.store, name), _n=name, **kw):
            seen_locked.append((_n, held_here()))
            return _r(*a, **kw)
        monkeypatch.setattr(cenv.store, name, spy)
    rec = cenv.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                      json={"version": rec["version"], "value": DEFAULT_RECEIVED})
    assert r.status_code == 200, r.text
    assert "warning" not in r.json()
    assert seen_locked == [("put_settings_doc", True), ("refresh_involvement", True)]
    assert P not in cenv.store.sync_locks_held  # released
    assert started == []  # applied in the request; no follow-up sync
    row = cenv.store.get_rfi(P, rid)
    assert row.nya_first_seen_at is not None and row.view_group == 1
    rh, sh = _rule_hashes(cenv.store)
    p = cenv.store.get_project(P)
    assert (p["involvement_hash"], p["scope_hash"]) == (rh, sh)
    assert cp.involvement_current(cenv.store, P) is True


def test_put_scope_applies_scope_in_request(cenv):
    started = []
    cenv.coord.start_soon = lambda mode, **kw: started.append(mode)
    cur = cenv.http.get(f"{BASE}/settings/scope", headers=PM_AUTH).json()
    narrower = {"rfi": cond({"field": "status", "op": "in", "values": ["open"]})}
    r = cenv.http.put(f"{BASE}/settings/scope", headers=PM_AUTH,
                      json={"version": cur["version"], "value": narrower})
    assert r.status_code == 200, r.text
    assert started == []
    assert cenv.store.get_project(P)["scope_hash"] == _rule_hashes(cenv.store)[1]
    assert {x.data["status"] for x in cenv.store.scope_rows(P)} <= {"open"}


def test_put_settings_waits_for_running_sync(cenv, monkeypatch):
    import backend.app_conditions as ac
    monkeypatch.setattr(ac, "SETTINGS_LOCK_RETRY", 0.02)
    monkeypatch.setattr(ac, "SETTINGS_LOCK_WAIT", 5.0)
    cenv.coord.start_soon = lambda mode, **kw: None
    release = threading.Event()
    t = _hold_lock(cenv.store, release)
    threading.Timer(0.2, release.set).start()
    rec = cenv.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                      json={"version": rec["version"], "value": DEFAULT_RECEIVED})
    t.join(5)
    assert r.status_code == 200, r.text  # waited for the sync, then saved
    assert r.json()["version"] == rec["version"] + 1

    # held longer than the wait: 409 sync_running, nothing written
    monkeypatch.setattr(ac, "SETTINGS_LOCK_WAIT", 0.1)
    release = threading.Event()
    t = _hold_lock(cenv.store, release)
    try:
        for name in ("received", "scope", "tags"):
            doc = cenv.http.get(f"{BASE}/settings/{name}", headers=PM_AUTH).json()
            r = cenv.http.put(f"{BASE}/settings/{name}", headers=PM_AUTH, json=doc)
            assert r.status_code == 409 and r.json() == {"error": "sync_running"}, name
            assert cenv.http.get(f"{BASE}/settings/{name}",
                                 headers=PM_AUTH).json()["version"] == doc["version"]
    finally:
        release.set()
        t.join(5)


def test_put_settings_apply_error_warns_and_queues_sync(cenv, monkeypatch):
    started = []
    cenv.coord.start_soon = lambda mode, **kw: started.append(mode)

    def boom(*a, **kw):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(cp, "apply_rules", boom)
    rec = cenv.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                      json={"version": rec["version"], "value": DEFAULT_RECEIVED})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == rec["version"] + 1  # the save stands
    assert r.json()["warning"] == "rules_not_applied"
    assert "db hiccup" not in r.text
    assert started == ["incremental"]
    assert P not in cenv.store.sync_locks_held


def test_put_settings_and_sync_never_interleave(cenv, monkeypatch):
    """A save racing a real sync: every rule write happens with the lock held, the save's in
    order write -> rederive -> regroup -> rescope; at the end every hash is current."""
    import backend.app_conditions as ac
    from backend.sync import NO_PICK_CHECK, run_sync
    monkeypatch.setattr(ac, "SETTINGS_LOCK_RETRY", 0.01)
    cenv.coord.start_soon = lambda mode, **kw: None
    rid = _co_reviewer_rfi(cenv.store)
    store = cenv.store
    store.set_activity_log(P, {rid: ("s", None, [])})
    events = []
    for name, tag in (("put_settings_doc", "write"), ("set_received_v2", "rederive"),
                      ("refresh_involvement", "regroup"), ("rescope", "rescope")):
        real = getattr(store, name)

        def spy(*a, _r=real, _t=tag, **kw):
            held = store.sync_locks_held.get(P)  # held by this very thread, not the other one
            mine = held is not None and held.owner == threading.get_ident()
            events.append((_t, threading.current_thread().name, mine))
            return _r(*a, **kw)
        monkeypatch.setattr(store, name, spy)
    results = {}

    def sync():
        results["sync"] = run_sync(cenv.acc, store, P, "incremental",
                                   expect_platform=NO_PICK_CHECK)
    th = threading.Thread(target=sync, name="sync-thread")
    th.start()
    rec = cenv.http.get(f"{BASE}/settings/received", headers=PM_AUTH).json()
    r = cenv.http.put(f"{BASE}/settings/received", headers=PM_AUTH,
                      json={"version": rec["version"], "value": DEFAULT_RECEIVED})
    th.join(30)
    assert r.status_code == 200, r.text
    assert results["sync"]["status"] in ("ok", "warning", "skipped"), results
    assert all(locked for _, _, locked in events), events
    save = [t for t, who, _ in events if who != "sync-thread"]
    assert save.count("write") == 1 and save[0] == "write"
    assert "rederive" in save and "regroup" in save
    order = ["write", "rederive", "regroup", "rescope"]
    firsts = [save.index(t) for t in order if t in save]
    assert firsts == sorted(firsts)
    rh, sh = _rule_hashes(store)
    p = store.get_project(P)
    assert (p["involvement_hash"], p["scope_hash"]) == (rh, sh)
    assert store.get_rfi(P, rid).view_group == 1


# ====================================================================== view groups (closed RFIs in the views)

def _closed_rfi(store):
    """A closed NYA RFI, listed once the scope carries no status (the rule switch)."""
    v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cp.NYA_SCOPE}, v, BY)
    rfi = fx.make_rfi(status="closed", title="INC 3 - Closed thing")
    store.upsert_detail_rows(P, [rfi])
    cp.apply_rules(store, P, rederive_limit=None)
    return rfi["id"]


def _ids(body):
    return {r["id"] for b in ("items", "review", "rejected") for r in body[b]}


def test_view_rows_route_groups_and_notices(cenv):
    rid = _closed_rfi(cenv.store)
    r = cenv.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["group"] == "with_nya" and rid not in _ids(body)
    assert set(body["groupCounts"]) == {"with_nya", "open_other", "closed", "all"}
    assert "notices" not in body  # staff
    body = cenv.http.get(f"{BASE}/views/inc-3/rows?group=closed", headers=PM_AUTH).json()
    assert body["group"] == "closed" and rid in _ids(body)
    assert set(body["notices"]) == {"goneFromAcc", "detailWaiting", "ungrouped"}
    assert "notices" in cenv.http.get(f"{BASE}/views/inc-3/rows",
                                      headers=ADMIN_AUTH).json()


def test_invalid_group_400(cenv):
    for url in (f"{BASE}/views/inc-3/rows?group=bogus", f"{BASE}/views/INC%203?group=bogus"):
        r = cenv.http.get(url, headers=AUTH)
        assert r.status_code == 400 and r.json()["error"] == "invalid_group", url


def test_by_name_route_passes_group(cenv):
    rid = _closed_rfi(cenv.store)
    group3 = {r.data["id"] for r in cenv.store.view_rows(P, 3)}
    r = cenv.http.get(f"{BASE}/views/INC%203?group=closed", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["group"] == "closed" and rid in _ids(body) and _ids(body) <= group3
    assert "notices" in body
    plain = cenv.http.get(f"{BASE}/views/INC%203", headers=AUTH).json()
    assert plain["group"] == "with_nya" and rid not in _ids(plain) and "notices" not in plain


def test_saved_view_decision_and_seen_read_the_view_once(clock):
    class Spy(InMemoryStore):
        view_reads = 0

        def get_view_def(self, project_id, view_id):
            self.view_reads += 1
            return super().get_view_def(project_id, view_id)

    env = conditions(make(clock, store=Spy(now=clock)))
    view = env.http.get(f"{BASE}/views/inc-3/rows", headers=AUTH).json()
    row = next(x for x in view["items"] + view["review"] if x["id"] == fx.RFI_05887["id"])
    env.store.view_reads = 0
    r = env.http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "rejected",
        "expectedVersion": row["decisionVersion"], "signature": row["signature"]})
    assert r.status_code == 200 and r.json()["row"]["decision"] == "rejected"
    assert env.store.view_reads == 1  # stored_view's read is handed to decide_view
    env.store.view_reads = 0
    r = env.http.post(f"{BASE}/views/inc-3/seen", headers=AUTH,
                      json={"cutoff": "2026-11-25T12:00:00+00:00"})
    assert r.json()["ok"] is True and env.store.get_last_seen(P, "oid-user", "inc-3")
    assert env.store.view_reads == 1
    env.store.view_reads = 0
    r = env.http.post(f"{BASE}/views/inc-3/seen/undo", headers=AUTH,
                      json={"cutoff": r.json()["cutoff"], "previous": None})
    assert r.status_code == 200 and env.store.get_last_seen(P, "oid-user", "inc-3") is None
    assert env.store.view_reads == 1


# ====================================================================== starter views (retire A3)

from backend.conditions import presets as PR  # noqa: E402
from backend.store import DiscoveredField  # noqa: E402
from backend.views import WARN_BASE_SKIPPED, WARN_FILTER_SKIPPED  # noqa: E402

STARTER = f"{BASE}/views/starter"
INC_BODY = {"preset": "increments", "tagSet": {"word": "INC", "from": 1, "to": 6}}
MISSING_WARNING = ('The Increment field isn\'t used to place RFIs: no field named "Increment" '
                   'in this project')


@pytest.fixture
def fast_lock(monkeypatch):
    import backend.app_conditions as ac
    monkeypatch.setattr(ac, "SETTINGS_LOCK_RETRY", 0.02)
    monkeypatch.setattr(ac, "SETTINGS_LOCK_WAIT", 0.1)


class _lock_held:
    """The project's sync lock held by another thread (a running sync) inside the block."""

    def __init__(self, store):
        self.store, self.release = store, threading.Event()

    def __enter__(self):
        self.thread = _hold_lock(self.store, self.release)

    def __exit__(self, *exc):
        self.release.set()
        self.thread.join(5)


def _fresh_conditions(env):
    """P as a new project: conditions mode, no views, no tag sets, the default scope."""
    force_conditions_mode(env.store, P, "conditions")
    cp.apply_rules(env.store, P, rederive_limit=None)
    return env


def _synced(env):
    env.store.start_sync(P, "incremental")
    env.store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    return env


def _name_increment_field(env, key=fx.INCREMENT_ATTR, name="Increment"):
    store = env.store
    store.record_discovered(P, "rfi", {key: DiscoveredField(
        {"options"}, set(fx.INCREMENT_OPTIONS.values()))}, fx.BASE_TIME)
    store.set_catalog_names(P, "rfi", "import", {key: name}, {key: {
        oid: f"INC {m}" for m, oid in fx.INCREMENT_OPTIONS.items()}}, "test")


def _synced_project_with_increment_field(env):
    _fresh_conditions(env)
    _synced(env)
    _name_increment_field(env)
    return env


@pytest.fixture
def senv(env):
    return _synced_project_with_increment_field(env)


def _starter(env, body, headers=PM_AUTH):
    return env.http.post(STARTER, headers=headers, json=body)


def _shared_names(env):
    return [v["name"] for v in env.store.list_views(P, "rfi", None)]


def _rows(env, view_id, group="all"):
    r = env.http.get(f"{BASE}/views/{view_id}/rows?group={group}", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_starter_all_creates_one_shared_view(env):
    _fresh_conditions(env)
    r = _starter(env, {"preset": "all"})
    assert r.status_code == 201, r.text
    (view,) = r.json()["views"]
    assert (view["name"], view["visibility"], view["baseFilter"]) == ("All RFIs", "shared", None)
    assert {"receivedByNyaAt", "respondedByNyaAt"} <= {c["key"] for c in view["columns"]}
    assert r.json()["notices"] == []
    assert _shared_names(env) == ["All RFIs"]
    actions = [a["action"] for a in env.store.list_audit(P)]
    assert actions[:2] == ["views_created_from_starter", "view_created"]


def test_starter_increments_with_existing_tag_set(senv):
    v = senv.store.get_settings_doc(P, "tag_sets:rfi")["version"]
    phase = {"id": "phase", "name": "Phase", "word": "Phase", "values": {"from": 1, "to": 3},
             "misspellings": []}
    senv.store.put_settings_doc(P, "tag_sets:rfi", [phase], v, BY)
    r = _starter(senv, {"preset": "increments", "tagSetId": "phase"})
    assert r.status_code == 201, r.text
    assert _shared_names(senv) == ["Phase 1", "Phase 2", "Phase 3", "All RFIs"]
    assert [t["id"] for t in senv.store.get_settings_doc(P, "tag_sets:rfi")["value"]] == ["phase"]
    gone = _starter(senv, {"preset": "increments", "tagSetId": "nope"})
    assert gone.status_code == 422 and gone.json()["error"] == "invalid_tag_set"


def test_starter_increments_creates_tag_set_then_views(senv):
    r = _starter(senv, INC_BODY)
    assert r.status_code == 201, r.text
    assert _shared_names(senv) == [f"INC {n}" for n in range(1, 7)] + ["All RFIs"]
    (ts,) = senv.store.get_settings_doc(P, "tag_sets:rfi")["value"]
    assert (ts["id"], ts["name"], ts["word"], ts["values"]) == (
        "inc", "Increment", "INC", {"from": 1, "to": 6})
    assert ts["misspellings"] == list(PR.INC_MISSPELLINGS)
    views = {v["name"]: v for v in senv.store.list_views(P, "rfi", None)}
    # stored as a label preset (Task 5), the same rule as the builder's expansion
    assert _unkeyed(views["INC 3"]["base_filter"]) == PR.LabelRule(ts["id"], 3, PR.LABEL_PLACES).to_json()
    assert views["INC 3"]["filter"] == EMPTY
    assert not {v["id"] for v in views.values()} & {f"inc-{n}" for n in range(1, 7)}
    audit = [a for a in senv.store.list_audit(P) if a["action"] == "views_created_from_starter"]
    assert audit[0]["detail"] == {"preset": "increments", "count": 7, "tagSet": "inc"}


def test_increment_starter_leaves_no_rfi_unlisted(senv):
    store = senv.store
    inc2 = fx.make_rfi(title="INC 2 - Plates", customAttributes=[fx.increment_attr(None)])
    plain = fx.make_rfi(title="Plain question", customAttributes=[fx.increment_attr(None)])
    phase = fx.make_rfi(title="Phase 9 - Embeds", customAttributes=[fx.increment_attr(None)])
    store.upsert_detail_rows(P, [inc2, plain, phase])
    cp.apply_rules(store, P, rederive_limit=None)
    body = {k: v for k, v in INC_BODY.items()}  # withAll omitted: defaults to true
    r = _starter(senv, body)
    assert r.status_code == 201, r.text
    created = r.json()["views"]
    assert [v["name"] for v in created] == [f"INC {n}" for n in range(1, 7)] + ["All RFIs"]
    union, inc_only = set(), set()
    for v in created:
        ids = _ids(_rows(senv, v["id"]))
        union |= ids
        if v["name"] != "All RFIs":
            inc_only |= ids
    in_scope = set(store.scope_ids(P))
    assert {inc2["id"], plain["id"], phase["id"]} <= in_scope
    assert in_scope <= union
    assert plain["id"] not in inc_only and inc2["id"] in inc_only  # All RFIs is what lists it


def test_unlisted_rfis_are_the_marked_ones_no_shared_view_lists(senv):
    """Coverage for PM / Admin: RFIs NYA took part in that no shared view lists, by number;
    a private view does not count; a shared view that lists them clears the notice."""
    store = senv.store
    inc2 = fx.make_rfi(title="INC 2 - Plates", customAttributes=[fx.increment_attr(None)])
    plain = fx.make_rfi(title="Plain question", customAttributes=[fx.increment_attr(None)])
    store.upsert_detail_rows(P, [inc2, plain])
    cp.apply_rules(store, P, rederive_limit=None)
    assert _starter(senv, {**INC_BODY, "withAll": False}).status_code == 201
    r = senv.http.get(f"{BASE}/coverage/unlisted", headers=PM_AUTH)
    assert r.status_code == 200, r.text
    got = r.json()
    numbers = [x["number"] for x in got["rfis"]]
    assert got["count"] == len(numbers) and plain["customIdentifier"] in numbers
    assert inc2["customIdentifier"] not in numbers
    assert numbers == sorted(numbers)
    assert senv.http.get(f"{BASE}/coverage/unlisted", headers=AUTH).status_code == 403  # Staff
    assert new_view(senv, headers=PM_AUTH).status_code == 201  # private: still unlisted
    again = senv.http.get(f"{BASE}/coverage/unlisted", headers=ADMIN_AUTH).json()
    assert plain["customIdentifier"] in [x["number"] for x in again["rfis"]]
    assert new_view(senv, headers=PM_AUTH, name="Everything",
                    visibility="shared").status_code == 201
    assert senv.http.get(f"{BASE}/coverage/unlisted", headers=PM_AUTH).json() == {
        "count": 0, "rfis": []}


def test_increment_starter_without_all_creates_only_increments(senv):
    r = _starter(senv, {**INC_BODY, "withAll": False})
    assert r.status_code == 201, r.text
    assert _shared_names(senv) == [f"INC {n}" for n in range(1, 7)]


def test_starter_all_refuses_when_shared_views_exist(senv):
    assert _starter(senv, {"preset": "all"}).status_code == 201
    n_audit, n_tags = len(senv.store.list_audit(P)), senv.store.get_settings_doc(
        P, "tag_sets:rfi")["version"]
    r = _starter(senv, {"preset": "all"})
    assert (r.status_code, r.json()) == (409, {"error": "views_exist"})
    assert _shared_names(senv) == ["All RFIs"]
    assert len(senv.store.list_audit(P)) == n_audit
    assert senv.store.get_settings_doc(P, "tag_sets:rfi")["version"] == n_tags


def test_add_increment_views_to_a_project_with_views(senv):
    """"Add increment views" works on any project: the phases go after the views there are
    (kept as they are), "All RFIs" is not added twice, the admin names the phases."""
    assert _starter(senv, {"preset": "all"}).status_code == 201
    before = {v["id"]: v for v in senv.store.list_views(P, "rfi", None)}
    body = {"preset": "increments", "tagSet": {"word": "PH", "from": 1, "to": 3},
            "names": ["Foundations", "Structure", "Envelope"]}
    r = _starter(senv, body)
    assert r.status_code == 201, r.text
    assert [v["name"] for v in r.json()["views"]] == ["Foundations", "Structure", "Envelope"]
    assert _shared_names(senv) == ["All RFIs", "Foundations", "Structure", "Envelope"]
    after = {v["id"]: v for v in senv.store.list_views(P, "rfi", None)}
    for vid, v in before.items():  # existing views untouched
        assert after[vid] == v
    (ts,) = senv.store.get_settings_doc(P, "tag_sets:rfi")["value"]
    assert (ts["word"], ts["values"], ts["misspellings"]) == ("PH", {"from": 1, "to": 3}, [])
    # a second set of phases, default names
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "Zone", "from": 1, "to": 2}})
    assert r.status_code == 201, r.text
    assert _shared_names(senv)[-2:] == ["Zone 1", "Zone 2"]
    # a name already used is refused, nothing written
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "Area", "from": 1, "to": 1},
                        "names": ["Structure"]})
    assert (r.status_code, r.json()["error"]) == (409, "duplicate_name")
    assert len(senv.store.get_settings_doc(P, "tag_sets:rfi")["value"]) == 2


def test_first_increment_starter_requires_no_shared_views_at_write(senv, monkeypatch):
    """Two first starters at once: each is checked against "no shared view yet" in the
    write's own transaction, so only one can succeed; adding to existing views is not."""
    real = senv.store.create_views_atomic
    seen = []

    def spy(*a, **kw):
        seen.append(kw.get("require_no_shared"))
        return real(*a, **kw)

    monkeypatch.setattr(senv.store, "create_views_atomic", spy)
    assert _starter(senv, {**INC_BODY, "withAll": False}).status_code == 201
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "PH", "from": 1, "to": 2}})
    assert r.status_code == 201, r.text
    assert seen == [True, False]
    # the concurrent loser: views appeared between its check and its write
    monkeypatch.setattr(senv.store, "list_views", lambda *a, **k: [])
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "Zone", "from": 1, "to": 2}})
    assert (r.status_code, r.json()["error"]) == (409, "views_exist")


@pytest.mark.parametrize("names, message", [
    (["Only one"], "Name each of the 3 phases."),
    (["A", " ", "C"], "Name each of the 3 phases."),
    (["A", "a", "C"], "Give each phase its own name."),
    ("A,B,C", "Name each of the 3 phases.")])
def test_add_increment_views_checks_phase_names(senv, names, message):
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "PH", "from": 1, "to": 3},
                        "names": names})
    assert (r.status_code, r.json()) == (422, {"error": "invalid_tag_set", "messages": [message]})
    assert _shared_names(senv) == []


@pytest.mark.parametrize("preset", ["all", "increments"])
@pytest.mark.parametrize("role,headers,status", [
    ("staff", AUTH, 403), ("unassigned principal", PRINCIPAL_AUTH, 403), ("pm", PM_AUTH, 201),
    ("assigned principal", PRINCIPAL_AUTH, 201), ("admin", ADMIN_AUTH, 201)])
def test_starter_access(clock, preset, role, headers, status):
    from backend.access import Access, allowed
    from tests.test_app import PRINCIPAL
    env = _synced_project_with_increment_field(make(clock, views=False))
    if role == "assigned principal":
        env.store.upsert_member(P, PRINCIPAL.upn, "staff", "admin@nya.com", create_firm_person=True)
    if role != "admin":
        access = {"staff": ("staff", True), "unassigned principal": ("principal", False),
                  "pm": ("pm", True), "assigned principal": ("principal", True)}[role]
        assert allowed(Access(*access), "edit_settings") is (status == 201)
    body = {"preset": "all"} if preset == "all" else INC_BODY
    r = _starter(env, body, headers=headers)
    assert r.status_code == status, r.text
    if status == 403:
        assert _shared_names(env) == []


def test_starter_route_triggers_prewarm():
    from backend.runtime import _NO_PREWARM
    assert not _NO_PREWARM.match("views/starter")
    assert not _NO_PREWARM.match("views/increment-rules")


def test_increment_rules_route_triggers_prewarm():
    from backend.runtime import _NO_PREWARM
    assert not _NO_PREWARM.match("views/increment-rules")


@pytest.mark.parametrize("problem", ["missing", "ambiguous"])
def test_starter_missing_increment_field_notice(env, problem):
    _fresh_conditions(env)
    _synced(env)
    if problem == "ambiguous":
        _name_increment_field(env)
        _name_increment_field(env, key="99999999-0000-4000-8000-0000000000e1")
    want = ('The Increment field isn\'t used to place RFIs: several fields are named '
            '"Increment" in this project') if problem == "ambiguous" else MISSING_WARNING
    r = _starter(env, INC_BODY)
    assert (r.status_code, r.json()) == (409, {"error": "increment_field_missing",
                                               "message": want})
    assert _shared_names(env) == []
    assert env.store.get_settings_doc(P, "tag_sets:rfi")["value"] is None
    r = _starter(env, {**INC_BODY, "withoutIncrementField": True})
    assert r.status_code == 201, r.text
    assert r.json()["notices"] == [want] and not UUID_RE.search(want)
    v3 = next(v for v in env.store.list_views(P, "rfi", None) if v["name"] == "INC 3")
    ts = env.store.get_settings_doc(P, "tag_sets:rfi")["value"][0]
    assert v3["base_filter"] == PR.LabelRule(ts["id"], 3, ("type", "title")).to_json()


@pytest.mark.parametrize("failure", ["rule", "name"])
def test_failed_starter_writes_no_tag_set(env, monkeypatch, failure):
    """Every check (rules compile, names, views exist) runs before the new tag set is saved:
    a refused starter leaves no tag set, no view and no audit."""
    import backend.app_conditions as AC
    _fresh_conditions(env)
    _synced(env)
    _name_increment_field(env)
    if failure == "rule":
        monkeypatch.setattr(AC, "_condition_messages", lambda changes, cctx: ["Broken rule"])
        want = 422
    else:
        real = PR.increment_views
        monkeypatch.setattr(AC.presets, "increment_views", lambda *a, **k: [
            {**v, "name": "INC 1"} for v in real(*a, **k)])
        want = 409
    n_audit = _route_audits(env.store)
    r = _starter(env, INC_BODY)
    assert r.status_code == want, r.text
    assert env.store.get_settings_doc(P, "tag_sets:rfi")["value"] is None
    assert _shared_names(env) == [] and _route_audits(env.store) == n_audit


def test_starter_increments_refused_before_first_sync(env):
    _fresh_conditions(env)
    _name_increment_field(env)
    n_audit = _route_audits(env.store)
    r = _starter(env, INC_BODY)
    assert (r.status_code, r.json()) == (409, {"error": "not_synced"})
    assert env.store.get_settings_doc(P, "tag_sets:rfi")["value"] is None
    assert _shared_names(env) == [] and _route_audits(env.store) == n_audit
    _synced(env)
    assert _starter(env, INC_BODY).status_code == 201


def test_starter_all_needs_no_sync(env):
    _fresh_conditions(env)
    assert _starter(env, {"preset": "all"}).status_code == 201


def _type_only_starter(env):
    """Increment views made with the confirm before the field was named, then the field named."""
    _fresh_conditions(env)
    _synced(env)
    r = _starter(env, {**INC_BODY, "withoutIncrementField": True})
    assert r.status_code == 201, r.text
    return {v["name"]: v for v in r.json()["views"]}


def test_views_listing_flags_increment_views_built_without_field(env):
    views = _type_only_starter(env)
    out = listed(env, PM_AUTH)
    assert out["notices"] == [] and not any(v["rulesWithoutIncrementField"]
                                            for v in out["views"])  # no field to use yet
    _name_increment_field(env)
    out = listed(env, PM_AUTH)
    marks = {v["name"]: v["rulesWithoutIncrementField"] for v in out["views"]}
    assert marks == {**{f"INC {n}": True for n in range(1, 7)}, "All RFIs": False}
    assert out["notices"] == ["6 increment views don't use the Increment field yet."]
    edited = views["INC 2"]
    base = {**PR.expand_label(edited["baseFilter"], cp.context(env.store, P)), "review": None}
    r = env.http.put(f"{BASE}/views/{edited['id']}", headers=PM_AUTH,
                     json={"version": edited["version"], "baseFilter": base})
    assert r.status_code == 200, r.text
    out = listed(env, PM_AUTH)
    assert {v["name"] for v in out["views"] if v["rulesWithoutIncrementField"]} == {
        f"INC {n}" for n in (1, 3, 4, 5, 6)}
    assert out["notices"] == ["5 increment views don't use the Increment field yet."]


def test_views_listing_flags_only_for_edit_settings(env, monkeypatch):
    """The flag (a tag-set read + a preset match per view) is computed only for callers who
    can rebuild the rules; Staff (edit_rules, no edit_settings) never pay for it."""
    _type_only_starter(env)
    _name_increment_field(env)
    import backend.app_conditions as AC
    calls = []
    real = AC._without_field
    monkeypatch.setattr(AC, "_without_field", lambda *a, **k: calls.append(1) or real(*a, **k))
    out = listed(env, AUTH)
    assert calls == [] and out["notices"] == []
    assert not any(v["rulesWithoutIncrementField"] for v in out["views"])
    out = listed(env, PM_AUTH)
    assert calls == [1] and len(out["notices"]) == 1


def test_increment_rules_rebuild(env, fast_lock):
    store = env.store
    field_only = fx.make_rfi(title="Plain question", question="",
                             customAttributes=[fx.increment_attr(3)])
    store.upsert_detail_rows(P, [field_only])
    cp.apply_rules(store, P, rederive_limit=None)
    views = _type_only_starter(env)
    inc_ids = {n: views[f"INC {n}"]["id"] for n in range(1, 7)}
    assert all(field_only["id"] not in _ids(_rows(env, vid)) for vid in inc_ids.values())
    store.decide_view_atomic(P, inc_ids[3], "kept-rfi", "rejected", None, "s",
                             lambda row: ("s", True), "o|u")
    _name_increment_field(env)
    flagged = [v for v in listed(env, PM_AUTH)["views"] if v["rulesWithoutIncrementField"]]
    # the rebuilt rule reads the Increment field: every decision in these views is re-checked
    assert {v["name"]: v["decisionsToRecheck"] for v in flagged} == {
        **{f"INC {n}": 0 for n in (1, 2, 4, 5, 6)}, "INC 3": 1}
    body = {"views": [{"id": v["id"], "version": v["version"]} for v in flagged]}
    # refusals first: nothing written
    stale = {"views": [{**body["views"][0], "version": 99}, *body["views"][1:]]}
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=stale)
    assert (r.status_code, r.json()) == (409, {"error": "view_changed"})
    not_flagged = {"views": [*body["views"], {"id": views["All RFIs"]["id"], "version": 1}]}
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=not_flagged)
    assert (r.status_code, r.json()) == (409, {"error": "view_changed"})
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PRINCIPAL_AUTH, json=body)
    assert r.status_code == 403
    # Staff edit rules but never a shared view's base rules (PUT /views refuses that too)
    r = env.http.post(f"{BASE}/views/increment-rules", headers=AUTH, json=body)
    assert r.status_code == 403
    with _lock_held(store):
        r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=body)
        assert (r.status_code, r.json()) == (409, {"error": "sync_running"})
    assert all(store.get_view_def(P, v["id"])["version"] == v["version"] for v in flagged)
    n_audit = len(store.list_audit(P))
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["decisionsToRecheck"] == 1
    ts = store.get_settings_doc(P, "tag_sets:rfi")["value"][0]
    for n, vid in inc_ids.items():
        row = store.get_view_def(P, vid)
        assert _unkeyed(row["base_filter"]) == PR.LabelRule(ts["id"], n, PR.LABEL_PLACES).to_json()
        assert row["filter"] == EMPTY and row["version"] == views[f"INC {n}"]["version"] + 1
    actions = [a["action"] for a in store.list_audit(P)[:len(store.list_audit(P)) - n_audit]]
    assert actions.count("view_updated") == 6 and actions[0] == "increment_rules_rebuilt"
    rebuilt = next(a for a in store.list_audit(P) if a["action"] == "increment_rules_rebuilt")
    assert rebuilt["detail"] == {"count": 6, "fieldKey": fx.INCREMENT_ATTR,
                                 "decisionsToRecheck": 1}
    assert "kept-rfi" in store.get_view_decisions(P, inc_ids[3])
    out = listed(env, PM_AUTH)
    assert out["notices"] == [] and not any(v["rulesWithoutIncrementField"]
                                            for v in out["views"])
    group = _rows(env, inc_ids[3])
    assert field_only["id"] in {r["id"] for r in group["items"]}
    assert all(field_only["id"] not in _ids(_rows(env, inc_ids[n])) for n in (1, 2, 4, 5, 6))


def test_increment_rules_rebuild_recognises_admin_named_phases(env, fast_lock):
    """A starter view is recognised by its rule, not its name: phases the admin named are
    offered the Increment field upgrade and rebuilt like "PH 1"."""
    _fresh_conditions(env)
    _synced(env)
    r = _starter(env, {"preset": "increments", "tagSet": {"word": "PH", "from": 1, "to": 3},
                       "names": ["Foundations", "Structure", "Envelope"],
                       "withoutIncrementField": True, "withAll": False})
    assert r.status_code == 201, r.text
    _name_increment_field(env)
    flagged = [v for v in listed(env, PM_AUTH)["views"] if v["rulesWithoutIncrementField"]]
    assert {v["name"] for v in flagged} == {"Foundations", "Structure", "Envelope"}
    body = {"views": [{"id": v["id"], "version": v["version"]} for v in flagged]}
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=body)
    assert r.status_code == 200, r.text
    assert "skipped" not in r.json()
    ts = env.store.get_settings_doc(P, "tag_sets:rfi")["value"][0]
    row = env.store.get_view_def(P, next(v["id"] for v in flagged if v["name"] == "Structure"))
    assert _unkeyed(row["base_filter"]) == PR.LabelRule(ts["id"], 2, PR.LABEL_PLACES).to_json()


def test_increment_rules_rebuild_with_more_phases_than_the_field_rule_holds(env, fast_lock):
    """7 phases fit without the Increment field (23) but not with it (6): those views are
    listed as too many (not offered the upgrade), a rebuild asked for them is a 422
    `too_many_increments` (never a 500), and they never block views that fit."""
    _fresh_conditions(env)
    _synced(env)
    wide = _starter(env, {"preset": "increments", "tagSet": {"word": "PH", "from": 1, "to": 7},
                          "withoutIncrementField": True, "withAll": False})
    assert wide.status_code == 201, wide.text
    small = _starter(env, {"preset": "increments", "tagSet": {"word": "Zone", "from": 1, "to": 2},
                           "withoutIncrementField": True, "withAll": False})
    assert small.status_code == 201, small.text
    _name_increment_field(env)
    out = listed(env, PM_AUTH)
    marks = {v["name"]: (v["rulesWithoutIncrementField"], v["incrementFieldTooMany"])
             for v in out["views"]}
    assert marks == {**{f"PH {n}": (False, True) for n in range(1, 8)},
                     "Zone 1": (True, False), "Zone 2": (True, False)}
    assert out["notices"] == [
        "2 increment views don't use the Increment field yet.",
        "7 increment views have more phases than a rule with the Increment field can hold "
        "(up to 6): they keep placing RFIs by title and type."]
    views = {v["name"]: v for v in out["views"]}
    ask = lambda names: {"views": [{"id": views[n]["id"], "version": views[n]["version"]}  # noqa: E731
                                   for n in names]}
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH, json=ask(["PH 7"]))
    assert r.status_code == 422 and r.json()["error"] == "too_many_increments", r.text
    assert r.json()["views"] == [{"id": views["PH 7"]["id"], "name": "PH 7"}]
    r = env.http.post(f"{BASE}/views/increment-rules", headers=PM_AUTH,
                      json=ask(["PH 1", "Zone 1", "Zone 2"]))
    assert r.status_code == 200, r.text
    assert [v["name"] for v in r.json()["views"]] == ["Zone 1", "Zone 2"]
    assert r.json()["skipped"] == [{"id": views["PH 1"]["id"], "name": "PH 1"}]
    assert env.store.get_view_def(P, views["PH 1"]["id"])["version"] == views["PH 1"]["version"]


@pytest.mark.parametrize("tag_set,want_id", [
    ({"word": "Phase", "from": 1, "to": 4}, "phase"), ({"word": "INC", "from": 2, "to": 7}, "inc")])
def test_starter_views_compile_for_any_tag_set(senv, tag_set, want_id):
    store = senv.store
    t7 = fx.make_rfi(title="INC 7 - Plates", customAttributes=[fx.increment_attr(3)])
    store.upsert_detail_rows(P, [t7])
    cp.apply_rules(store, P, rederive_limit=None)
    r = _starter(senv, {"preset": "increments", "tagSet": tag_set})
    assert r.status_code == 201, r.text
    assert [t["id"] for t in store.get_settings_doc(P, "tag_sets:rfi")["value"]] == [want_id]
    for v in r.json()["views"]:
        body = _rows(senv, v["id"])
        assert WARN_BASE_SKIPPED not in body["warnings"], v["name"]
        assert WARN_FILTER_SKIPPED not in body["warnings"], v["name"]
    if want_id == "inc":
        inc7 = next(v for v in r.json()["views"] if v["name"] == "INC 7")
        assert t7["id"] in {x["id"] for x in _rows(senv, inc7["id"])["review"]}


def test_starter_refuses_more_increments_than_a_rule_holds(senv):
    r = _starter(senv, {"preset": "increments", "tagSet": {"word": "INC", "from": 1, "to": 10}})
    assert (r.status_code, r.json()) == (422, {"error": "invalid_tag_set", "messages": [
        "10 phases don't fit in one view rule: a rule holds at most 50 conditions, enough for "
        "up to 6 phases when the Increment field is used."]})
    assert senv.store.get_settings_doc(P, "tag_sets:rfi")["value"] is None
    assert _shared_names(senv) == []


@pytest.mark.parametrize("saved", [
    {"id": "inc", "name": "Other name", "word": "INC", "values": {"from": 1, "to": 6},
     "misspellings": []},
    {"id": "other", "name": "increment", "word": "INC", "values": {"from": 1, "to": 6},
     "misspellings": []}])
def test_starter_tag_set_exists(senv, saved):
    v = senv.store.get_settings_doc(P, "tag_sets:rfi")["version"]
    senv.store.put_settings_doc(P, "tag_sets:rfi", [saved], v, BY)
    r = _starter(senv, INC_BODY)
    assert (r.status_code, r.json()) == (409, {"error": "tag_set_exists"})
    assert senv.store.get_settings_doc(P, "tag_sets:rfi")["value"] == [saved]
    assert _shared_names(senv) == []


ROWS = f"{BASE}/views/inc-3/rows?q=&fields=title,status"


def test_view_rows_request_records_view_build(cenv):
    from backend import obs
    obs.reset()
    assert cenv.http.get(ROWS, headers=AUTH).status_code == 200
    assert obs.metrics()["views"]["full"]["n"] == 1
    assert cenv.http.get(ROWS, headers=AUTH).status_code == 200
    views = obs.metrics()["views"]
    assert views["full"]["n"] == 1 and views["hit"]["n"] == 1


def test_view_build_line_debug_for_fast_hit_info_for_full_and_slow(cenv, caplog, monkeypatch):
    import logging
    from backend import views as views_mod

    def build_lines():
        return [r for r in caplog.records
                if r.name == "backend.views" and " in scope, " in r.getMessage()]

    with caplog.at_level(logging.DEBUG, logger="backend.views"):
        cenv.http.get(ROWS, headers=AUTH)  # full
        cenv.http.get(ROWS, headers=AUTH)  # hit
    full, hit = build_lines()
    assert "(full:" in full.getMessage() and full.levelno == logging.INFO
    assert "(hit:" in hit.getMessage() and hit.levelno == logging.DEBUG
    caplog.clear()
    monkeypatch.setattr(views_mod, "SLOW_VIEW_BUILD_MS", 0.0)
    with caplog.at_level(logging.DEBUG, logger="backend.views"):
        cenv.http.get(ROWS, headers=AUTH)  # a slow hit
    (slow,) = build_lines()
    assert "(hit:" in slow.getMessage() and slow.levelno == logging.INFO


def test_info_lines_per_request_at_most_two(cenv, caplog):
    import logging
    cenv.http.get(ROWS, headers=AUTH)  # warm: the ordinary request is a cache hit
    for path in (ROWS, BASE):
        caplog.clear()
        with caplog.at_level(logging.INFO):
            assert cenv.http.get(path, headers=AUTH).status_code == 200
        info = [r for r in caplog.records if r.levelno >= logging.INFO]
        assert len(info) <= 2, (path, [r.getMessage() for r in info])


def test_starter_tag_set_sync_running(senv, fast_lock):
    with _lock_held(senv.store):
        r = _starter(senv, INC_BODY)
    assert (r.status_code, r.json()) == (409, {"error": "sync_running"})
    assert senv.store.get_settings_doc(P, "tag_sets:rfi")["value"] is None
    assert _shared_names(senv) == []
