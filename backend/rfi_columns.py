"""Indexed columns derived from a raw ACC RFI. Shared by every Store implementation."""
from __future__ import annotations

from datetime import datetime, timezone


def parse_ts(value) -> datetime | None:
    """Parse an ACC ISO timestamp (e.g. '2026-02-04T19:33:52.814Z') to a tz-aware datetime."""
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def people_ids(value) -> set[str]:
    """The ids of an ACC people list (`assignedTo`, `coReviewers`, ...: [{id, type, ...}])."""
    return {p["id"] for p in value or [] if isinstance(p, dict) and p.get("id")}


def extract_columns(rfi: dict) -> dict:
    return {
        "custom_identifier": rfi.get("customIdentifier"),
        "status": rfi.get("status"),
        "assigned_ids": [a["id"] for a in rfi.get("assignedTo") or [] if a.get("id")],
        "rfi_type_id": rfi.get("rfiTypeId"),
        "created_at": parse_ts(rfi.get("createdAt")),
        "acc_updated_at": parse_ts(rfi.get("updatedAt")),
    }
