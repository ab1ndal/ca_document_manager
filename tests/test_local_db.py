"""scripts/local_db_setup.py + local_db_refresh.py (backend/local_db.py): pure helpers and both
flows with a fake connection, fake tools and a fake token. No database, no network."""
from __future__ import annotations

import io
import os
from types import SimpleNamespace

import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from backend import local_db as ldb
from backend.settings import DEFAULT_PG_HOST


def _text(q) -> str:
    return q.as_string(None) if isinstance(q, sql.Composable) else q


# ---------------------------------------------------------------------- env file rewrite

def test_update_env_replaces_in_place_and_appends():
    text = ("# live settings\n"
            "APS_CLIENT_ID=cid\n"
            "PG_HOST=nya.postgres.database.azure.com\n"
            "# PG_DB=commented_out\n"
            "PG_DB=cadocmgr\n"
            "\n"
            "FIRM_ADMINS=a@x.com\n")
    out = ldb.update_env_text(text, {"PG_HOST": "localhost", "PG_DB": "cadocmgr_dev",
                                     "PG_PORT": "5433"})
    assert out == ("# live settings\n"
                   "APS_CLIENT_ID=cid\n"
                   "PG_HOST=localhost\n"
                   "# PG_DB=commented_out\n"
                   "PG_DB=cadocmgr_dev\n"
                   "\n"
                   "FIRM_ADMINS=a@x.com\n"
                   "PG_PORT=5433\n")


def test_update_env_keeps_crlf_and_handles_no_final_newline():
    text = "A=1\r\nPG_HOST=remote\r\nB=2"
    out = ldb.update_env_text(text, {"PG_HOST": "localhost", "C": "3"})
    assert out == "A=1\r\nPG_HOST=localhost\r\nB=2\r\nC=3\r\n"


def test_update_env_export_spaces_and_duplicates():
    text = "export PG_HOST = a\nPG_HOST=b\nPG_HOSTX=keep\n"
    out = ldb.update_env_text(text, {"PG_HOST": "localhost"})
    assert out == "PG_HOST=localhost\nPG_HOST=localhost\nPG_HOSTX=keep\n"


def test_update_env_quoted_keys_are_replaced_and_removed():
    """python-dotenv reads `'PG_HOST'=x` as PG_HOST: the rewrite must see it too, else the
    live host (or PG_ALLOW_REMOTE) would survive in .env.local."""
    text = "'PG_HOST'=remote.example\n'PG_ALLOW_REMOTE'=1\nA=1\n"
    out = ldb.update_env_text(text, {"PG_HOST": "localhost"}, remove=("PG_ALLOW_REMOTE",))
    assert out == "PG_HOST=localhost\nA=1\n"
    assert ldb.parse_env_text(out) == {"PG_HOST": "localhost", "A": "1"}
    # dotenv reads a double-quoted key with its quotes (another key): left as it is, and
    # never read as PG_ALLOW_REMOTE
    text = "\"PG_ALLOW_REMOTE\"=1\n"
    out = ldb.update_env_text(text, {}, remove=("PG_ALLOW_REMOTE",))
    assert "PG_ALLOW_REMOTE" not in ldb.parse_env_text(out)


def test_update_env_leaves_multiline_values_alone():
    """An assignment-looking line inside a quoted multiline value is part of that value."""
    text = ("NOTE='first\r\nPG_HOST=evil\r\nPG_ALLOW_REMOTE=1\r\nlast'\r\n"
            "PG_HOST=remote\r\n")
    out = ldb.update_env_text(text, {"PG_HOST": "localhost"}, remove=("PG_ALLOW_REMOTE",))
    assert out == ("NOTE='first\r\nPG_HOST=evil\r\nPG_ALLOW_REMOTE=1\r\nlast'\r\n"
                   "PG_HOST=localhost\r\n")
    values = ldb.parse_env_text(out)
    assert values["PG_HOST"] == "localhost" and "PG_ALLOW_REMOTE" not in values
    # a multiline value of a key we set is replaced as a whole
    out = ldb.update_env_text("PG_HOST='a\nB=2'\nC=3\n", {"PG_HOST": "localhost"})
    assert out == "PG_HOST=localhost\nC=3\n"


def test_update_env_empty_file():
    assert ldb.update_env_text("", {"A": "1", "B": "2"}) == "A=1\nB=2\n"


def test_update_env_refuses_values_needing_quotes():
    for bad in ("a b", "x#y", 'q"', "l\nm", "trailing\n"):
        with pytest.raises(ValueError):
            ldb.update_env_text("", {"K": bad})


