"""Which database the Postgres test variants may use (pure; `conftest.pytest_configure`).

The variants wipe their database, so they run only against a local host and never against the
app's own database (`PG_DB`). `PG_TEST_DB` comes from the environment, else from the env file
(`ENV_FILE`, else the repo root's `.env.local`, never the retired `.env`; the environment wins, as python-dotenv loads it). With -n (xdist)
the fast suite runs: an env-file `PG_TEST_DB` is then ignored, one set in the environment is a
usage error (the variants share one database and must run in one process)."""
from __future__ import annotations

import os
from collections.abc import Mapping

from dotenv import dotenv_values

from backend.settings import DEFAULT_PG_HOST, env_file_path, is_local_host, is_plain_db_name


class PgTestRefused(Exception):
    """The configuration would run the wiping test variants somewhere they must not run."""


def env_file_values(environ: Mapping, repo_root) -> dict:
    """The env file Settings would load (`ENV_FILE`, else `<repo_root>/.env.local`; never
    `.env`), read without touching the environment; {} when there is none."""
    path = env_file_path(environ, repo_root)
    return dict(dotenv_values(path)) if path and os.path.isfile(path) else {}


def _value(name: str, environ: Mapping, file_values: Mapping) -> str | None:
    for source in (environ, file_values):
        value = (source.get(name) or "").strip()
        if value:
            return value
    return None


def pg_test_db(environ: Mapping, file_values: Mapping, parallel: bool) -> str | None:
    """The test database name, or None for the fast suite. Raises `PgTestRefused`."""
    from_env = (environ.get("PG_TEST_DB") or "").strip()
    test_db = from_env or (file_values.get("PG_TEST_DB") or "").strip()
    if not test_db:
        return None
    if parallel:
        if from_env:
            raise PgTestRefused(
                "PG_TEST_DB is set: run the Postgres tests without -n (one process); "
                "use -n only for the fast suite with PG_TEST_DB unset")
        return None  # the env file's value is for one-process runs
    host = _value("PG_HOST", environ, file_values) or DEFAULT_PG_HOST
    if not is_local_host(host):
        raise PgTestRefused(
            f"PG_TEST_DB is set but PG_HOST {host!r} is not local: the Postgres tests wipe "
            "their database and run only against the local one (PG_HOST=localhost)")
    app_db = _value("PG_DB", environ, file_values) or "cadocmgr"
    for name, value in (("PG_TEST_DB", test_db), ("PG_DB", app_db)):
        if not is_plain_db_name(value):  # never echoed: a URI could carry a password
            raise PgTestRefused(f"{name} is not a plain database name (letters, digits, "
                                "underscores; not a connection string)")
    if test_db == app_db:
        raise PgTestRefused(
            f"PG_TEST_DB equals PG_DB ({test_db!r}): the tests wipe it; use the test database "
            "(cadocmgr_test)")
    return test_db
