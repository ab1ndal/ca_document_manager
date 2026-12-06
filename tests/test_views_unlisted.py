"""RFIs in no shared view (`ViewService.unlisted_rfis`, managers' coverage notice): one
computation per generation and Pacific date at a time, only changed RFIs evaluated again,
the list capped with an exact count, warmed by the pre-warm, and its timing on real-size
rows (rule 8)."""
from __future__ import annotations

import threading
import time

import pytest

from backend import views as views_mod
from backend.store import ViewDecision
from backend.views import ViewService, _HealthCache
from tests import fixtures as fx
from tests.test_views_conditions import ALICE, P
from tests.test_views_groups_perf import _rows, _store


@pytest.fixture
def store():
    s = _store(_rows(130, 15, 15), widened=True)  # INC 3 view only: the closed INC 1-6 rows
    return s


def _service(store):
    return ViewService(store, P)


def _count_selects(monkeypatch) -> list[int]:
    calls = [0]
    real = ViewService._listed

    def spy(self, *a, **kw):
        calls[0] += 1
        return real(self, *a, **kw)

    monkeypatch.setattr(ViewService, "_listed", spy)
    return calls


def test_list_is_capped_and_the_count_exact(store, monkeypatch):
    full = _service(store).unlisted_rfis()
    assert full["count"] == len(full["rfis"]) > 5
    numbers = [r["number"] for r in full["rfis"]]
    assert numbers == sorted(numbers)
    views_mod.UNLISTED_CACHE.clear()
    monkeypatch.setattr(views_mod, "UNLISTED_LIST_MAX", 5)
    capped = _service(store).unlisted_rfis()
    assert capped["count"] == full["count"]
    assert capped["rfis"] == full["rfis"][:5]


def test_membership_is_the_views_own_placement(store):
    """`_listed` (membership only) agrees with `_select` (the view's placement) for every
    RFI and shared view, decided or not, fresh or stale."""
    rows = store.list_rfis(P)
    store.replace_view_decisions(P, "inc-3", [
        ViewDecision(rows[0]["id"], "inc-3", "rejected", "stale", 1, store.now(), "o|pm"),
        ViewDecision(rows[-1]["id"], "inc-3", "accepted", "stale", 1, store.now(), "o|pm")])
    svc = _service(store)
    gen = svc._generation()
    project = store.get_project(P)
    _, cctx = svc._cached_ctx(gen, "conditions", lambda: svc._conditions_ctx(project=project))
    plan = svc._plan(store.get_view_def(P, "inc-3"), cctx, [])
    decisions = store.get_view_decisions(P, "inc-3")
    got, _, _, _ = svc._group_rows(cctx, None, "all", project, gen)
    assert got
    for rfi in got:
        assert svc._listed(rfi, plan, decisions, []) == (
            svc._select(rfi, plan, decisions, [], []) is not None), rfi.data["title"]


def test_one_computation_per_key_at_a_time():
    cache = _HealthCache()
    started = threading.Event()
    release = threading.Event()

    def load():
        started.set()
        release.wait(5)
        return {"count": 1}

    got = []
    threads = [threading.Thread(target=lambda: got.append(cache.get(("s", "p", 1), load)))
               for _ in range(4)]
    for t in threads:
        t.start()
    assert started.wait(5)
    time.sleep(0.05)  # the others are waiting for the first load
    release.set()
    for t in threads:
        t.join(5)
    assert cache.loads == 1 and got == [{"count": 1}] * 4


def test_a_changed_row_or_decision_reevaluates_only_that_rfi(store, monkeypatch):
    svc = _service(store)
    first = svc.unlisted_rfis()
    calls = _count_selects(monkeypatch)
    rid = first["rfis"][0]["id"]
    row = next(r for r in store.list_rfis(P) if r["id"] == rid)
    store.upsert_detail_rows(P, [dict(row, title=row["title"] + " (edited)")])
    views_mod.GENERATIONS.clear()
    svc.unlisted_rfis()
    assert calls[0] <= 1  # at most the changed RFI (the rest from the memo)
    calls[0] = 0
    store.replace_view_decisions(P, "inc-3", [ViewDecision(
        first["rfis"][1]["id"], "inc-3", "rejected", "sig", 1, store.now(),
        "oid|pm@nya.com")])
    views_mod.GENERATIONS.clear()
    svc.unlisted_rfis()
    assert calls[0] == 1  # the decided RFI through the one shared view


