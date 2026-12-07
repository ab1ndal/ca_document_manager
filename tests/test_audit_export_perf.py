"""Admin activity log CSV export at its limits (Postgres only, wall-clock: `-m timing`, no
`-n`). 20,000 rows of ~2.5 kB hard-to-compress detail (just under the 50 MB byte budget) export
in under 60 s with peak Python allocation growth under 60 MB (stdlib `tracemalloc`) and no store
call over 1 s; 20,000 rows of 10 kB are refused on the byte budget (409) without reading any
row; the budget measures decoded text, not the TOAST-compressed size (a `repeat()` control)."""
from __future__ import annotations

import time
import tracemalloc

import pytest

from backend import app_admin
from backend.store import AuditQuery
from tests.test_app import ADMIN_AUTH, make

pytestmark = [pytest.mark.db, pytest.mark.timing]

ROWS = 20_000

# `md5` text is close to incompressible; `n` md5s per row (32 chars each)
_FILL = """
INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)
SELECT at, 'person@firm.com', %(pid)s, %(action)s, d, octet_length(d::text) FROM (
SELECT %(base)s - g * interval '1 second' AS at,
       jsonb_build_object('rfi', 'r' || g, 'column', 'notes',
                          'before', CASE WHEN %(cheap)s THEN repeat(md5(g::text), %(n)s)
                                    ELSE (SELECT string_agg(md5(g::text || '-' || k), '')
                                          FROM generate_series(1, %(n)s) k) END) AS d
FROM generate_series(1, %(rows)s) g) x
"""


def _fill(store, pid, action, n, rows=ROWS, cheap=False):
    """`cheap`: a repeated md5 (fast to write; its decoded size is what counts)."""
    with store._pool.connection() as conn:
        conn.execute(_FILL, {"pid": pid, "action": action, "n": n, "rows": rows,
                             "cheap": cheap,
                             "base": store.now()})


def _timed_store(store, slow: list):
    for name in ("search_audit", "count_audit", "audit_detail_bytes", "audit_export_refs",
                 "rfi_numbers", "view_names"):
        orig = getattr(store, name)

        def timed(*a, _o=orig, _n=name, **k):
            t = time.perf_counter()
            try:
                return _o(*a, **k)
            finally:
                ms = (time.perf_counter() - t) * 1000
                if ms > 1000:
                    slow.append((_n, ms))
        setattr(store, name, timed)


def test_export_at_byte_budget_completes_lean(pg_store, clock):
    env = make(clock, store=pg_store, rfis=[])
    _fill(pg_store, "big-a", "internal_value_set", 78)  # ~2.5 kB each, ~50.7 MB in all
    q = AuditQuery(project_id="big-a")
    total = pg_store.audit_detail_bytes(q)
    assert 0.9 * app_admin.AUDIT_EXPORT_BYTE_CAP < total <= app_admin.AUDIT_EXPORT_BYTE_CAP
    slow: list = []
    _timed_store(pg_store, slow)
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[1]
        peak = base
        t = time.perf_counter()
        lines = 0
        with env.http.stream("GET", "/api/admin/audit/export",
                             params={"project": "big-a"}, headers=ADMIN_AUTH) as r:
            assert r.status_code == 200
            for chunk in r.iter_bytes():
                lines += chunk.count(b"\r\n")
                peak = max(peak, tracemalloc.get_traced_memory()[1])
        elapsed = time.perf_counter() - t
    finally:
        tracemalloc.stop()
    assert lines >= ROWS + 1
    assert elapsed < 60, elapsed
    assert peak - base < 60 * 2**20, (peak - base) / 2**20
    assert slow == []


def test_export_over_byte_budget_refused_without_reading_rows(pg_store, clock, monkeypatch):
    env = make(clock, store=pg_store, rfis=[])
    _fill(pg_store, "big-b", "internal_value_set", 312, cheap=True)  # ~10 kB each, ~200 MB in all
    read = []
    monkeypatch.setattr(pg_store, "search_audit", lambda *a, **k: read.append(a) or [])
    monkeypatch.setattr(pg_store, "audit_export_refs", lambda *a, **k: read.append(a) or [])
    r = env.http.get("/api/admin/audit/export", params={"project": "big-b"},
                     headers=ADMIN_AUTH)
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "audit_export_too_large"
    assert body["bytes"] > body["byteCap"] == app_admin.AUDIT_EXPORT_BYTE_CAP
    assert read == []


def test_byte_budget_measures_decoded_not_compressed(pg_store):
    with pg_store._pool.connection() as conn:
        conn.execute(
            "INSERT INTO audit_log (at, by_user, project_id, action, detail)"
            " SELECT now(), 'x', 'ctl', 'internal_value_set',"
            "  jsonb_build_object('before', repeat('a', 10000))"
            " FROM generate_series(1, 50)")
        (compressed,) = conn.execute(
            "SELECT sum(pg_column_size(detail)) FROM audit_log WHERE project_id = 'ctl'"
        ).fetchone()
    decoded = pg_store.audit_detail_bytes(AuditQuery(project_id="ctl"))
    assert decoded >= 50 * 10000
    assert compressed < decoded / 5