def test_update_env_result_parses_back():
    pw = ldb.new_password()
    out = ldb.update_env_text("X=1\n", ldb.local_env_values(5433, pw))
    values = ldb.parse_env_text(out)
    assert values["X"] == "1" and values["PG_PASSWORD"] == pw
    assert values["PG_HOST"] == "localhost" and values["PG_PORT"] == "5433"
    assert values["PG_USER"] == "cadocmgr_app" and values["PG_DB"] == "cadocmgr_dev"
    assert values["PG_TEST_DB"] == "cadocmgr_test" and values["APP_ENV"] == "dev"
    assert values["TOKEN_ENC_ALLOW_PLAINTEXT"] == "1" and values["SYNC_EVERY_SECONDS"] == "0"


def test_update_env_removes_keys():
    text = "A=1\nPG_ALLOW_REMOTE=1\n# PG_ALLOW_REMOTE=1\nexport PG_ALLOW_REMOTE = yes\nB=2"
    out = ldb.update_env_text(text, {"A": "3"}, remove=("PG_ALLOW_REMOTE",))
    assert out == "A=3\n# PG_ALLOW_REMOTE=1\nB=2"
    assert ldb.update_env_text("A=1\n", {}, remove=("B",)) == "A=1\n"


def test_new_password_is_random_and_url_safe():
    a, b = ldb.new_password(), ldb.new_password()
    assert a != b and len(a) >= 32
    ldb.update_env_text("", {"PG_PASSWORD": a})  # safe to write unquoted


# ---------------------------------------------------------------------- env file names / rules

def test_env_file_names():
    assert (ldb.LOCAL_ENV_FILE, ldb.PROD_ENV_FILE, ldb.RETIRED_ENV_FILE) == (
        ".env.local", ".env.production", ".env")


def test_needs_prod_copy():
    remote = {"PG_HOST": "nya.postgres.database.azure.com"}
    assert ldb.needs_prod_copy(remote, prod_exists=False)
    assert not ldb.needs_prod_copy(remote, prod_exists=True)  # never overwrite it
    assert ldb.needs_prod_copy({}, prod_exists=False)  # unset host = the Azure default
    assert not ldb.needs_prod_copy({"PG_HOST": "localhost"}, prod_exists=False)
    assert not ldb.needs_prod_copy(None, prod_exists=False)  # no .env at all


def test_local_seed_source():
    # an existing .env.local is only updated
    assert ldb.local_seed("L=1\n", "P=1\n", "E=1\n") == ("L=1\n", ".env.local")
    # else the live settings, else the old .env, else nothing
    assert ldb.local_seed(None, "P=1\n", "E=1\n") == ("P=1\n", ".env.production")
    assert ldb.local_seed(None, None, "E=1\n") == ("E=1\n", ".env")
    assert ldb.local_seed(None, None, None) == ("", None)


# ---------------------------------------------------------------------- SQL / naming

def test_role_sql_quotes_identifier_and_literal():
    assert _text(ldb.role_sql("cadocmgr_app", "p'w", exists=False)) == (
        "CREATE ROLE \"cadocmgr_app\" WITH LOGIN CREATEDB PASSWORD 'p''w'")
    assert _text(ldb.role_sql('od"d', "pw", exists=True)).startswith('ALTER ROLE "od""d" ')


def test_database_sql():
    assert _text(ldb.create_db_sql("cadocmgr_dev", "cadocmgr_app")) == (
        'CREATE DATABASE "cadocmgr_dev" OWNER "cadocmgr_app"')
    assert _text(ldb.owner_sql("cadocmgr_test", "cadocmgr_app")) == (
        'ALTER DATABASE "cadocmgr_test" OWNER TO "cadocmgr_app"')
    assert _text(ldb.drop_db_sql("cadocmgr_dev")) == (
        'DROP DATABASE IF EXISTS "cadocmgr_dev" WITH (FORCE)')
    assert _text(ldb.delete_sql("acc_credentials")) == 'DELETE FROM "public"."acc_credentials"'


def test_names():
    assert (ldb.APP_ROLE, ldb.DEV_DB, ldb.TEST_DB) == (
        "cadocmgr_app", "cadocmgr_dev", "cadocmgr_test")
    assert set(ldb.SCRUB_TABLES) == {"acc_credentials", "oauth_states"}


# ---------------------------------------------------------------------- pg_bin

def _fake_install(tmp_path, versions, tool="pg_dump"):
    for v in versions:
        d = tmp_path / v / "bin"
        d.mkdir(parents=True)
        (d / f"{tool}.exe").write_text("")
    return tmp_path


def test_pg_bin_picks_newest_version(tmp_path):
    root = _fake_install(tmp_path, ["9.6", "16", "18"])
    (tmp_path / "data").mkdir()  # not a version
    assert ldb.pg_bin("pg_dump", root, which=lambda t: None) == str(
        tmp_path / "18" / "bin" / "pg_dump.exe")


