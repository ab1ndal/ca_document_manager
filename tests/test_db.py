"""`db.truncate_all` statement shape, with a fake pool (no Postgres needed)."""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from psycopg import sql

from backend import db


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _Conn:
    """Answers by query text: the database name, the table lookup, anything else nothing."""

    def __init__(self, tables, dbname="cadocmgr_test"):
        self.tables = tables
        self.dbname = dbname
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))
        text = _text(query)
        if "current_database()" in text:
            return _Rows([(self.dbname,)])
        if "pg_tables" in text:
            return _Rows([(t,) for t in self.tables])
        return _Rows([])


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    @contextmanager
    def connection(self):
        yield self.conn


def _text(query) -> str:
    return query.as_string(None) if isinstance(query, sql.Composable) else query


def test_truncate_all_empties_every_table_in_the_schema_but_migrations():
    # a newer branch's table (FK -> projects) must be truncated too, in the same statement;
    # audit_log's TRUNCATE guard (migration 17) is opened for this transaction only
    conn = _Conn(["projects", "rfis", "highlight_rules", 'odd"name'])
    db.truncate_all(_Pool(conn))
    (name, _), (lookup, lookup_params), (allow, allow_params), (truncate, truncate_params) =         conn.executed
    assert "current_database()" in _text(name)
    lookup = _text(lookup)
    assert "pg_tables" in lookup and "current_schema()" in lookup
    assert "schema_migrations" in lookup or "schema_migrations" in (lookup_params or ())
    assert _text(allow) == "SET LOCAL cadocmgr.allow_audit_truncate = 'on'" and allow_params is None
    assert truncate_params is None
    assert _text(truncate) == 'TRUNCATE "projects", "rfis", "highlight_rules", "odd""name"'


def test_truncate_all_with_no_data_tables_runs_nothing():
    conn = _Conn([])
    db.truncate_all(_Pool(conn))
    assert len(conn.executed) == 2  # the name check and the lookup; no SET, no TRUNCATE


@pytest.mark.parametrize("name", ["cadocmgr_dev", "cadocmgr", "cadocmgr_testing"])
def test_truncate_all_refused_on_non_test_db(name):
    conn = _Conn(["projects", "audit_log"], dbname=name)
    with pytest.raises(RuntimeError, match="not a test database"):
        db.truncate_all(_Pool(conn))
    assert len(conn.executed) == 1  # only the current_database() lookup


def test_is_test_db_name():
    for ok in ("cadocmgr_test", "cadocmgr_test_smallbatch", "x_test_m17"):
        assert db.is_test_db_name(ok), ok
    for bad in ("cadocmgr", "cadocmgr_dev", "cadocmgr_testing", "test", "Cadocmgr_test",
                "cadocmgr_test_", "", "cadocmgr_guard_smallbatch"):
        assert not db.is_test_db_name(bad), bad


# ---------------------------------------------------------------------- statement timeout

def _settings():
    from types import SimpleNamespace
    return SimpleNamespace(pg_host="db.example", pg_db="cadocmgr_x", pg_user="u")


def test_make_pool_sets_statement_timeout_per_connection():
    """The request pool's timeout rides in the connect options (no SET LOCAL per tx)."""
    pool = db.make_pool(_settings(), statement_timeout_ms=5000)
    assert "-c TimeZone=UTC -c statement_timeout=5000" in pool.conninfo
    plain = db.make_pool(_settings())
    assert "statement_timeout" not in plain.conninfo and "TimeZone=UTC" in plain.conninfo


def test_make_pool_max_idle_default_and_override():
    assert db.make_pool(_settings()).max_idle == 600.0
    assert db.make_pool(_settings(), max_idle=120.0).max_idle == 120.0


class _MigrateConn:
    def __init__(self):
        self.executed: list[str] = []
        self.autocommit = False
        self.closed = False

    def execute(self, query, params=None):
        self.executed.append(_text(query))
        if "SELECT version FROM schema_migrations" in self.executed[-1]:
            return [(v,) for v, _ in db.MIGRATIONS]  # nothing pending
        return _Rows([])

    @contextmanager
    def transaction(self):
        yield


def test_migrate_lifts_the_statement_timeout_and_restores_it():
    conn = _MigrateConn()
    assert db.migrate(_Pool(conn)) == []
    assert conn.executed[0] == "SET statement_timeout = 0"  # before the blocking lock wait
    assert "pg_advisory_lock" in conn.executed[1]
    assert conn.executed[-1] == "RESET statement_timeout"  # the connection default again
    assert conn.autocommit is False


# ---------------------------------------------------------------------- pool reset

class _ResetConn:
    def __init__(self, got_lock=True):
        self.executed: list[str] = []
        self.commits = 0
        self.autocommit = False
        self.closed = False
        self.got_lock = got_lock

    def execute(self, query, params=None):
        self.executed.append(_text(query))
        conn = self

        class _R:
            def fetchone(self):
                return (conn.got_lock,)
        return _R()

    def commit(self):
        self.commits += 1


def test_reset_skips_connections_that_took_no_session_lock():
    conn = _ResetConn()
    db._reset(conn)
    assert conn.executed == [] and conn.commits == 0  # no round trips


