"""Local PostgreSQL for tests and local sessions: `scripts/local_db_setup.py` and
`scripts/local_db_refresh.py` (run from the repo root; the user runs them, never the app).

setup: creates the login role `cadocmgr_app` (random password) and the databases `cadocmgr_dev` /
`cadocmgr_test` it owns on the local server, then writes them into `.env.local` (created from the
live settings, so the other keys carry over). It never modifies the retired `.env`: it only reads it
once, copying it verbatim to `.env.production` when that file is absent and `.env` points at Azure.
refresh: copies the live database (from `.env.production`, Entra token, read-only session) into the
local `cadocmgr_dev` (from `.env.local`) and deletes the copied ACC tokens and OAuth states (a local token refresh
would rotate the live refresh token and disconnect the live project).

Everything that decides something is a small pure function; the database, the PostgreSQL tools,
the password prompt and the Entra credential are passed in (tests replace them)."""
from __future__ import annotations

import argparse
import getpass as getpass_mod
import io
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from dotenv import dotenv_values
from dotenv.parser import parse_stream
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.settings import (
    DEFAULT_PG_HOST,
    DEFAULT_PG_PORT,
    LOCAL_ENV_FILE,
    PROD_ENV_FILE,
    RETIRED_ENV_FILE,
    is_local_host,
    is_plain_db_name,
    loopback_hostaddr,
)

APP_ROLE = "cadocmgr_app"
DEV_DB = "cadocmgr_dev"
TEST_DB = "cadocmgr_test"
SUPERUSER = "postgres"
LOCAL_HOST = "localhost"
PG_ROOT = r"C:\Program Files\PostgreSQL"
OLD_PROD_ENV_FILE = ".env.prod"  # the first layout's live settings: renamed by hand
# Never in the local file: it would let a local run reach the live database.
LOCAL_FORBIDDEN_KEYS = ("PG_ALLOW_REMOTE",)
SCHEMA = "public"  # the app's tables (always named with it: no search_path decides)
# Deleted from the local copy: tokens / OAuth states of the live ACC connection.
SCRUB_TABLES = ("acc_credentials", "oauth_states")
# Left out of the dump's data: the scrubbed tables plus the NYA cell locks (migration 24; their
# rows name the holders). pg_dump ignores a pattern that matches no table (no --strict-names),
# so a live database without migration 24 dumps fine. Not in SCRUB_TABLES: those must exist.
DUMP_EXCLUDE_DATA = (*SCRUB_TABLES, "cell_locks")
# Emptied after the restore when the table exists (a second line of defence, as the scrub).
CLEARED_IF_PRESENT = ("cell_locks",)
COUNT_TABLES = ("projects", "project_members", "rfis", "rfi_derived", "people", "views",
                "view_decisions", "review_decisions", "audit_log", "acc_identity",
                "acc_credentials", "oauth_states", "firm_people", "directory_people")

# A local copy keeps who is on the NYA list (access tests stay real: `left` is kept) but not
# their job, department, who changed their status or why they are inactive (R2.7 S11).
# `status_at` goes with `status_by` (the table's pair CHECK).
FIRM_SCRUB_SQL = (f"UPDATE {SCHEMA}.firm_people SET job_title = NULL, department = NULL,"
                  " status_by = NULL, status_at = NULL, entra_created_at = NULL,"
                  " firm_status = CASE WHEN firm_status = 'inactive' THEN 'active'"
                  " ELSE firm_status END")

_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.\-]*")


# ---------------------------------------------------------------------- pure helpers

def new_password() -> str:
    return secrets.token_urlsafe(24)


def local_env_values(port: int, password: str) -> dict[str, str]:
    """What setup writes into `.env.local` (other keys stay as they are)."""
    return {
        "PG_HOST": LOCAL_HOST,
        "PG_PORT": str(port),
        "PG_USER": APP_ROLE,
        "PG_PASSWORD": password,
        "PG_DB": DEV_DB,
        "PG_TEST_DB": TEST_DB,
        "APP_ENV": "dev",
        "TOKEN_ENC_ALLOW_PLAINTEXT": "1",
        "SYNC_EVERY_SECONDS": "0",
    }


