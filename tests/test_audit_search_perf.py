"""Admin activity log search at the 1-2 year volume (Postgres only, wall-clock: `-m timing`,
no `-n`). 1,500,000 audit rows over 10 projects and ~40 people, 20,000 of them 10 kB
`internal_value_set` details, a rare person and a rare action (10 rows each). Every page, capped
count and facet read stays under 200 ms, the export byte sum over 20,000 big rows under 1 s
(the rows carry `detail_bytes`, as the store writes them; summing decoded text took 1.2 s),
and the export's narrow ref pass fetches under 5 MB for those 20,000 rows."""
from __future__ import annotations

import time

import pytest

from backend import db
from backend.store import AuditQuery

pytestmark = [pytest.mark.db, pytest.mark.timing]

TOTAL = 1_500_000
BIG = 20_000
RARE_BY = "rare.person@firm.com"
RARE_ACTION = "rare_action"
REF_KEYS = ("rfi", "view", "column", "field", "option")

# detail_bytes as the store writes it (migration 20)
_FILL = f"""
INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)
SELECT at, by_user, project_id, action, d, octet_length(d::text) FROM (
SELECT now() - g * interval '20 seconds' AS at,
       CASE WHEN g % 148000 = 7 THEN '{RARE_BY}'
            ELSE 'person' || (g % 40) || '@firm.com' END AS by_user,
       CASE WHEN g % 50 = 0 THEN NULL ELSE 'proj-' || (g % 10) END AS project_id,
       CASE WHEN g % 148000 = 11 THEN '{RARE_ACTION}'
            ELSE (ARRAY['decision_set', 'view_updated', 'member_added', 'view_created',
                        'download', 'catalog_names_set'])[1 + g % 6] END AS action,
       jsonb_build_object('rfi', 'r' || (g % 5000), 'view', 'inc-' || (g % 6), 'i', g) AS d
FROM generate_series(1, {TOTAL - BIG}) g) x
"""

# 10 kB of hex digests per row: barely compressible, the realistic worst case for the bytes sum
_FILL_BIG = f"""
INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)
SELECT at, by_user, project_id, action, d, octet_length(d::text) FROM (
SELECT now() - g * interval '25 minutes' AS at, 'person' || (g % 40) || '@firm.com' AS by_user,
       'proj-' || (g % 10) AS project_id, 'internal_value_set' AS action,
       jsonb_build_object('rfi', 'r' || g, 'column', 'notes',
                          'before', (SELECT string_agg(md5(g::text || '-' || k), '')
                                     FROM generate_series(1, 320) k),
                          'after', 'x') AS d
FROM generate_series(1, {BIG}) g) x
"""


def _best_ms(fn, n=3):
    best, out = None, None
    for _ in range(n):
        t = time.perf_counter()
        out = fn()
        ms = (time.perf_counter() - t) * 1000
        best = ms if best is None else min(best, ms)
    return best, out


def _plan(conn, sql: str, args: dict) -> str:
    rows = conn.execute("EXPLAIN " + sql, args).fetchall()
    return "\n".join(r[0] for r in rows)


@pytest.mark.timeout(1800)
def test_audit_search_at_volume(pg_store):
    s = pg_store
    with s._pool.connection() as conn:
        conn.execute("SET statement_timeout = 0")
        conn.execute(_FILL)
        conn.execute(_FILL_BIG)
        conn.commit()
        conn.autocommit = True
        conn.execute("VACUUM ANALYZE audit_log")
        conn.autocommit = False
        conn.execute("RESET statement_timeout")
        assert conn.execute("SELECT count(*) FROM audit_log").fetchone()[0] == TOTAL
        (decoded, packed) = conn.execute(
            "SELECT sum(octet_length(detail::text)), sum(pg_column_size(detail))"
            " FROM audit_log WHERE action = 'internal_value_set'").fetchone()
        conn.rollback()
    print(f"\n10 kB rows: decoded {decoded / 1e6:.0f} MB, stored {packed / 1e6:.0f} MB")

    timings: dict[str, float] = {}

    def timed(name, fn, budget_ms=200):
        ms, out = _best_ms(fn)
        timings[name] = ms
        assert ms < budget_ms, (name, ms)
        return out

    page = timed("first page, all projects", lambda: s.search_audit(AuditQuery(), 100))
    assert len(page) == 100
    nxt = timed("second page, all projects", lambda: s.search_audit(
        AuditQuery(before=(page[-1]["at"], page[-1]["id"])), 100))
    assert nxt[0]["id"] != page[-1]["id"] and len(nxt) == 100
    one = timed("first page, one project",
                lambda: s.search_audit(AuditQuery(project_id="proj-3"), 100))
    assert len(one) == 100 and {r["projectId"] for r in one} == {"proj-3"}
    timed("page, by + action", lambda: s.search_audit(
        AuditQuery(by="person7@firm.com", actions=("view_updated",)), 100))
    rare = timed("page, rare by", lambda: s.search_audit(AuditQuery(by=RARE_BY), 100))
    assert len(rare) == 10
    assert timed("count, rare by", lambda: s.count_audit(AuditQuery(by=RARE_BY), 20000))[:2] \
        == (10, False)
    rare = timed("page, rare action",
                 lambda: s.search_audit(AuditQuery(actions=(RARE_ACTION,)), 100))
    assert len(rare) == 10
    assert timed("count, rare action", lambda: s.count_audit(
        AuditQuery(actions=(RARE_ACTION,)), 20000))[:2] == (10, False)
    assert timed("count, unfiltered", lambda: s.count_audit(AuditQuery(), 20000))[:2] \
        == (20000, True)
    people = timed("audit_by_values", s.audit_by_values)
    assert len(people) == 41 and RARE_BY in people
    actions = timed("audit_actions_seen", s.audit_actions_seen)
    assert RARE_ACTION in actions and "internal_value_set" in actions and len(actions) == 8

    big = AuditQuery(actions=("internal_value_set",))
    n, over, top = s.count_audit(big, 20000)
    assert (n, over) == (BIG, False)
    big = AuditQuery(actions=("internal_value_set",), max_id=top)
    total = timed("audit_detail_bytes, 20,000 x 10 kB",
                  lambda: s.audit_detail_bytes(big), budget_ms=1000)
    assert total >= BIG * 10000 and total == decoded

    def refs_pass():
        fetched, rows, before = 0, 0, None
        while True:
            page = s.audit_export_refs(
                AuditQuery(actions=("internal_value_set",), max_id=top, before=before),
                200, REF_KEYS)
            if not page:
                return fetched, rows
            rows += len(page)
            fetched += sum(len(repr(r)) for r in page)
            before = (page[-1]["at"], page[-1]["id"])

    t = time.perf_counter()
    fetched, rows = refs_pass()
    timings["export refs pass, 100 pages"] = (time.perf_counter() - t) * 1000
    assert rows == BIG and fetched < 5_000_000, fetched

    with s._pool.connection() as conn:
        where, args = s._audit_where(AuditQuery(project_id="proj-3"))
        plan = _plan(conn, "SELECT id FROM audit_log" + where
                     + " ORDER BY at DESC, id DESC LIMIT 100", args)
        assert "Sort" not in plan, plan
        for column in ("by_user", "action"):
            plan = _plan(conn, s._SKIP_SCAN.format(c=column), {})
            assert "Seq Scan on audit_log" not in plan, plan
        conn.rollback()

    for name, ms in timings.items():
        print(f"{name}: {ms:.1f} ms")
    db.truncate_all(s._pool)  # give the space back now, not at the next test
