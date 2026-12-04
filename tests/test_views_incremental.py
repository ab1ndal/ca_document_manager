"""Incremental view builds (row snapshot + per-RFI memo) are equal to builds from scratch:
after random sequences of edits (RFI add / change / delete, derived rows, decisions, view
rules, scope and received rule, catalog and label renames, people, highlight rules), every
group's payload served by a long-lived service equals the one built straight from the store
(no snapshot, no memo, no cache)."""
from __future__ import annotations

import random

import pytest

from backend import conditions_legacy as L
from backend import views as views_mod
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from backend.conditions.model import CONDITION_VERSION
from backend.store import VIEW_GROUPS
from backend.views import ViewService
from tests import fixtures as fx
from tests.test_views_conditions import ADMIN, ALICE, BY, P

GROUPS = ("with_nya", "open_other", "closed", "all")
FIELDS = (None, "*", "receivedByNyaAt,inc3Log,title")
OTHER = fx.OTHER_USER_ID
NYA = fx.NYA_USER_ID


def _clear():
    views_mod.GROUP_CACHE.clear()
    views_mod.ROW_MEMOS.clear()
    views_mod.ROW_SNAPSHOTS.clear()
    views_mod.LIVE_ROWS.clear()
    views_mod.HEALTH_CACHE.clear()
    views_mod.GENERATIONS.clear()


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


@pytest.fixture(autouse=True)
def _fresh():
    _clear()
    yield
    _clear()


def _stable(res: dict) -> dict:
    return {k: v for k, v in res.items() if k not in ("generatedAt", "durationMs")}


def _rfi(rng: random.Random, n: int) -> dict:
    status = rng.choice(["open", "open", "answered", "closed", "void", "draft"])
    who = rng.choice([[{"id": NYA, "type": "user"}], [{"id": OTHER, "type": "user"}]])
    tag = rng.choice(["INC 3", "INC 2", "INC 3-4", "INC3", "NC3", "WP 17"])
    rfi = fx.make_rfi(title=f"{tag} - item {n}", status=status, assignedTo=who,
                      question=rng.choice(["", "Coordinate with INC3 slab edge.",
                                           f"Ask @{{{OTHER}}} about INC 4"]),
                      customAttributes=[fx.increment_attr(rng.choice([None, 3, (3, 4), 2]))])
    if rng.random() < 0.3:
        rfi["coReviewers"] = [{"id": NYA, "type": "user"}]
    return rfi


def _entries(rng: random.Random, user: str) -> list[dict]:
    return [{"model": "rfi", "action": "update",
             "published": f"2026-0{rng.randint(1, 9)}-0{rng.randint(1, 9)}T08:00:00Z",
             "user": {"id": user}, "rfi": {"assignedTo": [{"id": NYA, "type": "user"}]}}]


def _setup(store, rng: random.Random) -> list[dict]:
    store.create_project(P, "Proj", "acc", BY)
    store.replace_connection(P, "at", "rt", 3600, NYA, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    rows = [_rfi(rng, i) for i in range(30)]
    store.upsert_detail_rows(P, rows)
    store.put_settings_doc(P, "tag_sets:rfi", [L.LEGACY_TAG_SET], 0, BY)
    v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cp.NYA_SCOPE}, v, BY)
    store.put_settings_doc(P, "received:rfi", DEFAULT_RECEIVED, 0, BY)
    for n in (3, 4):
        store.create_view(P, "rfi", L.legacy_view(n, None, increment_key=fx.INCREMENT_ATTR), BY)
    store.merge_people(P, {OTHER: "Olga Other", NYA: "NYA"}, "activity")
    cp.apply_rules(store, P, rederive_limit=None)
    return rows


def _cond(root: dict) -> dict:
    return {"v": CONDITION_VERSION, "kind": "rfi", "root": root}


