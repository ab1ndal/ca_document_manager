"""Migration 25 (people directory) fails fast behind an open transaction on project_members
and retries cleanly (`SET LOCAL lock_timeout = '5s'`, as migrations 17 and 20). Scratch database:
migrated through 24, then the full list."""
from __future__ import annotations

import time

import pytest


@pytest.mark.db
@pytest.mark.timeout(300)  # scratch CREATE/DROP DATABASE
def test_migration_25_lock_timeout_fails_fast_and_retries():
    import psycopg

    from backend import db
    from tests.scratch_db import make_scratch_db

    with make_scratch_db(23, "m25") as pool:  # 23 entries = through migration 24
        with pool.connection() as holder:
            holder.execute("LOCK project_members IN ROW EXCLUSIVE MODE")  # open transaction
            started = time.monotonic()
            with pytest.raises(psycopg.errors.LockNotAvailable):
                db.migrate(pool)
            assert time.monotonic() - started < 10
            holder.rollback()
            assert holder.execute("SELECT to_regclass('firm_people')").fetchone()[0] is None
            assert holder.execute(
                "SELECT max(version) FROM schema_migrations").fetchone()[0] == 24
            holder.rollback()
        assert db.migrate(pool) == [v for v, _ in db.MIGRATIONS if v >= 25]
        with pool.connection() as conn:
            assert conn.execute("SELECT to_regclass('firm_people')").fetchone()[0] is not None
