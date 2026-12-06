"""Response dashboard service (`backend.dashboard`): facts cache per generation, per-RFI memo,
single flight, warnings, people gating and timing. In-memory store only."""
from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time

import pytest

from backend import dashboard as dash
from backend import views as views_mod
from backend.dashboard import (DASHBOARD_FACTS, DASHBOARD_MEMOS, WARN_EARLIER_ACCOUNT,
                               DashboardService)
from backend.errors import NotFound
from backend.store import GROUP_WITH_NYA
from backend.views import WARN_STALE, ViewService
from tests.test_views_conditions import ADMIN, ALICE, BOB, BY, P, cond, migrate, seed, svc, widen


@pytest.fixture
def store(memory_store):
    s = seed(memory_store)
    migrate(s)
    widen(s)
    return s


def _spy(store, monkeypatch, name):
    calls: list = []
    real = getattr(store, name)

    def wrapped(*a, **kw):
        calls.append(a)
        return real(*a, **kw)

    monkeypatch.setattr(store, name, wrapped)
    return calls


def _with_nya_id(store) -> str:
    for data in store.list_rfis(P):
        rfi = store.get_rfi(P, data["id"])
        if rfi.view_group == GROUP_WITH_NYA:
            return data["id"]
    raise AssertionError("no with-NYA-now RFI")


def test_summary_facts_cached_per_generation(store, monkeypatch):
    calls = _spy(store, monkeypatch, "rfi_received")
    d = DashboardService(svc(store))
    a = d.summary(None, ALICE)
    b = d.summary(None, ALICE)
    assert a is not b and a["window"] == b["window"] and a["now"] == b["now"]
    assert len(calls) == 1


