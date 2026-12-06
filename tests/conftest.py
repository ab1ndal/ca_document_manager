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


# The Postgres variants' database, decided once at configure time (tests/pg_guard.py): a later
# env-file load by some test must never switch them on mid-run.
_PG_TEST_DB: str | None = None


def _env_file_values() -> dict:
    """The env file Settings loads (`ENV_FILE`, else the repo's `.env.local`; never `.env`),
    read without touching the environment; {} when there is none."""
    from pathlib import Path

    from tests.pg_guard import env_file_values

    return env_file_values(os.environ, Path(__file__).resolve().parents[1])


def pytest_configure(config):
    """Postgres variants (`PG_TEST_DB`, from the environment or the env file) wipe their
    database: only a local host, never `PG_DB`, never on several xdist workers at once
    (`PG_TEST_DB` in the environment with -n is refused; the env file's is then ignored)."""
    global _PG_TEST_DB
    from tests.pg_guard import PgTestRefused, pg_test_db

    parallel = bool(getattr(config.option, "numprocesses", None)
                    or os.environ.get("PYTEST_XDIST_WORKER"))
    try:
        _PG_TEST_DB = pg_test_db(os.environ, _env_file_values(), parallel)
    except PgTestRefused as e:
        raise pytest.UsageError(str(e)) from None
    if _PG_TEST_DB:
        os.environ["PG_TEST_DB"] = _PG_TEST_DB  # for fixtures that read it (second_pg_store)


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
    """Real Postgres store on the PG_TEST_DB database (the local database, password auth via
    Settings). Skipped when PG_TEST_DB is unset (or ignored under -n, see pytest_configure)."""
    test_db = _PG_TEST_DB
    if not test_db:
        pytest.skip("PG_TEST_DB not set")
    try:
        import psycopg

        from backend import db
        from backend import pg_store as pg_store_mod
    except ImportError as e:  # Task 3 not implemented yet
        pytest.skip(f"Postgres store unavailable: {e}")
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    from tests.pg_guard import PgTestRefused, check_resolved

    monkeypatch.setenv("TOKEN_ENC_KEYS", fx.TEST_TOKEN_KEY)  # a test-only key, not .env's
    resolved = Settings.from_env(require_entra=False)
    try:  # configure checked the inputs; this checks what Settings made of them
        check_resolved(test_db, resolved)
    except PgTestRefused as e:
        pytest.fail(str(e))
    settings = dataclasses.replace(resolved, pg_db=test_db)
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
        try:
            db.truncate_all(pool)
        except psycopg.errors.RaiseException as e:
            if "append-only: TRUNCATE refused" not in str(e):
                raise
            pytest.fail("audit_log refused TRUNCATE: this test database has migration 17 but "
                        "this checkout's truncate_all predates it. Rebase onto the integration "
                        "branch, or use your own PG_TEST_DB (see docs/runbooks/local-db.md).")
        yield pg_store_mod.PostgresStore(pool, now=clock, box=SecretBox.from_settings(settings))
    finally:
        pool.close()
