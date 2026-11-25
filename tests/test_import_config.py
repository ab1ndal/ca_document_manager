"""scripts/import_upstash_config.py without Redis or Postgres."""
import json

import pytest

from scripts import import_upstash_config as imp
from tests import fixtures as fx
from tests.fakes import InMemoryStore

CONFIGS = {"INC 3": {"searchTerm": "INC 3", "fields": ["title"]}}


def test_parse_bare_and_wrapped():
    assert imp.parse_configs(json.dumps(CONFIGS)) == CONFIGS
    assert imp.parse_configs(json.dumps({"configs": CONFIGS})) == CONFIGS
    with pytest.raises(ValueError):
        imp.parse_configs("[1, 2]")


def test_backup_and_refuse_overwrite_without_force(tmp_path):
    path = imp.write_backup(json.dumps(CONFIGS), CONFIGS, backup_dir=tmp_path)
    assert path.name.startswith("increments-") and json.loads(path.read_text())["configs"] == CONFIGS

    store = InMemoryStore()
    assert imp.import_configs(store, fx.PROJECT_ID, CONFIGS, force=False) is True
    assert store.get_config(fx.PROJECT_ID, "increments") == CONFIGS
    other = {"INC 1": {"searchTerm": "x", "fields": []}}
    assert imp.import_configs(store, fx.PROJECT_ID, other, force=False) is False
    assert store.get_config(fx.PROJECT_ID, "increments") == CONFIGS
    assert imp.import_configs(store, fx.PROJECT_ID, other, force=True) is True
    assert store.get_config(fx.PROJECT_ID, "increments") == other
