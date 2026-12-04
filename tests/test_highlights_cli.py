"""highlights_cli: import-legacy / set-source (in-memory store; never the real DB)."""
from __future__ import annotations

import json

import pytest

from backend import highlights_cli
from backend.catalog import load_catalog
from backend.discovery import rescan
from backend.flags import load_rules
from backend.highlights_legacy import convert_legacy
from tests import fixtures as fx
from tests.fakes import InMemoryStore
from tests.test_highlights_equivalence import CCD, CCD_IDS, IMPACT, IMPACT_IDS, INC, INC_IDS

PID = fx.PROJECT_ID
KIND = "rfi"
ADMIN = "admin@nya.com"


def _name_catalog(store, impact=IMPACT_IDS):
    store.set_catalog_names(PID, KIND, "seed", {
        IMPACT: "Impact To Ongoing Work", CCD: "CCD Status", INC: "Increment"}, {
        IMPACT: {oid: lab for lab, oid in impact.items()},
        CCD: {oid: lab for lab, oid in CCD_IDS.items()},
        INC: {oid: lab for lab, oid in INC_IDS.items()}}, "test")


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", ADMIN)
    s.set_highlight_source(PID, "legacy", by=ADMIN)  # as an existing project
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.upsert_detail_rows(PID, fx.real_rfis() + [fx.make_rfi(customAttributes=[
        {"id": IMPACT, "values": [IMPACT_IDS["Rebar"]]},
        {"id": CCD, "values": [CCD_IDS["ACD Required"]]}, fx.increment_attr(3)])])
    _name_catalog(s)
    rescan(s, PID, clock())  # the fields as seen on RFIs (option lists)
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


def test_import_writes_two_rules_with_legacy_keys_orange_in_file_order(store):
    out = highlights_cli.import_legacy(store, PID)
    assert out["written"] is True and out["missing"] == []
    assert [(r["name"], r["leaves"]) for r in out["rules"]] == [
        ("Impacting work in field", 2), ("INC 3 field — requires CCD", 4)]
    rules = store.list_highlight_rules(PID, KIND)
    assert [(r["id"], r["name"], r["color"], r["enabled"], r["position"]) for r in rules] == [
        ("impacting_field", "Impacting work in field", "orange", True, 0),
        ("inc3_field_ccd", "INC 3 field — requires CCD", "orange", True, 1)]
    assert all(r["created_by"] == "import:flags.json" for r in rules)
    expected = convert_legacy(load_rules(), load_catalog(store, PID, source="catalog")).rules
    assert [r["condition"] for r in rules] == [r["condition"] for r in expected]
    assert store.get_project(PID)["highlight_source"] == "legacy"  # never the source


def test_import_dry_run_writes_nothing(store):
    out = highlights_cli.import_legacy(store, PID, dry_run=True)
    assert out["written"] is False and out["missing"] == []
    assert [r["name"] for r in out["rules"]] == ["Impacting work in field",
                                                  "INC 3 field — requires CCD"]
    assert store.list_highlight_rules(PID, KIND) == []
    assert audits(store, "highlight_rules_migrated") == []


def test_import_missing_exit_2_nothing_written(monkeypatch, capsys, clock):
    other = InMemoryStore(now=clock)
    other.create_project(PID, "Project", "acc", ADMIN)
    other.set_catalog_names(PID, KIND, "seed", {IMPACT: "Impact To Ongoing Work",
                                                 INC: "Increment"}, {
        IMPACT: {oid: lab for lab, oid in IMPACT_IDS.items() if lab != "Concrete"},
        INC: {oid: lab for lab, oid in INC_IDS.items()}}, "test")
    missing = ["14 - Impact To Ongoing Work: Concrete", "02 - CCD Status"]
    out = highlights_cli.import_legacy(other, PID)
    assert out == {"rules": [], "missing": missing, "written": False}
    assert other.list_highlight_rules(PID, KIND) == []

    monkeypatch.setattr(highlights_cli, "_store_from_env", lambda: (other, None))
    code, out, err = run(capsys, "import-legacy", "--project", PID)
    assert code == 2 and out == ""
    assert all(name in err for name in missing)
    assert other.list_highlight_rules(PID, KIND) == []
    assert audits(other, "highlight_rules_migrated") == []


