"""Closed RFIs in the views: status groups and the fallback involvement rule (pure helpers)."""
from __future__ import annotations

import pytest

from backend.store import (GROUP_KEYS, NON_TERMINAL_STATUSES, OPEN_STATUSES, TERMINAL_STATUSES,
                           VIEW_GROUPS, fallback_involved, is_terminal, view_group)
from tests import fixtures as fx

ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID


@pytest.mark.parametrize("status,inv,g", [
    ("open", True, 1), ("openRev2", True, 1), ("open", False, 2),
    ("answered", True, 2), ("draft", True, 2), ("submitted", False, 2), ("weirdNew", True, 2),
    ("closed", True, 3), ("void", False, 3), ("rejected", True, 3), (None, True, 2)])
def test_view_group(status, inv, g):
    assert view_group(status, inv) == g


def test_group_constants():
    assert TERMINAL_STATUSES == ("closed", "void", "rejected")
    assert set(OPEN_STATUSES) <= set(NON_TERMINAL_STATUSES)
    assert not set(TERMINAL_STATUSES) & set(NON_TERMINAL_STATUSES)
    assert VIEW_GROUPS == {"with_nya": 1, "open_other": 2, "closed": 3}
    assert GROUP_KEYS == ("with_nya", "open_other", "closed", "all")


def test_is_terminal_unknown_code_is_non_terminal():
    assert is_terminal("rejected") and is_terminal("void")
    assert not is_terminal("weirdNew") and not is_terminal(None) and not is_terminal("open")


def test_fallback_involved_any_status(rfi_factory):
    assert fallback_involved(rfi_factory(status="closed"), ME) is True
    assert fallback_involved(rfi_factory(status="answered"), ME) is True
    assert fallback_involved(rfi_factory(status="open"), OTHER) is False
    assert fallback_involved(rfi_factory(assignedTo=[{"id": OTHER}]), ME) is False
    assert fallback_involved(rfi_factory(), None) is False