def test_a_new_pacific_day_computes_again(store, monkeypatch):
    clock = store.now  # the store's FakeClock
    svc = ViewService(store, P, now=clock)
    svc.unlisted_rfis()
    loads = views_mod.UNLISTED_CACHE.loads
    svc.unlisted_rfis()
    assert views_mod.UNLISTED_CACHE.loads == loads  # same generation and day: cached
    clock.advance(days=1)
    svc.unlisted_rfis()
    assert views_mod.UNLISTED_CACHE.loads == loads + 1


def test_rows_payload_carries_a_view_stamp_for_managers(store):
    svc = _service(store)
    out = svc.get_view_rows("inc-3", ALICE, group="all", notices=True)
    assert isinstance(out["viewStamp"], str) and len(out["viewStamp"]) == 16
    assert "viewStamp" not in svc.get_view_rows("inc-3", ALICE, group="all")
    row = next(r for r in store.list_rfis(P) if r["status"] == "closed")
    store.upsert_detail_rows(P, [dict(row, title=row["title"] + " (edited)")])
    views_mod.GENERATIONS.clear()
    moved = svc.get_view_rows("inc-3", ALICE, group="all", notices=True)
    assert moved["viewStamp"] != out["viewStamp"]


def test_prewarm_of_the_entry_point_warms_the_unlisted_rfis(store, monkeypatch):
    svc = _service(store)
    assert svc.prewarm_group("inc-3", None, None, "with_nya", health=True)
    computed = []
    monkeypatch.setattr(ViewService, "_unlisted", lambda self, gen: computed.append(gen))
    assert svc.unlisted_rfis()["count"] > 0
    assert computed == []


@pytest.mark.timing
def test_unlisted_on_6500_real_size_rows_within_budget():
    """Rule 8: 6.5k real-size rows, the six increment views: the first computation (the
    pre-warm's, row snapshot and context warmed as a table request leaves them; measured
    ~1.5 s, 2.7-2.9 s before the membership-only check) <= 2.5 s, a
    cache hit <= 20 ms, a decision on a warm memo after the table's rebuild <= 250 ms
    (measured ~75 ms, 2.7 s before the memo)."""
    mk = fx.make_real_size_rfi
    rows = [mk(title=f"INC 3 - Open item {i}") for i in range(150)]
    rows += [mk(title=f"INC 3 - Answered item {i}", status="answered") for i in range(150)]
    rows += [mk(title=f"INC {1 + i % 7} - Closed item {i}", status="closed")
             for i in range(6200)]
    store = _store(rows, widened=True)
    for n in (1, 2, 4, 5, 6):
        store.create_view(P, "rfi", fx.legacy_view(n), "test@nya.com")
    svc = _service(store)
    svc.get_view_rows("inc-3", ALICE, group="all", notices=True)  # snapshot + context
    t = time.perf_counter()
    first = svc.unlisted_rfis()
    cold = time.perf_counter() - t
    assert first["count"] >= 0  # (real-size rows carry the Increment field: all listed)
    t = time.perf_counter()
    svc.unlisted_rfis()
    hit = time.perf_counter() - t
    rid = rows[200]["id"]
    store.replace_view_decisions(P, "inc-3", [ViewDecision(
        rid, "inc-3", "rejected", "sig", 1, store.now(), "oid|pm@nya.com")])
    views_mod.GENERATIONS.clear()
    svc.get_view_rows("inc-3", ALICE, group="all", notices=True)  # the table first, as the UI
    t = time.perf_counter()
    svc.unlisted_rfis()
    decided = time.perf_counter() - t
    print(f"unlisted cold {cold * 1000:.0f} ms, hit {hit * 1000:.1f} ms, "
          f"after a decision {decided * 1000:.0f} ms")
    assert cold <= 2.5 and hit <= 0.02 and decided <= 0.25, (cold, hit, decided)


def test_registry_sizes_every_coverage_cache():
    views_mod.size_coverage_caches(40)
    try:
        assert views_mod.HEALTH_CACHE.max_items == 80
        assert views_mod.UNLISTED_CACHE.max_items == 80
        assert views_mod.UNLISTED_MEMOS.max_items == 80
    finally:
        views_mod.size_coverage_caches(0)