def test_import_refuses_rerun_without_replace(cli, capsys):
    highlights_cli.import_legacy(cli, PID)
    with pytest.raises(ValueError, match="rules_exist"):
        highlights_cli.import_legacy(cli, PID)
    code, _, err = run(capsys, "import-legacy", "--project", PID)
    assert code == 2 and "--replace" in err
    assert len(audits(cli, "highlight_rules_migrated")) == 1


def test_import_replace_one_migrated_audit(cli, capsys):
    cli.create_highlight_rule(PID, KIND, name="Mine", color="red", by=ADMIN, condition={
        "v": 1, "kind": "rfi", "root": {"all": [
            {"field": "status", "op": "in", "values": ["open"]}]}})
    code, out, _ = run(capsys, "import-legacy", "--project", PID, "--replace")
    assert code == 0
    printed = json.loads(out)
    assert printed["written"] is True
    assert [r["condition"]["kind"] for r in printed["rules"]] == ["rfi", "rfi"]
    assert [r["id"] for r in cli.list_highlight_rules(PID, KIND)] == ["impacting_field",
                                                                       "inc3_field_ccd"]
    migrated = audits(cli, "highlight_rules_migrated")
    assert len(migrated) == 1
    assert migrated[0]["by"] == "import:flags.json"
    assert [r["name"] for r in migrated[0]["detail"]["before"]] == ["Mine"]
    assert [r["id"] for r in migrated[0]["detail"]["after"]] == ["impacting_field",
                                                                 "inc3_field_ccd"]
    assert cli.get_project(PID)["highlight_source"] == "legacy"


def test_import_refuses_rule_that_does_not_compile(monkeypatch, capsys, clock):
    """Fields named but never seen on an RFI are not option lists yet: refused, not written
    as rules that would silently highlight nothing."""
    other = InMemoryStore(now=clock)
    other.create_project(PID, "Project", "acc", ADMIN)
    _name_catalog(other)
    with pytest.raises(ValueError, match="rule_not_compiled: Impacting work in field"):
        highlights_cli.import_legacy(other, PID, dry_run=True)
    monkeypatch.setattr(highlights_cli, "_store_from_env", lambda: (other, None))
    code, _, err = run(capsys, "import-legacy", "--project", PID)
    assert code == 2 and "can't be checked" in err and "Impacting work in field" in err
    assert other.list_highlight_rules(PID, KIND) == []


def test_import_cli_dry_run_prints_conditions(cli, capsys):
    code, out, _ = run(capsys, "import-legacy", "--project", PID, "--dry-run")
    assert code == 0
    printed = json.loads(out)
    assert printed["written"] is False
    assert printed["rules"][0]["condition"]["root"]["all"][0] == {
        "field": "status", "op": "in", "values": ["open", "openRev1", "openRev2"]}
    assert cli.list_highlight_rules(PID, KIND) == []


def test_unknown_project(cli, capsys):
    with pytest.raises(KeyError):
        highlights_cli.import_legacy(cli, "nope")
    assert run(capsys, "import-legacy", "--project", "nope")[0] == 2
    assert run(capsys, "set-source", "--project", "nope", "rules")[0] == 2


def test_set_source_cli(cli, capsys):
    highlights_cli.import_legacy(cli, PID)
    before = len(audits(cli, "highlight_source_set"))
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules", "--by", "pm@nya.com")
    assert code == 0
    assert json.loads(out) == {"projectId": PID, "from": "legacy", "to": "rules"}
    assert cli.get_project(PID)["highlight_source"] == "rules"
    got = audits(cli, "highlight_source_set")
    assert len(got) == before + 1
    assert got[0]["by"] == "pm@nya.com" and got[0]["detail"] == {"from": "legacy",
                                                                   "to": "rules"}
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules")  # no change, no audit
    assert code == 0 and len(audits(cli, "highlight_source_set")) == before + 1
    code, _, _ = run(capsys, "set-source", "--project", PID, "legacy")
    assert code == 0 and cli.get_project(PID)["highlight_source"] == "legacy"
    assert audits(cli, "highlight_source_set")[0]["by"] == "highlights_cli"
    with pytest.raises(SystemExit):
        highlights_cli.main(["set-source", "--project", PID, "bogus"])