def parse_env_text(text: str) -> dict[str, str | None]:
    return dict(dotenv_values(stream=io.StringIO(text)))


def update_env_text(text: str, values: Mapping[str, str], remove=()) -> str:
    """`text` (an env file) with each key of `values` set: every assignment of the key is
    replaced in place, a missing key is appended; every assignment of a key in `remove` is
    dropped. Other lines, comments (also commented-out assignments) and the line endings stay
    as they are.

    Works on python-dotenv's own bindings (its parser, the one Settings loads with), not on
    lines: a quoted key (`'PG_HOST'=x`) is the key PG_HOST, and a quoted multiline value is one
    binding (an assignment-looking line inside it is never rewritten); a line dotenv can not
    parse stays as it is (dotenv ignores it too)."""
    for key, value in values.items():
        if not _SAFE_VALUE.fullmatch(value):
            raise ValueError(f"{key}: value needs quoting; refusing to write it")
    newline = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    seen: set[str] = set()
    for binding in parse_stream(io.StringIO(text)):
        original = binding.original.string
        key = binding.key
        if key is not None and key in remove:
            continue
        if key is not None and key in values:
            ending = original[len(original.rstrip("\r\n")):]
            out.append(f"{key}={values[key]}{ending}")
            seen.add(key)
        else:
            out.append(original)
    missing = [k for k in values if k not in seen]
    if missing:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += newline
        out.extend(f"{k}={values[k]}{newline}" for k in missing)
    return "".join(out)


def needs_prod_copy(env_values: Mapping[str, str | None] | None, prod_exists: bool) -> bool:
    """Copy the retired `.env` verbatim to `.env.production`: only when `.env` exists, points
    at a remote host (the Azure default when PG_HOST is unset) and no `.env.production` is
    there yet (never overwrite it)."""
    if env_values is None or prod_exists:
        return False
    return not is_local_host(env_values.get("PG_HOST") or DEFAULT_PG_HOST)


def local_seed(local_text: str | None, prod_text: str | None,
               env_text: str | None) -> tuple[str, str | None]:
    """The text `.env.local` is written from, and the file it came from: an existing
    `.env.local` (only its local keys change), else `.env.production`, else the retired `.env`
    (so the non-database keys carry over), else empty."""
    for text, name in ((local_text, LOCAL_ENV_FILE), (prod_text, PROD_ENV_FILE),
                       (env_text, RETIRED_ENV_FILE)):
        if text is not None:
            return text, name
    return "", None


def pg_bin(tool: str, root: str | os.PathLike = PG_ROOT,
           which: Callable[[str], str | None] = shutil.which) -> str:
    """The newest `<root>\\<version>\\bin\\<tool>.exe`, else `tool` on PATH."""
    found = []
    base = Path(root)
    if base.is_dir():
        for d in base.iterdir():
            if not re.fullmatch(r"\d+(\.\d+)?", d.name):
                continue
            exe = d / "bin" / f"{tool}.exe"
            if exe.is_file():
                found.append((tuple(int(p) for p in d.name.split(".")), exe))
    if found:
        return str(max(found)[1])
    on_path = which(tool)
    if on_path:
        return on_path
    raise FileNotFoundError(f"{tool} not found under {root} or on PATH")


def role_sql(role: str, password: str, exists: bool) -> sql.Composed:
    verb = "ALTER" if exists else "CREATE"
    # CREATEDB: refresh drops and recreates the dev database as this role.
    return sql.SQL(verb + " ROLE {} WITH LOGIN CREATEDB PASSWORD {}").format(
        sql.Identifier(role), sql.Literal(password))


def _plain(dbname: str) -> str:
    if not is_plain_db_name(dbname):
        raise ValueError("not a plain database name")
    return dbname


def create_db_sql(dbname: str, owner: str) -> sql.Composed:
    return sql.SQL("CREATE DATABASE {} OWNER {}").format(
        sql.Identifier(_plain(dbname)), sql.Identifier(owner))


def owner_sql(dbname: str, owner: str) -> sql.Composed:
    return sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
        sql.Identifier(_plain(dbname)), sql.Identifier(owner))


def drop_db_sql(dbname: str) -> sql.Composed:
    return sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
        sql.Identifier(_plain(dbname)))


