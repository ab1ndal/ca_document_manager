"""View request caches: the request context and the built group are reused while the store's
`view_generation` is unchanged (few store round trips per request; a big closed group served
warm), per-user state and `q` are applied after the cache, and any write is a miss."""
from __future__ import annotations

import statistics
import time
from collections import Counter

import pytest

from backend import views as views_mod
from backend.views import ViewService
from tests import fixtures as fx
from tests.test_views_conditions import ADMIN, ALICE, BOB, P
from tests.test_views_groups_perf import N_OPEN_OTHER, N_TOTAL, N_WITH_NYA, _rows, _store

# store calls of a warm group request: view generation, project row, view row, the user's last
# visit, sync health, coverage counters (non-default group / managers)
WARM_CALLS_MAX = 6
CLOSED_WARM_BUDGET_S = 0.300
COLD_RUNS = 6  # timed cold / uncached builds each (medians), after one warm-up


class Counting:
    """Delegates to a store and counts its method calls (`now` is not a round trip)."""

    def __init__(self, inner):
        self._inner = inner
        self.calls: Counter = Counter()

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr) or name == "now":
            return attr

        def counted(*a, **kw):
            self.calls[name] += 1
            return attr(*a, **kw)
        return counted


def _small_store():
    mk = fx.make_rfi
    rows = [mk(title=f"INC 3 - Open item {i}", createdAt="2026-11-25T11:00:00.000Z")
            for i in range(8)]
    rows += [mk(title=f"INC 3 - Answered {i}", status="answered") for i in range(5)]
    rows += [mk(title=f"INC {1 + i % 6} - Closed item {i}", status="closed") for i in range(30)]
    return _store(rows, widened=True)


def _stable(res: dict) -> dict:
    return {k: v for k, v in res.items() if k not in ("generatedAt", "durationMs")}


@pytest.fixture(autouse=True)
def _fresh_cache():
    views_mod.GROUP_CACHE.clear()
    yield
    views_mod.GROUP_CACHE.clear()


@pytest.mark.parametrize("group", ["with_nya", "closed", "all"])
def test_warm_group_request_makes_few_store_calls(group):
    store = Counting(_small_store())
    svc = ViewService(store, P)
    cold = svc.get_view_rows("inc-3", ALICE, group=group, notices=True)
    cold_calls = sum(store.calls.values())
    store.calls.clear()
    warm = svc.get_view_rows("inc-3", ALICE, group=group, notices=True)
    assert sum(store.calls.values()) <= WARM_CALLS_MAX, store.calls
    assert cold_calls > WARM_CALLS_MAX
    assert _stable(warm) == _stable(cold)
    # another service instance (another worker of the process) shares the built group
    store.calls.clear()
    other = ViewService(store, P)
    assert _stable(other.get_view_rows("inc-3", ALICE, group=group, notices=True)) == \
        _stable(cold)
    assert "view_rows" not in store.calls and "get_view_decisions" not in store.calls


def _uncached(store, view_id, user, **kw):
    views_mod.GROUP_CACHE.clear()
    return ViewService(store, P).get_view_rows(view_id, user, **kw)


def test_q_and_per_user_state_applied_after_the_cache():
    store = _small_store()
    svc = ViewService(store, P)
    svc.get_view_rows("inc-3", ALICE, group="all")  # warm
    hit = svc.get_view_rows("inc-3", ALICE, group="all", q="Answered OR item 1")
    assert _stable(hit) == _stable(_uncached(store, "inc-3", ALICE, group="all",
                                             q="Answered OR item 1"))
    assert 0 < sum(len(hit[b]) for b in ("items", "review", "rejected")) < 43
    # Alice marks everything seen: her rows lose "new", Bob's keep it (one built group)
    before = svc.get_view_rows("inc-3", BOB, group="all")
    assert before["counts"]["new"] > 0
    svc.mark_seen_view("inc-3", ALICE, store.now())
    alice = svc.get_view_rows("inc-3", ALICE, group="all")
    bob = svc.get_view_rows("inc-3", BOB, group="all")
    assert alice["counts"]["new"] == 0 and all(
        r["newState"] is None for b in ("items", "review") for r in alice[b])
    assert _stable(bob) == _stable(before)
    # admins get their own entry (admin-only warnings are built with the group)
    adm = svc.get_view_rows("inc-3", ADMIN, group="all")
    assert adm["groupCounts"] == bob["groupCounts"]


