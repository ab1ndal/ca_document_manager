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


# ------------------------------------------------------------ backfill-member-names

@pytest.fixture
def team(clock, monkeypatch):
    """A project with members in every name/initials state (ACC_PROJECT_ID not needed)."""
    store = InMemoryStore(now=clock)
    store.create_project("team-1", "Team", "acc", "admin@nya.com")
    by = "admin@nya.com"
    store.upsert_member("team-1", "named@nya.com", "pm", by, name="Eve Stone", create_firm_person=True)  # ES
    store.upsert_member("team-1", "manual@nya.com", "staff", by, name="Mo Ng", create_firm_person=True)
    store.set_member_initials("team-1", "manual@nya.com", "YH", by)
    store.upsert_member("team-1", "blank@nya.com", "staff", by, create_firm_person=True)
    store.upsert_member("team-1", "blank2@nya.com", "staff", by, create_firm_person=True)
    store.upsert_member("team-1", "signed@nya.com", "staff", by, create_firm_person=True)
    # named before initials existed: a name and no initials
    store._members[("team-1", "signed@nya.com")]["display_name"] = "Alex Zha"
    monkeypatch.setattr(projects_cli, "_store_from_env", lambda: (store, None, None))
    return store


def _names_file(tmp_path, names):
    path = tmp_path / "member-names.json"
    path.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    return str(path)


NAMES = {"Blank@nya.com": "Eleanor  Siow", "blank2@nya.com": "Yue Hua",
         "named@nya.com": "Someone Else", "stranger@nya.com": "Not Here"}
EXPECTED = [
    {"email": "blank@nya.com", "nameSet": True, "initials": "ESI"},  # ES is taken
    {"email": "blank2@nya.com", "nameSet": True, "initials": "YHU"},  # YH set by hand
    {"email": "signed@nya.com", "nameSet": False, "initials": "AZ"},
]


def test_cli_backfill_member_names_dry_run_changes_nothing(team, tmp_path, capsys):
    before = (team.list_members("team-1"), team.list_audit("team-1"))
    args = ["backfill-member-names", "--project", "team-1",
            "--file", _names_file(tmp_path, NAMES), "--dry-run"]
    assert projects_cli.main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"projectId": "team-1", "dryRun": True, "changed": EXPECTED,
                   "unchanged": 1, "notMembers": ["stranger@nya.com"]}
    assert (team.list_members("team-1"), team.list_audit("team-1")) == before


def test_cli_backfill_member_names_fills_only_empty_and_audits(team, tmp_path, capsys):
    args = ["backfill-member-names", "--project", "team-1",
            "--file", _names_file(tmp_path, NAMES), "--by", "ops@nya.com"]
    assert projects_cli.main(args) == 0
    raw = capsys.readouterr().out
    out = json.loads(raw)
    assert out == {"projectId": "team-1", "dryRun": False, "changed": EXPECTED,
                   "unchanged": 1, "notMembers": ["stranger@nya.com"]}
    assert "Eleanor" not in raw  # the output never repeats names
    members = {m["email"]: (m["name"], m["initials"]) for m in team.list_members("team-1")}
    assert members == {
        "blank@nya.com": ("Eleanor  Siow", "ESI"), "blank2@nya.com": ("Yue Hua", "YHU"),
        "manual@nya.com": ("Mo Ng", "YH"), "named@nya.com": ("Eve Stone", "ES"),
        "signed@nya.com": ("Alex Zha", "AZ")}
    audit = [a for a in team.list_audit("team-1") if a["action"] == "member_name_filled"]
    assert len(audit) == 3 and {a["by"] for a in audit} == {"ops@nya.com"}
    # a second run changes nothing
    assert projects_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["changed"] == []


@pytest.mark.parametrize("content", ["[1, 2]", '{"not-an-email": "X"}', '{"a@nya.com": 3}',
                                     "not json"])
def test_cli_backfill_rejects_bad_file(team, tmp_path, content, capsys):
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    before = team.list_members("team-1")
    assert projects_cli.main(["backfill-member-names", "--project", "team-1",
                              "--file", str(path)]) == 2
    assert "names file" in capsys.readouterr().err
    assert team.list_members("team-1") == before


def test_cli_backfill_unknown_project_refused(team, tmp_path, capsys):
    args = ["backfill-member-names", "--project", "nope-1",
            "--file", _names_file(tmp_path, NAMES)]
    assert projects_cli.main(args) == 2
    assert "refused" in capsys.readouterr().err


# ---------------------------------------------------------------- set-conditions-mode

from tests.fakes import force_conditions_mode  # noqa: E402


def _set_mode_check(store, monkeypatch, capsys):
    """A row forced to `legacy` is set to `conditions` (one audit row); a rerun writes
    nothing; an unknown project exits 2."""
    store.create_project("p-legacy", "Legacy", "acc", "admin@nya.com")
    force_conditions_mode(store, "p-legacy", "legacy")
    monkeypatch.setattr(projects_cli, "_store_from_env", lambda: (store, None, None))

    def audits():
        return [a for a in store.list_audit("p-legacy") if a["action"] == "conditions_mode_set"]

    assert projects_cli.main(["set-conditions-mode", "--project", "p-legacy",
                              "--by", "ops@nya.com"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"projectId": "p-legacy", "mode": "conditions", "before": "legacy",
                   "changed": True}
    assert store.get_project("p-legacy")["conditions_mode"] == "conditions"
    [audit] = audits()
    assert audit["by"] == "ops@nya.com"
    assert audit["detail"] == {"before": "legacy", "after": "conditions"}

    assert projects_cli.main(["set-conditions-mode", "--project", "p-legacy"]) == 0
    assert json.loads(capsys.readouterr().out)["changed"] is False
    assert len(audits()) == 1

    assert projects_cli.main(["set-conditions-mode", "--project", "nope"]) == 2
    assert "unknown project" in capsys.readouterr().err


def test_projects_cli_sets_conditions_mode(clock, monkeypatch, capsys):
    _set_mode_check(InMemoryStore(now=clock), monkeypatch, capsys)


@pytest.mark.db
def test_projects_cli_sets_conditions_mode_pg(pg_store, monkeypatch, capsys):
    """Postgres: the legacy row is made by direct SQL (the CHECK allows it until the schema
    contract)."""
    _set_mode_check(pg_store, monkeypatch, capsys)


def test_unregister_existing_cli_refuses_with_nya_columns(legacy, capsys):
    from backend import internal_columns as ic

    assert projects_cli.main(["register-existing", "--name", "Hospital"]) == 0
    capsys.readouterr()
    col, _ = legacy.create_internal_column(
        LEGACY, ic.check_new_column({"name": "Hot", "type": "text", "scope": "project"}),
        by="oid|pm@nya.com", by_name="Pam")
    assert projects_cli.main(["unregister-existing"]) == 2
    assert "NYA columns" in capsys.readouterr().err
    assert legacy.get_project(LEGACY) is not None
    legacy.set_internal_column_archived(LEGACY, col["id"], True, expected_version=1,
                                        by="oid|pm@nya.com", by_name="Pam")
    assert projects_cli.main(["unregister-existing"]) == 0
    assert legacy.get_project(LEGACY) is None
