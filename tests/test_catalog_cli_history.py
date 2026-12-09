"""catalog_cli names-from-history (in-memory store, mocked ACC client; never live)."""
from __future__ import annotations

import json

import pytest

from backend import catalog_cli
from backend import history_names as hn
from tests import fixtures as fx
from tests.fakes import InMemoryStore

PID = fx.PROJECT_ID
FIELD = "f0000000-0000-0000-0000-00000000000a"
GONE = "f0000000-0000-0000-0000-00000000000b"
O1 = "a0000000-0000-0000-0000-00000000000a"
O2 = "a0000000-0000-0000-0000-00000000000b"


class Client:
    def __init__(self, activities):
        self.activities = activities
        self.calls: list[str] = []

    def rfi_activities(self, rid):
        self.calls.append(rid)
        acts = self.activities.get(rid, [])
        if isinstance(acts, BaseException):
            raise acts
        return acts


def entry(published, key, prop, *values):
    return {"published": published, "model": "rfi",
            "differences": [{"customAttributeId": key, "propertyName": prop, "oldValue": [],
                             "newValue": list(values)}]}


@pytest.fixture
def env(clock):
    store = InMemoryStore(now=clock)
    store.create_project(PID, "Project", "acc", "a@nya.com")
    rfis = [fx.make_rfi(customAttributes=[{"id": FIELD, "values": [O1]}]) for _ in range(3)]
    rfis.append(fx.make_rfi(customAttributes=[{"id": FIELD, "values": [O2]},
                                              {"id": GONE, "values": ["free text"]}]))
    store.upsert_detail_rows(PID, rfis)
    catalog_cli.discover(store, PID)
    acts = {rfis[0]["id"]: [entry("2026-01-01T00:00:00Z", FIELD, "Materiality",
                                  {"name": "Non-Material", "id": O1})],
            rfis[3]["id"]: [entry("2026-02-01T00:00:00Z", FIELD, "Materiality",
                                  {"name": "Material", "id": O2})]}
    return store, rfis, Client(acts)


def test_names_from_history_names_and_reports_rest(env):
    store, rfis, client = env
    out = catalog_cli.names_from_history(store, PID, client=client, per=6)
    assert out["fieldsNamed"] == 1 and out["optionsNamed"] == 2
    assert out["rfisRead"] == 4 and out["readFailed"] == 0
    assert out["stillUnnamed"] == {"fields": ["Unnamed field 2"], "options": []}
    rows = {r["field_key"]: r for r in store.get_catalog(PID, "rfi")["fields"]}
    assert rows[FIELD]["name_sync"] == "Materiality"
    assert hn.state_from_json(store.get_config(PID, hn.CONFIG_KEY))[0][FIELD][1] == "Materiality"
    text = json.dumps(out)
    assert FIELD not in text and O1 not in text  # names, never ids


def test_names_from_history_per_limits_reads(env):
    store, rfis, client = env
    catalog_cli.names_from_history(store, PID, client=client, per=1)
    assert len(client.calls) <= 3  # one per unnamed field / option


def test_names_from_history_dry_run_writes_nothing(env):
    store, _, client = env
    version = store.get_catalog(PID, "rfi")["version"]
    out = catalog_cli.names_from_history(store, PID, client=client, dry_run=True)
    assert out["dryRun"] is True and out["fieldsNamed"] == 1 and out["optionsNamed"] == 2
    assert out["stillUnnamed"]["fields"] == ["Unnamed field 2"]
    assert store.get_catalog(PID, "rfi")["version"] == version
    assert store.get_config(PID, hn.CONFIG_KEY) is None


def test_names_from_history_read_failure_counted(env):
    store, rfis, client = env
    client.activities[rfis[0]["id"]] = RuntimeError("boom")
    out = catalog_cli.names_from_history(store, PID, client=client)
    assert out["readFailed"] == 1 and out["optionsNamed"] == 1
    assert [o for o in out["stillUnnamed"]["options"]
            if o.startswith("Materiality / Unnamed option ")]


