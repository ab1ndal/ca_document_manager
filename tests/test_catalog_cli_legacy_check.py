"""catalog_cli legacy-check: gates G-B1 (Increment options) and G-B2 (learned labels covered)
before the legacy field list is deleted. Read-only; labels only, never ids."""
from __future__ import annotations

import re

import pytest

from backend import catalog_cli
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
INC = fx.INCREMENT_ATTR
NEW_ATTR = "c0000000-0000-0000-0000-000000000001"
NEW_OPT = "d0000000-0000-0000-0000-000000000001"
EXTRA_OPT = "e0000000-0000-0000-0000-000000000008"
ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-", re.I)


@pytest.fixture
def store(clock):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    s.set_config(PID, "rfi_types", fx.RFI_TYPES)
    s.merge_attribute_labels(PID, {NEW_ATTR: "Impact To Ongoing Work"}, {NEW_ATTR: {NEW_OPT: "Yes"}})
    s.upsert_detail_rows(PID, fx.real_rfis())
    catalog_cli.seed_legacy(s, PID)
    return s


@pytest.fixture
def cli(store, monkeypatch):
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    return store


def _run(capsys, *argv):
    code = catalog_cli.main(["legacy-check", "--project", PID, *argv])
    out = capsys.readouterr().out
    assert not ID.search(out)  # labels only
    return code, out


def test_legacy_check_seeded_catalog_passes(cli, capsys):
    code, out = _run(capsys)
    assert code == 0
    assert "G-B1 Increment options: same" in out
    assert "G-B2 learned labels: covered" in out


def test_legacy_check_catalog_only_option_is_note(cli, capsys):
    cli.set_catalog_names(PID, "rfi", "seed", {}, {INC: {EXTRA_OPT: "INC 8"}}, "test")
    code, out = _run(capsys)
    assert code == 0
    notes = [ln for ln in out.splitlines() if ln.startswith("note:")]
    assert notes == ['note: option "INC 8" only in catalog (added in ACC)']
    assert "G-B1 Increment options: same" in out


def test_legacy_check_renamed_option_fails(cli, capsys):
    cli.set_catalog_names(PID, "rfi", "seed", {}, {INC: {fx.INCREMENT_OPTIONS[3]: "INC Three"}},
                          "test")
    code, out = _run(capsys)
    assert code == 1
    assert 'named "INC 3" in field list, "INC Three" in catalog' in out


def test_legacy_check_field_list_only_option_fails(cli, capsys, monkeypatch):
    real = catalog_cli.increment_options
    monkeypatch.setattr(catalog_cli, "increment_options",
                        lambda key: {**real(key), EXTRA_OPT: "INC 7"})
    code, out = _run(capsys)
    assert code == 1
    assert 'option "INC 7" only in field list' in out


def test_legacy_check_uncovered_label_fails(cli, capsys):
    cli.merge_attribute_labels(PID, {"c0000000-0000-0000-0000-000000000009": "Cost Impact"},
                               {NEW_ATTR: {"d0000000-0000-0000-0000-000000000009": "Maybe"}})
    code, out = _run(capsys)
    assert code == 1
    assert 'field "Cost Impact" has no catalog name' in out
    assert 'option "Impact To Ongoing Work / Maybe" has no catalog name' in out


def test_legacy_check_without_increment_field_fails(store, capsys, monkeypatch):
    store.set_catalog_names(PID, "rfi", "seed", {INC: "Phase"}, {}, "test")
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    code, out = _run(capsys)
    assert code == 1
    assert 'no field named "Increment"' in out


_WRITES = ("set_", "merge_", "upsert_", "record_", "update_", "create_", "delete_", "add_",
           "save_", "replace_", "mark_", "write_", "clear_", "try_sync_lock", "put_")


class _ReadOnly:
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        if name.startswith(_WRITES):
            raise AssertionError(f"legacy-check wrote: {name}")
        return getattr(self._inner, name)


def test_legacy_check_writes_nothing(store, capsys, monkeypatch):
    before = (store.get_catalog(PID, "rfi"), store.get_attribute_labels(PID))
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (_ReadOnly(store), None))
    code, _ = _run(capsys)
    assert code == 0
    assert (store.get_catalog(PID, "rfi"), store.get_attribute_labels(PID)) == before


def test_legacy_check_unknown_project(cli, capsys):
    assert catalog_cli.main(["legacy-check", "--project", "nope"]) == 2
