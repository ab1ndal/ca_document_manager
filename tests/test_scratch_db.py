"""`tests/scratch_db.py` shape (fast suite, no database)."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from backend import db
from tests import scratch_db


@pytest.mark.parametrize("test_db, suffix, expected", [
    ("cadocmgr_test", "", "cadocmgr_guard"),
    ("cadocmgr_test_smallbatch", "m17", "cadocmgr_guard_smallbatch_m17"),
    ("cadocmgr_test_people", "m21", "cadocmgr_guard_people_m21"),
    ("cadocmgr_test", "bypass", "cadocmgr_guard_bypass"),
])
def test_scratch_db_name(test_db, suffix, expected):
    name = scratch_db.scratch_db_name(test_db, suffix)
    assert name == expected
    assert not db.is_test_db_name(name)


@pytest.mark.parametrize("test_db, suffix", [
    ("cadocmgr_dev", ""), ("mytests", "x"), ("cadocmgr_test", "Bad"),
    ("cadocmgr_test", "x" * 13), ("cadocmgr_test", "a-b")])
def test_scratch_db_name_refuses(test_db, suffix):
    with pytest.raises(ValueError):
        scratch_db.scratch_db_name(test_db, suffix)


class _Admin:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query, params=None):
        self.log.append(query.as_string(None))


class _Rows:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return (self.value,)


class _Pool:
    def __init__(self, version):
        self.version = version
        self.closed = False

    def open(self):
        pass

    def close(self):
        self.closed = True

    @contextmanager
    def connection(self):
        yield SimpleNamespace(execute=lambda q, p=None: _Rows(self.version()))


def test_make_scratch_db_restores_migrations(monkeypatch):
    import psycopg

    from backend.settings import Settings

    original = db.MIGRATIONS
    seen: dict = {}
    admin_log: list[str] = []
    resolved = SimpleNamespace(pg_host="localhost", pg_db="cadocmgr_dev")
    monkeypatch.setenv("PG_TEST_DB", "cadocmgr_test_smallbatch")
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls, **kw: resolved))
    monkeypatch.setattr(scratch_db, "dataclasses", SimpleNamespace(
        replace=lambda s, **kw: SimpleNamespace(**{**vars(s), **kw})))
    monkeypatch.setattr(db, "_conninfo_and_auth", lambda s, o: (f"dbname={s.pg_db}", {}))
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Admin(admin_log))

    def fake_migrate(pool):
        seen["during"] = [v for v, _ in db.MIGRATIONS]

    monkeypatch.setattr(db, "migrate", fake_migrate)
    pools = []

    def fake_make_pool(settings, max_size=5):
        seen["db"] = settings.pg_db
        pools.append(_Pool(lambda: seen["during"][-1]))
        return pools[0]

    monkeypatch.setattr(db, "make_pool", fake_make_pool)
    with scratch_db.make_scratch_db(16, "m17") as pool:
        assert db.MIGRATIONS is original  # the cut list is gone before the yield
        assert pool is pools[0]
    assert seen["during"] == list(range(1, 17))
    assert seen["db"] == "cadocmgr_guard_smallbatch_m17"
    assert pools[0].closed and db.MIGRATIONS is original
    assert any("CREATE DATABASE" in q for q in admin_log)
    assert admin_log[-1].startswith("DROP DATABASE IF EXISTS")
    assert all("cadocmgr_guard_smallbatch_m17" in q for q in admin_log)