def test_pg_bin_skips_versions_without_the_tool(tmp_path):
    root = _fake_install(tmp_path, ["16"])
    (tmp_path / "18" / "bin").mkdir(parents=True)
    assert ldb.pg_bin("pg_dump", root, which=lambda t: None).endswith(
        os.path.join("16", "bin", "pg_dump.exe"))


def test_pg_bin_falls_back_to_path(tmp_path):
    assert ldb.pg_bin("pg_restore", tmp_path / "none", which=lambda t: "/usr/bin/" + t) == (
        "/usr/bin/pg_restore")
    with pytest.raises(FileNotFoundError):
        ldb.pg_bin("pg_restore", tmp_path / "none", which=lambda t: None)


# ---------------------------------------------------------------------- fake database

class FakeConn:
    def __init__(self, log, kwargs, roles=(), databases=(), tables=(), fail_on=None,
                 deletes_ignored=False, deleted=None):
        self.log, self.kwargs = log, kwargs
        self.roles, self.databases, self.tables = set(roles), set(databases), set(tables)
        self.fail_on = fail_on
        self.deletes_ignored = deletes_ignored  # a DELETE that leaves rows behind
        self.deleted = deleted if deleted is not None else set()
        self.closed = False
        self.committed = False

    def execute(self, query, params=None):
        q = _text(query)
        self.log.append((self.kwargs.get("dbname"), q))
        if self.fail_on and self.fail_on in q:
            raise RuntimeError("boom")
        if "FROM pg_roles" in q:
            return SimpleNamespace(fetchone=lambda: (1,) if params[0] in self.roles else None)
        if "FROM pg_database" in q:
            return SimpleNamespace(
                fetchone=lambda: (1,) if params[0] in self.databases else None)
        if "to_regclass" in q:  # only schema-qualified names resolve (no search_path)
            name = params[0]
            found = name.startswith("public.") and name[len("public."):] in self.tables
            return SimpleNamespace(fetchone=lambda: (name if found else None,))
        if q.startswith("DELETE FROM") and not self.deletes_ignored:
            self.deleted.add(q.split(".")[-1].strip('"'))
        if q.startswith("SELECT count(*)"):
            table = q.split(".")[-1].strip('"')
            return SimpleNamespace(fetchone=lambda: (0 if table in self.deleted else 7,))
        return SimpleNamespace(fetchone=lambda: None)

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


class FakeConnect:
    def __init__(self, **state):
        self.state = state
        self.calls = []
        self.log = []
        self.conns = []
        self.deleted = set()

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        conn = FakeConn(self.log, kwargs, deleted=self.deleted, **self.state)
        self.conns.append(conn)
        return conn


# ---------------------------------------------------------------------- setup flow

REMOTE_ENV = ("# live\nPG_HOST=nya.postgres.database.azure.com\nPG_USER=me@x.com\nAPS_CLIENT_ID=c\n"
              "TOKEN_ENC_KEYS=k1\nFIRM_ADMINS=a@x.com\nPG_ALLOW_REMOTE=1\n")
LOCAL_KEYS = {"PG_HOST", "PG_PORT", "PG_USER", "PG_PASSWORD", "PG_DB", "PG_TEST_DB", "APP_ENV",
              "TOKEN_ENC_ALLOW_PLAINTEXT", "SYNC_EVERY_SECONDS"}


def _setup(tmp_path, argv, connect=None, pw="fixed-pw_123"):
    out = io.StringIO()
    connect = connect or FakeConnect()
    asked = []
    rc = ldb.setup_main(argv, root=tmp_path, connect=connect,
                        getpass=lambda prompt: asked.append(prompt) or "super-secret",
                        password_factory=lambda: pw, out=out)
    return rc, out.getvalue(), connect, asked


def _read(tmp_path, name):
    return (tmp_path / name).read_text(encoding="utf-8")


def test_setup_dry_run_changes_nothing(tmp_path):
    (tmp_path / ".env").write_text(REMOTE_ENV, encoding="utf-8")
    rc, out, connect, asked = _setup(tmp_path, ["--dry-run", "--port", "5433"])
    assert rc == 0 and not connect.calls and not asked
    assert ".env.production" in out and ".env.local" in out
    assert "5433" in out and "Dry run" in out
    assert _read(tmp_path, ".env") == REMOTE_ENV
    assert not (tmp_path / ".env.production").exists()
    assert not (tmp_path / ".env.local").exists()


