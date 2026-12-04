"""Migration lint (H7): new migrations must be "expand then contract".

The app and the database are deployed separately and the previous app version keeps running
against a migrated database for a while (and a rollback runs the old code on the new schema;
migrations have no down step). So a migration may only *expand* the schema in a way the
running code tolerates: new tables, new nullable columns, columns with a DEFAULT, new indexes.
*Contracting* (dropping or renaming a table/column, making a column NOT NULL) is done in a
later release, once no deployed code reads or writes the old shape anymore - and then needs a
deliberate exception here (raise GRANDFATHERED_THROUGH only for a reviewed migration).

Migrations 1-16 predate this check and are grandfathered.
"""
from __future__ import annotations

import re

import pytest

from backend import db

GRANDFATHERED_THROUGH = 16

_FORBIDDEN = (
    (re.compile(r"\bDROP\s+TABLE\b", re.I), "DROP TABLE"),
    (re.compile(r"\bDROP\s+COLUMN\b", re.I), "DROP COLUMN"),
    (re.compile(r"\bRENAME\b", re.I), "RENAME"),
    (re.compile(r"\bALTER\b[^;]*?\bSET\s+NOT\s+NULL\b", re.I | re.S), "ALTER ... SET NOT NULL"),
)
_ADD_COLUMN = re.compile(r"\bADD\s+COLUMN\b", re.I)


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def _clause_end(sql: str, start: int) -> int:
    """End of an ADD COLUMN clause: the next top-level `,` or `;` (or the end)."""
    depth = 0
    for i in range(start, len(sql)):
        c = sql[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c in ",;" and depth <= 0:
            return i
    return len(sql)


def problems(sql: str) -> list[str]:
    """The contracting changes in one migration's SQL (empty = expand-only)."""
    sql = _strip_comments(sql)
    found = [label for pattern, label in _FORBIDDEN if pattern.search(sql)]
    for m in _ADD_COLUMN.finditer(sql):
        clause = sql[m.end():_clause_end(sql, m.end())]
        if re.search(r"\bNOT\s+NULL\b", clause, re.I) and not re.search(r"\bDEFAULT\b",
                                                                        clause, re.I):
            found.append("ADD COLUMN ... NOT NULL without DEFAULT")
    return found


def test_new_migrations_only_expand():
    bad = {version: problems(sql) for version, sql in db.MIGRATIONS
           if version > GRANDFATHERED_THROUGH}
    bad = {v: p for v, p in bad.items() if p}
    assert not bad, f"migrations must expand, then contract in a later release: {bad}"


def test_grandfathered_migrations_exist():
    versions = [v for v, _ in db.MIGRATIONS]
    assert versions[:GRANDFATHERED_THROUGH] == list(range(1, GRANDFATHERED_THROUGH + 1))


@pytest.mark.parametrize("sql, expected", [
    ("DROP TABLE old_things;", ["DROP TABLE"]),
    ("ALTER TABLE rfis DROP COLUMN foo;", ["DROP COLUMN"]),
    ("ALTER TABLE rfis RENAME COLUMN a TO b;", ["RENAME"]),
    ("ALTER TABLE rfis RENAME TO rfis2;", ["RENAME"]),
    ("ALTER TABLE rfis ALTER COLUMN a SET NOT NULL;", ["ALTER ... SET NOT NULL"]),
    ("ALTER TABLE rfis ADD COLUMN a text NOT NULL;", ["ADD COLUMN ... NOT NULL without DEFAULT"]),
    ("ALTER TABLE rfis ADD COLUMN a text NOT NULL DEFAULT '', ADD COLUMN b int;", []),
    ("ALTER TABLE rfis ADD COLUMN IF NOT EXISTS a numeric(10, 2) DEFAULT 0 NOT NULL;", []),
    ("ALTER TABLE rfis ADD COLUMN a int, ADD COLUMN b int NOT NULL;",
     ["ADD COLUMN ... NOT NULL without DEFAULT"]),
    ("CREATE TABLE t (id int NOT NULL, x text NOT NULL); CREATE INDEX i ON t (x);", []),
    ("-- DROP TABLE in a comment only\nCREATE TABLE t (id int);", []),
    ("/* RENAME later */ ALTER TABLE t ADD COLUMN c text;", []),
])
def test_lint_catches_contracting_changes(sql, expected):
    assert problems(sql) == expected
