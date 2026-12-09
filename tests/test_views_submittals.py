"""`ViewService(kind="submittal")` (submittals plan Task 9): groups, rows, decisions, caches,
notices, highlights and the pre-warm per kind, on stored submittals (InMemoryStore; the
`store`-fixture tests also on Postgres, no -n). RFI views keep today's store calls and output
(the golden file and the pinned doubles prove the rest)."""
from __future__ import annotations

import dataclasses
import json
import logging
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import submittal_fields, sync_submittals as ss
from backend import views as views_mod
from backend.conditions import presets
from backend.store import SubmittalRow
from backend.submittal_revisions import row_key
from backend.sync import NO_PICK_CHECK
from backend.views import ViewService
from tests import fixtures as fx
from tests.test_sync_submittals import (BY, NYA_U, OTHER_U, P, FakeSource, env, rec,
                                        rev, task)
from tests.test_views_conditions import ADMIN, ALICE

UTC = timezone.utc
KIND = "submittal"


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


@pytest.fixture(autouse=True)
def _fresh_caches(monkeypatch):
    monkeypatch.setattr(ss, "_ON_OPEN_CURSOR", {})
    for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS,
                  views_mod.PARTY_FACTS):
        cache.clear()
    views_mod.GENERATIONS.clear()
    views_mod.INTERNAL_STAMPS.clear()
    views_mod.HEALTH_CACHE.clear()
    yield
    for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS):
        cache.clear()
    views_mod.GENERATIONS.clear()
    views_mod.INTERNAL_STAMPS.clear()
    views_mod.HEALTH_CACHE.clear()


def scond(root) -> dict:
    return {"v": 1, "kind": KIND, "root": root}


def contains(field, *words) -> dict:
    return {"field": field, "op": "contains", "values": list(words)}


class Counting:
    """Delegates to a store and records its method calls (name, args, kwargs)."""

    def __init__(self, inner):
        self._inner = inner
        self.calls: Counter = Counter()
        self.log: list[tuple] = []

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr) or name == "now":
            return attr

        def counted(*a, **kw):
            self.calls[name] += 1
            self.log.append((name, a, tuple(sorted(kw))))
            return attr(*a, **kw)
        return counted


def seed(store, clock, records, revisions=None, *, parties=None, files=None, setup=True):
    if setup:
        env(store)
    src = FakeSource(records, revisions=revisions, parties=parties, files=files)
    res = ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=clock)
    assert res["status"] in ("ok", "warning"), res
    _settle(store, P)
    return src


def _settle(store, pid):
    """The InMemoryStore creates a kind's empty highlight-rule list on its first read, which
    moves that kind's `view_generation` once (Postgres does not): read it before any build so
    cache tests see only their own writes."""
    store.list_highlight_rules(pid, KIND)
    store.list_highlight_rules(pid, "rfi")


def all_view(store) -> dict:
    return store.create_view(P, KIND, presets.all_submittals_view(
        submittal_fields.default_columns()), BY)


def review_view(store, *, filter=None, include=None, review=None, name="INC 3") -> dict:
    return store.create_view(P, KIND, {
        "name": name, "visibility": "shared",
        "filter": filter or scond({"all": []}),
        "base_filter": {"include": include or scond(contains("title", "INC 3")),
                        "review": review or scond(contains("description", "INC 3"))},
        "query": "", "columns": submittal_fields.default_columns()}, BY)


def svc(store, **kw) -> ViewService:
    return ViewService(store, P, kind=KIND, **kw)


def K(sid: str, revision: int = 1) -> str:
    """The table row key of a seeded record (`rec` lists revision 1 by default)."""
    return row_key(sid, revision)


def ids(res: dict, bucket="items") -> list[str]:
    return sorted(r["id"] for r in res[bucket])


def every_id(res: dict) -> list[str]:
    return sorted(r["id"] for b in ("items", "review", "rejected") for r in res[b])


def _three_groups(store, clock):
    return seed(store, clock, [
        rec("1", ball=[("user", NYA_U)]),                       # with NYA now
        rec("2", ball=[("user", OTHER_U)]),                     # NYA reviewed, open elsewhere
        rec("3", state="closed", ball=[]),                      # closed, NYA reviewed
        rec("4", ball=[("user", OTHER_U)]),                     # NYA never involved
        rec("5", state="draft", ball=[("user", NYA_U)]),        # ignored
    ], revisions={"2": (rev(1, [task("user", NYA_U)]),),
                  "3": (rev(1, [task("user", NYA_U)]),)})


# ====================================================================== groups and rows

def test_submittal_groups_and_counts(store, clock):
    _three_groups(store, clock)
    view = all_view(store)
    s = svc(store)
    one = s.get_view_rows(view["id"], ALICE, group="with_nya")
    assert every_id(one) == [K("1")]
    counts = one["groupCounts"]
    assert counts["with_nya"] == 1 and counts["open_other"] == 1 and counts["closed"] == 1
    assert counts["all"] == 3
    assert every_id(s.get_view_rows(view["id"], ALICE, group="all")) == [
        K("1"), K("2"), K("3")]
    assert every_id(s.get_view_rows(view["id"], ALICE, group="closed")) == [K("3")]
    assert one["kind"] == KIND and one["hasReview"] is False
    row = one["items"][0]
    assert row["number"] == "S-1" and row["state"] == "In review"
    assert row["ballInCourt"] == [{"name": "NYA", "isNya": True}] or \
        row["ballInCourt"][0]["isNya"] is True
    # never an id in the row
    assert NYA_U not in json.dumps(one["items"])


def test_revision_bump_adds_row_and_keeps_decision(store, clock):
    """Rewritten from `test_revision_bump_makes_decision_stale` (one row per revision): an
    Accept on the rev 1 row of a title-only view stays fresh when rev 2 arrives; the rev 1 row
    moves to "Closed" and rev 2 is a new row with no decision."""
    seed(store, clock, [rec("1", ball=[("user", NYA_U)], title="Steel")])
    view = review_view(store, include=scond(contains("title", "nothing")),
                       review=scond(contains("title", "Steel")))
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    [row] = res["review"]
    assert row["id"] == K("1") and row["signature"].endswith("|rev:1")
    s.decide_view(view["id"], K("1"), "accepted", None, row["signature"], ADMIN)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    [row] = res["items"]
    assert row["decision"] == "accepted" and not row["decisionStale"]
    clock.advance(minutes=10)
    src = FakeSource([rec("1", ball=[("user", NYA_U)], title="Steel", revision=2,
                          updated=clock())])
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    [old] = res["items"]
    assert old["id"] == K("1") and old["decision"] == "accepted" and not old["decisionStale"]
    assert old["state"] == "Superseded"
    [new] = res["review"]
    assert new["id"] == K("1", 2) and new["decision"] is None
    assert new["signature"].endswith("|rev:2")
    closed = s.get_view_rows(view["id"], ALICE, group="closed")
    assert every_id(closed) == [K("1")]


def test_supersede_stales_state_based_decision(store, clock):
    """The stated limit: a view whose rule reads the state sees its decision on the rev 1
    row go stale when that row is superseded."""
    seed(store, clock, [rec("1", ball=[("user", NYA_U)], title="Steel")])
    view = review_view(store, include=scond(contains("title", "nothing")),
                       review=scond({"field": "state", "op": "in",
                                     "values": ["in_review", "superseded"]}))
    s = svc(store)
    [row] = s.get_view_rows(view["id"], ALICE, group="all")["review"]
    s.decide_view(view["id"], K("1"), "accepted", None, row["signature"], ADMIN)
    clock.advance(minutes=10)
    src = FakeSource([rec("1", ball=[("user", NYA_U)], title="Steel", revision=2,
                          updated=clock())])
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    old = next(r for b in ("items", "review") for r in res[b] if r["id"] == K("1"))
    assert old["decisionStale"] is True


