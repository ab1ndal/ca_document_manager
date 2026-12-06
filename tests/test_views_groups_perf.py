"""Closed RFIs in the views (R5 budget): the default group read stays within 20 % of today's
narrow-scope view on 6.5k rows, and only the requested group's rows are classified / built."""
from __future__ import annotations

import gc
import time

import pytest

from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from backend.store import GROUP_WITH_NYA
from backend.views import WARN_GROUPS_UPDATING, WARN_SCOPE_UPDATING, ViewService
from tests import fixtures as fx
from tests.fakes import FakeClock, InMemoryStore
from tests.test_views_conditions import ALICE, BY, P

N_TOTAL, N_WITH_NYA, N_OPEN_OTHER = 6500, 150, 150
# the behaviour (not timing) tests: same shape, small (the real-size data is only for the
# `timing` test, rule 8; building it costs ~10 s per test)
S_TOTAL, S_WITH_NYA, S_OPEN_OTHER = 130, 15, 15
RUNS = 40
LOG_ENTRIES = 25  # per RFI: the coverage counter must not scan the stored logs


def _rows(total: int = N_TOTAL, with_nya: int = N_WITH_NYA,
          open_other: int = N_OPEN_OTHER) -> list[dict]:
    mk = fx.make_rfi
    rows = [mk(title=f"INC 3 - Open item {i}") for i in range(with_nya)]
    rows += [mk(title=f"INC 3 - Answered item {i}", status="answered")
             for i in range(open_other)]
    rows += [mk(title=f"INC {1 + i % 6} - Closed item {i}", status="closed")
             for i in range(total - with_nya - open_other)]
    return rows


def _store(rows: list[dict], *, widened: bool) -> InMemoryStore:
    """The project after the rule switch (`widened`: default received rule, no extra scope
    condition) or with today's rules (open + assigned to NYA in scope, assignee rule)."""
    store = InMemoryStore(now=FakeClock())
    store.create_project(P, "Proj", "acc", BY)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, rows)
    store.put_settings_doc(P, "tag_sets:rfi", [fx.LEGACY_TAG_SET], 0, BY)
    v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cp.NYA_SCOPE if widened else fx.legacy_scope()},
                           v, BY)
    store.put_settings_doc(P, "received:rfi",
                           DEFAULT_RECEIVED if widened else fx.legacy_received(), 0, BY)
    store.create_view(P, "rfi", fx.legacy_view(3), BY)
    entries = [{"model": "rfi", "action": "update", "published": f"2026-01-01T00:{i:02d}:00Z",
                "user": {"id": fx.OTHER_USER_ID}, "rfi": {"status": "open", "title": "x" * 80}}
               for i in range(LOG_ENTRIES)]
    store.set_activity_log(P, {r["id"]: ("s1", None, entries) for r in rows})
    cp.apply_rules(store, P, rederive_limit=None)
    return store


def _p95(samples: list[float]) -> float:
    s = sorted(samples)
    return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]


@pytest.fixture
def stores():
    # function scope: built after the autouse catalog-source setting, so the stored scope and
    # involvement hashes are the ones the requests compute (no stale path)
    rows = _rows()
    return _store(rows, widened=True), _store(rows, widened=False)


@pytest.fixture
def grouped_store():
    """The project after the rule switch, small (behaviour tests)."""
    return _store(_rows(S_TOTAL, S_WITH_NYA, S_OPEN_OTHER), widened=True)