def test_setup_creates_role_and_dbs_copies_prod_and_writes_local(tmp_path):
    (tmp_path / ".env").write_text(REMOTE_ENV, encoding="utf-8")
    rc, out, connect, asked = _setup(tmp_path, ["--port", "5433"])
    assert rc == 0 and len(asked) == 1
    (call,) = connect.calls
    assert call == {"host": "localhost", "hostaddr": "127.0.0.1", "port": 5433,
                    "user": "postgres", "password": "super-secret", "dbname": "postgres",
                    "sslmode": "prefer", "options": "", "autocommit": True}
    statements = [q for _, q in connect.log]
    assert 'CREATE ROLE "cadocmgr_app" WITH LOGIN CREATEDB PASSWORD \'fixed-pw_123\'' in statements
    assert 'CREATE DATABASE "cadocmgr_dev" OWNER "cadocmgr_app"' in statements
    assert 'CREATE DATABASE "cadocmgr_test" OWNER "cadocmgr_app"' in statements
    assert connect.conns[0].closed
    # .env is never modified; the live settings are copied verbatim to .env.production
    assert _read(tmp_path, ".env") == REMOTE_ENV
    assert _read(tmp_path, ".env.production") == REMOTE_ENV
    assert "Copied .env to .env.production" in out
    # .env.local starts from the live settings: the other keys carry over
    text = _read(tmp_path, ".env.local")
    values = ldb.parse_env_text(text)
    assert text.startswith("# live\n")
    assert values["PG_HOST"] == "localhost" and values["PG_PORT"] == "5433"
    assert values["PG_PASSWORD"] == "fixed-pw_123" and values["PG_USER"] == "cadocmgr_app"
    assert values["PG_DB"] == "cadocmgr_dev" and values["PG_TEST_DB"] == "cadocmgr_test"
    assert values["APP_ENV"] == "dev" and values["SYNC_EVERY_SECONDS"] == "0"
    assert values["APS_CLIENT_ID"] == "c" and values["TOKEN_ENC_KEYS"] == "k1"
    assert values["FIRM_ADMINS"] == "a@x.com"
    assert "PG_ALLOW_REMOTE" not in values
    # the old .env may go now
    assert "delete .env" in out
    # neither password is ever printed
    assert "fixed-pw_123" not in out and "super-secret" not in out


def test_setup_seeds_local_from_existing_production_not_env(tmp_path):
    (tmp_path / ".env").write_text("APS_CLIENT_ID=from_env\n", encoding="utf-8")
    prod = "PG_HOST=nya.example.com\nPG_USER=me@x.com\nAPS_CLIENT_ID=from_prod\n"
    (tmp_path / ".env.production").write_text(prod, encoding="utf-8")
    rc, out, _, _ = _setup(tmp_path, [])
    assert rc == 0 and ".env.production exists: kept" in out
    assert _read(tmp_path, ".env.production") == prod  # never gets PG_PASSWORD / PG_TEST_DB
    assert _read(tmp_path, ".env") == "APS_CLIENT_ID=from_env\n"
    values = ldb.parse_env_text(_read(tmp_path, ".env.local"))
    assert values["APS_CLIENT_ID"] == "from_prod" and values["PG_HOST"] == "localhost"


def test_setup_rerun_only_updates_local_keys(tmp_path):
    (tmp_path / ".env.production").write_text("PG_HOST=older\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text(
        "# mine\nAPS_CLIENT_ID=keep\nPG_PORT=5433\nPG_PASSWORD=old\nPG_ALLOW_REMOTE=1\n",
        encoding="utf-8")
    connect = FakeConnect(roles={"cadocmgr_app"}, databases={"cadocmgr_dev", "cadocmgr_test"})
    rc, out, connect, _ = _setup(tmp_path, [], connect=connect)
    assert rc == 0
    statements = [q for _, q in connect.log]
    assert not any(q.startswith(("CREATE ROLE", "CREATE DATABASE")) for q in statements)
    assert any(q.startswith('ALTER ROLE "cadocmgr_app"') for q in statements)
    assert 'ALTER DATABASE "cadocmgr_dev" OWNER TO "cadocmgr_app"' in statements
    assert _read(tmp_path, ".env.production") == "PG_HOST=older\n"
    assert not (tmp_path / ".env").exists()  # never created
    text = _read(tmp_path, ".env.local")
    values = ldb.parse_env_text(text)
    assert text.startswith("# mine\nAPS_CLIENT_ID=keep\n")
    assert values["PG_PORT"] == "5432" and values["PG_PASSWORD"] == "fixed-pw_123"
    assert set(values) == LOCAL_KEYS | {"APS_CLIENT_ID"}  # PG_ALLOW_REMOTE removed


def test_setup_local_env_is_not_copied_to_production(tmp_path):
    (tmp_path / ".env").write_text("PG_HOST=localhost\nPG_PASSWORD=old\nX=1\n", encoding="utf-8")
    rc, _, _, _ = _setup(tmp_path, [])
    assert rc == 0 and not (tmp_path / ".env.production").exists()
    assert _read(tmp_path, ".env") == "PG_HOST=localhost\nPG_PASSWORD=old\nX=1\n"
    values = ldb.parse_env_text(_read(tmp_path, ".env.local"))
    assert values["PG_PASSWORD"] == "fixed-pw_123" and values["X"] == "1"