def test_decide_submittal_through_view_service(store, clock):
    seed(store, clock, [rec("1", ball=[("user", NYA_U)], title="INC 3 steel"),
                        rec("2", ball=[("user", NYA_U)], title="Doors")])
    view = review_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    [row] = res["items"]
    out = s.decide_view(view["id"], K("1"), "rejected", None, row["signature"], ADMIN)
    assert out["bucket"] == "rejected" and out["row"]["id"] == K("1")
    assert s.listed_in_view(view, K("1")) is True
    assert s.listed_in_view(view, "1") is False  # a bare id is never listed
    assert s.listed_in_view(view, K("2")) is False
    assert s.listed_in_view(view, fx.make_rfi()["id"]) is False
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert ids(res, "rejected") == [K("1")]


def test_find_items_and_detail(store, clock):
    seed(store, clock, [rec("1", ball=[("user", NYA_U)], title="Steel beams")],
         revisions={"1": (rev(1, [task("user", NYA_U, "in_progress")]),)})
    s = svc(store)
    [hit] = s.find_items("S-1")
    assert hit == {"id": K("1"), "number": "S-1", "revision": 1, "revisionLabel": "S-1 rev 1",
                   "title": "Steel beams", "state": "In review", "group": "with_nya",
                   "match": "exact"}
    with pytest.raises(ValueError):
        s.find_items("  ")
    got = s.item_detail("1")
    assert got["submittal"]["number"] == "S-1"
    assert [r["number"] for r in got["revisions"]] == [1]
    assert NYA_U not in json.dumps(got, default=str)


def test_submittal_snapshot_has_no_raw(store, clock):
    seed(store, clock, [rec("1", ball=[("user", NYA_U)]), rec("2", ball=[("user", NYA_U)])])
    view = all_view(store)
    svc(store).get_view_rows(view["id"], ALICE, group="all")
    snaps = [entry[0] for key, entry in views_mod.ROW_SNAPSHOTS._items.items()
             if key[-1] == KIND]
    assert snaps
    rows = [r for snap in snaps for r in snap.rows.values()]
    assert rows and all(isinstance(r, SubmittalRow) for r in rows)
    for r in rows:
        assert "raw" not in (r.item.data.get("source") or {})


def test_derived_filter_decide_and_listed(store, clock):
    seed(store, clock, [rec("1", ball=[("user", "U-ANN")], title="INC 3 doors"),
                        rec("2", ball=[("user", OTHER_U)], title="INC 3 steel")],
         revisions={"1": (rev(1, [task("user", NYA_U)]),),
                    "2": (rev(1, [task("user", NYA_U)]),)})
    store.merge_people(P, {"U-ANN": "Ann Lee"}, "export")
    view = review_view(store, filter=scond(contains("ballInCourt", "Ann")))
    counting = Counting(store)
    s = svc(counting)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert every_id(res) == [K("1")]
    assert res["items"][0]["ballInCourt"] == [{"name": "Ann Lee", "isNya": False}]
    assert s.listed_in_view(view, K("1")) is True
    assert s.listed_in_view(view, K("2")) is False
    out = s.decide_view(view["id"], K("1"), "accepted", None, res["items"][0]["signature"],
                        ADMIN)
    assert out["row"]["decision"] == "accepted"
    assert counting.calls["get_submittal_row"] >= 1
    assert counting.calls["get_submittal"] == 0 and counting.calls["get_submittal_derived"] == 0
    with pytest.raises(Exception):  # an excluded item cannot be decided
        s.decide_view(view["id"], K("2"), "accepted", None, "x|rev:1", ADMIN)


def test_derived_filter_end_to_end(store, clock):
    seed(store, clock, [rec("1", ball=[("user", NYA_U)]), rec("2", ball=[("user", OTHER_U)])],
         revisions={"2": (rev(1, [task("user", NYA_U, responded=clock())]),)})
    store.merge_people(P, {NYA_U: "Nia Young"}, "export")
    by_ball = store.create_view(P, KIND, {
        "name": "Ball", "visibility": "shared", "query": "", "base_filter": None,
        "filter": scond(contains("ballInCourt", "Nia")),
        "columns": submittal_fields.default_columns()}, BY)
    s = svc(store)
    assert every_id(s.get_view_rows(by_ball["id"], ALICE, group="all")) == [K("1")]
    everything = s.get_view_rows(all_view(store)["id"], ALICE, group="all",
                                 fields=["receivedByNyaAt"])
    received = sorted(r["id"] for r in everything["items"] if r.get("receivedByNyaAt"))
    by_received = store.create_view(P, KIND, {
        "name": "Received", "visibility": "shared", "query": "", "base_filter": None,
        "filter": scond({"field": "receivedByNyaAt", "op": "after", "value": "2026-11-01"}),
        "columns": submittal_fields.default_columns()}, BY)
    assert received
    assert every_id(s.get_view_rows(by_received["id"], ALICE, group="all")) == received
    broken = store.create_view(P, KIND, {
        "name": "Broken", "visibility": "shared", "query": "", "base_filter": None,
        "filter": scond({"field": "receivedByNyaAt", "op": "has_value"}),
        "columns": submittal_fields.default_columns()}, BY)
    res = s.get_view_rows(broken["id"], ALICE, group="all")
    assert ("This view's filter could not be applied — showing all submittals in scope"
            in res["warnings"])


# ====================================================================== caches

def _rfi_and_submittal_store(clock, store=None):
    from tests.test_views_cache import _small_store
    store = store if store is not None else _small_store()
    pid = fx.PROJECT_ID
    store.set_item_kinds(pid, ["rfi", "submittal"], BY)
    src = FakeSource([rec("1", ball=[("user", NYA_U)]), rec("2", ball=[("user", NYA_U)])])
    res = ss.run_submittal_sync(src, store, pid, "full", expect_platform=NO_PICK_CHECK,
                                now=store.now)
    assert res["status"] in ("ok", "warning"), res
    _settle(store, pid)
    view = store.create_view(pid, KIND, presets.all_submittals_view(
        submittal_fields.default_columns()), BY)
    return store, view


def _how(caplog) -> list[str]:
    out = []
    for r in caplog.records:
        msg = r.getMessage()
        if " in scope, " in msg and msg.startswith("view "):
            out.append(msg.rsplit("(", 1)[1].split(":")[0])
    return out


def _built(caplog) -> str:
    msg = [r.getMessage() for r in caplog.records if " in scope, " in r.getMessage()]
    assert msg
    return msg[-1]


def test_kind_caches_separate(clock, caplog):
    stores = [_rfi_and_submittal_store(clock) for _ in range(2)]
    pid = fx.PROJECT_ID
    with caplog.at_level(logging.DEBUG, logger="backend.views"):
        for store, view in stores:
            ViewService(store, pid).get_view_rows("inc-3", ALICE, group="all")
            ViewService(store, pid, kind=KIND).get_view_rows(view["id"], ALICE, group="all")
        store1, view1 = stores[0]
        caplog.clear()
        ViewService(store1, pid).get_view_rows("inc-3", ALICE, group="all")
        assert _how(caplog) == ["hit"]
        store1.upsert_detail_rows(pid, [fx.make_rfi(title="INC 3 - changed")])
        views_mod.GENERATIONS.clear()
        caplog.clear()
        ViewService(store1, pid).get_view_rows("inc-3", ALICE, group="all")
        assert _how(caplog) == ["incremental"]
        caplog.clear()
        ViewService(store1, pid, kind=KIND).get_view_rows(view1["id"], ALICE, group="all")
        # an RFI write moves only the RFI generation: the submittal group is still cached
        assert _how(caplog) == ["hit"]


