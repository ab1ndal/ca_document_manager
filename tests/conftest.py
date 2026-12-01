import dataclasses
import os

import pytest

from tests import fixtures as fx
from tests.fakes import FakeAcc, FakeClock, InMemoryStore


@pytest.fixture(autouse=True)
def _legacy_field_source(monkeypatch):
    """The app defaults to the project catalog (`FIELD_CATALOG_SOURCE=catalog`), but most test
    stores are never seeded, so tests read the legacy source unless they set or delete the
    variable themselves (tests of the default `delenv` it)."""
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "legacy")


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
def pg_store(clock, monkeypatch):
    """Real Postgres store on the PG_TEST_DB database (Entra-token auth via Settings).
    Skipped when PG_TEST_DB is unset or the Task 3 modules do not exist yet."""
    test_db = os.environ.get("PG_TEST_DB")
    if not test_db:
        pytest.skip("PG_TEST_DB not set")
    try:
        from backend import db
        from backend import pg_store as pg_store_mod
    except ImportError as e:  # Task 3 not implemented yet
        pytest.skip(f"Postgres store unavailable: {e}")
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    monkeypatch.setenv("TOKEN_ENC_KEYS", fx.TEST_TOKEN_KEY)  # a test-only key, not .env's
    settings = dataclasses.replace(Settings.from_env(require_entra=False), pg_db=test_db)
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
        db.truncate_all(pool)
        yield pg_store_mod.PostgresStore(pool, now=clock, box=SecretBox.from_settings(settings))
    finally:
        pool.close()
