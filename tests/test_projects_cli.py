"""projects_cli: register-existing / unregister-existing (in-memory store; never the real DB)."""
from __future__ import annotations

import json

import pytest

from backend import projects_cli
from tests import fixtures as fx
from tests.fakes import InMemoryStore

LEGACY = "0e3f6c8a-1b2d-4c5e-9f70-1a2b3c4d5e6f"  # shaped like an ACC project id
ME = fx.NYA_USER_ID


@pytest.fixture
def legacy(clock, monkeypatch):
    """Today's single-project state, and the CLI wired to it (id from ACC_PROJECT_ID)."""
    store = InMemoryStore(now=clock)
    store.replace_connection("global", "at", "rt", 3600, ME, "NYA")
    store.set_config(LEGACY, "rfi_types", fx.RFI_TYPES)
    store.upsert_detail_rows(LEGACY, fx.real_rfis())
    store.merge_people(LEGACY, {"SEEDUSER0001": "Seed One"}, "seed")
    monkeypatch.setattr(projects_cli, "_store_from_env", lambda: (store, LEGACY, None))
    return store


def seed_file(tmp_path, people):
    path = tmp_path / "seed-people.json"
    path.write_text(json.dumps(people), encoding="utf-8")
    return str(path)


def state(store):
    return {
        "project": store.get_project(LEGACY),
        "projects": store.list_projects(),
        "global": (store.get_credentials("global"), store.get_acc_identity("global")),
        "own": (store.get_credentials(LEGACY), store.get_acc_identity(LEGACY)),
        "people": store.get_people(LEGACY),
        "rfis": store.list_rfis(LEGACY),
        "audit": store.list_audit(LEGACY),
    }


def test_cli_dry_run_changes_nothing(legacy, tmp_path, capsys):
    before = state(legacy)
    seeds = seed_file(tmp_path, {"SEEDUSER0001": "Seed One", "SEEDUSER0002": "Seed Two"})
    assert projects_cli.main(["register-existing", "--name", "Hospital",
                              "--seed-people", seeds, "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dryRun"] is True and out["projectId"] == LEGACY and out["name"] == "Hospital"
    assert out["alreadyRegistered"] is False
    assert out["globalConnection"] == {"present": True, "accountName": "NYA", "connected": True}
    assert out["seedPeople"] == 2
    assert out["rowsUnderProject"]["rfis"] == 4 and out["rowsUnderProject"]["people"] == 1
    assert state(legacy) == before


def test_cli_register_then_unregister(legacy, tmp_path, capsys):
    creds = legacy.get_credentials("global")
    seeds = seed_file(tmp_path, {"SEEDUSER0002": "Seed Two"})
    assert projects_cli.main(["register-existing", "--name", "Hospital",
                              "--seed-people", seeds, "--by", "admin@nya.com"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["connectionRelabeled"] is True and out["seedPeople"] == 1
    assert legacy.get_credentials(LEGACY) == creds
    assert legacy.get_project(LEGACY)["name"] == "Hospital"
    assert legacy.list_audit(LEGACY)[0]["by"] == "admin@nya.com"

    # twice: refused, exit 2, nothing changed
    assert projects_cli.main(["register-existing", "--name", "Again"]) == 2
    assert "already" in capsys.readouterr().err
    assert legacy.get_project(LEGACY)["name"] == "Hospital"

    assert projects_cli.main(["unregister-existing"]) == 0
    assert legacy.get_project(LEGACY) is None
    assert legacy.get_credentials("global") == creds


def test_cli_rejects_bad_seed_file_and_missing_project(legacy, tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    assert projects_cli.main(["register-existing", "--name", "H", "--seed-people", str(bad)]) == 2
    assert projects_cli.main(["register-existing", "--name", "H", "--seed-people",
                              str(tmp_path / "missing.json")]) == 2
    assert legacy.get_project(LEGACY) is None

    monkeypatch.setattr(projects_cli, "_store_from_env", lambda: (legacy, None, None))
    assert projects_cli.main(["register-existing", "--name", "H"]) == 2
    assert "ACC_PROJECT_ID" in capsys.readouterr().err