def test_health_cache_kinds_do_not_evict(clock):
    store, _ = _rfi_and_submittal_store(clock)
    counting = Counting(store)
    pid = fx.PROJECT_ID
    first = views_mod.coverage_counts(counting, counting, pid, generation_ttl=0)
    sub = views_mod.coverage_counts(counting, counting, pid, generation_ttl=0, kind=KIND)
    assert counting.calls["view_health"] == 1 and counting.calls["item_health"] == 1
    assert views_mod.coverage_counts(counting, counting, pid, generation_ttl=0) == first
    assert views_mod.coverage_counts(counting, counting, pid, generation_ttl=0,
                                     kind=KIND) == sub
    assert counting.calls["view_health"] == 1 and counting.calls["item_health"] == 1
    assert [c for c in counting.log if c[0] == "item_health"][0][1] == (pid, KIND)


def test_group_build_no_per_row_reads(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec(f"{i:03d}", ball=[("user", NYA_U)]) for i in range(200)])
    view = all_view(store)
    counting = Counting(store)
    res = svc(counting).get_view_rows(view["id"], ALICE, group="all")
    assert len(every_id(res)) == 200
    assert 1 <= counting.calls["item_rows_versioned"] <= 2
    for name in ("get_submittal", "get_submittal_derived", "get_submittal_row"):
        assert counting.calls[name] == 0, name
    assert counting.calls["rfi_versions"] == 0 and counting.calls["view_rows"] == 0


def test_name_change_reevaluates_rows(memory_store, clock, caplog):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", "U-ANN")]), rec("2", ball=[("user", NYA_U)])],
         revisions={"1": (rev(1, [task("user", NYA_U)]),)})
    view = all_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    ann = next(r for r in res["items"] if r["id"] == K("1"))
    assert ann["ballInCourt"][0]["name"].startswith("Unnamed person")
    store.merge_people(P, {"U-ANN": "Ann Lee"}, "export")
    with caplog.at_level(logging.DEBUG, logger="backend.views"):
        res = s.get_view_rows(view["id"], ALICE, group="all")
    ann = next(r for r in res["items"] if r["id"] == K("1"))
    assert ann["ballInCourt"] == [{"name": "Ann Lee", "isNya": False}]
    assert "2 evaluated, 0 reused" in _built(caplog)


def test_unrelated_rfi_write_keeps_submittal_memos(clock, caplog):
    store, view = _rfi_and_submittal_store(clock)
    pid = fx.PROJECT_ID
    s = ViewService(store, pid, kind=KIND)
    s.get_view_rows(view["id"], ALICE, group="all")
    store.upsert_detail_rows(pid, [fx.make_rfi(title="INC 3 - other")])
    views_mod.GENERATIONS.clear()
    views_mod.GROUP_CACHE.clear()
    with caplog.at_level(logging.DEBUG, logger="backend.views"):
        s.get_view_rows(view["id"], ALICE, group="all")
    assert "0 evaluated, 2 reused" in _built(caplog)


# ====================================================================== notices, sync

def test_unread_detail_notice(memory_store, clock):
    from backend.sources.submittals import SourceError
    store = memory_store
    env(store)
    items = [rec(str(i), ball=[("user", NYA_U if i == 1 else OTHER_U)]) for i in range(1, 6)]
    fail = {str(i): SourceError("failed", status=500) for i in (3, 4, 5)}
    src = FakeSource(items, revisions=fail)
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    assert store.item_health(P, KIND)["detail_unread"] == 3
    view = all_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ADMIN, group="all", notices=True)
    assert res["coverage"] == {"detailUnread": 3}
    assert ("3 submittals not read in full yet: their earlier revisions are not listed"
            in res["noticeTexts"])
    src.revs = {}
    clock.advance(minutes=5)
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    assert store.item_health(P, KIND)["detail_unread"] == 0
    res = s.get_view_rows(view["id"], ADMIN, group="all", notices=True)
    assert not any("not read" in t for t in res["noticeTexts"])