def delete_sql(table: str) -> sql.Composed:
    return sql.SQL("DELETE FROM {}").format(sql.Identifier(SCHEMA, table))


def count_sql(table: str) -> sql.Composed:
    return sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(SCHEMA, table))


def _read_text(path: Path) -> str | None:
    if not path.is_file():
        return None
    with open(path, encoding="utf-8-sig", newline="") as f:
        return f.read()


def _write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def local_conn_params(host: str, port: int, user: str, password: str, dbname: str) -> dict:
    """Every connection param of a local connection named: libpq (and psycopg) fill a missing
    one from PGHOSTADDR / PGHOST / PGPORT / PGUSER / PGDATABASE / PGOPTIONS or a PGSERVICE
    entry, which could point "localhost" at another server. `hostaddr` pins the loopback
    address; an explicit empty `options` overrides PGOPTIONS (libpq fills only unset params)."""
    return {"host": host, "hostaddr": loopback_hostaddr(host), "port": port, "user": user,
            "password": password, "dbname": dbname, "sslmode": "prefer", "options": ""}


def without_pg_env(base: Mapping[str, str]) -> dict[str, str]:
    """`base` without any `PG*` variable (any case): the PostgreSQL tools read PGHOSTADDR,
    PGSERVICE, PGPASSFILE... from the environment; only what we add may reach them."""
    return {k: v for k, v in base.items() if not k.upper().startswith("PG")}


def _default_connect(**kwargs):
    import psycopg

    return psycopg.connect(**kwargs)


# ---------------------------------------------------------------------- setup

def setup_main(argv: list[str] | None = None, *, root: Path | None = None,
               connect: Callable = _default_connect,
               getpass: Callable[[str], str] = getpass_mod.getpass,
               password_factory: Callable[[], str] = new_password,
               out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(
        prog="local_db_setup.py",
        description="Create the local role and databases and write them into .env.local"
                    " (the live settings stay in .env.production; .env is never modified).")
    ap.add_argument("--port", type=int, default=DEFAULT_PG_PORT,
                    help="local PostgreSQL port (default 5432)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, change nothing")
    args = ap.parse_args(argv)

    root = Path(root or Path.cwd())
    env_path, prod_path = root / RETIRED_ENV_FILE, root / PROD_ENV_FILE
    local_path = root / LOCAL_ENV_FILE
    env_text = _read_text(env_path)
    env_values = None if env_text is None else parse_env_text(env_text)
    prod_text = _read_text(prod_path)
    copy_prod = needs_prod_copy(env_values, prod_text is not None)
    local_text = _read_text(local_path)
    # after the copy `.env.production` holds `.env`'s text
    _, seed_from = local_seed(local_text, env_text if copy_prod else prod_text, env_text)
    keys = list(local_env_values(args.port, "x"))

    print(f"Local server: {LOCAL_HOST}:{args.port} (superuser {SUPERUSER})", file=out)
    print(f"Role {APP_ROLE} (login, new random password); databases {DEV_DB} and {TEST_DB}"
          f" owned by it", file=out)
    if copy_prod:
        print(f"{RETIRED_ENV_FILE} points at a remote database: copy it to {PROD_ENV_FILE}"
              f" (live settings kept for deliberate use; {RETIRED_ENV_FILE} itself is not"
              " changed)", file=out)
    elif prod_text is not None:
        print(f"{PROD_ENV_FILE} exists: kept as it is", file=out)
    elif (root / OLD_PROD_ENV_FILE).is_file():
        print(f"Found {OLD_PROD_ENV_FILE} (older layout): rename {OLD_PROD_ENV_FILE} to"
              f" {PROD_ENV_FILE} to keep the live settings for deliberate use", file=out)
    if local_text is not None:
        print(f"Update {LOCAL_ENV_FILE}: " + ", ".join(keys) + " (other keys unchanged)",
              file=out)
    else:
        origin = f"a copy of {seed_from}" if seed_from else "an empty file"
        print(f"Create {LOCAL_ENV_FILE} from {origin} (its other keys carry over) and set: "
              + ", ".join(keys), file=out)
    print(f"{LOCAL_ENV_FILE} never keeps " + ", ".join(LOCAL_FORBIDDEN_KEYS), file=out)
    if args.dry_run:
        print("Dry run: nothing changed.", file=out)
        return 0

    superuser_pw = getpass(f"Password of the local '{SUPERUSER}' user on port {args.port}: ")
    password = password_factory()
    try:
        conn = connect(**local_conn_params(LOCAL_HOST, args.port, SUPERUSER, superuser_pw,
                                           "postgres"), autocommit=True)
    except Exception as e:  # shown to the user; nothing changed yet
        print(f"Could not connect to the local server: {e}", file=out)
        return 1
    try:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s",
                              (APP_ROLE,)).fetchone() is not None
        conn.execute(role_sql(APP_ROLE, password, exists))
        print(f"Role {APP_ROLE}: {'password reset' if exists else 'created'}", file=out)
        for dbname in (DEV_DB, TEST_DB):
            if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                            (dbname,)).fetchone() is None:
                conn.execute(create_db_sql(dbname, APP_ROLE))
                print(f"Database {dbname}: created", file=out)
            else:
                conn.execute(owner_sql(dbname, APP_ROLE))
                print(f"Database {dbname}: exists (owner {APP_ROLE})", file=out)
    finally:
        conn.close()

    if copy_prod:
        shutil.copy2(env_path, prod_path)
        print(f"Copied {RETIRED_ENV_FILE} to {PROD_ENV_FILE}", file=out)
    seed, _ = local_seed(local_text, _read_text(prod_path), env_text)
    _write_text(local_path, update_env_text(seed, local_env_values(args.port, password),
                                            remove=LOCAL_FORBIDDEN_KEYS))
    print(f"{LOCAL_ENV_FILE} now points at {LOCAL_HOST}:{args.port}/{DEV_DB} (tests:"
          f" {TEST_DB}). Copy the live data in with scripts/local_db_refresh.py.", file=out)
    if env_path.is_file():
        print(f"{RETIRED_ENV_FILE} is no longer read: check {LOCAL_ENV_FILE} and"
              f" {PROD_ENV_FILE}, then delete {RETIRED_ENV_FILE}.", file=out)
    return 0