def test_any_write_is_a_miss():
    store = _small_store()
    svc = ViewService(store, P)
    first = svc.get_view_rows("inc-3", ALICE, group="all", fields="*")
    row = next(r for r in first["review"] + first["items"] if "Open item" in r["title"])
    rid = row["id"]
    # an RFI change (as a sync writes it)
    stored = store.get_rfi(P, rid).data
    store.upsert_detail_rows(P, [{**stored, "title": stored["title"] + " (edited)"}])
    after = svc.get_view_rows("inc-3", ALICE, group="all", fields="*")
    got = next(r for b in ("items", "review", "rejected") for r in after[b] if r["id"] == rid)
    assert got["title"].endswith("(edited)")
    assert _stable(after) == _stable(_uncached(store, "inc-3", ALICE, group="all", fields="*"))
    # a shared decision
    bucket = next(b for b in ("items", "review") if any(r["id"] == rid for r in after[b]))
    got = next(r for r in after[bucket] if r["id"] == rid)
    svc.decide_view("inc-3", rid, "rejected", got["decisionVersion"], got["signature"], ALICE)
    decided = svc.get_view_rows("inc-3", ALICE, group="all", fields="*")
    assert rid in {r["id"] for r in decided["rejected"]}


@pytest.mark.timing
def test_closed_group_warm_within_budget_cold_not_slower():
    store = _store(_rows(), widened=True)
    svc = ViewService(store, P)

    def timed(fn):
        t = time.perf_counter()
        res = fn()
        return time.perf_counter() - t, res

    def cold_run():
        views_mod.GROUP_CACHE.clear()
        svc._ctx_cache.clear()
        return timed(lambda: svc.get_view_rows("inc-3", ALICE, group="closed", notices=True))

    def uncached_run():  # gen None: built from the store (today's path)
        return timed(lambda: ViewService(store, P)._view_rows(
            store.get_view_def(P, "inc-3"), ALICE, [], None, project=store.get_project(P),
            group="closed", notices=True))

    cold_run(), uncached_run()  # warm-up (first-use lazy setup), not measured
    colds, uncached = [], []
    for i in range(COLD_RUNS):  # interleaved, order alternating: machine noise hits both alike
        first, second = (cold_run, uncached_run) if i % 2 == 0 else (uncached_run, cold_run)
        for run in (first, second):
            dt, got = run()
            if run is cold_run:
                colds.append(dt)
                cold = got
            else:
                uncached.append(dt)
    warm = []
    for _ in range(5):
        dt, res = timed(lambda: svc.get_view_rows("inc-3", ALICE, group="closed",
                                                  notices=True))
        warm.append(dt)
    assert res["groupCounts"]["closed"] == N_TOTAL - N_WITH_NYA - N_OPEN_OTHER
    assert _stable(res) == _stable(cold)
    assert statistics.median(warm) <= CLOSED_WARM_BUDGET_S, warm
    assert statistics.median(colds) <= 1.25 * statistics.median(uncached), (colds, uncached)


def test_gc_pause_nests_and_restores():
    import gc
    pause = views_mod._GcPause()
    was = gc.isenabled()
    try:
        gc.enable()
        with pause:
            with pause:
                assert not gc.isenabled()
            assert not gc.isenabled()  # an outer build still runs
        assert gc.isenabled()
        gc.disable()  # off before: stays off
        with pause:
            pass
        assert not gc.isenabled()
    finally:
        (gc.enable if was else gc.disable)()