def test_submittal_view_sync_field_is_submittal(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    for mode in ("incremental", "full"):
        store.start_sync(P, mode)
        store.finish_sync(P, mode, "error", {}, [], "rfi boom", None)
        store.start_sync(P, mode, item_kind=KIND)
        store.finish_sync(P, mode, "ok", {}, [], None, clock(), item_kind=KIND)
    view = all_view(store)
    res = svc(store).get_view_rows(view["id"], ALICE, group="all")
    assert res["sync"]["lastError"] is None
    assert views_mod.WARN_STALE not in res["warnings"]
    assert store.sync_health(P)["lastError"] == "rfi boom"
    assert ViewService(store, P).stale_warning(store.sync_health(P)) == views_mod.WARN_STALE
    clock.advance(days=2)
    views_mod.GENERATIONS.clear()
    views_mod.GROUP_CACHE.clear()
    res = svc(store).get_view_rows(view["id"], ALICE, group="all")
    assert views_mod.WARN_STALE in res["warnings"]


# ====================================================================== highlights

def test_submittal_view_uses_submittal_highlights(clock):
    store, view = _rfi_and_submittal_store(clock)
    pid = fx.PROJECT_ID
    rfi_rule = store.create_highlight_rule(pid, "rfi", name="Open RFIs", color="red",
                                           condition={"v": 1, "kind": "rfi", "root": {
                                               "field": "status", "op": "in",
                                               "values": ["open"]}}, by=BY)
    sub_rule = store.create_highlight_rule(pid, KIND, name="In review", color="blue",
                                           condition=scond({"field": "state", "op": "in",
                                                            "values": ["in_review"]}), by=BY)
    res = ViewService(store, pid, kind=KIND).get_view_rows(view["id"], ALICE, group="all")
    assert {r["key"] for r in res["flagDefs"]} == {str(sub_rule["id"])}
    assert res["items"] and all(r["flags"] == [str(sub_rule["id"])] for r in res["items"])
    assert views_mod.highlights.WARN_RULES_UNREADABLE not in res["warnings"]
    rfi = ViewService(store, pid).get_view_rows("inc-3", ALICE, group="all")
    assert {r["key"] for r in rfi["flagDefs"]} == {str(rfi_rule["id"])}
    assert not any(str(sub_rule["id"]) in r["flags"] for b in ("items", "review")
                   for r in rfi[b])


# ====================================================================== pre-warm

def test_prewarm_records_kind(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    s = svc(store)
    r = views_mod._Recent(s, "v", views_mod._PrewarmUser(), None, "with_nya", True, 0.0, 60.0)
    assert views_mod._recent_record(r, False)["kind"] == KIND
    rfi = views_mod._Recent(ViewService(store, P), "v", views_mod._PrewarmUser(), None,
                            "with_nya", True, 0.0, 60.0)
    assert "kind" not in views_mod._recent_record(rfi, False)
    assert views_mod._record_kind({"view": "v"}) == "rfi"
    assert views_mod._record_kind({"view": "v", "kind": KIND}) == KIND
    assert views_mod._record_kind({"view": "v", "kind": "bogus"}) == "rfi"


def test_prewarm_registers_both_kinds(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    pw = views_mod.GroupPrewarmer(persist=False)
    rfi, sub = ViewService(store, P), svc(store)
    pw.register(rfi)
    pw.register(sub)
    assert pw._services[P] is rfi and pw._kind_services[(P, KIND)] is sub


def test_submittal_landing_keeps_rfi_landing(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    pw = views_mod.GroupPrewarmer(persist=False)
    rfi, sub = ViewService(store, P), svc(store)
    pw.note(rfi, "inc-3", ALICE, None, "with_nya", saved_query=True)
    pw.note(sub, "sv", ALICE, None, "with_nya", saved_query=True)
    assert pw._landing[P][1].view_id == "inc-3"
    assert pw._kind_landing[(P, KIND)][1].view_id == "sv"
    assert [lk[1].view_id for lk in pw._landings(P)] == ["inc-3", "sv"]


def test_restore_routes_record_by_kind(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    pw = views_mod.GroupPrewarmer(persist=False, wall=lambda: 10_000.0)
    rfi, sub = ViewService(store, P), svc(store)
    pw.register(rfi)
    pw.register(sub)
    value = {"v": 1, "groups": [
        {"view": "inc-3", "group": "with_nya", "fields": None, "at": 9_960, "landing": True},
        {"view": "sv", "group": "all", "fields": None, "at": 9_960, "kind": KIND,
         "landing": False}]}
    assert pw._merge_stored(P, rfi, value) == 2
    by_view = {r.view_id: r.service for r in pw._recent.values()}
    assert by_view["inc-3"] is rfi and by_view["sv"] is sub
    assert pw._landing[P][1].service is rfi


def test_rfi_entry_groups_first(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])])
    store.create_view(P, "rfi", presets.all_rfis_view(list(presets.DEFAULT_FIELDS)), BY)
    sview = all_view(store)
    pw = views_mod.GroupPrewarmer(persist=False, max_keys=2)
    rfi, sub = ViewService(store, P), svc(store)
    pw.register(sub)
    pw.register(rfi)
    for i in range(5):
        pw.note(sub, f"s{i}", ALICE, None, "all", saved_query=True)
    todo = pw._todo(P)
    assert todo[0][1].service is rfi and todo[0][2] is True
    assert todo[1][1].service is sub and todo[1][1].view_id == sview["id"]


# ====================================================================== RFI stays as it is

def _signatures(obj) -> list[str]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "signature" and isinstance(v, str):
                out.append(v)
            else:
                out += _signatures(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _signatures(v)
    return out


def test_rfi_decision_signature_unchanged(clock):
    from tests.test_rfi_golden import GOLDEN, _dump, capture
    want = _signatures(json.loads(GOLDEN.read_text(encoding="utf-8")))
    got = _signatures(json.loads(_dump(capture(clock))))
    assert want and got == want
    assert not any("|rev:" in s for s in got)


def test_rfi_snapshot_unchanged(clock):
    from backend import snapshot_cli
    from tests.test_snapshot_cli import USER
    from tests.test_views_cache import _small_store
    pid = fx.PROJECT_ID

    def take(store):
        for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS):
            cache.clear()
        views_mod.GENERATIONS.clear()
        views_mod.HEALTH_CACHE.clear()
        log = Counting(store)
        snap = snapshot_cli.snapshot(ViewService(snapshot_cli.MemoStore(log), pid), USER)
        assert not [c for c in log.calls if c.startswith("item_")]
        return snap

    store = _small_store()
    before = take(store)
    _rfi_and_submittal_store(clock, store)  # the same RFIs, plus submittals and their view
    after = take(store)
    assert json.dumps(after, sort_keys=True, default=str) == \
        json.dumps(before, sort_keys=True, default=str)


TODAYS_RFI_READS = {"rfi_versions", "rfi_rows_versioned", "view_rows", "view_group_counts",
                    "scope_ids", "view_health", "view_generation", "internal_stamp",
                    "sync_health"}
PID_ONLY = {"view_generation", "internal_stamp", "sync_health", "view_health"}


def test_rfi_paths_call_todays_store_names(clock):
    store, sview = _rfi_and_submittal_store(clock)
    pid = fx.PROJECT_ID
    log = Counting(store)
    s = ViewService(log, pid)
    res = s.get_view_rows("inc-3", ADMIN, group="all", notices=True)  # full
    store.upsert_detail_rows(pid, [fx.make_rfi(title="INC 3 - new one")])
    views_mod.GENERATIONS.clear()
    res = s.get_view_rows("inc-3", ADMIN, group="all", notices=True)  # incremental
    views_mod.coverage_counts(log, log, pid, generation_ttl=0)
    views_mod.GENERATIONS.get(log, log, pid, 0)
    views_mod.INTERNAL_STAMPS.get(log, log, pid, 0)
    view = store.get_view_def(pid, "inc-3")
    row = res["items"][0]
    s.decide_view("inc-3", row["id"], "rejected", None, row["signature"], ADMIN)
    assert s.listed_in_view(view, row["id"]) is True
    names = {c[0] for c in log.log}
    assert not [n for n in names if n.startswith("item_")]
    assert {"rfi_versions", "view_generation", "sync_health"} <= names
    for name, args, kw in log.log:
        assert "kind" not in kw and "item_kind" not in kw, (name, kw)
        if name in PID_ONLY:
            assert args == (pid,) and kw == (), (name, args, kw)
    # the same flows on a submittal service read the kind's methods with "submittal"
    log.log.clear()
    sub = ViewService(log, pid, kind=KIND)
    sub.get_view_rows(sview["id"], ADMIN, group="all", notices=True)
    views_mod.coverage_counts(log, log, pid, generation_ttl=0, kind=KIND)
    sub_names = {c[0] for c in log.log}
    assert {"item_rows_versioned", "item_health"} <= sub_names
    assert not sub_names & {"rfi_versions", "rfi_rows_versioned", "view_rows", "view_health"}
    for name, args, kw in log.log:
        if name.startswith("item_"):
            assert args[:2] == (pid, KIND), (name, args)
        if name in ("view_generation", "internal_stamp"):
            assert args == (pid, KIND), (name, args)
        if name == "sync_health":
            assert args == (pid,) and kw == ("item_kind",)


# ====================================================================== real shapes, names

def test_group_build_from_real_shape_submittals(memory_store, clock):
    from backend.acc.submittals import record_from_acc
    store = memory_store
    page = json.loads((Path(__file__).parent / "fixtures" / "submittals" / "items_page.json")
                      .read_text(encoding="utf-8"))
    payloads = page.get("results") or page.get("items") or page.get("data") or []
    assert payloads
    records = []
    for p in payloads:
        r = record_from_acc(p)
        # every real-shape item with NYA's ball, so all are listed
        records.append(dataclasses.replace(
            r, source="fake", ball_in_court=(*r.ball_in_court, _party("user", NYA_U))))
    seed(store, clock, records)
    view = all_view(store)
    res = svc(store).get_view_rows(view["id"], ALICE, group="all", fields="*")
    listed = [r for b in ("items", "review", "rejected") for r in res[b]]
    live = [r for r in records if r.state not in ("void", "draft")]
    assert len(listed) == len(live)
    for row in listed:
        assert row["id"] and "number" in row and "title" in row
        assert row["newState"] in (None, "new", "updated")
    q = listed[0]["number"] or listed[0]["title"]
    found = svc(store).get_view_rows(view["id"], ALICE, q=q, group="all")
    assert listed[0]["id"] in every_id(found)


def _party(kind, pid):
    from backend.sources.submittals import Party
    return Party(kind, pid)


def test_party_names_from_people_store(store, clock):
    seed(store, clock, [rec("1", ball=[("user", "U-ANN"), ("company", "C1"),
                                        ("company", "U-BOB"), ("user", "U-NONE"),
                                        ("company", "C-NONE")])],
         revisions={"1": (rev(1, [task("user", NYA_U)]),)})
    store.merge_people(P, {"U-ANN": "Ann Lee", "U-BOB": "Bob Ray"}, "export",
                       companies={"U-BOB": "Bob's Co"})
    store.set_submittal_lookups(P, {"company_names": {"C1": {"name": "HBW",
                                                             "source": "admin"}}},
                                now=clock())
    view = all_view(store)
    res = svc(store).get_view_rows(view["id"], ALICE, group="all")
    names = [p["name"] for p in res["items"][0]["ballInCourt"]]
    assert names[0] == "Ann Lee" and names[1] == "HBW"
    # a company id equal to a user id with a people.company is still an unnamed company
    assert names[2].startswith("Unnamed company ")
    assert names[3].startswith("Unnamed person ")
    assert names[4].startswith("Unnamed company ")
    assert {names[2], names[4]} == {"Unnamed company 1", "Unnamed company 2"}


def test_submittal_spec_filter_and_search_end_to_end(memory_store, clock):
    store = memory_store
    steel = dict(spec_section="05 12 00", spec_title="Structural Steel")
    doors = dict(spec_section="08 11 13", spec_title="Hollow Metal Doors")
    seed(store, clock, [dataclasses.replace(rec("1", ball=[("user", NYA_U)]), **steel),
                        dataclasses.replace(rec("2", ball=[("user", NYA_U)]), **steel),
                        dataclasses.replace(rec("3", ball=[("user", NYA_U)]), **doors)])
    view = store.create_view(P, KIND, {
        "name": "Steel", "visibility": "shared", "query": "", "base_filter": None,
        "filter": scond({"field": "specSection", "op": "in", "values": ["05 12 00"]}),
        "columns": submittal_fields.default_columns()}, BY)
    s = svc(store)
    assert every_id(s.get_view_rows(view["id"], ALICE, group="all")) == [K("1"), K("2")]
    every = all_view(store)
    assert every_id(s.get_view_rows(every["id"], ALICE, q="S-3", group="all")) == [K("3")]
    assert every_id(s.get_view_rows(every["id"], ALICE, q="Hollow", group="all")) == [K("3")]
    rule = store.create_highlight_rule(P, KIND, name="Steel", color="red", condition=scond(
        {"field": "specSection", "op": "in", "values": ["05 12 00"]}), by=BY)
    res = s.get_view_rows(every["id"], ALICE, group="all")
    flagged = sorted(r["id"] for r in res["items"] if r["flags"] == [str(rule["id"])])
    assert flagged == [K("1"), K("2")]
    # the decision signature reads the spec section when the rule does
    rv = review_view(store, include=scond(contains("title", "nothing")),
                     review=scond({"field": "specSection", "op": "has_value"}), name="Spec")
    res = s.get_view_rows(rv["id"], ALICE, group="all")
    sig = {r["id"]: r["signature"] for r in res["review"]}
    clock.advance(minutes=5)
    src = FakeSource([dataclasses.replace(rec("1", ball=[("user", NYA_U)], updated=clock()),
                                          spec_section="05 12 01", spec_title="Steel")])
    src.hidden = set()
    ss.run_submittal_sync(src, store, P, "incremental", expect_platform=NO_PICK_CHECK,
                          now=clock, profile="manual", open_pass=False)
    res = s.get_view_rows(rv["id"], ALICE, group="all")
    assert {r["id"]: r["signature"] for r in res["review"]}[K("1")] != sig[K("1")]


def test_settings_saves_show_in_next_view(memory_store, clock):
    store = memory_store
    seed(store, clock, [dataclasses.replace(rec("1", state="closed", ball=[]), package="P"),
                        dataclasses.replace(rec("2", ball=[("user", NYA_U)]), package="P"),
                        dataclasses.replace(rec("3", ball=[("user", NYA_U)]), package="Q")],
         revisions={"1": (rev(1, [task("company", "C1")]),)})
    view = all_view(store)
    s = svc(store)
    assert every_id(s.get_view_rows(view["id"], ALICE, group="all")) == [K("2"), K("3")]
    nya = frozenset({("user", NYA_U), ("company", "C1")})
    ss.rederive_submittals(store, P, nya=nya, setup_parties=frozenset({("company", "C1")}),
                           scope_pred=ss.all_in_scope, now=clock)
    assert every_id(s.get_view_rows(view["id"], ALICE, group="closed")) == [K("1")]
    assert every_id(s.get_view_rows(view["id"], ALICE, group="all")) == [
        K("1"), K("2"), K("3")]
    doc = store.get_settings_doc(P, "scope:submittal")
    store.put_settings_doc(P, "scope:submittal", scond(
        {"none": [{"field": "package", "op": "in", "values": ["P"]}]}),
        doc["version"], BY)
    from backend.conditions import project as cproject
    with store.try_sync_lock(P, kind="submittal") as held:
        assert held is not None
        cproject.ensure_scope(store, P, kind=KIND)
    assert every_id(s.get_view_rows(view["id"], ALICE, group="all")) == [K("3")]


def test_seeded_submittal_view_places_items(clock):
    from backend import conditions_cli
    from tests.test_app_conditions_submittal import _env, seed as app_seed
    from tests.test_app import P as APP_P
    senv = _env(clock)
    app_seed(senv, [rec("1", ball=[("user", NYA_U)], title="INC3 - SEQ 102"),
                    dataclasses.replace(rec("2", ball=[("user", NYA_U)], title="Doors"),
                                        description="for INC 3")])
    code, _ = conditions_cli.seed_submittal_views(senv.store, APP_P, confirm=True)
    assert code == 0
    s = ViewService(senv.store, APP_P, kind=KIND)
    views = [v for v in senv.store.list_views(APP_P, KIND, None)
             if v["id"].startswith("sub-inc-")]
    assert views and all(v["base_filter"]["review"] is not None for v in views)
    res = s.get_view_rows("sub-inc-3", ALICE, group="all")
    assert res["hasReview"] is True
    assert ids(res) == [K("1")] and ids(res, "review") == [K("2")]


def test_all_submittals_preset_rows_and_decision(memory_store, clock):
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)]), rec("2", ball=[("user", NYA_U)])])
    view = all_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert res["hasReview"] is False and ids(res) == [K("1"), K("2")]
    assert res["review"] == [] and res["rejected"] == []
    assert all(r["signature"] is None and not r["decisionStale"] for r in res["items"])
    with pytest.raises(ValueError, match="no_review_pile"):
        s.decide_view(view["id"], K("1"), "accepted", None, "x", ADMIN)