def test_import_dry_run_previews_when_rules_exist(cli, capsys):
    highlights_cli.import_legacy(cli, PID)
    before = cli.list_highlight_rules(PID, KIND)
    out = highlights_cli.import_legacy(cli, PID, dry_run=True)
    assert out["written"] is False and len(out["rules"]) == 2 and out["note"]
    code, out, err = run(capsys, "import-legacy", "--project", PID, "--dry-run")
    assert code == 0 and json.loads(out)["written"] is False
    assert "note:" in err and "--replace" in err
    assert cli.list_highlight_rules(PID, KIND) == before
    assert len(audits(cli, "highlight_rules_migrated")) == 1


def test_import_rule_without_attributes_is_missing(cli, capsys, monkeypatch):
    """Legacy treats a rule with no attributes as inactive (it highlights nothing); converted,
    it would be a status-only rule highlighting every open RFI. Refused, listed by name."""
    rules = load_rules() + [{"key": "bare", "label": "Bare rule", "color": "orange",
                             "status": ["open"], "attributes": {}}]
    monkeypatch.setattr(highlights_cli.flags, "load_rules", lambda: rules)
    out = highlights_cli.import_legacy(cli, PID)
    assert out["written"] is False and out["rules"] == []
    assert len(out["missing"]) == 1 and "Bare rule" in out["missing"][0]
    code, _, err = run(capsys, "import-legacy", "--project", PID)
    assert code == 2 and "Bare rule" in err
    assert cli.list_highlight_rules(PID, KIND) == []


def test_import_race_with_the_app_never_replaces_new_rules(cli, capsys, monkeypatch):
    """A rule created from the app between the CLI's check and its write: refused by the
    store's expect-empty precondition, the app's rule kept."""
    real = cli.list_highlight_rules
    calls = {"n": 0}

    def first_empty(pid, kind):
        calls["n"] += 1
        if calls["n"] == 1:  # the CLI's check sees none; then someone adds one
            cli.create_highlight_rule(PID, KIND, name="From the app", color="red", by=ADMIN,
                                      condition={"v": 1, "kind": "rfi", "root": {"all": [
                                          {"field": "status", "op": "in",
                                           "values": ["open"]}]}})
            return []
        return real(pid, kind)
    monkeypatch.setattr(cli, "list_highlight_rules", first_empty)
    code, _, err = run(capsys, "import-legacy", "--project", PID)
    assert code == 2 and "--replace" in err
    assert [r["name"] for r in real(PID, KIND)] == ["From the app"]
    assert audits(cli, "highlight_rules_migrated") == []


def test_set_source_rules_without_enabled_rules_needs_force(cli, capsys):
    cli.create_highlight_rule(PID, KIND, name="Off", color="red", by=ADMIN, enabled=False,
                              condition={"v": 1, "kind": "rfi", "root": {"all": [
                                  {"field": "status", "op": "in", "values": ["open"]}]}})
    with pytest.raises(ValueError, match="no_enabled_rules"):
        highlights_cli.set_source(cli, PID, "rules")
    code, out, err = run(capsys, "set-source", "--project", PID, "rules")
    assert code == 2 and out == "" and "--force" in err and "no enabled" in err
    assert cli.get_project(PID)["highlight_source"] == "legacy"
    code, out, _ = run(capsys, "set-source", "--project", PID, "rules", "--force")
    assert code == 0 and cli.get_project(PID)["highlight_source"] == "rules"
    # back to legacy never needs --force
    assert run(capsys, "set-source", "--project", PID, "legacy")[0] == 0
