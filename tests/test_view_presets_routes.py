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
    assert inc3["rulePreset"] == inc3["baseFilter"]
    preset = dict(inc3["rulePreset"])
    assert preset.pop("fieldKey")  # the label field's key, stored with the rule
    assert preset == {"preset": "label", "v": 1, "tagSet": "inc", "value": 3,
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
    title_only = {k: x for k, x in v["rulePreset"].items() if k != "fieldKey"}
    title_only["where"] = ["title"]
    r = senv.http.put(url, headers=PM_AUTH,  # a leftover key of an unticked field is dropped
                      json={"version": v["version"],
                            "baseFilter": {**title_only, "fieldKey": "k"}})
    assert r.status_code == 200, r.text
    assert r.json()["rulePreset"] == title_only
    assert senv.store.get_view_def(P, v["id"])["base_filter"] == title_only
    out_of_range = {**title_only, "value": 9}
    r = senv.http.put(url, headers=PM_AUTH,
                      json={"version": v["version"] + 1, "baseFilter": out_of_range})
    assert r.status_code == 422, r.text


def test_put_label_rule_with_field_stamps_its_key(senv):
    """Codex review: a preset saved with the label field ticked stores the field's key."""
    assert _starter(senv, INC_BODY).status_code == 201
    v = next(x for x in listed(senv, PM_AUTH)["views"] if x["name"] == "INC 3")
    key = v["rulePreset"]["fieldKey"]
    sent = {k: x for k, x in v["rulePreset"].items() if k != "fieldKey"}
    sent["value"] = 4
    r = senv.http.put(f"{BASE}/views/{v['id']}", headers=PM_AUTH,
                      json={"version": v["version"], "baseFilter": sent})
    assert r.status_code == 200, r.text
    assert senv.store.get_view_def(P, v["id"])["base_filter"] == {**sent, "fieldKey": key}


def test_rule_conditions_is_the_expansion(senv):
    assert _starter(senv, INC_BODY).status_code == 201
    views = {v["name"]: v for v in listed(senv, PM_AUTH)["views"]}
    inc3 = views["INC 3"]
    raw = inc3["ruleConditions"]
    assert set(raw) == {"include", "review"}
    assert views["All RFIs"]["ruleConditions"] is None
    # saved as a custom rule, the expansion is a raw rule the preset matcher recognises
    url = f"{BASE}/views/{inc3['id']}"
    r = senv.http.put(url, headers=PM_AUTH, json={"version": inc3["version"],
                                                    "baseFilter": raw})
    assert r.status_code == 200, r.text
    assert r.json()["baseFilter"] == raw
    assert r.json()["rulePreset"] == inc3["rulePreset"]
    assert r.json()["ruleConditions"] == raw


def test_rule_conditions_null_when_expansion_fails(senv, monkeypatch):
    from backend.conditions import presets
    assert _starter(senv, INC_BODY).status_code == 201

    def boom(*a, **k):
        raise presets.LabelRuleError("too_many_labels", "too wide")
    monkeypatch.setattr(presets, "expand_label", boom)
    inc3 = next(v for v in listed(senv, PM_AUTH)["views"] if v["name"] == "INC 3")
    assert inc3["rulePreset"] is not None and inc3["ruleConditions"] is None


def test_has_label_field_true(senv):
    assert listed(senv, PM_AUTH)["hasLabelField"] is True
    r = senv.http.get(f"{BASE}/conditions/schema?kind=rfi", headers=PM_AUTH)
    assert r.status_code == 200 and r.json()["hasLabelField"] is True


def test_has_label_field_false(clock):
    env = make(clock, views=False)
    assert listed(env, PM_AUTH)["hasLabelField"] is False
    r = env.http.get(f"{BASE}/conditions/schema?kind=rfi", headers=PM_AUTH)
    assert r.status_code == 200 and r.json()["hasLabelField"] is False