def test_fresh_service_shows_account_nya(memory_store, clock):
    store = memory_store
    open_task = dataclasses.replace(task("user", "U-ACC", "in_progress"),
                                    due_date=datetime(2026, 12, 1).date())
    seed(store, clock, [rec("1", ball=[("user", "U-ACC")], title="INC 3 steel")],
         revisions={"1": (rev(1, [open_task]),)}, parties={("user", "U-ACC")})
    assert store.get_kind_state(P, KIND)["account_parties"] == [{"kind": "user",
                                                                 "id": "U-ACC"}]
    view = review_view(store)
    for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS):
        cache.clear()
    s = svc(store)  # fresh: no source, nothing cached
    res = s.get_view_rows(view["id"], ALICE, group="all", fields="*")
    [row] = res["items"]
    assert row["ballInCourt"][0]["isNya"] is True
    assert row["nyaDueDate"] == "2026-12-01"
    out = s.decide_view(view["id"], K("1"), "accepted", None, row["signature"], ADMIN)
    assert out["row"]["signature"] == row["signature"]


def test_enable_preset_is_entry_point(clock, monkeypatch):
    from tests.test_app import BASE, AUTH
    from tests.test_runtime_kinds import (GatedRun, _ok, enable_env, put_kinds, sub_coord_of,
                                          wait_idle)
    run = GatedRun(_ok("full"))
    run.release()
    monkeypatch.setattr(ss, "run_submittal_sync", run)
    monkeypatch.setattr(ss, "first_detail_crawl", lambda *a, **k: None)
    env_ = enable_env(clock, enable=False)
    assert put_kinds(env_, ["rfi", "submittal"]).json()["presetCreated"] is True
    wait_idle(sub_coord_of(env_))
    r = env_.http.get(f"{BASE}/views?kind=submittal", headers=AUTH)
    assert r.status_code == 200, r.text
    listed = r.json()
    listed = listed.get("views", listed) if isinstance(listed, dict) else listed
    assert [v["name"] for v in listed] == ["All submittals"]
    rt = env_.app.state.registry.get(fx.PROJECT_ID)
    sub = rt.kinds[KIND].views
    [(view_id, _fields, group)] = sub.entry_groups()
    assert view_id == listed[0]["id"] and group == views_mod.DEFAULT_GROUP
    pw = env_.app.state.registry.prewarm
    if pw is not None:
        assert pw._kind_services[(fx.PROJECT_ID, KIND)] is sub