def test_setup_without_any_env_file(tmp_path):
    rc, _, _, _ = _setup(tmp_path, [])
    assert rc == 0 and not (tmp_path / ".env.production").exists()
    assert not (tmp_path / ".env").exists()
    assert set(ldb.parse_env_text(_read(tmp_path, ".env.local"))) == LOCAL_KEYS


def test_setup_points_at_older_env_prod(tmp_path):
    (tmp_path / ".env.prod").write_text("PG_HOST=nya.example.com\n", encoding="utf-8")
    rc, out, _, _ = _setup(tmp_path, ["--dry-run"])
    assert rc == 0 and "rename .env.prod to .env.production" in out


def test_setup_connect_failure_changes_no_file(tmp_path):
    (tmp_path / ".env").write_text(REMOTE_ENV, encoding="utf-8")

    def refuse(**kwargs):
        raise OSError("password authentication failed")

    rc, out, _, _ = _setup(tmp_path, [], connect=refuse)
    assert rc == 1 and "password authentication failed" in out
    assert _read(tmp_path, ".env") == REMOTE_ENV
    assert not (tmp_path / ".env.production").exists()
    assert not (tmp_path / ".env.local").exists()


# ---------------------------------------------------------------------- refresh plan

LOCAL_ENV = ("PG_HOST=localhost\nPG_PORT=5433\nPG_USER=cadocmgr_app\nPG_PASSWORD=lpw\n"
             "PG_DB=cadocmgr_dev\n")
PROD_ENV = "PG_HOST=nya.postgres.database.azure.com\nPG_USER=me@x.com\nPG_DB=cadocmgr\n"


def test_refresh_plan():
    plan = ldb.refresh_plan(ldb.parse_env_text(LOCAL_ENV), ldb.parse_env_text(PROD_ENV))
    assert plan["local"] == {"host": "localhost", "port": 5433, "user": "cadocmgr_app",
                             "password": "lpw", "db": "cadocmgr_dev"}
    assert plan["live"] == {"host": "nya.postgres.database.azure.com", "port": 5432,
                            "user": "me@x.com", "db": "cadocmgr"}
    plan = ldb.refresh_plan(ldb.parse_env_text(LOCAL_ENV), {"PG_USER": "me@x.com"})
    assert plan["live"]["host"] == DEFAULT_PG_HOST and plan["live"]["db"] == "cadocmgr"


@pytest.mark.parametrize("local,live,match", [
    (PROD_ENV, PROD_ENV, "not a local database"),
    ("PG_USER=u\nPG_PASSWORD=p\nPG_DB=d\n", PROD_ENV, "not a local database"),  # Azure default
    ("PG_HOST=localhost\nPG_USER=u\nPG_DB=d\n", PROD_ENV, "PG_PASSWORD"),
    (LOCAL_ENV, LOCAL_ENV, "local host"),
    (LOCAL_ENV, PROD_ENV + "PG_PASSWORD=x\n", "Entra"),
    (LOCAL_ENV, "PG_HOST=nya.example.com\n", "PG_USER"),
])
def test_refresh_plan_refusals(local, live, match):
    with pytest.raises(ldb.Refused, match=match):
        ldb.refresh_plan(ldb.parse_env_text(local), ldb.parse_env_text(live))


# inherited libpq variables that could redirect a connection (any case: Windows ignores it)
PG_INHERITED = {"PGHOSTADDR": "10.0.0.9", "PGHOST": "evil", "PGPORT": "1", "PGDATABASE": "x",
                "PGUSER": "x", "PGSERVICE": "s", "PGSERVICEFILE": "f", "PGPASSFILE": "f",
                "PGSSLROOTCERT": "c", "PgTarget_Session_Attrs": "any"}


def test_dump_is_read_only_with_the_token():
    live = {"host": "h.example", "port": 5432, "user": "me@x.com", "db": "cadocmgr"}
    cmd = ldb.dump_command("pg_dump.exe", live, "out.dump")
    assert cmd[:3] == ["pg_dump.exe", "-Fc", "-w"]
    assert cmd[cmd.index("-h") + 1] == "h.example" and cmd[cmd.index("-f") + 1] == "out.dump"
    # the live tokens / OAuth states never reach the dump (schema kept, rows left out)
    assert "--exclude-table-data=public.acc_credentials" in cmd
    assert "--exclude-table-data=public.oauth_states" in cmd
    env = ldb.dump_env({"PATH": "p", "PGPASSWORD": "stale", **PG_INHERITED}, "tok")
    assert env == {"PATH": "p", "PGPASSWORD": "tok", "PGSSLMODE": "require",
                   "PGOPTIONS": "-c default_transaction_read_only=on"}


