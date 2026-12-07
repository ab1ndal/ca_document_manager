"""Domain exceptions. The API layer maps each to an HTTP response (see global constraints)."""
from __future__ import annotations


class AuthRequired(Exception):
    """401 {"error": "unauthenticated"}."""


class Forbidden(Exception):
    """403."""


class NotFound(Exception):
    """404."""


class LeftCompany(Exception):
    """403 {"error": "left_company"}: the signed-in person is marked "Left NYA" on the firm
    list (every route but the project ones, which answer 404, and the public three)."""


class AccAuthExpired(Exception):
    """409 {"error": "acc_disconnected"}: the ACC connection must be re-established by an admin."""


class AccError(Exception):
    """502 {"error": "acc_error", "status": n}."""

    def __init__(self, status: int, body: str = ""):
        super().__init__(f"ACC error {status}: {body[:200]}" if body else f"ACC error {status}")
        self.status = status
        self.body = body


class Conflict(Exception):
    """409 {"error": "conflict", "row": Row | null, "bucket": str | null, "internalPeople"}
    (`people`: the labels of the Person ids on `row`, `{}` when none)."""

    def __init__(self, row: dict | None = None, bucket: str | None = None,
                 people: dict | None = None):
        super().__init__("conflict")
        self.row = row
        self.bucket = bucket
        self.people = people or {}


class ServiceUnavailable(Exception):
    """503 {"error": "db_unavailable"}."""


class AuthUnavailable(Exception):
    """503 {"error": "auth_unavailable"}: Entra's signing keys can't be fetched, so no token
    can be checked (our outage, not a bad token; not the database either)."""


class Busy(Exception):
    """503 {"error": "busy"} + Retry-After: a download cannot start now (every download slot is
    taken, or ACC asked the whole process to pause); try again after `retry_after` seconds."""

    def __init__(self, retry_after: int):
        super().__init__("busy")
        self.retry_after = max(1, int(retry_after))


class DownloadTooLarge(Exception):
    """413 {"error": "too_large", "maxFiles": n, "maxMb": n}: an attachment download over the
    file-count or byte limit."""

    def __init__(self, max_files: int, max_bytes: int):
        super().__init__("download too large")
        self.max_files = max_files
        self.max_bytes = max_bytes


class StaleCatalog(Exception):
    """409 {"error": "stale_catalog", "catalog": ...}: the field catalog changed since the
    editor read it (`version` is the current one); nothing was written."""

    def __init__(self, version: int):
        super().__init__(f"stale catalog (current version {version})")
        self.version = version


class StaleSettings(Exception):
    """409: a settings document (scope, received definition, tag sets) changed since the
    editor read it; `version`/`value` are the current ones. Nothing was written."""

    def __init__(self, version: int, value=None):
        super().__init__(f"stale settings (current version {version})")
        self.version = version
        self.value = value


class StaleView(Exception):
    """409: a saved view changed (or was edited by someone else) since the editor read it;
    `view` is the current copy. Nothing was written."""

    def __init__(self, view: dict):
        super().__init__(f"stale view (current version {view.get('version')})")
        self.view = view


class DuplicateName(Exception):
    """409 {"error": "duplicate_name", "what", "name"}: another visible field (or another
    option of the same field, or another view of the same group: shared views, or one
    owner's private views) is already called this, case and spacing folded."""

    def __init__(self, name: str, what: str):
        super().__init__(f"duplicate {what} name {name!r}")
        self.name = name
        self.what = what


class StaleRule(Exception):
    """409: a highlight rule changed since the editor read it; `current` is the stored copy
    (None: deleted meanwhile). Nothing was written."""

    def __init__(self, current: dict | None):
        version = current.get("version") if current else None
        super().__init__(f"stale highlight rule (current version {version})")
        self.current = current