# ====================================================================== timing (PG, -m timing)

FULL_BUDGET_S = 1.5
INCREMENTAL_BUDGET_S = 0.150
INCREMENTAL_ROUNDS = 3


def _rss_mb() -> float | None:
    """The process's resident memory in MB (None when it can't be read here)."""
    import os
    import sys
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            psapi = ctypes.WinDLL("psapi")
            kernel = ctypes.WinDLL("kernel32")
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters),
                                                   wintypes.DWORD]
            if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(c),
                                              c.cb):
                return None
            return c.WorkingSetSize / 2**20
        with open(f"/proc/{os.getpid()}/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
    except Exception:  # noqa: BLE001 - diagnostics only
        return None


def _clear_view_caches():
    for cache in (views_mod.GROUP_CACHE, views_mod.ROW_MEMOS, views_mod.ROW_SNAPSHOTS,
                  views_mod.PARTY_FACTS):
        cache.clear()
    views_mod.GENERATIONS.clear()
    views_mod.HEALTH_CACHE.clear()


@pytest.mark.db
@pytest.mark.timing
# ~32 s alone (3,000-row setup + 3 incremental syncs; the budgets apply to the measured builds
# only); the 60 s default hang guard tripped under a loaded serial suite.
@pytest.mark.timeout(240)
def test_all_3000_submittals_within_budget(pg_store, clock):
    from tests.test_submittal_rederive_perf import N, _records
    store = pg_store
    pid = fx.PROJECT_ID
    store.create_project(pid, "Perf", "acc", BY)
    store.replace_connection(pid, "at", "rt", 3600, NYA_U, "NYA")
    store.set_item_kinds(pid, ["rfi", "submittal"], BY)
    records, revisions = _records()
    parties = {("user", NYA_U), *(("company", f"C{k}") for k in range(40))}
    src = FakeSource(records, revisions=revisions, parties=parties)
    res = ss.run_submittal_sync(src, store, pid, "full", expect_platform=NO_PICK_CHECK,
                                now=clock)
    assert res["status"] in ("ok", "warning"), res
    view = store.create_view(pid, KIND, presets.all_submittals_view(
        submittal_fields.default_columns()), BY)
    rss0 = _rss_mb()
    _clear_view_caches()
    s = ViewService(store, pid, kind=KIND)
    t = time.perf_counter()
    out = s.get_view_rows(view["id"], ALICE, group="all")
    full = time.perf_counter() - t
    # one row per revision NYA took part in (the fixture's revision rows, read so far)
    n_rows = sum(store.item_group_counts(pid, KIND).values())
    assert n_rows > N and len(every_id(out)) == n_rows
    rss1 = _rss_mb()
    # 10 items change (a later incremental sync), then the next build re-reads only them;
    # the median of INCREMENTAL_ROUNDS rounds (one local round trip is ~2.5 ms on Windows)
    samples = []
    for round_ in range(INCREMENTAL_ROUNDS):
        clock.advance(minutes=10)
        changed = [dataclasses.replace(r, title=f"{r.title} (rev {round_})",
                                       updated_at=clock())
                   for r in records[10 * round_:10 * round_ + 10]]
        src.records.update({r.source_id: r for r in changed})
        res = ss.run_submittal_sync(src, store, pid, "incremental",
                                    expect_platform=NO_PICK_CHECK, now=clock,
                                    profile="manual", open_pass=False)
        assert res["status"] in ("ok", "warning"), res
        views_mod.GENERATIONS.clear()
        t = time.perf_counter()
        again = s.get_view_rows(view["id"], ALICE, group="all")
        samples.append(time.perf_counter() - t)
        # the sync's detail reads may add earlier revisions of the changed items
        assert len(every_id(again)) == sum(store.item_group_counts(pid, KIND).values())
    incremental = statistics.median(samples)
    assert views_mod.ROW_SNAPSHOTS.reads["partial"] >= 1
    print(f"\nAll {N} submittals ({n_rows} rows): full {full * 1000:.0f} ms, incremental (10 changed) "
          f"median {incremental * 1000:.0f} ms of {[round(x * 1000) for x in samples]}; "
          f"RSS {rss0} -> {rss1} MB")
    assert full < FULL_BUDGET_S
    assert incremental < INCREMENTAL_BUDGET_S


# ====================================================================== review fix round

def test_submittal_condition_context_is_its_kind_and_keeps_rfi_live_rows(store, clock):
    """A submittal service's condition context is the submittal one (its catalog and tag
    sets) and never fills the RFI live-row cache with submittal rows."""
    views_mod.LIVE_ROWS.clear()
    _three_groups(store, clock)
    sub = svc(store)
    cctx = sub.condition_context()
    assert cctx.kind == KIND
    assert sub.rules_context([]).kind == KIND
    assert ViewService(store, P).live_rfis() == []
    with pytest.raises(ValueError):
        sub.live_rfis()


def test_item_health_follows_crawl_only_writes(store, clock, monkeypatch):
    """Coverage counts of another kind read crawl bookkeeping that no generation covers: a
    new detail failure shows once the entry's TTL passed, without any view input change."""
    _three_groups(store, clock)
    first = views_mod.coverage_counts(store, store, P, generation_ttl=0, kind=KIND)
    assert first["detail_failing"] == 0
    store.set_submittal_detail_error(P, "1", "failed", inaccessible=False, now=clock())
    # within the TTL the entry is reused (one read per generation and TTL window)
    assert views_mod.coverage_counts(store, store, P, generation_ttl=0,
                                     kind=KIND)["detail_failing"] == 0
    monkeypatch.setattr(views_mod, "ITEM_HEALTH_TTL_SECONDS", 0.0)
    assert views_mod.coverage_counts(store, store, P, generation_ttl=0,
                                     kind=KIND)["detail_failing"] == 1


# ====================================================================== one row per revision (Task 4)

def _nya(status="completed"):
    return task("user", NYA_U, status)


def _other(status="completed"):
    return task("user", OTHER_U, status)


def _three_revs(store, clock, sid="1", *, ball=None, nya_in=(0, 2), cur=2, title=None):
    """Item `sid` at revision `cur`, revisions 0..cur read, NYA's started task in `nya_in`."""
    revs = tuple(rev(n, [_nya("in_progress" if n == cur else "completed") if n in nya_in
                         else _other()]) for n in range(cur + 1))
    return seed(store, clock, [rec(sid, revision=cur, title=title,
                                   ball=ball if ball is not None else [("user", NYA_U)])],
                revisions={sid: revs})


def test_rows_per_revision_listed_and_counted(store, clock):
    _three_revs(store, clock)
    view = all_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert every_id(res) == [K("1", 0), K("1", 2)]
    assert res["groupCounts"] == {"with_nya": 1, "open_other": 0, "closed": 1, "all": 2}
    assert every_id(s.get_view_rows(view["id"], ALICE, group="with_nya")) == [K("1", 2)]
    assert every_id(s.get_view_rows(view["id"], ALICE, group="closed")) == [K("1", 0)]
    old = next(r for r in res["items"] if r["id"] == K("1", 0))
    assert old["state"] == "Superseded" and old["revisionLabel"] == "S-1 rev 0"
    assert old["isCurrentRevision"] is False and old["currentRevision"] == 2
    assert "~" not in old["revisionLabel"]


def test_row_order_revision_desc(memory_store, clock):
    store = memory_store
    two = (rev(0, [_nya()]), rev(1, [_nya("in_progress")]))
    seed(store, clock, [rec("A", ball=[("user", NYA_U)]), rec("B", ball=[("user", NYA_U)]),
                        rec("X", ball=[("user", NYA_U)], number=None),
                        rec("Y", ball=[("user", NYA_U)], number=None)],
         revisions={"A": two, "B": two, "X": two, "Y": two})
    res = svc(store).get_view_rows(all_view(store)["id"], ALICE, group="all")
    order = [r["id"] for r in res["items"]]
    assert order[:4] == [K("B"), K("B", 0), K("A"), K("A", 0)]
    tail = order[4:]
    assert sorted(tail) == sorted([K("X"), K("X", 0), K("Y"), K("Y", 0)])
    # each unnumbered submittal's rows stay together, newest revision first
    assert tail in ([K("Y"), K("Y", 0), K("X"), K("X", 0)],
                    [K("X"), K("X", 0), K("Y"), K("Y", 0)])


def test_snapshot_listing_per_revision(memory_store, clock):
    store = memory_store
    _three_revs(store, clock)
    s = svc(store)
    gen = s._generation()
    _, cctx = s._conditions_ctx(gen=gen)
    normal = s._kind_group_rows(cctx, ALICE, "all", gen)
    assert sorted(r.row_key for r in normal[0]) == [K("1", 0), K("1", 2)]
    # a scope saved but not applied yet: the fallback lists the same rows (each row's mark)
    store.put_settings_doc(P, "scope:submittal", scond(
        {"none": [{"field": "package", "op": "in", "values": ["ZZ"]}]}), 0, BY)
    views_mod.GENERATIONS.clear()
    gen = s._generation()
    _, cctx = s._conditions_ctx(gen=gen)
    for g in (gen, None):
        rows, warnings, counts, _ = s._kind_group_rows(cctx, ALICE, "all", g)
        assert warnings, "the fallback path"
        assert sorted(r.row_key for r in rows) == [K("1", 0), K("1", 2)]
        assert counts == {1: 1, 2: 0, 3: 1}
        closed = s._kind_group_rows(cctx, ALICE, "closed", g)[0]
        assert [r.row_key for r in closed] == [K("1", 0)]


def test_decision_applied_in_group_build(store, clock):
    _three_revs(store, clock, title="INC 3 steel")
    view = review_view(store)
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="closed")
    [row] = res["items"]
    assert row["id"] == K("1", 0)
    out = s.decide_view(view["id"], K("1", 0), "rejected", None, row["signature"], ADMIN)
    assert out["bucket"] == "rejected"
    for _ in range(2):  # a fresh build, then the cached / memo one
        res = s.get_view_rows(view["id"], ALICE, group="closed")
        assert ids(res, "rejected") == [K("1", 0)] and res["items"] == []
    res = s.get_view_rows(view["id"], ALICE, group="with_nya")
    assert ids(res) == [K("1", 2)] and res["rejected"] == []


