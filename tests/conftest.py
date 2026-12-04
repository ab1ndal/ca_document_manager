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


@pytest.fixture(autouse=True)
def _no_view_prewarm(monkeypatch):
    """The app's view pre-warm rebuilds groups on background threads after writes; off in
    tests (stray threads would touch other tests' stores and spies) unless a test turns it
    on (tests/test_views_prewarm.py)."""
    monkeypatch.setenv("VIEW_PREWARM", "0")


@pytest.fixture(autouse=True)
def _fresh_view_caches():
    """`backend.views` keeps process-wide caches (built groups, row memos, live rows,
    generations...) keyed by store id and project: a test must never see another test's
    entries (an id can be reused once a store is freed). Cleared before and after each test."""
    from tests.test_views_incremental import _clear

    _clear()
    yield
    _clear()


@pytest.fixture(autouse=True)
def _fresh_same_shape():
    """`backend.sync` remembers search rows proven equal to their stored detail, per project
    and RFI, process-wide: never carried from one test to the next."""
    from backend.sync import reset_same_shape

    reset_same_shape()
    yield
    reset_same_shape()


def pytest_configure(config):
    """Postgres variants share one test database (`PG_TEST_DB`, wiped per test): never run
    them on several xdist workers at once. The fast suite (`PG_TEST_DB` unset) may use -n."""
    if os.environ.get("PG_TEST_DB") and getattr(config.option, "numprocesses", None):
        raise pytest.UsageError(
            "PG_TEST_DB is set: run the Postgres tests without -n (one process); "
            "use -n only for the fast suite with PG_TEST_DB unset")


def pytest_collection_modifyitems(config, items):
    run_live = os.environ.get("RUN_LIVE") == "1"
    skip_live = pytest.mark.skip(reason="live ACC test; set RUN_LIVE=1")
    parallel = bool(os.environ.get("PYTEST_XDIST_WORKER"))
    skip_timing = pytest.mark.skip(reason="wall-clock timing test: run without -n")
    for item in items:
        if "pg_store" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)
        if "live" in item.keywords and not run_live:
            item.add_marker(skip_live)
        if parallel and "timing" in item.keywords:
            item.add_marker(skip_timing)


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
