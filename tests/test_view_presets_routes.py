"""Task 5: the starter writes label presets; the views list shows `rulePreset` /
`baseSummary`; PUT /views takes a label-rule base filter (bad shape: 400 + code)."""
from __future__ import annotations

import pytest

from tests.test_app import BASE, PM_AUTH, P, make
from tests.test_app_conditions import (INC_BODY, _starter, listed,
                                       _synced_project_with_increment_field)


@pytest.fixture
def senv(clock):
    return _synced_project_with_increment_field(make(clock, views=False))


def test_listing_shows_preset_and_sentence(senv):
    assert _starter(senv, INC_BODY).status_code == 201
    views = {v["name"]: v for v in listed(senv, PM_AUTH)["views"]}
    inc3 = views["INC 3"]
    assert inc3["rulePreset"] == inc3["baseFilter"] == {
        "preset": "label", "v": 1, "tagSet": "inc", "value": 3,
        "where": ["field", "type", "title"]}
    assert inc3["baseSummary"].startswith("RFIs labelled INC 3 in Increment (the label field)")
    assert views["All RFIs"]["rulePreset"] is None
    assert views["All RFIs"]["baseSummary"] is None


def test_put_view_label_rule(senv):
    assert _starter(senv, INC_BODY).status_code == 201
    v = next(x for x in listed(senv, PM_AUTH)["views"] if x["name"] == "INC 3")
    url = f"{BASE}/views/{v['id']}"
    bad = {**v["rulePreset"], "where": ["title", "type"]}
    r = senv.http.put(url, headers=PM_AUTH, json={"version": v["version"], "baseFilter": bad})
    assert r.status_code == 400 and r.json()["error"] == "invalid_label_rule", r.text
    title_only = {**v["rulePreset"], "where": ["title"]}
    r = senv.http.put(url, headers=PM_AUTH,
                      json={"version": v["version"], "baseFilter": title_only})
    assert r.status_code == 200, r.text
    assert r.json()["rulePreset"] == title_only
    assert senv.store.get_view_def(P, v["id"])["base_filter"] == title_only
    out_of_range = {**title_only, "value": 9}
    r = senv.http.put(url, headers=PM_AUTH,
                      json={"version": v["version"] + 1, "baseFilter": out_of_range})
    assert r.status_code == 422, r.text