def test_decide_superseded_row(store, clock):
    _three_revs(store, clock, title="Steel")
    view = review_view(store, include=scond(contains("title", "nothing")),
                       review=scond(contains("title", "Steel")))
    s = svc(store)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    old = next(r for r in res["review"] if r["id"] == K("1", 0))
    out = s.decide_view(view["id"], K("1", 0), "accepted", None, old["signature"], ADMIN)
    assert out["bucket"] == "items" and out["row"]["id"] == K("1", 0)
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert ids(res) == [K("1", 0)] and ids(res, "review") == [K("1", 2)]


def test_find_returns_newest_listed_row(memory_store, clock):
    store = memory_store
    revs = (rev(0, [_nya()]), rev(1, [_nya()]), rev(2, [_other("in_progress")]))
    seed(store, clock, [rec("1", revision=2, ball=[("user", OTHER_U)], title="Steel"),
                        rec("2", revision=1, ball=[("user", OTHER_U)], title="Doors"),
                        rec("3", revision=1, ball=[("user", OTHER_U)], title="Glass")],
         revisions={"1": revs, "2": (rev(0, [_nya()]), rev(1, [_other("in_progress")])),
                    "3": (rev(0, [_other()]), rev(1, [_other("in_progress")]))})
    s = svc(store)
    [hit] = s.find_items("S-1")
    assert (hit["id"], hit["revisionLabel"], hit["group"]) == (K("1", 1), "S-1 rev 1", "closed")
    [hit] = s.find_items("S-2")
    assert (hit["id"], hit["group"]) == (K("2", 0), "closed")
    [hit] = s.find_items("S-3")
    assert (hit["id"], hit["group"]) == (K("3", 1), None)


def test_detail_focus_revision(memory_store, clock):
    from backend.errors import NotFound

    store = memory_store
    _three_revs(store, clock)
    s = svc(store)
    got = s.item_detail(K("1", 0))
    assert (got["focusRevision"], got["currentRevision"]) == (0, 2)
    assert [r["number"] for r in got["revisions"]] == [0, 1, 2]
    assert got["submittal"]["id"] == K("1", 0) and got["submittal"]["state"] == "Superseded"
    assert got["revisionRows"] == [{"id": K("1", n), "revision": n, "listed": n in (0, 2)}
                                   for n in (0, 1, 2)]
    assert got["involvement"] is not None
    cur = s.item_detail("1")
    assert cur["focusRevision"] == 2 and cur["submittal"]["id"] == K("1", 2)
    for bad in ("1~x", "~2", K("nope", 0)):
        with pytest.raises(NotFound):
            s.item_detail(bad)


def test_party_facts_and_live_items_item_level(memory_store, clock):
    from backend.store import SubmittalUpsert

    store = memory_store
    _three_revs(store, clock)
    view = all_view(store)
    counting = Counting(store)
    s = svc(counting)
    s.get_view_rows(view["id"], ALICE, group="all")
    assert counting.calls["item_rows_live"] == 0  # snapshot-only with a generation
    facts = frozenset().union(*s._live_facts(s._generation()))
    assert sum(1 for f in facts if f[1] == NYA_U) == 1  # once, whatever the row count
    # an item stored without a revision row (written before migration 26): its facts come
    # from the item-level read while the store counts it missing
    store.upsert_submittals(P, [SubmittalUpsert(
        id="9", data={"id": "9", "number": "S-9", "state": "in_review", "revision": 0,
                      "ballInCourt": [{"kind": "user", "id": "U-LONE", "name": "Lone"}],
                      "source": {"name": "fake"}},
        number="S-9", number_sort="9", title="Lone", state="in_review", revision=0,
        spec_section=None, package=None, due_date=None, required_on_site_date=None,
        source_updated_at=clock(), parties=[{"role": "ball", "kind": "user", "id": "U-LONE",
                                             "name": "Lone", "revision": 0, "open": True}],
        in_scope=True, took_part=False, view_group=2)], now=clock())
    views_mod.GENERATIONS.clear()
    assert store.item_health(P, KIND)["revision_rows_missing"] == 1
    facts = frozenset().union(*s._live_facts(s._generation()))
    assert ("user", "U-LONE", "Lone") in facts
    assert counting.calls["item_rows_live"] == 1


