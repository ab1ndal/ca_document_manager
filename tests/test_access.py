import pytest

from backend.access import ACTIONS, Access, allowed, permissions, resolve_access
from backend.auth import User

ADMIN = User(oid="a", upn="a@x", name="A", is_admin=True)
PRINCIPAL = User(oid="p", upn="p@x", name="P", is_principal=True)
PLAIN = User(oid="u", upn="u@x", name="U")

FULL = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"]
MATRIX = {
    ("admin", True): list(ACTIONS),
    ("admin", False): list(ACTIONS),
    ("principal", True): [*FULL, "edit_internal"],
    ("pm", True): [*FULL, "edit_internal"],
    ("principal", False): ["view", "export"],
    ("staff", True): ["view", "export", "decide", "edit_rules", "edit_internal"],
    (None, False): [],
}


@pytest.mark.parametrize("key,expected", list(MATRIX.items()))
@pytest.mark.parametrize("action", ACTIONS)
def test_matrix(key, expected, action):
    role, assigned = key
    assert allowed(Access(role, assigned), action) is (action in expected)


@pytest.mark.parametrize("key,expected", list(MATRIX.items()))
def test_permissions_order(key, expected):
    assert permissions(Access(*key)) == [a for a in ACTIONS if a in expected]


def test_archived_hidden_from_non_admin():
    assert resolve_access(PLAIN, "pm", "archived") is None
    assert resolve_access(PRINCIPAL, None, "archived") is None
    acc = resolve_access(ADMIN, None, "archived")
    assert acc == Access("admin", False)
    assert permissions(acc) == list(ACTIONS)


def test_unknown_action_raises():
    with pytest.raises(ValueError):
        allowed(Access("pm", True), "nope")


def test_principal_member_is_assigned():
    assert resolve_access(PRINCIPAL, "staff", "active") == Access("principal", True)
    assert resolve_access(PRINCIPAL, None, "active") == Access("principal", False)


def test_no_role_no_membership_has_nothing():
    acc = resolve_access(PLAIN, None, "active")
    assert acc == Access(None, False)
    assert permissions(acc) == []


def test_member_roles_and_unknown_role():
    assert resolve_access(PLAIN, "pm", "setup") == Access("pm", True)
    assert resolve_access(PLAIN, "staff", "active") == Access("staff", True)
    with pytest.raises(ValueError):
        resolve_access(PLAIN, "boss", "active")


def test_edit_internal_roles():
    assert ACTIONS[-1] == "edit_internal"
    for key in (("admin", True), ("admin", False), ("pm", True), ("principal", True),
                ("staff", True)):
        assert allowed(Access(*key), "edit_internal"), key
    assert not allowed(Access("principal", False), "edit_internal")
    assert not allowed(Access(None, False), "edit_internal")


def test_full_slice_unchanged():
    from backend import access

    assert access._FULL == {"view", "export", "decide", "edit_rules", "manage_members",
                            "edit_settings"}
