"""`scripts/make_view_presets_fixture.py` refuses a non-local database before it opens any
connection (opening runs migrations)."""
from types import SimpleNamespace

import pytest

from scripts import make_view_presets_fixture as script


def test_refuses_remote_host_before_opening_the_store(monkeypatch, capsys):
    import backend.pg_store as pg_store
    import backend.settings as settings

    monkeypatch.setattr(settings.Settings, "from_env",
                        classmethod(lambda cls, **kw: SimpleNamespace(pg_host="db.example.com")))

    def boom(*a, **k):
        pytest.fail("the store was opened for a remote host")
    monkeypatch.setattr(pg_store, "open_store", boom)
    monkeypatch.setattr(pg_store, "open_from_env", boom)
    assert script.main(["--project", "p1"]) == 2
    assert "local database only" in capsys.readouterr().err
