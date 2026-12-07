"""`ViewService.group_items` (people-directory Task 9b): the listed RFIs of a view's group as
the table shows them, from the same cached group build. In-memory store only."""
from __future__ import annotations

import pytest

from backend import views as views_mod
from backend.conditions.presets import column_keys
from backend.views import GROUP_CACHE
from tests.test_views_conditions import ALICE, P, migrate, seed, svc, widen


@pytest.fixture
def store(memory_store):
    s = seed(memory_store)
    migrate(s)
    widen(s)
    return s


def _fields(store, view_id="inc-3") -> str:
    return ",".join(column_keys(store.get_view_def(P, view_id).get("columns")))


def _rows(s, store, view_id="inc-3"):
    return s.get_view_rows(view_id, ALICE, fields=_fields(store, view_id))


def _listed(res) -> list[str]:
    return [r["id"] for b in ("items", "review") for r in res[b]]


def _reject_one(s, store, view_id="inc-3") -> str:
    res = _rows(s, store, view_id)
    r = res["review"][0]
    s.decide_view(view_id, r["id"], "rejected", None, r["signature"], ALICE)
    views_mod.GENERATIONS.clear()
    return r["id"]


def test_group_items_hit_after_rows_request(store):
    s = svc(store)
    rejected = _reject_one(s, store)
    res = _rows(s, store)
    assert rejected in {r["id"] for r in res["rejected"]}
    got = s.group_items(store.get_view_def(P, "inc-3"), ALICE)
    assert got.built == "hit"
    ids = [i.rfi.data["id"] for i in got.items]
    assert sorted(ids) == sorted(_listed(res)) and rejected not in ids


def test_group_items_builds_when_cold(store):
    got = svc(store).group_items(store.get_view_def(P, "inc-3"), ALICE)
    assert got.built in ("full", "incremental") and got.items


def test_group_items_returns_snapshot_rfi_with_responses(store):
    s = svc(store)
    assert "responses" not in _fields(store)
    rid = _listed(_rows(s, store))[0]
    data = store.get_rfi(P, rid).data
    store.upsert_detail_rows(P, [dict(data, responses=[
        {"createdBy": "OTHERUSER0001", "createdAt": "2026-11-02T00:00:00Z", "text": "r"}])])
    views_mod.GENERATIONS.clear()
    res = _rows(s, store)
    assert all("responses" not in r for r in res["items"])
    got = s.group_items(store.get_view_def(P, "inc-3"), ALICE)
    item = next(i for i in got.items if i.rfi.data["id"] == rid)
    assert item.rfi.data["responses"][0]["text"] == "r"


def test_group_items_received_matches_column(store):
    s = svc(store)
    res = _rows(s, store)
    shown = {r["id"]: r["receivedByNyaAt"] for b in ("items", "review") for r in res[b]}
    got = s.group_items(store.get_view_def(P, "inc-3"), ALICE)
    assert got.items
    for i in got.items:
        at = i.received_at.isoformat() if i.received_at else None
        assert at == shown[i.rfi.data["id"]]


def test_group_items_cache_key_unchanged(store):
    s = svc(store)
    _rows(s, store)
    keys = set(GROUP_CACHE._items)
    s.group_items(store.get_view_def(P, "inc-3"), ALICE)
    assert set(GROUP_CACHE._items) == keys  # the same entry, no second key


def test_group_items_preparing_while_another_build_runs(store, monkeypatch):
    monkeypatch.setattr(views_mod, "GROUP_BUILD_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(GROUP_CACHE, "building", lambda key: True)
    assert svc(store).group_items(store.get_view_def(P, "inc-3"), ALICE) is None