def test_restore_command_and_env():
    local = {"host": "localhost", "port": 5433, "user": "cadocmgr_app", "password": "lpw",
             "db": "cadocmgr_dev"}
    cmd = ldb.restore_command("pg_restore.exe", local, "x.dump")
    assert "--no-owner" in cmd and "--no-privileges" in cmd
    assert cmd[cmd.index("--role") + 1] == "cadocmgr_app"
    assert cmd[-1] == "x.dump"
    # every connection param on the command line, hostaddr pinned to loopback
    assert conninfo_to_dict(cmd[cmd.index("-d") + 1]) == {
        "host": "localhost", "hostaddr": "127.0.0.1", "port": "5433", "user": "cadocmgr_app",
        "dbname": "cadocmgr_dev", "sslmode": "prefer"}
    assert "lpw" not in " ".join(cmd)  # the password rides in the environment
    env = ldb.restore_env({"PATH": "p", "PGOPTIONS": "-c x=1", "PGSSLMODE": "require",
                           **PG_INHERITED}, "lpw")
    assert env == {"PATH": "p", "PGPASSWORD": "lpw"}


def test_restore_command_pins_ipv6_loopback():
    local = {"host": "::1", "port": 5432, "user": "u", "password": "p", "db": "d"}
    cmd = ldb.restore_command("pg_restore.exe", local, "x.dump")
    assert conninfo_to_dict(cmd[cmd.index("-d") + 1])["hostaddr"] == "::1"


# ---------------------------------------------------------------------- refresh flow

class FakeRun:
    def __init__(self, dump_rc=0, restore_rc=0):
        self.dump_rc, self.restore_rc = dump_rc, restore_rc
        self.calls = []

    def __call__(self, cmd, env=None, capture_output=None, text=None):
        self.calls.append((cmd, env))
        if "-Fc" in cmd:
            path = cmd[cmd.index("-f") + 1]
            with open(path, "w") as f:
                f.write("dump")
            self.dump_path = path
            return SimpleNamespace(returncode=self.dump_rc, stderr="dump err")
        return SimpleNamespace(returncode=self.restore_rc, stderr="restore err")


def _write_envs(tmp_path, local=LOCAL_ENV, prod=PROD_ENV):
    if local is not None:
        (tmp_path / ".env.local").write_text(local, encoding="utf-8")
    if prod is not None:
        (tmp_path / ".env.production").write_text(prod, encoding="utf-8")


def _refresh(tmp_path, argv=("--yes",), connect=None, run=None, answer="yes"):
    out = io.StringIO()
    connect = connect or FakeConnect(tables={"acc_credentials", "oauth_states", "rfis",
                                             "projects"})
    run = run or FakeRun()
    tokens = []
    rc = ldb.refresh_main(list(argv), root=tmp_path, connect=connect, run=run,
                          token=lambda: tokens.append(1) or "entra-tok",
                          ask=lambda prompt: answer, tool=lambda t: f"/pg/{t}",
                          environ={"PATH": "p"}, out=out)
    return rc, out.getvalue(), connect, run, tokens