def test_draft_bump_keeps_closed_row(memory_store, clock, monkeypatch):
    from backend import internal_columns as ic

    monkeypatch.setattr(ic, "ROUTE_ITEM_KINDS", ("rfi", "submittal"))
    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)], title="INC 3 steel")])
    view = review_view(store)
    s = svc(store)
    [row] = s.get_view_rows(view["id"], ALICE, group="all")["items"]
    s.decide_view(view["id"], K("1"), "accepted", None, row["signature"], ADMIN)
    col, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "Engr", "type": "text", "scope": "project", "itemKind": "submittal"}),
        by="oid|pm@nya.com", by_name="Pat")
    store.set_internal_value(P, column_id=col["id"], rfi_id=K("1"), value="AB",
                             expected_version=None, by="oid|pm@nya.com", by_name="Pat",
                             audit={"column": col["id"]})
    clock.advance(minutes=10)
    src = FakeSource([rec("1", ball=[("user", NYA_U)], title="INC 3 steel", revision=2,
                          state="draft", updated=clock())])
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    closed = s.get_view_rows(view["id"], ALICE, group="closed")
    [old] = closed["items"]
    assert old["id"] == K("1") and old["decision"] == "accepted"
    res = s.get_view_rows(view["id"], ALICE, group="all")
    assert every_id(res) == [K("1")] and res["groupCounts"]["all"] == 1
    cells = store.internal_cells(P, [(col["id"], K("1")), (col["id"], K("1", 2))], None)
    assert [k[1] for k in cells] == [K("1")]


def test_pending_counts_items(memory_store, clock):
    from backend.sources.submittals import SourceError

    store = memory_store
    env(store)
    src = FakeSource([rec("1", revision=1, ball=[("user", NYA_U)])],
                     revisions={"1": SourceError("failed", status=500)})
    ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK, now=clock)
    # a second (stored) revision row of the unread item
    marks = store.submittal_revision_marks(P, ["1"])["1"]
    assert list(marks) == [1]
    clock.advance(minutes=5)
    src.records["1"] = rec("1", revision=2, ball=[("user", NYA_U)], updated=clock())
    ss.run_submittal_sync(src, store, P, "incremental", expect_platform=NO_PICK_CHECK,
                          now=clock, profile="manual", open_pass=False)
    assert sorted(store.submittal_revision_marks(P, ["1"])["1"]) == [1, 2]
    view = all_view(store)
    s = svc(store)
    built, _, _ = s._group_result(view, ALICE, [], None, saved_query=True, project=None,
                                  group="all", gen=None)
    assert built.in_scope == 2 and built.pending == 1


def test_review_days_change_rebuilds_submittal_only(clock):
    from backend.submittal_revisions import REVIEW_DAYS_KEY

    store, view = _rfi_and_submittal_store(clock)
    pid = fx.PROJECT_ID
    rfi_s = ViewService(store, pid)
    sub_s = ViewService(store, pid, kind=KIND)
    rfi_view = store.get_view_def(pid, "inc-3")
    rfi_before, _, _ = rfi_s._group_result(rfi_view, ALICE, [], None, saved_query=True,
                                           project=None, group="all", gen=rfi_s._generation())
    first = sub_s.get_view_rows(view["id"], ALICE, group="all", fields="*")
    assert first["meta"] == {"reviewBusinessDays": 21}
    store.set_config(pid, REVIEW_DAYS_KEY, 10)
    views_mod.GENERATIONS.clear()
    built, fresh, _ = sub_s._group_result(view, ALICE, [], "*", saved_query=True,
                                          project=None, group="all",
                                          gen=sub_s._generation())
    assert fresh and built.evaluated > 0
    again = sub_s.get_view_rows(view["id"], ALICE, group="all", fields="*")
    assert again["meta"] == {"reviewBusinessDays": 10}
    rfi_after, fresh_rfi, _ = rfi_s._group_result(rfi_view, ALICE, [], None, saved_query=True,
                                                  project=None, group="all",
                                                  gen=rfi_s._generation())
    assert rfi_after is rfi_before and not fresh_rfi


def test_review_days_in_due_date(memory_store, clock):
    from backend.submittal_revisions import REVIEW_DAYS_KEY

    store = memory_store
    seed(store, clock, [rec("1", ball=[("user", NYA_U)])],
         revisions={"1": (rev(1, [_nya("in_progress")]),)})
    view = all_view(store)
    s = svc(store)
    [row] = s.get_view_rows(view["id"], ALICE, group="all", fields="*")["items"]
    assert row["receivedByNyaAt"] and row["nyaReviewDue"]
    due21 = row["nyaReviewDue"]
    store.set_config(P, REVIEW_DAYS_KEY, 5)
    views_mod.GENERATIONS.clear()
    [row] = s.get_view_rows(view["id"], ALICE, group="all", fields="*")["items"]
    assert row["nyaReviewDue"] < due21
    due5 = row["nyaReviewDue"]
    # the new `review_time:submittal` setting wins over the old key
    store.set_config(P, "review_time:submittal", {"days": 21, "unit": "business"})
    views_mod.GENERATIONS.clear()
    res = s.get_view_rows(view["id"], ALICE, group="all", fields="*")
    assert res["items"][0]["nyaReviewDue"] == due21 != due5
    assert res["meta"] == {"reviewBusinessDays": 21}


_LISTING_SITES = ("_kind_group_rows", "_ItemSnapshot", "_place", "_listed",
                  "_kind_current_view", "_kind_listed_in_view")
# the only view-path functions that may read the per-submittal mark / group (item-level on
# purpose: find by number, coverage health)
_ITEM_LEVEL_ALLOWED = ("find_items", "item_health", "_kind_group_payload", "coverage_counts")


def _functions(source: str) -> dict[str, str]:
    """name -> source of every top-level def / class and method (indentation-based)."""

    return {name: bodies[0] for name, bodies in _all_functions(source).items()}


def _all_functions(source: str) -> dict[str, list[str]]:
    """name -> the source of every def / class of that name (methods of several classes)."""
    import re as _re

    out: dict[str, list[str]] = {}
    lines = source.splitlines()
    starts = [(i, m.group(2), len(m.group(1))) for i, line in enumerate(lines)
              if (m := _re.match(r"^(\s*)(?:def|class) (\w+)", line))]
    for n, (i, name, indent) in enumerate(starts):
        end = len(lines)
        for j, _, ind in starts[n + 1:]:
            if ind <= indent:
                end = j
                break
        out.setdefault(name, []).append("\n".join(lines[i:end]))
    return out


def test_no_view_path_reads_item_mark():
    import re as _re

    banned = _re.compile(r"\b(item\.nya_first_seen_at|item\.view_group|r\.item\.view_group|"
                         r"r\.item\.nya_first_seen_at|s\.view_group)\b")
    for path in ("backend/views.py", "backend/app_conditions.py"):
        source = (Path(__file__).parent.parent / path).read_text(encoding="utf-8")
        for name, body in _functions(source).items():
            if name in _ITEM_LEVEL_ALLOWED or body.lstrip().startswith("class "):
                continue  # a class is checked through its methods
            hits = banned.findall(body)
            # `_sub_when` and class bodies are checked through their methods; RFI paths read
            # `rfi.` names, never these
            assert not hits, (path, name, hits)
    views = _all_functions((Path(__file__).parent.parent / "backend/views.py").read_text(
        encoding="utf-8"))
    for site in _LISTING_SITES:
        for body in views[site]:
            if "r: StoredRfi" in body.splitlines()[0]:
                continue  # the RFI snapshot's own rule
            assert "_live_items(" not in body, site
            assert not _re.search(r"\b(item|r)\.ignored\b", body), site
    assert "_live_rows(" in views["_kind_group_rows"][0]