def test_reset_unlocks_a_marked_connection_once():
    conn = _ResetConn()
    db.mark_session_lock(conn)
    db._reset(conn)
    assert conn.executed == ["SELECT pg_advisory_unlock_all()"] and conn.commits == 1
    db._reset(conn)  # reused without a new lock: nothing to release
    assert len(conn.executed) == 1


class _LockPool:
    """getconn / putconn as psycopg_pool: putconn runs the reset hook."""

    def __init__(self, conn):
        self.conn = conn

    def getconn(self, timeout=None):
        return self.conn

    def putconn(self, conn):
        db._reset(conn)


def test_sync_lock_connection_is_always_unlocked_by_the_reset():
    from backend.pg_store import PostgresStore

    for got in (True, False):  # held and released, or refused: both reset
        conn = _ResetConn(got_lock=got)
        store = PostgresStore(_LockPool(conn))
        with store.try_sync_lock("p1") as lock:
            assert (lock is not None) is got
        assert conn.executed[-1] == "SELECT pg_advisory_unlock_all()", got
        assert conn.commits == 1


# ---------------------------------------------------------------------- local vs Azure auth

def _no_azure(monkeypatch):
    """Fail the test if anything reaches for an Entra credential."""
    def boom():
        raise AssertionError("a local database must never ask azure.identity for a token")
    monkeypatch.setattr(db, "_get_credential", boom)


def test_make_pool_local_host_uses_password_and_prefer_ssl(monkeypatch):
    import sys
    from types import SimpleNamespace
    _no_azure(monkeypatch)
    before = "azure.identity" in sys.modules
    s = SimpleNamespace(pg_host="localhost", pg_port=5433, pg_db="cadocmgr_dev",
                        pg_user="cadocmgr_app", pg_password="pw-local")
    pool = db.make_pool(s)
    assert "sslmode=prefer" in pool.conninfo and "sslmode=require" not in pool.conninfo
    assert "port=5433" in pool.conninfo and "host=localhost" in pool.conninfo
    assert "pw-local" not in pool.conninfo  # the password rides in kwargs, not the conninfo
    assert pool.kwargs == {"password": "pw-local"}
    assert ("azure.identity" in sys.modules) == before  # nothing imported it


def test_make_pool_local_host_without_password_refused(monkeypatch):
    from types import SimpleNamespace
    _no_azure(monkeypatch)
    s = SimpleNamespace(pg_host="127.0.0.1", pg_port=5432, pg_db="d", pg_user="u",
                        pg_password=None)
    with pytest.raises(RuntimeError, match="PG_PASSWORD"):
        db.make_pool(s)


def test_make_pool_remote_host_unchanged_entra_token():
    """Azure: the same conninfo as before (no port at the default, sslmode=require) and the
    Entra token callable as the connect kwargs."""
    pool = db.make_pool(_settings())
    assert pool.conninfo == (
        "host=db.example dbname=cadocmgr_x user=u sslmode=require"
        " application_name=ca-document-manager options='-c TimeZone=UTC'")
    assert pool.kwargs is db._connect_kwargs
    from types import SimpleNamespace
    s = SimpleNamespace(pg_host="db.example", pg_port=5432, pg_db="cadocmgr_x", pg_user="u",
                        pg_password=None)
    assert db.make_pool(s).conninfo == pool.conninfo
    s.pg_port = 6432
    assert "port=6432" in db.make_pool(s).conninfo


def test_make_pool_remote_host_with_password_refused():
    from types import SimpleNamespace
    s = SimpleNamespace(pg_host="db.example", pg_port=5432, pg_db="d", pg_user="u",
                        pg_password="pw")
    with pytest.raises(RuntimeError, match="PG_PASSWORD"):
        db.make_pool(s)


def test_connect_kwargs_remote_asks_for_a_token(monkeypatch):
    monkeypatch.setattr(db, "_access_token", lambda: "tok")
    assert db._connect_kwargs() == {"password": "tok"}


@pytest.mark.parametrize("host,addr", [("localhost", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"),
                                       ("LocalHost ", "127.0.0.1"), ("::1", "::1")])
def test_make_pool_local_pins_every_param_so_pg_env_cannot_redirect(monkeypatch, host, addr):
    """An inherited PGHOSTADDR / PGPORT / PGDATABASE / PGUSER / PGOPTIONS / PGSERVICE fills
    only the params a conninfo leaves out: a local one names them all (hostaddr pinned to the
    loopback address), so the environment can never point it at another server."""
    from types import SimpleNamespace

    from psycopg.conninfo import conninfo_to_dict
    _no_azure(monkeypatch)
    s = SimpleNamespace(pg_host=host, pg_port=5433, pg_db="cadocmgr_dev",
                        pg_user="cadocmgr_app", pg_password="pw-local")
    params = conninfo_to_dict(db.make_pool(s).conninfo)
    assert params["hostaddr"] == addr
    assert params["port"] == "5433" and params["dbname"] == "cadocmgr_dev"
    assert params["user"] == "cadocmgr_app" and params["sslmode"] == "prefer"
    assert params["options"] == "-c TimeZone=UTC"
    assert "service" not in params