@pytest.mark.parametrize("manager", [False, True], ids=["staff", "manager"])
@pytest.mark.timing
def test_with_nya_p95_within_budget_of_todays_view(stores, manager):
    """Staff and managers (PM / Admin: `notices`, the coverage counters on every request)."""
    grouped_store, today_store = stores
    grouped = ViewService(grouped_store, P)
    # today's path: the saved view over the stored scope rows (`_scope`, no groups), exactly
    # as before groups existed (served then by the retired non-conditions modes)
    today = _Ungrouped(ViewService(today_store, P))
    a = grouped.get_view_rows("inc-3", ALICE, notices=manager)
    b = today.get_view_rows("inc-3", ALICE)
    assert a["groupCounts"]["with_nya"] == N_WITH_NYA and "groupCounts" not in b
    assert ("notices" in a) is manager
    for res in (a, b):  # both stored lists current: no in-process fallback
        assert not {WARN_GROUPS_UPDATING, WARN_SCOPE_UPDATING} & set(res["warnings"])
    assert {r["id"] for r in a["items"]} == {r["id"] for r in b["items"]}
    for _ in range(3):  # warm-up (catalog / live rows caches)
        grouped.get_view_rows("inc-3", ALICE, notices=manager)
        today.get_view_rows("inc-3", ALICE)
    ta, tb = [], []
    gc.collect()
    gc.disable()  # a full collection over the stored logs is noise, not request cost
    try:
        _time(grouped, today, manager, ta, tb)
    finally:
        gc.enable()
    print(f"p95 {'manager' if manager else 'staff'}: grouped {_p95(ta) * 1000:.1f} ms, "
          f"narrow baseline {_p95(tb) * 1000:.1f} ms (budget 1.2x)")
    assert _p95(ta) <= 1.2 * _p95(tb), (_p95(ta), _p95(tb))


class _Ungrouped:
    """The narrow baseline: `get_view_rows` without a group (the stored scope rows, never
    cached), as the retired non-conditions modes served it."""

    def __init__(self, svc: ViewService):
        self.svc = svc

    def get_view_rows(self, view_id, user):
        svc = self.svc
        t0 = time.perf_counter()
        gen = svc._generation()
        project = svc.store.get_project(P) or {}
        view = svc._own_view(view_id, user)
        return svc._view_rows(view, user, [], None, t0=t0, project=project, group=None,
                              gen=gen)


def _time(grouped, today, manager, ta, tb):
    for _ in range(RUNS):  # interleaved, so machine noise hits both alike
        t = time.perf_counter()
        grouped.get_view_rows("inc-3", ALICE, notices=manager)
        ta.append(time.perf_counter() - t)
        t = time.perf_counter()
        today.get_view_rows("inc-3", ALICE)
        tb.append(time.perf_counter() - t)


def test_with_nya_classifies_only_group_1_rows(grouped_store, monkeypatch):
    group1 = {r.data["id"] for r in grouped_store.view_rows(P, GROUP_WITH_NYA)}
    assert len(group1) == S_WITH_NYA
    placed, built = [], []
    real_place, real_row = ViewService._place, ViewService._row

    def place(self, rfi, *a, **kw):
        placed.append(rfi.data["id"])
        return real_place(self, rfi, *a, **kw)

    def row(self, rfi, *a, **kw):
        built.append(rfi.data["id"])
        return real_row(self, rfi, *a, **kw)
    monkeypatch.setattr(ViewService, "_place", place)
    monkeypatch.setattr(ViewService, "_row", row)
    res = ViewService(grouped_store, P).get_view_rows(
        "inc-3", ALICE)
    assert placed and set(placed) <= group1 and set(built) <= group1
    assert len(placed) == S_WITH_NYA and res["groupCounts"]["closed"] == (
        S_TOTAL - S_WITH_NYA - S_OPEN_OTHER)


def test_closed_group_for_a_manager_reads_counters_once(grouped_store, monkeypatch):
    """Group 3 with notices: one coverage read per request, all its rows, counts consistent."""
    calls = []
    real = grouped_store.view_health
    monkeypatch.setattr(grouped_store, "view_health",
                        lambda pid: calls.append(pid) or real(pid))
    res = ViewService(grouped_store, P).get_view_rows(
        "inc-3", ALICE, group="closed", notices=True)
    assert calls == [P]
    assert res["group"] == "closed" and res["coverage"] is None  # every log stored, current
    assert res["notices"]["ungrouped"] == 0
    assert res["groupCounts"]["closed"] == S_TOTAL - S_WITH_NYA - S_OPEN_OTHER
