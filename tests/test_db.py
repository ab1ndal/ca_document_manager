"""`db.truncate_all` statement shape, with a fake pool (no Postgres needed)."""
from __future__ import annotations

from contextlib import contextmanager

from psycopg import sql

from backend import db


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, tables):
        self.tables = tables
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))
        if len(self.executed) == 1:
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
    # a newer branch's table (FK -> projects) must be truncated too, in the same statement
    conn = _Conn(["projects", "rfis", "highlight_rules", 'odd"name'])
    db.truncate_all(_Pool(conn))
    (lookup, lookup_params), (truncate, truncate_params) = conn.executed
    lookup = _text(lookup)
    assert "pg_tables" in lookup and "current_schema()" in lookup
    assert "schema_migrations" in lookup or "schema_migrations" in (lookup_params or ())
    assert truncate_params is None
    assert _text(truncate) == 'TRUNCATE "projects", "rfis", "highlight_rules", "odd""name"'


def test_truncate_all_with_no_data_tables_runs_nothing():
    conn = _Conn([])
    db.truncate_all(_Pool(conn))
    assert len(conn.executed) == 1
