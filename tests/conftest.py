import os

import pytest

from tests import fixtures as fx
from tests.fakes import FakeAcc, FakeClock, InMemoryStore


def pytest_collection_modifyitems(config, items):
    run_live = os.environ.get("RUN_LIVE") == "1"
    skip_live = pytest.mark.skip(reason="live ACC test; set RUN_LIVE=1")
    for item in items:
        if "pg_store" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)
        if "live" in item.keywords and not run_live:
            item.add_marker(skip_live)


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def memory_store(clock):
    return InMemoryStore(now=clock)


@pytest.fixture
def fake_acc(clock):
    return FakeAcc(types=fx.RFI_TYPES, now=clock)


@pytest.fixture
def rfi_factory():
    return fx.make_rfi


@pytest.fixture
def pg_store(clock):
    """Real Postgres store against PG_TEST_DB (a conninfo string). Skipped when unset."""
    conninfo = os.environ.get("PG_TEST_DB")
    if not conninfo:
        pytest.skip("PG_TEST_DB not set")
    try:
        from backend import db
        from backend import pg_store as pg_store_mod
    except ImportError as e:  # Task 3 not implemented yet
        pytest.skip(f"Postgres store unavailable: {e}")
    pool = db.make_pool(conninfo)
    try:
        db.migrate(pool)
        db.truncate_all(pool)
        yield pg_store_mod.PgStore(pool, now=clock)
    finally:
        pool.close()
