"""Storage contract (Store protocol), value types and the ACC client protocol.

Implementations: `backend.pg_store.PostgresStore` (Postgres) and `tests.fakes.InMemoryStore`.
Every implementation takes an injectable clock `now: Callable[[], datetime]` in its constructor.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, ContextManager, Iterable, Protocol, runtime_checkable

OPEN_STATUSES = ("open", "openRev1", "openRev2")
SYNC_KINDS = ("incremental", "full")
DECISIONS = ("accepted", "rejected", None)
OAUTH_STATE_TTL_SECONDS = 600
RUNNING_HEARTBEAT_SECONDS = 120
STALE_INCREMENTAL_SECONDS = 30 * 60
STALE_FULL_SECONDS = 36 * 3600


def is_candidate(columns: dict, deleted: bool, user_id: str | None) -> bool:
    """Open, non-deleted, and assigned to the connected ACC identity."""
    return (
        user_id is not None
        and not deleted
        and columns.get("status") in OPEN_STATUSES
        and user_id in (columns.get("assigned_ids") or [])
    )


@dataclass(frozen=True)
class Credentials:
    """Stored ACC OAuth tokens.

    `version` is the credential version: it increases on every credential write
    (`replace_connection` and each successful refresh in `refresh_locked`) and is used only
    for refresh staleness. It is NOT the connection generation (`get_acc_identity()["version"]`).
    """

    access_token: str
    refresh_token: str
    expires_at: datetime
    version: int


@dataclass(frozen=True)
class Decision:
    rfi_id: str
    increment: int
    decision: str | None  # None = cleared (tombstone)
    signature: str
    version: int
    decided_at: datetime
    decided_by: str  # "<oid>|<upn>"


@dataclass(frozen=True)
class StoredRfi:
    data: dict
    first_seen_at: datetime
    became_candidate_at: datetime | None
    acc_updated_at: datetime | None
    has_detail: bool
    deleted_at: datetime | None


class SyncLock(Protocol):
    def alive(self) -> bool: ...


@runtime_checkable
class AccLike(Protocol):
    def search_rfis(self, body: dict) -> dict: ...
    def rfi_detail(self, rfi_id: str) -> dict: ...  # AccError(404) when gone
    def rfi_types(self) -> dict[str, str]: ...
    def credentials_version(self) -> int:
        """The connection generation (== `Store.get_acc_identity()["version"]`), NOT
        `Credentials.version`. Unchanged by token refreshes; a change means an admin
        reconnected or disconnected ACC, which fences a running sync."""
        ...


@runtime_checkable
class Store(Protocol):
    # credentials and identity
    #
    # Two independent counters:
    # - credential version (`Credentials.version`): bumps on every credential write, i.e.
    #   replace_connection and each successful refresh. Used only for refresh staleness.
    # - connection generation (`get_acc_identity()["version"]`): bumps ONLY in
    #   replace_connection and clear_connection, never on refresh. Fences running syncs.
    def get_credentials(self) -> Credentials | None: ...

    def replace_connection(self, access_token: str, refresh_token: str, expires_in: int,
                           user_id: str, name: str) -> int:
        """Atomically save credentials, set acc_identity, delete pending oauth states and bump
        both counters. Returns the new connection generation."""
        ...

    def clear_connection(self) -> int:
        """Delete credentials and pending oauth states, keep the identity (connected=false),
        bump the generation. Returns the new connection generation."""
        ...

    def refresh_locked(self, stale_version: int,
                       do_refresh: Callable[[str], dict]) -> Credentials:
        """Serialized refresh. If `Credentials.version != stale_version`, return the current
        credentials untouched; otherwise call `do_refresh(refresh_token)` and save the result
        with a bumped credential version. Never changes the connection generation."""
        ...

    def get_acc_identity(self) -> dict | None:
        """`{user_id, name, connected, version}`; `version` is the connection generation."""
        ...


    # oauth state
    def create_oauth_state(self, admin_oid: str) -> tuple[str, str]: ...
    def consume_oauth_state(self, state: str, browser_nonce: str) -> str | None: ...

    # config
    def get_config(self, project_id: str, key: str) -> Any | None: ...
    def set_config(self, project_id: str, key: str, value: Any) -> None: ...

    # decisions
    def get_decisions(self, project_id: str, increment: int) -> dict[str, Decision]: ...
    def decide_atomic(self, project_id: str, increment: int, rfi_id: str,
                      decision: str | None, expected_version: int | None,
                      expected_signature: str,
                      evaluate: Callable[[StoredRfi | None], tuple[str | None, bool]],
                      decided_by: str) -> Decision: ...

    # rfis
    def upsert_search_rows(self, project_id: str, rows: Iterable[dict]) -> int: ...
    def upsert_detail_rows(self, project_id: str, rows: Iterable[dict]) -> int: ...
    def open_without_detail(self, project_id: str) -> list[str]: ...
    def candidate_ids(self, project_id: str, user_id: str) -> set[str]: ...
    def open_candidates(self, project_id: str, user_id: str) -> list[StoredRfi]: ...
    def get_rfi(self, project_id: str, rfi_id: str) -> StoredRfi | None: ...
    def all_ids(self, project_id: str) -> set[str]: ...
    def mark_deleted(self, project_id: str, ids: set[str]) -> int: ...

    # sync state
    def get_sync_state(self, project_id: str, kind: str) -> dict | None: ...
    def start_sync(self, project_id: str, kind: str) -> None: ...
    def heartbeat(self, project_id: str, kind: str) -> None: ...
    def finish_sync(self, project_id: str, kind: str, status: str, counts: dict,
                    warnings: list[str], error: str | None,
                    watermark: datetime | None) -> None: ...
    def sync_health(self, project_id: str) -> dict: ...

    # visits
    def get_last_seen(self, project_id: str, user_oid: str, view: str) -> datetime | None: ...
    def set_last_seen(self, project_id: str, user_oid: str, view: str,
                      cutoff: datetime) -> None: ...

    # locks
    def try_sync_lock(self, project_id: str) -> ContextManager[SyncLock | None]: ...