# ---------------------------------------------------------------------- refresh

class Refused(Exception):
    """The configuration does not allow the refresh; nothing was changed."""


_PLAIN_HOST = re.compile(r"[A-Za-z0-9:][A-Za-z0-9.:\-]*")


def _shown_host(host: str) -> str:
    """`host` for a message, unless it looks like a connection string (could hold a password)."""
    return repr(host) if _PLAIN_HOST.fullmatch(host) else "a value that is not a plain host name"


def refresh_plan(local: Mapping[str, str | None], live: Mapping[str, str | None]) -> dict:
    """Target (local, from `.env.local`) and source (live, from `.env.production`) settings.
    Raises `Refused` unless the target is local and the source is a remote (Entra) host."""
    host = (local.get("PG_HOST") or DEFAULT_PG_HOST).strip()
    if not is_local_host(host):
        raise Refused(f"{LOCAL_ENV_FILE} points at {_shown_host(host)}, not a local database:"
                      " run scripts/local_db_setup.py first; the refresh only writes locally")
    for key in ("PG_USER", "PG_PASSWORD", "PG_DB"):
        if not (local.get(key) or "").strip():
            raise Refused(f"{LOCAL_ENV_FILE} has no {key}: run scripts/local_db_setup.py first")
    # never a URI / key=value string (pg_restore / pg_dump -d would read it as connection
    # params) and never echoed (it could carry a password)
    if not is_plain_db_name(local["PG_DB"].strip()):
        raise Refused(f"{LOCAL_ENV_FILE}: PG_DB is not a plain database name (letters, digits,"
                      " underscores; not a connection string)")
    if not is_plain_db_name((live.get("PG_DB") or "cadocmgr").strip()):
        raise Refused(f"{PROD_ENV_FILE}: PG_DB is not a plain database name (letters, digits,"
                      " underscores; not a connection string)")
    live_host = (live.get("PG_HOST") or DEFAULT_PG_HOST).strip()
    if not _PLAIN_HOST.fullmatch(live_host):
        raise Refused(f"{PROD_ENV_FILE}: PG_HOST is not a plain host name (not a connection"
                      " string)")
    if is_local_host(live_host):
        raise Refused(f"{PROD_ENV_FILE} points at a local host ({live_host!r}): it must hold"
                      " the live (Azure) settings")
    if (live.get("PG_PASSWORD") or "").strip():
        raise Refused(f"{PROD_ENV_FILE} has PG_PASSWORD: the live database takes Entra tokens"
                      " only; remove it")
    if not (live.get("PG_USER") or "").strip():
        raise Refused(f"{PROD_ENV_FILE} has no PG_USER (your Entra user)")
    return {
        "local": {"host": host, "port": int(local.get("PG_PORT") or DEFAULT_PG_PORT),
                  "user": local["PG_USER"].strip(), "password": local["PG_PASSWORD"].strip(),
                  "db": local["PG_DB"].strip()},
        "live": {"host": live_host, "port": int(live.get("PG_PORT") or DEFAULT_PG_PORT),
                 "user": live["PG_USER"].strip(),
                 "db": (live.get("PG_DB") or "cadocmgr").strip()},
    }


