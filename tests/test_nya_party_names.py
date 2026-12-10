"""Company / role names from RFI activity logs (plan 2026-12-09-shared-nya-parties, Task 2):
the pure harvest, `catalog_cli party-names` and the sync's activity crawl."""
from __future__ import annotations

import json

import pytest

from backend import catalog_cli
from backend import history_names as hn
from backend.conditions import model
from tests import fixtures as fx
from tests.fakes import InMemoryStore
from tests.test_sync import PID, make_env, sync_

NYA_CO = "273700666"
ROLE = "420914918"


def _watchers_entry(published="2026-03-01T00:00:00Z"):
    return {"id": "a1", "published": published, "verb": "update",
            "rfi": {"watchers": [{"id": NYA_CO, "name": "NYA", "type": "company"},
                                 {"id": ROLE, "name": "IOR RFIs", "type": "role"}]}}


def test_party_names_latest_wins_and_types_only():
    entries = [
        {"published": "2026-03-02T10:00:00Z", "rfi": {"watchers": [
            {"id": NYA_CO, "name": "NYA old", "type": "company"},
            {"id": ROLE, "name": "IOR RFIs", "type": "role"},
            {"id": "U1", "name": "Some One", "type": "user"},
            {"id": "999", "name": "999", "type": "company"}]}},
        {"published": "2026-04-02T10:00:00Z", "differences": [{
            "propertyName": "coReviewers",
            "newValue": [{"id": NYA_CO, "name": " NYA ", "type": "company"}]}]},
        {"published": None, "rfi": {"watchers": [
            {"id": NYA_CO, "name": "No time", "type": "company"}]}},
        "not an entry",
    ]
    assert hn.party_names(entries) == {"company": {NYA_CO: "NYA"}, "role": {ROLE: "IOR RFIs"}}
    assert hn.party_names([]) == {"company": {}, "role": {}}
    merged = hn.merge_party_names({"company": {"A": "x"}, "role": {}},
                                  {"company": {"A": "y", "B": "z"}, "role": {}})
    assert merged == {"company": {"A": "y", "B": "z"}, "role": {}}


@pytest.fixture
def cli(clock, monkeypatch):
    s = InMemoryStore(now=clock)
    s.create_project(PID, "Project", "acc", "a@nya.com")
    s.upsert_search_rows(PID, [fx.make_rfi()])
    monkeypatch.setattr(catalog_cli, "_store_from_env", lambda: (s, None))
    return s


def test_cli_party_names(cli, capsys):
    rid = cli.list_rfis(PID)[0]["id"]
    cli.set_activity_log(PID, {rid: ("s", None, [_watchers_entry()])})
    assert catalog_cli.main(["party-names", "--project", PID, "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["companiesFound"], out["companiesWritten"], out["rolesWritten"]) == (1, 1, 1)
    assert cli.get_submittal_lookups(PID) == {}  # dry run: nothing written
    assert catalog_cli.main(["party-names", "--project", PID]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["companiesWritten"] == 1 and out["dryRun"] is False
    assert cli.get_submittal_lookups(PID)["company_names"] == {
        NYA_CO: {"name": "NYA", "source": "history"}}
    assert catalog_cli.main(["party-names", "--project", PID]) == 0
    assert json.loads(capsys.readouterr().out)["companiesWritten"] == 0  # unchanged
    assert catalog_cli.main(["party-names", "--project", "nope"]) == 2


def test_crawl_stores_company_and_role_names(clock):
    rfi = fx.make_rfi()
    store, acc = make_env(clock, [rfi])
    acc.activities[rfi["id"]] = [_watchers_entry()]
    res = sync_(acc, store, "full", clock)
    assert res["status"] == "ok", res
    assert res["counts"]["party_names_from_history"] == 2
    lookups = store.get_submittal_lookups(PID)
    assert lookups["company_names"][NYA_CO] == {"name": "NYA", "source": "history"}
    assert lookups["role_names"][ROLE] == {"name": "IOR RFIs", "source": "history"}
    assert store.set_party_names(PID, "company", {NYA_CO: "NYA"}, "history") == 0


def test_nya_ref_is_a_people_value_with_a_name():
    from backend.conditions.history import NYA_RECEIVED, nya_ref_rule

    assert model._valid_value("people", "in", {"ref": "nya"})
    assert not model._valid_value("people", "in", {"ref": "team"})
    rule, changed = nya_ref_rule({"condition": {"any": [
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}, {"ref": "nya"}]},
        {"field": "coReviewers", "op": "in", "values": [{"person": "X"}]}]}})
    assert changed
    assert rule["condition"]["any"][0]["values"] == [{"ref": "nya"}]
    assert rule["condition"]["any"][1]["values"] == [{"person": "X"}]
    assert nya_ref_rule(NYA_RECEIVED) == (NYA_RECEIVED, False)
