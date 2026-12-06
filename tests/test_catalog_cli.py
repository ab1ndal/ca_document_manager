"""catalog_cli: discover (in-memory store; never the real DB). `seed-legacy` and
`legacy-check` are gone with the legacy field list."""
from __future__ import annotations

import json

import pytest

from backend import catalog_cli
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
INCREMENT = fx.INCREMENT_ATTR


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.upsert_detail_rows(PID, fx.real_rfis())
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    return store


def test_cli_unknown_project_exit_2(cli, capsys):
    assert catalog_cli.main(["discover", "--project", "nope"]) == 2
    assert cli.get_catalog("nope", "rfi")["version"] == 0


@pytest.mark.parametrize("cmd", ["seed-legacy", "legacy-check"])
def test_retired_subcommands_gone(cli, capsys, cmd):
    with pytest.raises(SystemExit) as e:
        catalog_cli.main([cmd, "--project", PID])
    assert e.value.code == 2
    assert cli.get_catalog(PID, "rfi")["version"] == 0


def test_cli_discover(cli, capsys):
    assert catalog_cli.main(["discover", "--project", PID]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["projectId"] == PID and out["discovered"] > 0
    keys = {r["field_key"] for r in cli.get_catalog(PID, "rfi")["fields"]}
    assert INCREMENT in keys
    assert catalog_cli.main(["discover", "--project", PID]) == 0
    assert json.loads(capsys.readouterr().out)["discovered"] == 0
