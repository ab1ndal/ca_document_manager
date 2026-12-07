"""Pure project access policy (no I/O)."""
from __future__ import annotations

from dataclasses import dataclass

ACTIONS = (
    "view", "export", "decide", "edit_rules", "manage_members",
    "edit_settings", "connect", "manage_project", "create_project",
    # appended last so _FULL (the first six) never shifts: NYA internal column values
    "edit_internal",
)

_FULL = frozenset(ACTIONS[:6])
_POLICY = {
    ("admin", True): frozenset(ACTIONS),
    ("admin", False): frozenset(ACTIONS),
    ("principal", True): _FULL | {"edit_internal"},
    ("pm", True): _FULL | {"edit_internal"},
    ("principal", False): frozenset({"view", "export"}),
    ("staff", True): frozenset({"view", "export", "decide", "edit_rules", "edit_internal"}),
}
_MEMBER_ROLES = ("pm", "staff")


@dataclass(frozen=True)
class Access:
    role: str | None
    assigned: bool


def resolve_access(user, member_role: str | None, project_status: str) -> Access | None:
    """Return the user's Access on a project, or None (treat as not found)."""
    if member_role is not None and member_role not in _MEMBER_ROLES:
        raise ValueError(f"unknown member role: {member_role!r}")
    if user.is_admin:
        return Access("admin", member_role is not None)
    if project_status == "archived":
        return None
    if user.is_principal:
        return Access("principal", member_role is not None)
    if member_role is not None:
        return Access(member_role, True)
    return Access(None, False)


def allowed(access: Access, action: str) -> bool:
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action!r}")
    if access.role == "admin":
        return True
    return action in _POLICY.get((access.role, access.assigned), frozenset())


def permissions(access: Access) -> list[str]:
    return [a for a in ACTIONS if allowed(access, a)]
