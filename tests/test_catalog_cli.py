"""catalog_cli: seed-legacy / discover (in-memory store; never the real DB)."""
from __future__ import annotations

import json

import pytest

from backend import catalog_cli
from backend.catalog import load_catalog
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
INCREMENT = fx.INCREMENT_ATTR
TRADE = "20860698-83f4-4cd7-9268-12a26b829820"
WEBCOR = "3cdac403-6f2e-4aaa-a55b-8f818f210252"
NEW_ATTR = "c0000000-0000-0000-0000-000000000001"
NEW_OPT = "d0000000-0000-0000-0000-000000000001"
LEARNED_ATTRS = {NEW_ATTR: "Impact To Ongoing Work", TRADE: "Trade (export name)"}
LEARNED_OPTS = {NEW_ATTR: {NEW_OPT: "Yes"}, TRADE: {WEBCOR: "Webcor (export)"}}


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.merge_attribute_labels(PID, LEARNED_ATTRS, LEARNED_OPTS)
    s.upsert_detail_rows(PID, fx.real_rfis())
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    return store


def test_seed_legacy_names_manual_and_import(store):
    out = catalog_cli.seed_legacy(store, PID)
    assert out["dryRun"] is False and out["fieldsNamed"] > 0 and out["optionsNamed"] > 0
    rows = store.get_catalog(PID, "rfi")
    fields = {r["field_key"]: r for r in rows["fields"]}
    opts = {(o["field_key"], o["option_id"]): o for o in rows["options"]}
    assert fields[TRADE]["name_manual"] == "Trade Partner"
    assert fields[TRADE]["name_import"] == "Trade (export name)"
    assert fields[NEW_ATTR]["name_manual"] is None
    assert fields[NEW_ATTR]["name_import"] == "Impact To Ongoing Work"
    assert opts[(TRADE, WEBCOR)]["name_manual"] == "Webcor Concrete"
    assert opts[(TRADE, WEBCOR)]["name_import"] == "Webcor (export)"
    assert opts[(NEW_ATTR, NEW_OPT)]["name_import"] == "Yes"
    assert fields[INCREMENT]["name_manual"] == "Increment"
    assert fields[INCREMENT]["first_seen_at"] is not None  # rescan saw the stored RFIs
    assert out["discovered"] > 0


def test_seed_legacy_idempotent(store):
    catalog_cli.seed_legacy(store, PID)
    version = store.get_catalog(PID, "rfi")["version"]
    again = catalog_cli.seed_legacy(store, PID)
    assert (again["fieldsNamed"], again["optionsNamed"], again["discovered"]) == (0, 0, 0)
    assert store.get_catalog(PID, "rfi")["version"] == version


def test_seed_dry_run_writes_nothing(store):
    before = store.get_catalog(PID, "rfi")
    dry = catalog_cli.seed_legacy(store, PID, dry_run=True)
    assert store.get_catalog(PID, "rfi") == before
    real = catalog_cli.seed_legacy(store, PID)
    assert dry == {**real, "dryRun": True}


def test_seed_unknown_project_keyerror(store):
    with pytest.raises(KeyError):
        catalog_cli.seed_legacy(store, "nope")


def test_seed_then_catalog_equals_legacy(store):
    catalog_cli.seed_legacy(store, PID)
    legacy = load_catalog(store, PID, source="legacy")
    seeded = load_catalog(store, PID, source="catalog")
    assert seeded.attribute_names() == legacy.attribute_names()
    assert seeded.option_labels() == legacy.option_labels()

    def visible(c):
        return {(f.key, f.name, f.type, f.category) for f in c.visible_fields()}

    assert visible(seeded) == visible(legacy)


def test_cli_unknown_project_exit_2(cli, capsys):
    assert catalog_cli.main(["seed-legacy", "--project", "nope", "--dry-run"]) == 2
    assert catalog_cli.main(["discover", "--project", "nope"]) == 2
    assert cli.get_catalog("nope", "rfi")["version"] == 0


def test_cli_seed_writes_out_file(cli, tmp_path, capsys):
    out = tmp_path / "sub" / "catalog.json"
    assert catalog_cli.main(["seed-legacy", "--project", PID, "--out", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["dryRun"] is False and printed["out"] == str(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["projectId"] == PID
    assert any(f["key"] == TRADE and f["name"] == "Trade Partner" for f in data["fields"])


def test_cli_seed_dry_run_writes_no_file(cli, tmp_path, capsys):
    out = tmp_path / "catalog.json"
    assert catalog_cli.main(["seed-legacy", "--project", PID, "--dry-run",
                             "--out", str(out)]) == 0
    assert not out.exists()
    assert json.loads(capsys.readouterr().out)["dryRun"] is True
    assert cli.get_catalog(PID, "rfi")["version"] == 0


def test_cli_discover(cli, capsys):
    assert catalog_cli.main(["discover", "--project", PID]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["projectId"] == PID and out["discovered"] > 0
    keys = {r["field_key"] for r in cli.get_catalog(PID, "rfi")["fields"]}
    assert INCREMENT in keys
    assert catalog_cli.main(["discover", "--project", PID]) == 0
    assert json.loads(capsys.readouterr().out)["discovered"] == 0