def test_json_response_same_bytes_as_the_encoder():
    from datetime import datetime, timezone

    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    from backend.app import json_response
    store = _small_store()
    payload = ViewService(store, P).get_view_rows(
        "inc-3", ALICE, group="all", fields="*")
    odd = {"at": datetime(2026, 1, 2, tzinfo=timezone.utc), "s": {1}, "t": (1, "x")}
    for body in (payload, odd):
        got = json_response(body, 201, {"X-A": "1"})
        want = JSONResponse(jsonable_encoder(body), status_code=201, headers={"X-A": "1"})
        assert (got.body, got.status_code, got.headers["x-a"]) == \
            (want.body, want.status_code, "1")


def test_gc_pause_bounded_under_overlapping_builds():
    """Back-to-back overlapping builds never keep cyclic garbage past max_pause: a young
    collection runs, and the collector is back on when the last build ends."""
    import gc as _gc
    from backend.views import _GcPause
    now = [0.0]
    calls = []
    pause = _GcPause(max_pause=5.0, clock=lambda: now[0], collect=lambda g: calls.append(g))
    was = _gc.isenabled()
    _gc.enable()
    try:
        pause.__enter__()                 # build A starts (t=0)
        now[0] = 3.0
        pause.__enter__()                 # build B overlaps
        assert calls == []                # within max_pause: nothing
        now[0] = 6.0
        pause.__exit__(None, None, None)  # A ends while B runs: paused 6 s > 5 s
        assert calls == [1]               # young generation only
        assert not _gc.isenabled()
        now[0] = 9.0
        pause.__enter__()                 # C overlaps B (3 s since last collect)
        assert calls == [1]
        now[0] = 12.0
        pause.__exit__(None, None, None)  # B ends: 6 s since last collect
        assert calls == [1, 1]
        pause.__exit__(None, None, None)  # C ends: last build -> collector back on
        assert _gc.isenabled()
    finally:
        _gc.enable() if was else _gc.disable()


def test_view_cache_key_without_mode_override():
    """The retired legacy mode left no override: `ViewService` takes no `conditions_mode`,
    and the group / row-memo keys hold no mode, so a row still on a retired mode shares the
    built group with a conditions row of the same data."""
    store = _small_store()
    with pytest.raises(TypeError):
        ViewService(store, P, conditions_mode="legacy")
    views_mod.GROUP_CACHE.clear()
    views_mod.ROW_MEMOS.clear()
    ViewService(store, P).get_view_rows("inc-3", ALICE, group="all")
    group_keys = list(views_mod.GROUP_CACHE._items)
    memo_keys = list(views_mod.ROW_MEMOS._items)
    assert group_keys and memo_keys
    modes = {"legacy", "shadow", "conditions"}
    for key in group_keys + memo_keys:
        assert not modes & {part for part in key if isinstance(part, str)}, key
    assert not hasattr(ViewService(store, P), "conditions_mode")


# ---------------------------------------------------------------- admin portal stats

def _gkey(pid, view="v", gen="g1"):
    return (1, pid, view, "with_nya", None, True, False, gen)


def test_group_cache_counts_hits_misses_evictions():
    cache = views_mod.GroupResultCache(2)
    assert cache.get(_gkey("a")) is None
    cache.put(_gkey("a"), None, "r1")
    assert cache.get(_gkey("a")) == "r1"
    cache.put(_gkey("a", "v2"), None, "r2")
    cache.put(_gkey("a", "v3"), None, "r3")  # evicts v
    st = cache.stats()
    assert (st["hits"], st["misses"], st["evictions"]) == (1, 1, 1)
    assert st["size"] == 2 and st["max"] == 2 and st["building"] == 0


