"""Memory side of the 2026-12-08 alerts: cache caps, `memtrim.trim`, the snapshot's cache counts."""
from __future__ import annotations

import sys

import pytest

from backend import business_days, dashboard_metrics, memtrim, obs, submittal_rows, sync, views
from backend.conditions import tags


@pytest.fixture(autouse=True)
def _fresh_trim():
    memtrim.reset()
    yield
    memtrim.reset()


def test_cache_caps():
    kinds = views._KINDS
    assert views.LIVE_ROWS_MAX_PROJECTS == 1 and views.LIVE_ROWS.max_projects == 1
    assert views.ROW_SNAPSHOTS_MAX == 1 * kinds
    assert views.GROUP_CACHE_MAX == 6 * kinds
    assert views.ROW_MEMO_MAX == 3 * kinds
    assert sync.SAME_SHAPE_MAX == 5000
    for fn in (business_days.business_days, business_days.add_business_days,
               dashboard_metrics._pt_day_of, submittal_rows.nya_review_due,
               tags._normalize_text, tags._find_cached):
        assert 4096 <= fn.cache_info().maxsize <= 8192, fn


def test_trim_throttled_process_wide():
    clock = [1000.0]
    now = lambda: clock[0]  # noqa: E731
    assert memtrim.trim("a", monotonic=now) is True
    clock[0] += 59.0
    assert memtrim.trim("b", monotonic=now) is False
    clock[0] += 1.5
    assert memtrim.trim("c", monotonic=now) is True


def test_trim_no_libc_off_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(memtrim, "_loaded", False)
    monkeypatch.setattr(memtrim, "_malloc_trim", None)

    def boom(*_a, **_k):
        raise AssertionError("libc loaded off Linux")

    monkeypatch.setattr(memtrim.ctypes, "CDLL", boom)
    assert memtrim.trim("sync") is True
    assert memtrim._malloc_trim is None


def test_trim_calls_malloc_trim_on_linux(monkeypatch):
    calls = []

    class Libc:
        def malloc_trim(self, pad):
            calls.append(pad)
            return 1

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(memtrim, "_loaded", False)
    monkeypatch.setattr(memtrim, "_malloc_trim", None)
    monkeypatch.setattr(memtrim.ctypes, "CDLL", lambda name: Libc())
    assert memtrim.trim("sync") is True
    assert calls == [0]


def test_trim_never_raises(monkeypatch):
    def bad():
        raise RuntimeError("x")

    monkeypatch.setattr(memtrim, "_loaded", True)
    monkeypatch.setattr(memtrim, "_malloc_trim", lambda pad: bad())
    assert memtrim.trim("sync") is False


def test_trim_missing_libc_is_gc_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(memtrim, "_loaded", False)
    monkeypatch.setattr(memtrim, "_malloc_trim", None)

    def missing(name):
        raise OSError("no glibc")

    monkeypatch.setattr(memtrim.ctypes, "CDLL", missing)
    assert memtrim.trim("sync") is True


def test_snapshot_line_has_cache_sizes():
    caches = obs.snapshot_line()["caches"]
    for key in ("views.LIVE_ROWS", "views.GROUP_CACHE", "views.ROW_MEMOS",
                "views.ROW_SNAPSHOTS", "dashboard.DASHBOARD_MEMOS", "sync._SAME_SHAPE",
                "tags._find_cached", "business_days.business_days"):
        assert isinstance(caches[key], int) and caches[key] >= 0, key


def test_snapshot_cache_sizes_fail_safe(monkeypatch):
    class Broken:
        @property
        def _items(self):
            raise RuntimeError("x")

    monkeypatch.setattr(views, "GROUP_CACHE", Broken())
    caches = obs.snapshot_line()["caches"]
    assert "views.GROUP_CACHE" not in caches and "views.ROW_MEMOS" in caches

    monkeypatch.setattr(obs, "cache_sizes", lambda: 1 / 0)
    line = obs.snapshot_line()
    assert line["caches"] == {} and "routes" in line