class RulesChanged(Exception):
    """409: a reorder did not list exactly the stored highlight rules (someone added or
    deleted one meanwhile); `current` is the stored list in priority order. Nothing written."""

    def __init__(self, current: list[dict]):
        super().__init__("highlight rules changed")
        self.current = current


class RuleLimit(Exception):
    """422: a project and item kind already has `limit` highlight rules."""

    def __init__(self, limit: int):
        super().__init__(f"at most {limit} highlight rules")
        self.limit = limit


class ViewsExist(Exception):
    """409 {"error": "views_exist"}: starter views are created only while the project has no
    shared view (another admin was quicker). Nothing was written."""


class ViewIdUsed(Exception):
    """409 {"error": "view_id_used"}: a new view id already has decisions or visits (a deleted
    view's rows outlive it); a retry generates new ids. Nothing was written."""


class InternalValueConflict(Exception):
    """409 {"error": "conflict", ...}: the NYA cell changed since the editor read it;
    `current` = {value, version, updatedAt, updatedBy, updatedByName} (version None: no value
    yet). Nothing was written."""

    def __init__(self, current: dict):
        super().__init__(f"internal value conflict (current version {current.get('version')})")
        self.current = current


class StaleInternalColumn(Exception):
    """409 {"error": "stale_internal_column", "column"}: the NYA column changed since the
    editor read it; `current` is the stored column. Nothing was written."""

    def __init__(self, current: dict):
        super().__init__(f"stale internal column (current version {current.get('version')})")
        self.current = current


class ViewHasInternalColumns(Exception):
    """409 {"error": "view_has_internal_columns", "columns"}: the view owns NYA columns that
    are not archived (deleting it or making it private would strand their values)."""

    def __init__(self, view_id: str, names: list[str]):
        super().__init__(f"view {view_id!r} owns NYA columns: {', '.join(names)}")
        self.view_id = view_id
        self.names = list(names)


class CellLocked(Exception):
    """423 {"error": "locked", "name", "ttlMs", "otherTab"}: someone else holds a live edit
    lock on the NYA cell (`backend.cell_locks.locked_json`). `current` is the lock row
    (`column_id`, `item_id`, `lease_id`, `holder_key`, `holder_name`, `session_id`, `ttl_ms`,
    ...; never sent as is), or None when the lock went away in between. Nothing was written."""

    def __init__(self, current: dict | None):
        super().__init__("cell locked")
        self.current = current


class LockLost(Exception):
    """410 {"error": "lock_lost", "name"?, "reason"}: the caller's lease no longer holds the
    cell (expired, taken over, or past the max hold). `current` is the lock row now holding
    it, or None."""

    def __init__(self, current: dict | None, reason: str = "expired"):
        super().__init__(f"lock lost ({reason})")
        self.current = current
        self.reason = reason


class TooManyLocks(Exception):
    """429 {"error": "too_many_locks"}: the user already holds `LOCK_MAX_PER_USER` live cell
    locks (other tabs / sessions). Nothing was written."""

    def __init__(self):
        super().__init__("too many cell locks")


class LiveOff(Exception):
    """503 {"error": "live_off"}: live updates are switched off (`LIVE_UPDATES=0`)."""

    def __init__(self):
        super().__init__("live updates off")


class LiveBusy(Exception):
    """503 {"error": "live_busy"}: this instance holds `LIVE_MAX_STREAMS` live streams, or
    it is shutting down. The client backs off and keeps working without live updates."""

    def __init__(self):
        super().__init__("live busy")


class TooManyStreams(Exception):
    """429 {"error": "too_many_streams"}: the user already has live streams of
    `LIVE_MAX_SESSIONS_PER_USER` distinct tab sessions on this instance."""

    def __init__(self):
        super().__init__("too many live streams")


class BadSession(Exception):
    """400 {"error": "bad_session"}: a live stream or cell lock call whose tab `session` is
    not 16-64 of [A-Za-z0-9_-] (`backend.cell_locks.valid_session`)."""

    def __init__(self):
        super().__init__("bad session")