def dump_command(pg_dump: str, live: Mapping, path: str) -> list[str]:
    # The live ACC tokens, OAuth states and cell locks never leave the server: their rows are
    # left out of the dump (an interrupted refresh can not leave them locally); the
    # post-restore scrub stays as the second line of defence.
    return [pg_dump, "-Fc", "-w", "-h", live["host"], "-p", str(live["port"]),
            "-U", live["user"], "-d", live["db"],
            *(f"--exclude-table-data={SCHEMA}.{t}" for t in DUMP_EXCLUDE_DATA), "-f", path]


def dump_env(base: Mapping[str, str], token: str) -> dict[str, str]:
    env = without_pg_env(base)
    env.update({"PGPASSWORD": token, "PGSSLMODE": "require",
                "PGOPTIONS": "-c default_transaction_read_only=on"})
    return env


def restore_command(pg_restore: str, local: Mapping, path: str) -> list[str]:
    # --no-privileges: the live grants name Azure roles that do not exist locally.
    # -d: a connection string naming every param (hostaddr pinned to loopback); the password
    # rides in the environment.
    conninfo = make_conninfo(host=local["host"], hostaddr=loopback_hostaddr(local["host"]),
                             port=local["port"], user=local["user"], dbname=local["db"],
                             sslmode="prefer")
    return [pg_restore, "--no-owner", "--no-privileges", "--role", local["user"], "-w",
            "-d", conninfo, path]


def restore_env(base: Mapping[str, str], password: str) -> dict[str, str]:
    env = without_pg_env(base)
    env["PGPASSWORD"] = password
    return env


def _local_params(local: Mapping, dbname: str) -> dict:
    return local_conn_params(local["host"], local["port"], local["user"], local["password"],
                             dbname)


def _default_token() -> str:
    from azure.identity import DefaultAzureCredential

    from backend.db import PG_SCOPE

    return DefaultAzureCredential().get_token(PG_SCOPE).token