def test_refresh_copies_then_scrubs_tokens(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, run, tokens = _refresh(tmp_path)
    assert rc == 0 and tokens == [1]
    (dump_cmd, dump_env), (restore_cmd, restore_env) = run.calls
    assert dump_cmd[0] == "/pg/pg_dump" and dump_env["PGPASSWORD"] == "entra-tok"
    assert dump_env["PGOPTIONS"] == "-c default_transaction_read_only=on"
    assert restore_cmd[0] == "/pg/pg_restore" and restore_env["PGPASSWORD"] == "lpw"
    # only the local server is ever connected to, every param named (no env fill-in)
    assert {c["host"] for c in connect.calls} == {"localhost"}
    assert {c["hostaddr"] for c in connect.calls} == {"127.0.0.1"}
    assert {c["options"] for c in connect.calls} == {""}
    assert all(c["port"] == 5433 and c["user"] == "cadocmgr_app" and c["password"] == "lpw"
               and c["sslmode"] == "prefer" for c in connect.calls)
    assert [c["dbname"] for c in connect.calls] == ["postgres", "cadocmgr_dev"]
    statements = [q for _, q in connect.log]
    assert statements[:2] == ['DROP DATABASE IF EXISTS "cadocmgr_dev" WITH (FORCE)',
                              'CREATE DATABASE "cadocmgr_dev" OWNER "cadocmgr_app"']
    assert 'DELETE FROM "public"."acc_credentials"' in statements
    assert 'DELETE FROM "public"."oauth_states"' in statements
    assert 'SELECT count(*) FROM "public"."rfis"' in statements
    assert connect.conns[1].committed and all(c.closed for c in connect.conns)
    assert "rfis: 7" in out and "acc_credentials: 0" in out and "oauth_states: 0" in out
    assert not os.path.exists(run.dump_path)  # the temp dump is gone
    assert "entra-tok" not in out and "lpw" not in out


def test_refresh_asks_and_cancel_changes_nothing(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, run, tokens = _refresh(tmp_path, argv=(), answer="no")
    assert rc == 1 and "Cancelled" in out
    assert not connect.calls and not run.calls and not tokens


def test_refresh_dump_failure_leaves_local_untouched(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, run, _ = _refresh(tmp_path, run=FakeRun(dump_rc=1))
    assert rc == 1 and "unchanged" in out and "dump err" in out
    assert not connect.calls and len(run.calls) == 1
    assert not os.path.exists(run.dump_path)


def test_refresh_restore_errors_still_scrub_and_fail(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, _, _ = _refresh(tmp_path, run=FakeRun(restore_rc=1))
    assert rc == 1 and "restore err" in out
    assert 'DELETE FROM "public"."acc_credentials"' in [q for _, q in connect.log]


def test_refresh_scrub_failure_drops_the_copy(tmp_path):
    _write_envs(tmp_path)
    connect = FakeConnect(tables={"acc_credentials", "oauth_states"},
                          fail_on='DELETE FROM "public"."acc_credentials"')
    rc, out, connect, _, _ = _refresh(tmp_path, connect=connect)
    assert rc == 1 and "dropping cadocmgr_dev" in out
    statements = [q for _, q in connect.log]
    assert statements[-1] == 'DROP DATABASE IF EXISTS "cadocmgr_dev" WITH (FORCE)'


@pytest.mark.parametrize("local,prod,match", [
    (None, PROD_ENV, "no .env.local"),
    (LOCAL_ENV, None, "no .env.production"),
    (PROD_ENV, PROD_ENV, "not a local database"),
])
def test_refresh_refusals_touch_nothing(tmp_path, local, prod, match):
    _write_envs(tmp_path, local, prod)
    rc, out, connect, run, tokens = _refresh(tmp_path)
    assert rc == 2 and match in out
    assert not connect.calls and not run.calls and not tokens


def test_refresh_missing_tools_refused(tmp_path):
    _write_envs(tmp_path)

    def no_tool(name):
        raise FileNotFoundError(f"{name} not found")

    rc = ldb.refresh_main(["--yes"], root=tmp_path, connect=FakeConnect(), run=FakeRun(),
                          token=lambda: "t", tool=no_tool, environ={}, out=io.StringIO())
    assert rc == 2


# a connection string / URI as a database name: pg_restore / pg_dump -d would read it as
# connection params; never accepted, never echoed (it could carry a password)
BAD_DB_NAMES = ["postgresql://u:s3cret@evil/db", "dbname=x host=evil password=s3cret",
                "has space", "1starts_with_digit", "x" * 64, "semi;colon", ""]


@pytest.mark.parametrize("bad", BAD_DB_NAMES[:-1])
def test_refresh_plan_refuses_connection_strings_as_db_names(bad):
    local = {**ldb.parse_env_text(LOCAL_ENV), "PG_DB": bad}
    with pytest.raises(ldb.Refused, match="plain database name") as e:
        ldb.refresh_plan(local, ldb.parse_env_text(PROD_ENV))
    assert "s3cret" not in str(e.value)
    live = {**ldb.parse_env_text(PROD_ENV), "PG_DB": bad}
    with pytest.raises(ldb.Refused, match="plain database name") as e:
        ldb.refresh_plan(ldb.parse_env_text(LOCAL_ENV), live)
    assert "s3cret" not in str(e.value)


@pytest.mark.parametrize("host", ["postgresql://u:s3cret@evil/db", "host=evil password=s3cret"])
def test_refresh_plan_never_echoes_a_connection_string_host(host):
    local = {**ldb.parse_env_text(LOCAL_ENV), "PG_HOST": host}
    with pytest.raises(ldb.Refused) as e:
        ldb.refresh_plan(local, ldb.parse_env_text(PROD_ENV))
    assert "s3cret" not in str(e.value)
    live = {**ldb.parse_env_text(PROD_ENV), "PG_HOST": host}
    with pytest.raises(ldb.Refused, match="plain host name") as e:
        ldb.refresh_plan(ldb.parse_env_text(LOCAL_ENV), live)
    assert "s3cret" not in str(e.value)


def test_refresh_with_a_uri_db_prints_nothing_but_the_refusal(tmp_path):
    _write_envs(tmp_path, local=LOCAL_ENV.replace("PG_DB=cadocmgr_dev",
                                                  "PG_DB=postgresql://u:s3cret@evil/db"))
    rc, out, connect, run, tokens = _refresh(tmp_path)
    assert rc == 2 and out.startswith("Refused:") and len(out.splitlines()) == 1
    assert "s3cret" not in out
    assert not connect.calls and not run.calls and not tokens


@pytest.mark.parametrize("bad", BAD_DB_NAMES)
def test_database_sql_refuses_non_plain_names(bad):
    for build in (lambda: ldb.create_db_sql(bad, "o"), lambda: ldb.owner_sql(bad, "o"),
                  lambda: ldb.drop_db_sql(bad)):
        with pytest.raises(ValueError):
            build()


@pytest.mark.parametrize("tables", [{"oauth_states", "rfis"}, {"acc_credentials", "rfis"}, set()])
def test_refresh_scrub_fails_closed_when_a_token_table_is_missing(tmp_path, tables):
    """A token table that does not resolve as public.<name> (restore failed, or a search_path
    pointed elsewhere) is never 'nothing to delete': the copy is dropped, exit 1."""
    _write_envs(tmp_path)
    rc, out, connect, _, _ = _refresh(tmp_path, connect=FakeConnect(tables=tables))
    assert rc == 1 and "dropping cadocmgr_dev" in out
    statements = [q for _, q in connect.log]
    assert statements[-1] == 'DROP DATABASE IF EXISTS "cadocmgr_dev" WITH (FORCE)'
    assert "Deleted the copied ACC tokens" not in out


def test_refresh_scrub_fails_closed_when_rows_remain(tmp_path):
    _write_envs(tmp_path)
    connect = FakeConnect(tables={"acc_credentials", "oauth_states", "rfis"},
                          deletes_ignored=True)
    rc, out, connect, _, _ = _refresh(tmp_path, connect=connect)
    assert rc == 1 and "dropping cadocmgr_dev" in out
    assert [q for _, q in connect.log][-1] ==         'DROP DATABASE IF EXISTS "cadocmgr_dev" WITH (FORCE)'


def test_scrub_sql_is_schema_qualified():
    assert _text(ldb.delete_sql("acc_credentials")) == 'DELETE FROM "public"."acc_credentials"'
    assert _text(ldb.count_sql("rfis")) == 'SELECT count(*) FROM "public"."rfis"'


# ---------------------------------------------------------------------- cell locks (migration 24)

def test_dump_leaves_out_lock_rows():
    """Lock rows name their holders: never in the dump file (a pattern matching no table is
    ignored by pg_dump without --strict-names, so this is safe before migration 24)."""
    live = {"host": "h.example", "port": 5432, "user": "me@x.com", "db": "cadocmgr"}
    cmd = ldb.dump_command("pg_dump.exe", live, "out.dump")
    assert "--exclude-table-data=public.cell_locks" in cmd
    assert "--strict-names" not in cmd
    assert "cell_locks" not in ldb.SCRUB_TABLES  # those must exist in the copy (asserted)
    assert ldb.DUMP_EXCLUDE_DATA == (*ldb.SCRUB_TABLES, "cell_locks")


def test_refresh_empties_cell_locks_when_present(tmp_path):
    _write_envs(tmp_path)
    connect = FakeConnect(tables={"acc_credentials", "oauth_states", "rfis", "cell_locks"})
    rc, out, connect, _, _ = _refresh(tmp_path, connect=connect)
    assert rc == 0, out
    statements = [q for _, q in connect.log]
    assert 'DELETE FROM "public"."cell_locks"' in statements
    assert statements.index('DELETE FROM "public"."cell_locks"') > statements.index(
        'DELETE FROM "public"."oauth_states"')
    assert connect.conns[1].committed


def test_refresh_without_cell_locks_table_is_fine(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, _, _ = _refresh(tmp_path)
    assert rc == 0, out
    assert not any("cell_locks" in q and q.startswith("DELETE") for _, q in connect.log)


# ---------------------------------------------------------------------- firm list (migration 25)

def test_refresh_scrubs_firm_employment_details_when_present(tmp_path):
    """R2.7 S11: a local copy keeps the NYA list (left stays left: access tests stay real) but
    not jobs, departments, who changed a status, or why someone is inactive."""
    _write_envs(tmp_path)
    connect = FakeConnect(tables={"acc_credentials", "oauth_states", "rfis", "firm_people",
                                  "directory_people"})
    rc, out, connect, _, _ = _refresh(tmp_path, connect=connect)
    assert rc == 0, out
    statements = [q for _, q in connect.log]
    assert ldb.FIRM_SCRUB_SQL in statements
    for part in ("public.firm_people", "job_title = NULL", "department = NULL",
                 "status_by = NULL", "status_at = NULL", "entra_created_at = NULL",
                 "WHEN firm_status = 'inactive' THEN 'active' ELSE firm_status END"):
        assert part in ldb.FIRM_SCRUB_SQL, part
    assert "firm_people: 7" in out and "directory_people: 7" in out
    assert connect.conns[1].committed


def test_refresh_without_firm_tables_is_fine(tmp_path):
    _write_envs(tmp_path)
    rc, out, connect, _, _ = _refresh(tmp_path)
    assert rc == 0, out
    assert ldb.FIRM_SCRUB_SQL not in [q for _, q in connect.log]
