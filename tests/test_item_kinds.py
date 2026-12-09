"""The document kinds (`backend.item_kinds`, submittals plan Task 1)."""
from __future__ import annotations

import logging

import pytest

from backend import item_kinds, rfi_rules, submittal_rules


def test_enabled_kinds_defaults_to_rfi(caplog):
    assert item_kinds.enabled_kinds({"item_kinds": None}) == ("rfi",)
    assert item_kinds.enabled_kinds({}) == ("rfi",)
    assert item_kinds.enabled_kinds({"item_kinds": ["rfi"]}) == ("rfi",)
    assert item_kinds.enabled_kinds({"item_kinds": ["submittal", "rfi"]}) == \
        ("rfi", "submittal")
    with caplog.at_level(logging.WARNING, logger="backend.item_kinds"):
        assert item_kinds.enabled_kinds({"id": "p1", "item_kinds": ["rfi", "bogus"]}) == \
            ("rfi",)
    assert any("bogus" in r.getMessage() for r in caplog.records)


def test_enabled_kinds_stored_without_rfi():
    """A stored list without `rfi` means RFIs off (setup flow): RFIs are not forced on."""
    assert item_kinds.enabled_kinds({"item_kinds": ["submittal"]}) == ("submittal",)
    assert item_kinds.enabled_kinds({"item_kinds": ("submittal",)}) == ("submittal",)


@pytest.mark.parametrize("stored", [[], (), ["bogus"], ["RFI", "x"], "rfi", 3])
def test_enabled_kinds_empty_or_unknown_falls_back_to_rfi(stored, caplog):
    """A project never has no kind: empty / all-unknown / not a list -> RFIs, with a WARNING."""
    with caplog.at_level(logging.WARNING, logger="backend.item_kinds"):
        assert item_kinds.enabled_kinds({"id": "p1", "item_kinds": stored}) == ("rfi",)
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_landing_kind():
    assert item_kinds.landing_kind({}) == "rfi"
    assert item_kinds.landing_kind({"item_kinds": ["rfi", "submittal"]}) == "rfi"
    assert item_kinds.landing_kind({"item_kinds": ["submittal"]}) == "submittal"
    assert item_kinds.landing_kind({"item_kinds": []}) == "rfi"


def test_new_project_kinds():
    assert item_kinds.NEW_PROJECT_KINDS == ("rfi", "submittal")
    assert set(item_kinds.NEW_PROJECT_KINDS) <= set(item_kinds.ALL_KINDS)


def test_kind_constants():
    assert (item_kinds.RFI, item_kinds.SUBMITTAL) == ("rfi", "submittal")
    assert item_kinds.ALL_KINDS == ("rfi", "submittal")
    assert set(item_kinds.SPECS) == set(item_kinds.ALL_KINDS)


def test_rfi_spec_matches_rfi_rules():
    rules = item_kinds.spec("rfi").rules
    assert rules.terminal_states == frozenset(rfi_rules.TERMINAL_STATUSES)
    assert rules.open_states == frozenset(rfi_rules.OPEN_STATUSES)
    assert rules.ignored_states == frozenset(rfi_rules.IGNORED_STATUSES)
    assert rules.status_groups is rfi_rules.STATUS_GROUPS
    s = item_kinds.spec("rfi")
    assert (s.kind, s.noun, s.noun_plural, s.number_key) == \
        ("rfi", "RFI", "RFIs", "customIdentifier")


def test_submittal_spec_matches_submittal_rules():
    s = item_kinds.spec("submittal")
    assert (s.kind, s.noun, s.noun_plural, s.number_key) == \
        ("submittal", "Submittal", "Submittals", "number")
    assert s.rules.terminal_states == submittal_rules.TERMINAL_STATES
    assert s.rules.ignored_states == submittal_rules.IGNORED_STATES
    assert s.rules.open_states == submittal_rules.OPEN_STATES
    assert s.rules.status_groups is submittal_rules.STATE_GROUPS


def test_spec_unknown_kind_raises():
    for bad in ("bogus", "", None, "RFI"):
        with pytest.raises(ValueError):
            item_kinds.spec(bad)


def test_specs_are_frozen():
    with pytest.raises(AttributeError):
        item_kinds.spec("rfi").noun = "x"  # type: ignore[misc]
