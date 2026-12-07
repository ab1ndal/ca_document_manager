"""highlights_cli: set-source (in-memory store; never the real DB). The legacy `flags.json`
source is retired: `import-legacy` is gone and `set-source` writes only `rules`."""
from __future__ import annotations

import json

import pytest

from backend import highlights_cli
from tests import fixtures as fx
from tests.fakes import InMemoryStore, force_highlight_source

PID = fx.PROJECT_ID
KIND = "rfi"
ADMIN = "admin@nya.com"
OPEN = {"v": 1, "kind": "rfi", "root": {"all": [
    {"field": "status", "op": "in", "values": ["open"]}]}}


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", ADMIN)
    force_highlight_source(s, PID, "legacy")  # a row still on the retired source
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(highlights_cli, "_store_from_env", lambda: (store, None))
    return store


def audits(store, action):
    """Newest first."""
    return [a for a in store.list_audit(PID) if a["action"] == action]


def run(capsys, *argv):
    code = highlights_cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_import_legacy_is_gone(cli, capsys):
    assert not hasattr(highlights_cli, "import_legacy")
    with pytest.raises(SystemExit):
        highlights_cli.main(["import-legacy", "--project", PID])


def test_unknown_project(cli, capsys):
    assert run(capsys, "set-source", "--project", "nope", "rules")[0] == 2


def test_set_source_cli(cli, capsys):
    cli.create_highlight_rule(PID, KIND, name="Open", color="red", by=ADMIN, condition=OPEN)
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules", "--by", "pm@nya.com")
    assert code == 0
    assert json.loads(out) == {"projectId": PID, "from": "legacy", "to": "rules"}
    assert cli.get_project(PID)["highlight_source"] == "rules"
    got = audits(cli, "highlight_source_set")
    assert len(got) == 1
    assert got[0]["by"] == "pm@nya.com" and got[0]["detail"] == {"from": "legacy",
                                                                   "to": "rules"}
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules")  # no change, no audit
    assert code == 0 and len(audits(cli, "highlight_source_set")) == 1


@pytest.mark.parametrize("source", ["legacy", "bogus"])
def test_set_source_refuses_anything_but_rules(cli, capsys, source):
    with pytest.raises(SystemExit):
        highlights_cli.main(["set-source", "--project", PID, source])
    with pytest.raises(ValueError):
        highlights_cli.set_source(cli, PID, source, force=True)
    assert cli.get_project(PID)["highlight_source"] == "legacy"
    assert audits(cli, "highlight_source_set") == []


def test_set_source_rules_without_enabled_rules_needs_force(cli, capsys):
    cli.create_highlight_rule(PID, KIND, name="Off", color="red", by=ADMIN, enabled=False,
                              condition=OPEN)
    with pytest.raises(ValueError, match="no_enabled_rules"):
        highlights_cli.set_source(cli, PID, "rules")
    code, out, err = run(capsys, "set-source", "--project", PID, "rules")
    assert code == 2 and out == "" and "--force" in err and "no enabled" in err
    assert cli.get_project(PID)["highlight_source"] == "legacy"
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules", "--force")
    assert code == 0 and cli.get_project(PID)["highlight_source"] == "rules"