def test_summary_rebuilt_after_a_write_reads_only_changed(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    before = d.summary(None, ALICE)
    # a title edit that moves no group (a group-1 edit may re-derive the scope: no memo)
    data = store.list_rfis(P)[0]
    store.upsert_detail_rows(P, [dict(data, title=data["title"] + " (edited)")])
    views_mod.GENERATIONS.clear()
    caplog.clear()
    after = d.summary(None, ALICE)
    n = len(before["rfis"]) if "rfis" in before else None
    assert re.search(r"\(incremental: 1 evaluated, \d+ reused\)", caplog.text), caplog.text
    assert after["now"]["withNyaNow"] == before["now"]["withNyaNow"] and n is None


def test_view_scope_equals_items_plus_review(store):
    res = svc(store).get_view_rows("inc-3", ALICE, group="all")
    want = {r["customIdentifier"] for b in ("items", "review") for r in res[b]}
    got = DashboardService(svc(store)).summary("inc-3", ALICE, detail=True)["rfis"]
    assert want and {r["number"] for r in got} == want


def test_decision_change_moves_rfi_out_of_view_scope(store):
    d = DashboardService(svc(store))
    first = {r["number"] for r in d.summary("inc-3", ALICE, detail=True)["rfis"]}
    res = svc(store).get_view_rows("inc-3", ALICE, group="all")
    row = (res["items"] + res["review"])[0]
    svc(store).decide("INC 3", row["id"], "rejected", None, row["signature"], ALICE)
    views_mod.GENERATIONS.clear()
    after = {r["number"] for r in d.summary("inc-3", ALICE, detail=True)["rfis"]}
    assert after == first - {row["customIdentifier"]}


def test_dashboard_open_with_nya_equals_with_nya_now_group_count(store):
    s = DashboardService(svc(store)).summary(None, ALICE)
    count = svc(store).get_view_rows("inc-1", ALICE)["groupCounts"]["with_nya"]
    assert s["now"]["withNyaNow"] == count == s["now"]["projectWithNyaNow"]


def test_view_scope_reports_project_with_nya_now(store):
    s = DashboardService(svc(store)).summary("inc-3", ALICE)
    count = svc(store).get_view_rows("inc-3", ALICE)["groupCounts"]["with_nya"]
    assert s["now"]["withNyaNow"] <= s["now"]["projectWithNyaNow"] == count
    assert s["scope"] == {"view": "inc-3", "name": store.get_view(P, "inc-3")["name"]} \
        if hasattr(store, "get_view") else s["scope"]["view"] == "inc-3"


def test_private_view_cache_hit_still_404_for_other_user(store):
    view = store.create_view(P, "rfi", {"name": "Bob's", "visibility": "private",
                                        "owner_key": "bob@nya.com",
                                        "filter": cond({"all": []})}, BY)
    DashboardService(svc(store)).summary(view["id"], BOB)
    with pytest.raises(NotFound):
        DashboardService(svc(store)).summary(view["id"], ALICE)


def test_staff_has_no_people_numbers(store):
    out = DashboardService(svc(store)).summary(None, ALICE)
    assert "byInitials" not in out and "byEngineer" not in out


def test_engineer_breakdown_without_person_column(store):
    out = DashboardService(svc(store)).summary(None, ALICE, can_see_people=True)
    assert out["byEngineer"] == {"column": None, "reason": "no_person_column"}
    assert "byInitials" in out


def test_admin_key_separate_from_staff(store):
    DashboardService(svc(store)).summary(None, ADMIN)
    DashboardService(svc(store)).summary(None, ALICE)
    assert {k[-1] for k in DASHBOARD_FACTS._items} == {True, False}


def test_detail_request_leaves_cache_size_unchanged(store):
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    n = len(DASHBOARD_FACTS._items)
    d.summary(None, ALICE, detail=True)
    d.summary(None, ALICE, weeks=104)
    assert len(DASHBOARD_FACTS._items) == n == 1


def test_dashboard_never_touches_table_caches(store):
    DashboardService(svc(store)).summary("inc-3", ALICE)
    assert len(views_mod.GROUP_CACHE._items) == 0 and len(views_mod.ROW_MEMOS._items) == 0
    assert len(DASHBOARD_MEMOS._items) == 1


def test_summary_invalid_weeks(store):
    with pytest.raises(ValueError, match="invalid_weeks"):
        DashboardService(svc(store)).summary(None, ALICE, weeks=7)


def test_summary_logs_timing(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    d.summary(None, ALICE)
    assert re.search(r"dashboard \S+ view -: \d+ facts, [\d.]+ ms \(full: \d+ evaluated",
                     caplog.text)
    assert re.search(r"view -: \d+ facts, [\d.]+ ms \(hit\)", caplog.text)


def test_build_counts_as_foreground(store, monkeypatch):
    seen = []
    real = store.rfi_received

    def spy(*a, **kw):
        seen.append(views_mod.FOREGROUND_BUILDS.active)
        return real(*a, **kw)

    monkeypatch.setattr(store, "rfi_received", spy)
    DashboardService(svc(store)).summary(None, ALICE)
    assert seen == [1] and views_mod.FOREGROUND_BUILDS.active == 0


def test_two_concurrent_cold_summaries_build_once(store, monkeypatch):
    gate = threading.Event()
    calls = []
    real = store.rfi_received

    def slow(*a, **kw):
        calls.append(1)
        gate.wait(5)
        return real(*a, **kw)

    monkeypatch.setattr(store, "rfi_received", slow)
    d = DashboardService(svc(store))
    out: list = []
    ts = [threading.Thread(target=lambda: out.append(d.summary(None, ALICE)))
          for _ in range(2)]
    for t in ts:
        t.start()
    time.sleep(0.3)
    gate.set()
    for t in ts:
        t.join(10)
    assert len(calls) == 1 and len(out) == 2 and out[0]["now"] == out[1]["now"]


def test_dashboard_stale_sync_warns_like_table(store):
    out = DashboardService(svc(store)).summary(None, ALICE)
    table = svc(store).get_view_rows("inc-1", ALICE)
    assert (WARN_STALE in out["warnings"]) == (WARN_STALE in table["warnings"])
    assert out["dataAsOf"] == store.sync_health(P).get("lastIncrementalSuccessAt")


def test_generation_read_once_per_summary(store, monkeypatch):
    views_mod.GENERATIONS.clear()
    gens = _spy(store, monkeypatch, "view_generation")
    DashboardService(svc(store)).summary("inc-3", ALICE)
    assert len(gens) == 1


def test_mode_switch_reevaluates_facts(store, caplog):
    caplog.set_level(logging.INFO, logger="backend.dashboard")
    d = DashboardService(svc(store))
    d.summary(None, ALICE)
    store.now.advance(minutes=1)
    store.add_audit(P, BY, "conditions_mode_set", {"before": "legacy", "after": "conditions"})
    store.set_conditions_mode(P, "conditions", BY)
    views_mod.GENERATIONS.clear()
    caplog.clear()
    d.summary(None, ALICE)
    m = re.search(r"\(full: (\d+) evaluated, 0 reused\)", caplog.text)
    assert m and int(m.group(1)) > 0


def test_earlier_account_warns_and_nulls_response_numbers(store, monkeypatch):
    d = DashboardService(svc(store))
    assert WARN_EARLIER_ACCOUNT not in d.summary(None, ALICE)["warnings"]
    real_build = dash.build_fact

    def earlier_build(data, **kw):
        return dataclasses.replace(real_build(data, **kw), earlier_account_response=True)

    monkeypatch.setattr(dash, "build_fact", earlier_build)
    DASHBOARD_FACTS.clear()
    DASHBOARD_MEMOS.clear()
    out = d.summary(None, ALICE)
    assert WARN_EARLIER_ACCOUNT in out["warnings"]
    assert out["window"]["answeredRate"] is None


def test_project_runtime_positional_without_dashboard():
    from backend.projects import ProjectRuntime

    rt = ProjectRuntime({"id": P}, None, None, None)
    assert rt.dashboard is None


@pytest.mark.timing
def test_dashboard_6500_real_rows_within_budget():
    """The dashboard's own share (rule 8, 6.5k real-size rows): the row snapshot and request
    context are the table's (`dashboard_members`), warmed first as any table request does;
    then cold facts <= 1.5 s, a facts hit <= 50 ms, 10 changed rows on a warm memo <= 100 ms."""
    from tests.test_views_groups_perf import _rows, _store

    store = _store(_rows(), widened=True)
    v = ViewService(store, P)
    d = DashboardService(v)

    def warm_shared():
        views_mod.GENERATIONS.clear()
        v.dashboard_members(None, ALICE, v._generation())

    warm_shared()
    t = time.perf_counter()
    d.summary(None, ALICE)
    cold = time.perf_counter() - t
    warm = min(_timed(lambda: d.summary(None, ALICE)) for _ in range(5))
    rows = [r for r in store.list_rfis(P) if r["status"] == "closed"][:10]
    store.upsert_detail_rows(P, [dict(r, title=r["title"] + " x") for r in rows])
    warm_shared()
    changed = _timed(lambda: d.summary(None, ALICE))
    assert cold <= 1.5 and warm <= 0.05 and changed <= 0.1, (cold, warm, changed)


def _timed(fn) -> float:
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t
