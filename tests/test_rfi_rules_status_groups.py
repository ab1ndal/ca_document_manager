"""One status-group list for the condition editor (`rfi_rules.STATUS_GROUPS`)."""
from backend.acc.fields import STATUS_OPTIONS
from backend.rfi_rules import (NON_TERMINAL_STATUSES, OPEN_STATUSES, STATUS_GROUPS,
                               TERMINAL_STATUSES)

NAMES = ["Open", "Answered", "Closed", "Void", "Draft", "Submitted", "Rejected"]


def test_status_groups_cover_every_known_status_once():
    ids = [s for _, group in STATUS_GROUPS for s in group]
    assert len(ids) == len(set(ids))
    assert set(ids) == {i for i, _ in STATUS_OPTIONS}
    assert [name for name, _ in STATUS_GROUPS] == NAMES


def test_open_group_is_open_statuses():
    assert dict(STATUS_GROUPS)["Open"] == OPEN_STATUSES


def test_terminal_and_non_terminal_are_grouped():
    grouped = {s for _, group in STATUS_GROUPS for s in group}
    assert set(TERMINAL_STATUSES + NON_TERMINAL_STATUSES) <= grouped


def test_one_definition():
    import backend.app_conditions as app_conditions
    import backend.conditions.fields as cfields
    import backend.rfi_rules as rfi_rules

    assert cfields.STATUS_GROUPS is rfi_rules.STATUS_GROUPS
    assert app_conditions.STATUS_GROUPS is rfi_rules.STATUS_GROUPS
