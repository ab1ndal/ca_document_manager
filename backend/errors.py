"""Domain exceptions. The API layer maps each to an HTTP response (see global constraints)."""
from __future__ import annotations


class AuthRequired(Exception):
    """401 {"error": "unauthenticated"}."""


class Forbidden(Exception):
    """403."""


class NotFound(Exception):
    """404."""


class AccAuthExpired(Exception):
    """409 {"error": "acc_disconnected"}: the ACC connection must be re-established by an admin."""


class AccError(Exception):
    """502 {"error": "acc_error", "status": n}."""

    def __init__(self, status: int, body: str = ""):
        super().__init__(f"ACC error {status}: {body[:200]}" if body else f"ACC error {status}")
        self.status = status
        self.body = body


class Conflict(Exception):
    """409 {"error": "conflict", "row": Row | null, "bucket": str | null}."""

    def __init__(self, row: dict | None = None, bucket: str | None = None):
        super().__init__("conflict")
        self.row = row
        self.bucket = bucket


class ServiceUnavailable(Exception):
    """503 {"error": "db_unavailable"}."""