def refresh_main(argv: list[str] | None = None, *, root: Path | None = None,
                 connect: Callable = _default_connect,
                 run: Callable = subprocess.run,
                 token: Callable[[], str] = _default_token,
                 ask: Callable[[str], str] = input,
                 tool: Callable[[str], str] = pg_bin,
                 environ: Mapping[str, str] | None = None,
                 out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(
        prog="local_db_refresh.py",
        description="Copy the live database (.env.production) into the local dev database"
                    " (.env.local).")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = ap.parse_args(argv)

    root = Path(root or Path.cwd())
    environ = dict(os.environ if environ is None else environ)
    local_text = _read_text(root / LOCAL_ENV_FILE)
    live_text = _read_text(root / PROD_ENV_FILE)
    try:
        if local_text is None:
            raise Refused(f"no {LOCAL_ENV_FILE}: run scripts/local_db_setup.py first")
        if live_text is None:
            raise Refused(f"no {PROD_ENV_FILE}: it holds the live settings to copy from")
        plan = refresh_plan(parse_env_text(local_text), parse_env_text(live_text))
    except Refused as e:
        print(f"Refused: {e}", file=out)
        return 2
    local, live = plan["local"], plan["live"]
    target = f"{local['host']}:{local['port']}/{local['db']}"
    print(f"Copy live {live['host']}/{live['db']} (read-only, as {live['user']})"
          f" -> local {target}", file=out)
    print(f"The local database {local['db']} is dropped and recreated; the copied ACC tokens"
          " and OAuth states are deleted.", file=out)
    if not args.yes and ask(f"Replace local {local['db']}? Type 'yes': ").strip().lower() \
            != "yes":
        print("Cancelled: nothing changed.", file=out)
        return 1

    try:
        pg_dump, pg_restore = tool("pg_dump"), tool("pg_restore")
    except FileNotFoundError as e:
        print(f"Refused: {e}", file=out)
        return 2
    workdir = tempfile.mkdtemp(prefix="cadocmgr-refresh-")
    dump_path = os.path.join(workdir, "live.dump")
    try:
        print(f"Dumping with {pg_dump} ...", file=out)
        done = run(dump_command(pg_dump, live, dump_path), env=dump_env(environ, token()),
                   capture_output=True, text=True)
        if done.returncode != 0:
            print(f"pg_dump failed (exit {done.returncode}); the local database is unchanged:"
                  f"\n{done.stderr}", file=out)
            return 1

        admin = connect(**_local_params(local, "postgres"), autocommit=True)
        try:
            admin.execute(drop_db_sql(local["db"]))
            admin.execute(create_db_sql(local["db"], local["user"]))
        finally:
            admin.close()
        print(f"Recreated {local['db']}; restoring with {pg_restore} ...", file=out)
        restored = run(restore_command(pg_restore, local, dump_path),
                       env=restore_env(environ, local["password"]),
                       capture_output=True, text=True)
        restore_ok = restored.returncode == 0
        if not restore_ok:
            print(f"pg_restore reported errors (exit {restored.returncode}):\n"
                  f"{restored.stderr}", file=out)

        try:
            counts = _scrub_and_count(connect, local)
        except Exception as e:  # never leave live tokens in a local copy
            print(f"Could not delete the copied ACC tokens ({e}); dropping {local['db']} so"
                  " no local run can use them. Fix the problem and run the refresh again.",
                  file=out)
            admin = connect(**_local_params(local, "postgres"), autocommit=True)
            try:
                admin.execute(drop_db_sql(local["db"]))
            finally:
                admin.close()
            return 1
        print("Deleted the copied ACC tokens and OAuth states. Rows per table:", file=out)
        for table, n in counts:
            print(f"  {table}: {n}", file=out)
        return 0 if restore_ok else 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _scrub_and_count(connect: Callable, local: Mapping) -> list[tuple[str, int]]:
    """Delete the token / OAuth state rows and any cell lock rows (schema-qualified: no
    search_path decides which tables) and count the main tables. Fails closed (raises; the caller drops the copy) when
    a token table is missing or still has rows."""
    conn = connect(**_local_params(local, local["db"]))
    try:
        def exists(table):
            return conn.execute("SELECT to_regclass(%s::text)",
                                (f"{SCHEMA}.{table}",)).fetchone()[0] is not None

        missing = [t for t in SCRUB_TABLES if not exists(t)]
        if missing:
            raise RuntimeError(f"table {', '.join(f'{SCHEMA}.{t}' for t in missing)} not"
                               " found in the restored copy")
        for table in SCRUB_TABLES:
            conn.execute(delete_sql(table))
        for table in CLEARED_IF_PRESENT:  # absent before migration 24: nothing to clear
            if exists(table):
                conn.execute(delete_sql(table))
        if exists("firm_people"):  # migration 25: employment details stay on the live server
            conn.execute(FIRM_SCRUB_SQL)
        conn.commit()
        counts = [(t, conn.execute(count_sql(t)).fetchone()[0])
                  for t in COUNT_TABLES if exists(t)]
        left = [t for t, n in counts if t in SCRUB_TABLES and n]
        if left:
            raise RuntimeError(f"rows left in {', '.join(f'{SCHEMA}.{t}' for t in left)}")
        return counts
    finally:
        conn.close()