def test_names_from_history_unknown_project(env):
    with pytest.raises(KeyError):
        catalog_cli.names_from_history(env[0], "nope", client=env[2])


def test_cli_names_from_history(env, monkeypatch, capsys):
    store, _, client = env
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    monkeypatch.setattr(catalog_cli, "_client_for", lambda s, pid: client)
    assert catalog_cli.main(["names-from-history", "--project", "nope"]) == 2
    assert catalog_cli.main(["names-from-history", "--project", PID, "--dry-run",
                             "--per", "2"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["dryRun"] is True and printed["projectId"] == PID
    assert catalog_cli.main(["names-from-history", "--project", PID]) == 0
    assert json.loads(capsys.readouterr().out)["fieldsNamed"] == 1


def test_cli_names_from_history_refused_when_rfis_off(env, monkeypatch, capsys):
    """RFIs turned off: exit 2 with the message, nothing read (no ACC call, no write)."""
    store, _, client = env
    store.set_item_kinds(PID, ["submittal"], "a@nya.com")
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    monkeypatch.setattr(catalog_cli, "_client_for", lambda s, pid: client)
    version = store.get_catalog(PID, "rfi")["version"]
    assert catalog_cli.main(["names-from-history", "--project", PID]) == 2
    assert "RFIs are turned off for this project" in capsys.readouterr().err
    assert client.calls == [] and store.get_catalog(PID, "rfi")["version"] == version


def test_cli_all_reads_failed_exit_1(env, monkeypatch, capsys):
    store, rfis, _ = env
    client = Client({r["id"]: RuntimeError("down") for r in rfis})
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    monkeypatch.setattr(catalog_cli, "_client_for", lambda s, pid: client)
    assert catalog_cli.main(["names-from-history", "--project", PID]) == 1


# ---------------------------------------------------------------- review fixes

def test_stored_logs_first_no_acc_calls(env):
    store, rfis, client = env
    store.set_activity_log(PID, {rid: ("sig", None, acts)
                                 for rid, acts in client.activities.items()})
    out = catalog_cli.names_from_history(store, PID, client=client)
    assert out["storedLogsRead"] == 2 and out["fieldsNamed"] == 1 and out["optionsNamed"] == 2
    # only the field no stored log names is read live, from RFIs without a stored log
    assert out["stillUnnamed"]["fields"] == ["Unnamed field 2"]
    assert not set(client.calls) & set(client.activities)


def test_no_live_reads_nothing_from_acc(env):
    store, rfis, client = env
    store.set_activity_log(PID, {rfis[0]["id"]: ("sig", None, client.activities[rfis[0]["id"]])})
    out = catalog_cli.names_from_history(store, PID, client=client, live=False)
    assert client.calls == [] and out["rfisRead"] == 0
    assert out["fieldsNamed"] == 1 and out["optionsNamed"] == 1


def test_busy_sync_lock_skips(env):
    store, _, client = env
    with store.try_sync_lock(PID):
        with pytest.raises(catalog_cli.Busy):
            catalog_cli.names_from_history(store, PID, client=client)
    assert client.calls == [] and store.get_config(PID, hn.CONFIG_KEY) is None


def test_cli_busy_exit_1(env, monkeypatch, capsys):
    store, _, client = env
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (store, None))
    monkeypatch.setattr(catalog_cli, "_client_for", lambda s, pid: client)
    with store.try_sync_lock(PID):
        assert catalog_cli.main(["names-from-history", "--project", PID]) == 1
    assert "sync" in capsys.readouterr().err


def test_connection_change_mid_run_writes_nothing(env):
    store, rfis, client = env
    real = client.rfi_activities

    def reconnect(rid):
        store.replace_connection(PID, "a2", "r2", 3600, "someone", "Someone")
        return real(rid)

    client.rfi_activities = reconnect
    version = store.get_catalog(PID, "rfi")["version"]
    with pytest.raises(ValueError):
        catalog_cli.names_from_history(store, PID, client=client)
    assert store.get_catalog(PID, "rfi")["version"] == version
    assert store.get_config(PID, hn.CONFIG_KEY) is None