class Editor:
    """Random edits of every kind a view result depends on."""

    def __init__(self, store, svc, rng, rows):
        self.store, self.svc, self.rng, self.rows = store, svc, rng, rows
        self.n = 1000

    def live(self) -> list[dict]:
        return self.store.list_rfis(P)

    def add_rfi(self):
        self.n += 1
        self.store.upsert_detail_rows(P, [_rfi(self.rng, self.n)])

    def change_rfi(self):
        live = self.live()
        if not live:
            return
        r = dict(self.rng.choice(live))
        what = self.rng.choice(["title", "status", "assignee", "increment", "question"])
        if what == "title":
            r["title"] = self.rng.choice(["INC 4 - moved", "INC 3 - again", "no tag"])
        elif what == "status":
            r["status"] = self.rng.choice(["open", "answered", "closed", "void"])
        elif what == "assignee":
            r["assignedTo"] = [{"id": self.rng.choice([NYA, OTHER]), "type": "user"}]
        elif what == "increment":
            r["customAttributes"] = [fx.increment_attr(self.rng.choice([None, 3, 4, (2, 3)]))]
        else:
            r["question"] = self.rng.choice(["", "see INC 3", f"@{{{OTHER}}} please"])
        self.store.upsert_detail_rows(P, [r])

    def delete_rfi(self):
        live = self.live()
        if live:
            self.store.mark_deleted(P, {self.rng.choice(live)["id"]})

    def derived(self):
        live = self.live()
        if not live:
            return
        rid = self.rng.choice(live)["id"]
        kind = self.rng.choice(["log", "names", "inaccessible"])
        if kind == "log":
            self.store.set_activity_log(
                P, {rid: (f"s{self.rng.random()}", None,
                          _entries(self.rng, self.rng.choice([NYA, OTHER])))})
        elif kind == "names":
            self.store.set_attachment_names(P, {rid: [f"file-{self.rng.randint(1, 9)}.pdf"]})
        else:
            self.store.set_history_inaccessible(P, [rid])

    def decide(self):
        res = self.svc.get_view_rows("inc-3", ALICE, group="all")
        pile = res["items"] + res["review"] + res["rejected"]
        if not pile:
            return
        row = self.rng.choice(pile)
        try:
            self.svc.decide_view("inc-3", row["id"],
                                 self.rng.choice(["accepted", "rejected", None]),
                                 row["decisionVersion"], row["signature"], ALICE)
        except ValueError:
            pass  # e.g. the review rules can't be used right now: nothing written

    def view_rule(self):
        v = self.store.get_view_def(P, "inc-3")
        if self.rng.random() < 0.5:
            changes = {"query": self.rng.choice(["", "item", "INC"])}
        else:
            changes = {"filter": _cond({"field": "status", "op": "in", "values": self.rng.choice(
                [["open", "answered"], ["open", "answered", "closed", "void", "draft"]])})}
        self.store.update_view(P, "inc-3", changes, v["version"], BY)

    def scope(self):
        v = self.store.get_settings_doc(P, "scope")["version"]
        root = self.rng.choice([cp.NYA_SCOPE["root"], {"all": [
            cp.NYA_SCOPE["root"], {"field": "status", "op": "in",
                                    "values": ["open", "answered", "closed"]}]}])
        self.store.put_settings_doc(P, "scope", {"rfi": _cond(root)}, v, BY)
        if self.rng.random() < 0.7:  # else: the stale (in-process scope) path
            cp.apply_rules(self.store, P, rederive_limit=None)

    def received(self):
        v = self.store.get_settings_doc(P, "received:rfi")["version"]
        cond = self.rng.choice([DEFAULT_RECEIVED["condition"], {
            "field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}])
        self.store.put_settings_doc(P, "received:rfi", {**DEFAULT_RECEIVED, "condition": cond},
                                    v, BY)
        cp.apply_rules(self.store, P, rederive_limit=None)

    def catalog(self):
        name = self.rng.choice(["Increment", "Phase", "INC field"])
        self.store.set_catalog_names(P, "rfi", "seed", {fx.INCREMENT_ATTR: name}, {}, BY)
        self.store.merge_attribute_labels(P, {fx.INCREMENT_ATTR: name}, {})

    def people(self):
        self.store.merge_people(P, {OTHER: self.rng.choice(["Olga", "Olga Other", "O. O."])},
                                "export")

    def highlight(self):
        rules = self.store.list_highlight_rules(P, "rfi")
        if not rules or self.rng.random() < 0.5:
            self.store.create_highlight_rule(
                P, "rfi", name=f"rule {self.rng.random()}", color="red",
                condition=_cond({"field": "title", "op": "contains",
                                 "values": [self.rng.choice(["INC", "item", "again"])]}), by=BY)
        source = self.rng.choice(["rules", "legacy"])
        self.store.set_highlight_source(P, source, by=BY)

    def step(self):
        getattr(self, self.rng.choice([
            "add_rfi", "change_rfi", "change_rfi", "delete_rfi", "derived", "derived",
            "decide", "decide", "view_rule", "scope", "received", "catalog", "people",
            "highlight"]))()


def _scratch(store, group, fields, user) -> dict:
    """The group built straight from the store: no snapshot, memo or group cache."""
    fresh = ViewService(store, P, conditions_mode="conditions", highlight_shadow=False)
    return fresh._view_rows(store.get_view_def(P, "inc-3"), user, [], fields,
                            project=store.get_project(P), group=group, notices=True)


def _check(store, svc, step):
    for group in GROUPS:
        for fields in FIELDS:
            user = ADMIN if fields is None else ALICE
            inc = svc.get_view_rows("inc-3", user, group=group, fields=fields, notices=True)
            ref = _scratch(store, group, fields, user)
            assert _stable(inc) == _stable(ref), (step, group, fields)


@pytest.mark.parametrize("source", ["legacy", "catalog"])
@pytest.mark.parametrize("seed", range(4))
def test_incremental_builds_equal_scratch_builds(memory_store, monkeypatch, seed, source):
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", source)
    rng = random.Random(seed)
    store = memory_store
    rows = _setup(store, rng)
    svc = ViewService(store, P, conditions_mode="conditions", highlight_shadow=False)
    _check(store, svc, "start")
    edit = Editor(store, svc, rng, rows)
    for i in range(14):
        edit.step()
        _check(store, svc, i)
    # the memo did its job: after a one-RFI change only that RFI is evaluated again
    cp.apply_rules(store, P, rederive_limit=None)  # stored scope current (no fallback)

    def build():
        views_mod.GROUP_CACHE.clear()
        return svc._group_result(store.get_view_def(P, "inc-3"), ALICE, [], None,
                                 saved_query=True, highlight_shadow=True,
                                 project=store.get_project(P), group="all",
                                 gen=store.view_generation(P))[0]
    build()
    edit.change_rfi()
    res = build()
    assert res.evaluated <= 1 and res.reused >= res.in_scope - 1


def test_snapshot_rows_and_counts_equal_the_store(store):
    """`_Snapshot.view_rows` / `group_counts` = `Store.view_rows` / `view_group_counts`."""
    rng = random.Random(7)
    _setup(store, rng)
    live = store.list_rfis(P)
    store.set_history_inaccessible(P, [live[0]["id"]])
    store.mark_deleted(P, {live[1]["id"]})
    views_mod.ROW_SNAPSHOTS.clear()
    snap = views_mod.ROW_SNAPSHOTS.get(store, store, P, ("t", 1))
    for g in (None, *VIEW_GROUPS.values()):
        assert [r.data["id"] for r in snap.view_rows(g)] == [
            r.data["id"] for r in store.view_rows(P, g)], g
    assert snap.group_counts() == store.view_group_counts(P)
    assert snap.live_data() == store.list_rfis(P)


def test_snapshot_rereads_only_changed_rows(store):
    rng = random.Random(3)
    _setup(store, rng)
    cache = views_mod.RowSnapshotCache(max_projects=2)
    calls = []
    real = store.rfi_rows_versioned

    def spy(pid, ids):
        calls.append(None if ids is None else sorted(ids))
        return real(pid, ids)

    first = cache.get(_Spy(store, spy), store, P, "a")
    assert calls == [None]
    assert cache.get(_Spy(store, spy), store, P, "a") is first  # same token: no read
    live = store.list_rfis(P)
    changed = {**live[2], "title": "INC 3 - edited"}
    store.upsert_detail_rows(P, [changed])
    store.set_attachment_names(P, {live[3]["id"]: ["x.pdf"]})  # derived row only
    store.mark_deleted(P, {live[4]["id"]})
    snap = cache.get(_Spy(store, spy), store, P, "b")
    assert calls[1] == sorted([live[2]["id"], live[3]["id"]])
    assert snap.rows[live[2]["id"]].data["title"] == "INC 3 - edited"
    assert live[4]["id"] not in snap.rows
    assert snap.rows[live[5]["id"]] is first.rows[live[5]["id"]]  # unchanged: shared
    assert cache.get(_Spy(store, spy), store, P, "c") is snap  # nothing new: no row read
    assert len(calls) == 2 and cache.reads["none"] == 1


class _Spy:
    """The store with `rfi_rows_versioned` replaced (other calls pass through)."""

    def __init__(self, store, rows_versioned):
        self._store, self.rfi_rows_versioned = store, rows_versioned

    def __getattr__(self, name):
        return getattr(self._store, name)


def test_memo_context_change_reevaluates_everything(memory_store):
    store = memory_store
    _setup(store, random.Random(1))
    svc = ViewService(store, P, conditions_mode="conditions", highlight_shadow=False)
    view = store.get_view_def(P, "inc-3")

    def build():
        views_mod.GROUP_CACHE.clear()
        return svc._group_result(view, ALICE, [], None, saved_query=True,
                                 highlight_shadow=True, project=store.get_project(P),
                                 group="all", gen=store.view_generation(P))[0]

    first = build()
    assert first.evaluated == first.in_scope and first.reused == 0
    again = build()  # nothing changed but the group cache: every RFI reused
    assert again.evaluated == 0 and again.reused == again.in_scope
    store.merge_people(P, {OTHER: "Renamed"}, "export")  # a context change
    assert build().reused == 0


# ---------------------------------------------------------------- cache races (review fixes)

class _GenStore:
    """A store whose `view_generation` returns the queued values, running `during` (once)
    while the first read is in flight."""

    def __init__(self, *gens, during=None):
        self.gens, self.during, self.reads = list(gens), during, 0

    def view_generation(self, project_id):
        self.reads += 1
        if self.during is not None:
            hook, self.during = self.during, None
            hook()
        return self.gens.pop(0)


def test_generation_read_started_before_forget_is_not_cached():
    """A read started before a write (`forget`) returns its value but never caches it: the
    next request reads the generation again instead of serving the pre-write one."""
    cache = views_mod.GenerationCache(clock=lambda: 100.0)
    store = _GenStore("old", "new", during=lambda: cache.forget(P))
    assert cache.get(store, store, P, ttl=60) == "old"
    assert cache.get(store, store, P, ttl=60) == "new"
    assert store.reads == 2
    assert cache.get(store, store, P, ttl=60) == "new"  # a clean read is cached
    assert store.reads == 2


def test_generation_read_started_before_clear_is_not_cached():
    cache = views_mod.GenerationCache(clock=lambda: 100.0)
    store = _GenStore("old", "new", during=cache.clear)
    assert cache.get(store, store, P, ttl=60) == "old"
    assert cache.get(store, store, P, ttl=60) == "new"


def test_row_memo_put_waits_for_a_prune_in_progress():
    """Concurrent builds share a memo: a put from another build while a prune walks the
    entries waits for it (never 'dictionary changed size during iteration')."""
    import threading

    memo = views_mod._RowMemo(("ctx",))
    putter: list[threading.Thread] = []

    class _Entries(dict):
        def __iter__(self):
            for i, k in enumerate(super().__iter__()):
                if i == 0:  # another build stores a result mid-walk
                    t = threading.Thread(target=memo.put, args=("new", ("v",), None))
                    t.start()
                    t.join(0.3)
                    putter.append(t)
                yield k

    memo.entries = _Entries({f"r{i}": (("v",), None) for i in range(200)})
    memo.prune({"r0": None})  # 200 entries > 1.2 * 1 + 50: drops the dead ones
    putter[0].join(5)
    assert set(memo.entries) == {"r0", "new"}
    assert memo.get("new", ("v",)) is None


def test_row_memo_is_filed_under_the_date_its_results_used(memory_store):
    """Results computed with the condition context of day D (`cctx.now_pt`) are filed under
    D even when the memo is looked up after midnight PT: a build for D+1 never reuses them."""
    import dataclasses
    from datetime import datetime, timedelta

    from backend.views import PT

    store = memory_store
    _setup(store, random.Random(5))
    after_midnight = datetime(2026, 12, 4, 0, 0, 5, tzinfo=PT)
    svc = ViewService(store, P, conditions_mode="conditions", highlight_shadow=False,
                      now=lambda: after_midnight)
    view = store.get_view_def(P, "inc-3")
    gen = store.view_generation(P)
    ctx, cctx = svc._conditions_ctx(highlight_shadow=True)
    day_before = dataclasses.replace(cctx, now_pt=after_midnight - timedelta(seconds=10))
    old = svc._row_memo(view, None, True, True, gen, ctx, day_before)
    old.put("r1", ("v",), "computed on Dec 3")
    new = svc._row_memo(view, None, True, True, gen, ctx, cctx)
    assert new.get("r1", ("v",)) is views_mod._MISS


def test_snapshot_tokens_stay_bounded(memory_store):
    """Every view-decision write gives the unchanged snapshot a new token: only the latest
    few per namespace are kept, and the latest still hits without a row read."""
    store = memory_store
    _setup(store, random.Random(2))
    cache = views_mod.RowSnapshotCache(max_projects=2)
    first = cache.get(store, store, P, ("gen", "0"))
    for i in range(1, 200):
        assert cache.get(store, store, P, ("gen", str(i))) is first
        assert cache.get(store, store, P, ("data", str(i))) is first
    tokens = cache._items[(id(store), P)][1]
    assert len(tokens) <= 4
    reads = dict(cache.reads)
    assert cache.get(store, store, P, ("gen", "199")) is first
    assert cache.get(store, store, P, ("data", "199")) is first
    assert dict(cache.reads) == reads  # latest of each namespace: a hit, no refresh
