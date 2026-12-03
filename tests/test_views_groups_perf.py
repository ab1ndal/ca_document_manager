"""Closed RFIs in the views (R5 budget): the default group read stays within 20 % of today's
narrow-scope view on 6.5k rows, and only the requested group's rows are classified / built."""
from __future__ import annotations

import time

import pytest

from backend import conditions_legacy as L
from backend.conditions import project as cp
from backend.conditions.history import DEFAULT_RECEIVED
from backend.store import GROUP_WITH_NYA
from backend.views import WARN_GROUPS_UPDATING, WARN_SCOPE_UPDATING, ViewService
from tests import fixtures as fx
from tests.fakes import FakeClock, InMemoryStore
from tests.test_views_conditions import ALICE, BY, P

N_TOTAL, N_WITH_NYA, N_OPEN_OTHER = 6500, 150, 150
RUNS = 20


def _rows() -> list[dict]:
    mk = fx.make_rfi
    rows = [mk(title=f"INC 3 - Open item {i}") for i in range(N_WITH_NYA)]
    rows += [mk(title=f"INC 3 - Answered item {i}", status="answered")
             for i in range(N_OPEN_OTHER)]
    rows += [mk(title=f"INC {1 + i % 6} - Closed item {i}", status="closed")
             for i in range(N_TOTAL - N_WITH_NYA - N_OPEN_OTHER)]
    return rows


def _store(rows: list[dict], *, widened: bool) -> InMemoryStore:
    """The project after the rule switch (`widened`: default received rule, no extra scope
    condition) or with today's rules (open + assigned to NYA in scope, assignee rule)."""
    store = InMemoryStore(now=FakeClock())
    store.create_project(P, "Proj", "acc", BY)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_config(P, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(P, rows)
    store.put_settings_doc(P, "tag_sets:rfi", [L.LEGACY_TAG_SET], 0, BY)
    v = store.get_settings_doc(P, "scope")["version"]
    store.put_settings_doc(P, "scope", {"rfi": cp.NYA_SCOPE if widened else L.legacy_scope()},
                           v, BY)
    store.put_settings_doc(P, "received:rfi",
                           DEFAULT_RECEIVED if widened else L.legacy_received(), 0, BY)
    store.create_view(P, "rfi", L.legacy_view(3, None), BY)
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


def test_with_nya_p95_within_budget_of_todays_view(stores):
    grouped_store, today_store = stores
    grouped = ViewService(grouped_store, P, conditions_mode="conditions")
    # today's path: a non-conditions mode serves the saved view over the stored scope rows
    # (`_scope`), exactly as before groups existed
    today = ViewService(today_store, P, conditions_mode="shadow")
    a = grouped.get_view_rows("inc-3", ALICE)
    b = today.get_view_rows("inc-3", ALICE)
    assert a["groupCounts"]["with_nya"] == N_WITH_NYA and "groupCounts" not in b
    for res in (a, b):  # both stored lists current: no in-process fallback
        assert not {WARN_GROUPS_UPDATING, WARN_SCOPE_UPDATING} & set(res["warnings"])
    assert {r["id"] for r in a["items"]} == {r["id"] for r in b["items"]}
    for _ in range(3):  # warm-up (catalog / live rows caches)
        grouped.get_view_rows("inc-3", ALICE)
        today.get_view_rows("inc-3", ALICE)
    ta, tb = [], []
    for _ in range(RUNS):  # interleaved, so machine noise hits both alike
        t = time.perf_counter()
        grouped.get_view_rows("inc-3", ALICE)
        ta.append(time.perf_counter() - t)
        t = time.perf_counter()
        today.get_view_rows("inc-3", ALICE)
        tb.append(time.perf_counter() - t)
    assert _p95(ta) <= 1.2 * _p95(tb), (_p95(ta), _p95(tb))


def test_with_nya_classifies_only_group_1_rows(stores, monkeypatch):
    grouped_store, _ = stores
    group1 = {r.data["id"] for r in grouped_store.view_rows(P, GROUP_WITH_NYA)}
    assert len(group1) == N_WITH_NYA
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
    res = ViewService(grouped_store, P, conditions_mode="conditions").get_view_rows(
        "inc-3", ALICE)
    assert placed and set(placed) <= group1 and set(built) <= group1
    assert len(placed) == N_WITH_NYA and res["groupCounts"]["closed"] == (
        N_TOTAL - N_WITH_NYA - N_OPEN_OTHER)
