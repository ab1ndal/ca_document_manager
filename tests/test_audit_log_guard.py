"""Migration 17: audit_log is append-only (Postgres only).

UPDATE / DELETE are refused per row, TRUNCATE per statement unless the transaction set
`cadocmgr.allow_audit_truncate = 'on'` in a test database (`db.truncate_all`)."""
from __future__ import annotations

import time

import psycopg
import pytest

from backend import db
from tests.scratch_db import make_scratch_db

pytestmark = pytest.mark.db

P = "audit-1"


def _audited(store, pid=P):
    store.create_project(pid, "Audit", "acc", "admin@nya.com")
    return store.list_audit(pid)


def _count(pool) -> int:
    with pool.connection() as conn:
        return conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]


def _refused(pool, statement: str, op: str, *, setup: str | None = None):
    with pool.connection() as conn:
        with pytest.raises(psycopg.errors.RaiseException, match=f"append-only: {op} refused"):
            with conn.transaction():
                if setup:
                    conn.execute(setup)
                conn.execute(statement)


def test_migration_17_objects_exist(pg_store):
    with pg_store._pool.connection() as conn:
        triggers = conn.execute(
            "SELECT tgname, tgisinternal, tgenabled FROM pg_trigger"
            " WHERE tgrelid = 'audit_log'::regclass ORDER BY tgname").fetchall()
        assert triggers == [("audit_log_no_truncate", False, "O"),
                            ("audit_log_no_update_delete", False, "O")]
        assert conn.execute("SELECT count(*) FROM pg_proc"
                            " WHERE proname = 'audit_log_append_only'").fetchone()[0] == 1
        assert conn.execute("SELECT 1 FROM schema_migrations WHERE version = 17").fetchone()


def test_audit_insert_and_read_still_work(pg_store):
    rows = _audited(pg_store)
    assert [r["action"] for r in rows] == ["project_created"]


def test_audit_update_refused(pg_store):
    before = _audited(pg_store)
    _refused(pg_store._pool, "UPDATE audit_log SET action = 'x'", "UPDATE")
    assert pg_store.list_audit(P) == before


def test_audit_delete_refused(pg_store):
    before = _audited(pg_store)  # a row trigger fires only on matching rows
    _refused(pg_store._pool, "DELETE FROM audit_log", "DELETE")
    assert pg_store.list_audit(P) == before


def test_audit_truncate_refused_without_the_setting(pg_store):
    before = _audited(pg_store)
    _refused(pg_store._pool, "TRUNCATE audit_log", "TRUNCATE")
    assert pg_store.list_audit(P) == before


def test_audit_truncate_refused_when_setting_is_not_on(pg_store):
    before = _audited(pg_store)
    _refused(pg_store._pool, "TRUNCATE audit_log", "TRUNCATE",
             setup=f"SET LOCAL {db.AUDIT_TRUNCATE_GUC} = 'off'")
    assert pg_store.list_audit(P) == before


def test_truncate_all_still_empties_audit_log(pg_store):
    _audited(pg_store)
    assert _count(pg_store._pool) > 0
    db.truncate_all(pg_store._pool)
    assert _count(pg_store._pool) == 0


def test_setting_does_not_leak_past_the_transaction(pg_store):
    _audited(pg_store)
    with pg_store._pool.connection() as conn:
        with conn.transaction():
            conn.execute(f"SET LOCAL {db.AUDIT_TRUNCATE_GUC} = 'on'")
            conn.execute("TRUNCATE audit_log")
        conn.execute("INSERT INTO audit_log (at, by_user, project_id, action, detail)"
                     " VALUES (now(), 'x', %s, 'again', '{}')", (P,))
        conn.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="TRUNCATE refused"):
            with conn.transaction():
                conn.execute("TRUNCATE audit_log")
    assert _count(pg_store._pool) == 1


def test_unregister_existing_keeps_audit_rows(pg_store, clock, rfi_factory):
    from tests.test_store_contract import LEGACY, _legacy

    _legacy(pg_store, clock, rfi_factory)
    pg_store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    before = _count(pg_store._pool)
    assert before > 0
    pg_store.unregister_existing(LEGACY, "admin@nya.com")
    assert _count(pg_store._pool) == before + 1  # its own project_unregistered row


def test_set_platform_project_change_keeps_audit_rows(pg_store):
    from tests.test_store_contract import HUB, PLAT_A, PLAT_B

    _audited(pg_store)
    pg_store.set_platform_project(P, HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    before = _count(pg_store._pool)
    pg_store.set_platform_project(P, HUB, PLAT_B, "Project B", "US", "y@nyase.com")
    assert _count(pg_store._pool) == before + 1


def test_scratch_tests_do_not_leak_migrations(pg_store):
    assert db.MIGRATIONS[-1][0] == 17
    with pg_store._pool.connection() as conn:
        assert conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 17


# ---------------------------------------------------------------- scratch databases

def test_migration_17_waits_at_most_lock_timeout():
    with make_scratch_db(16, "m17") as pool:
        with pool.connection() as holder, pool.connection() as conn:
            holder.execute("LOCK audit_log IN ROW EXCLUSIVE MODE")  # open transaction
            started = time.monotonic()
            with pytest.raises(psycopg.errors.LockNotAvailable):
                with conn.transaction():
                    conn.execute(db._MIGRATION_AUDIT_APPEND_ONLY)
            assert time.monotonic() - started < 15
            holder.rollback()
            assert conn.execute("SELECT count(*) FROM pg_trigger"
                                " WHERE tgrelid = 'audit_log'::regclass").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM pg_proc"
                                " WHERE proname = 'audit_log_append_only'").fetchone()[0] == 0


def test_bypass_refused_on_a_non_test_database():
    with make_scratch_db(None, "bypass") as pool:
        with pool.connection() as conn:
            conn.execute("INSERT INTO audit_log (at, by_user, project_id, action, detail)"
                         " VALUES (now(), 'x', 'p', 'kept', '{}')")
            conn.commit()
            conn.autocommit = True
            conn.execute(f"SET {db.AUDIT_TRUNCATE_GUC} = 'on'")  # session level
            with pytest.raises(psycopg.errors.RaiseException, match="TRUNCATE refused"):
                conn.execute("TRUNCATE audit_log")
            conn.execute(f"RESET {db.AUDIT_TRUNCATE_GUC}")
            conn.autocommit = False
        assert _count(pool) == 1
