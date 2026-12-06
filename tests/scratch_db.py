"""A throw-away database for tests that need a migration state the shared test database cannot
give (a cut migration list, a non-test database name). Not a fixture module: call
`make_scratch_db` from function-scoped code only. Each call builds, migrates and drops its own
database, so no outcome depends on test order.

The name derives from the worktree's own `PG_TEST_DB` (`_test` -> `_guard`, plus a suffix), so
two worktrees running Postgres suites at once never drop each other's scratch database, and it
never matches `db.TEST_DB_PATTERN` (the audit-truncate bypass must stay closed there)."""
from __future__ import annotations

import contextlib
import dataclasses
import os
import re
from collections.abc import Iterator

import pytest

_SUFFIX = re.compile(r"[a-z0-9]{1,12}")


def scratch_db_name(test_db: str, suffix: str = "") -> str:
    """`cadocmgr_test` -> `cadocmgr_guard`; `cadocmgr_test_smallbatch` + `m17` ->
    `cadocmgr_guard_smallbatch_m17`. ValueError without `_test` or with a bad suffix."""
    name, n = re.subn(r"_test(?=(_|$))", "_guard", test_db, count=1)
    if not n:
        raise ValueError(f"{test_db!r} is not a test database name (no _test part)")
    if suffix:
        if not _SUFFIX.fullmatch(suffix):
            raise ValueError(f"scratch suffix {suffix!r} must be 1-12 of [a-z0-9]")
        name = f"{name}_{suffix}"
    return name


@contextlib.contextmanager
def make_scratch_db(upto: int | None, suffix: str) -> Iterator:
    """A pool on a fresh database migrated through migration `upto` (None = all). Skips unless
    `PG_TEST_DB` is set (the Postgres run). The cut migration list is restored before the pool
    is yielded; the database is dropped afterwards."""
    import psycopg
    from psycopg import sql

    from backend import db
    from backend.settings import Settings
    from tests import fixtures as fx
    from tests.pg_guard import check_resolved

    test_db = (os.environ.get("PG_TEST_DB") or "").strip()
    if not test_db:
        pytest.skip("PG_TEST_DB not set")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TOKEN_ENC_KEYS", fx.TEST_TOKEN_KEY)
        resolved = Settings.from_env(require_entra=False)
    check_resolved(test_db, resolved)
    name = scratch_db_name(test_db, suffix)
    assert not db.is_test_db_name(name) and name != resolved.pg_db, name

    conninfo, kwargs = db._conninfo_and_auth(dataclasses.replace(resolved, pg_db="postgres"),
                                             "-c TimeZone=UTC")
    ident = sql.Identifier(name)
    with psycopg.connect(conninfo, autocommit=True, **kwargs) as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
        try:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(ident))
        except psycopg.errors.InsufficientPrivilege:
            pytest.skip("the test role lacks CREATEDB: cannot build a scratch database")
    pool = db.make_pool(dataclasses.replace(resolved, pg_db=name), max_size=2)
    try:
        pool.open()
        with pytest.MonkeyPatch.context() as mp:
            if upto is not None:
                mp.setattr(db, "MIGRATIONS", db.MIGRATIONS[:upto])
            db.migrate(pool)
        expected = db.MIGRATIONS[(upto - 1) if upto is not None else -1][0]
        with pool.connection() as conn:
            got = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
        assert got == expected, (got, expected)
        yield pool
    finally:
        pool.close()
        with psycopg.connect(conninfo, autocommit=True, **kwargs) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
