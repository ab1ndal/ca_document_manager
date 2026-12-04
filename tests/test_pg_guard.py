"""The Postgres test variants' target guard (pure, no database)."""
import pytest

from backend.settings import DEFAULT_PG_HOST
from tests.pg_guard import PgTestRefused, pg_test_db

LOCAL = {"PG_HOST": "localhost", "PG_DB": "cadocmgr_dev"}


def test_unset_is_the_fast_suite():
    assert pg_test_db({}, {}, parallel=False) is None
    assert pg_test_db({"PG_TEST_DB": "  "}, {**LOCAL}, parallel=True) is None


def test_local_host_runs_the_variants():
    assert pg_test_db({"PG_TEST_DB": "cadocmgr_test", **LOCAL}, {}, False) == "cadocmgr_test"
    for host in ("127.0.0.1", "::1"):
        assert pg_test_db({"PG_TEST_DB": "t", "PG_HOST": host}, {}, False) == "t"


def test_env_file_value_used_in_one_process():
    assert pg_test_db({}, {"PG_TEST_DB": "cadocmgr_test", **LOCAL}, False) == "cadocmgr_test"


def test_env_file_value_ignored_with_xdist():
    assert pg_test_db({}, {"PG_TEST_DB": "cadocmgr_test", **LOCAL}, True) is None


def test_environment_value_with_xdist_refused():
    with pytest.raises(PgTestRefused, match="without -n"):
        pg_test_db({"PG_TEST_DB": "cadocmgr_test"}, LOCAL, parallel=True)


@pytest.mark.parametrize("host", ["pg.example.com", DEFAULT_PG_HOST])
def test_remote_host_refused(host):
    with pytest.raises(PgTestRefused, match="not local"):
        pg_test_db({"PG_TEST_DB": "cadocmgr_test", "PG_HOST": host}, {}, False)


def test_default_host_is_remote_so_refused():
    with pytest.raises(PgTestRefused, match="not local"):
        pg_test_db({"PG_TEST_DB": "cadocmgr_test"}, {}, False)


def test_environment_wins_over_env_file():
    # the shell points at Azure, the file at localhost: the shell wins (as python-dotenv)
    with pytest.raises(PgTestRefused, match="not local"):
        pg_test_db({"PG_TEST_DB": "t", "PG_HOST": "pg.example.com"}, LOCAL, False)
    assert pg_test_db({"PG_TEST_DB": "t", "PG_HOST": "localhost"},
                      {"PG_HOST": "pg.example.com"}, False) == "t"


def test_test_db_equal_to_app_db_refused():
    with pytest.raises(PgTestRefused, match="PG_DB"):
        pg_test_db({"PG_TEST_DB": "cadocmgr_dev", **LOCAL}, {}, False)
    with pytest.raises(PgTestRefused, match="PG_DB"):  # the default app database
        pg_test_db({"PG_TEST_DB": "cadocmgr", "PG_HOST": "localhost"}, {}, False)


def test_env_file_values_reads_what_settings_would(tmp_path):
    """ENV_FILE, else the repo root's `.env.local`; never the retired `.env`."""
    from tests.pg_guard import env_file_values

    assert env_file_values({}, tmp_path) == {}
    (tmp_path / ".env").write_text("PG_TEST_DB=from_env\n", encoding="utf-8")
    assert env_file_values({}, tmp_path) == {}
    (tmp_path / ".env.local").write_text("PG_TEST_DB=cadocmgr_test\nPG_HOST=localhost\n",
                                         encoding="utf-8")
    assert env_file_values({}, tmp_path) == {"PG_TEST_DB": "cadocmgr_test",
                                             "PG_HOST": "localhost"}
    other = tmp_path / ".env.production"
    other.write_text("PG_HOST=nya.example.com\n", encoding="utf-8")
    assert env_file_values({"ENV_FILE": str(other)}, tmp_path) == {"PG_HOST": "nya.example.com"}
    assert env_file_values({"ENV_FILE": str(tmp_path / "missing")}, tmp_path) == {}


@pytest.mark.parametrize("bad", ["postgresql://u:s3cret@localhost/cadocmgr",
                                 "dbname=cadocmgr host=localhost", "has space", "x" * 64])
def test_non_plain_database_names_refused(bad):
    with pytest.raises(PgTestRefused, match="plain database name") as e:
        pg_test_db({"PG_TEST_DB": bad, **LOCAL}, {}, False)
    assert "s3cret" not in str(e.value)
    with pytest.raises(PgTestRefused, match="plain database name") as e:
        pg_test_db({"PG_TEST_DB": "cadocmgr_test", "PG_HOST": "localhost", "PG_DB": bad},
                   {}, False)
    assert "s3cret" not in str(e.value)