def test_group_cache_counts_waits_and_fallbacks():
    cache = views_mod.GroupResultCache(4)
    key = _gkey("a")
    flight, mine = cache.claim(key)
    assert mine
    assert cache.claim(key) == (flight, False)
    assert cache.claim(key) == (flight, False)
    assert cache.take_fallback(key, flight) is True
    assert cache.take_fallback(key, flight) is False  # only one fallback
    st = cache.stats()
    assert st["waits"] == 2 and st["fallbacks"] == 1 and st["building"] == 1
    cache.release(key, flight)
    cache.release(key, flight)
    assert cache.stats()["building"] == 0


def test_group_cache_stats_by_project():
    cache = views_mod.GroupResultCache(8)
    for view in ("v1", "v2", "v3"):
        cache.put(_gkey("a", view), None, view)
    cache.put(_gkey("b"), None, "x")
    st = cache.stats()
    assert st["byProject"] == {"a": 3, "b": 1}
    st["byProject"]["a"] = 0  # a copy
    assert cache.stats()["byProject"]["a"] == 3


def test_row_memo_stats_context_resets():
    memos = views_mod.RowMemoCache(4)
    m1 = memos.get(("k",), ("ctx1",))
    assert memos.get(("k",), ("ctx1",)) is m1
    assert memos.stats() == {"size": 1, "max": 4, "contextResets": 0}
    memos.get(("k",), ("ctx2",))
    memos.get(("k2",), ("ctx1",))  # a new key is no reset
    assert memos.stats() == {"size": 2, "max": 4, "contextResets": 1}


def test_coverage_counts_reuses_health_cache():
    views_mod.HEALTH_CACHE.clear()
    views_mod.GENERATIONS.clear()
    store = Counting(_small_store())
    first = views_mod.coverage_counts(store, store, P, generation_ttl=0)
    assert store.calls["view_health"] == 1
    assert views_mod.coverage_counts(store, store, P, generation_ttl=0) == first
    assert store.calls["view_health"] == 1  # same generation: cached
    # the entry is the one ViewService reads for its managers' notices
    ViewService(store, P).get_view_rows("inc-3", ADMIN, group="closed", notices=True)
    assert store.calls["view_health"] == 1
    assert views_mod.HEALTH_CACHE.stats()["size"] == 1
    views_mod.HEALTH_CACHE.clear()


def test_health_cache_put_drops_older_generation_of_same_project():
    cache = views_mod._HealthCache()
    cache.get((1, "a", "genA"), lambda: {"n": 1})
    cache.get((1, "b", "genA"), lambda: {"n": 2})
    cache.get((2, "a", "genA"), lambda: {"n": 3})  # another cache store
    cache.get((1, "a", "genB"), lambda: {"n": 4})
    keys = set(cache._items)
    assert keys == {(1, "b", "genA"), (2, "a", "genA"), (1, "a", "genB")}
    assert cache.get((1, "b", "genA"), lambda: {"n": 99}) == {"n": 2}


def test_health_cache_other_projects_survive_overview_sweep():
    views_mod.HEALTH_CACHE.clear()
    views_mod.GENERATIONS.clear()
    old_max = views_mod.HEALTH_CACHE.max_items
    try:
        views_mod.HEALTH_CACHE.size_for(21)
        assert views_mod.HEALTH_CACHE.stats()["max"] == 42
        views_mod.HEALTH_CACHE.size_for(3)
        assert views_mod.HEALTH_CACHE.stats()["max"] == 16
        views_mod.HEALTH_CACHE.size_for(21)
        managed = Counting(_small_store())
        views_mod.coverage_counts(managed, managed, P, generation_ttl=0)
        for i in range(20):  # the overview reads every other project's coverage
            other = Counting(_small_store())
            views_mod.coverage_counts(other, other, f"p{i}", generation_ttl=0)
        views_mod.coverage_counts(managed, managed, P, generation_ttl=0)
        assert managed.calls["view_health"] == 1  # still a hit
    finally:
        views_mod.HEALTH_CACHE.max_items = old_max
        views_mod.HEALTH_CACHE.clear()
