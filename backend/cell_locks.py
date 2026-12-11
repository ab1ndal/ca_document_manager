"""Pure rules of NYA cell edit locks and live updates: the binding numbers, the NOTIFY payload
(`cadocmgr_live`) encode / decode, the client JSON of locks, unlocks and cells, leases, stream
cursors and the SSE wire format. No I/O: the stores, the hub (`backend.live`) and the routes
(`backend.app_live`) use it.

NOTIFY payload: compact JSON with short keys, always under 1000 bytes (Postgres refuses 8000+,
and a refused NOTIFY rolls back the write that sent it):

    k  kind: cell | lock | unlock | columns | view       p  project id
    c  column id      i  item id      v  cell version (cell, unlock "saved")
    l  lockId = sha256(lease)[:16], never the lease     n  holder display name (<= 120)
    s  holder session id      h  holder_hash(holder_key), never the key itself
    t  ttl in ms (lock)       r  unlock reason        b  taker's display name (<= 120)
    y  1 = the taker has the old holder's key ("Edit here")
    o  columns scope: project | view      w  view id (columns of a view, view, presence)

Presence (`k` = presence; docs/superpowers/specs/2026-12-11-live-presence-design.md): `w` view,
`s` = session_hash(session) (never the raw session), `h` holder hash, `n` name (<= 60),
`i` item (row key), `e` the sender's row label (display only), `c` column key, `x` where
(table | panel), `g` 1 = leave, `a` time (epoch ms; a leave applies only to entries not
updated after it). Nothing of it is stored.

Clients never see `s` or `h`: `lock_json` / `unlock_json` turn them into the viewer's
`you` / `otherTab` / `byYou` booleans."""
from __future__ import annotations

import hashlib
import logging
import random
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import orjson

from backend.internal_columns import NOTES_PREVIEW, column_key, preview_text, who

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ binding numbers

LOCK_TTL_SECONDS = 20               # lease length; a dead tab frees its cell within 20 s
LOCK_HEARTBEAT_SECONDS = 7          # client renew interval: three renewals per TTL
LOCK_IDLE_SECONDS = 30              # client: a pause this long saves and frees the cell
LOCK_IDLE_WARN_SECONDS = 10         # client: the countdown shows from 10 s idle (20 s left)
LOCK_MAX_HOLD_SECONDS = 900         # renew / same-session re-acquire refused past this
LOCK_STREAM_CLOSE_GRACE_SECONDS = 10  # sweep a closed stream's locks not renewed for 10 s
LOCK_MAX_PER_USER = 4               # live locks per holder_key (429 too_many_locks)
LOCK_PURGE_AFTER_SECONDS = 600      # expired rows older than this are deleted on acquire

PING_SECONDS = 15                   # `: ping` comment, far under the 230 s LB idle timeout
STREAM_MAX_SECONDS_MIN = 480        # each stream ends (bye max_age) at a random time
STREAM_MAX_SECONDS_MAX = 720        # in [min, max], never past the bearer token's exp
STREAM_ACCESS_RECHECK_SECONDS = 60
STREAM_TICK_SECONDS = 60
BYE_RETRY_MS = 2000                 # max_age / access / view_gone / replaced
SHUTDOWN_RETRY_MS = (1000, 8000)    # bye shutdown: random, spreads the reconnect wave

CATCHUP_LOOKBACK_SECONDS = 30
CATCHUP_MAX_AGE_SECONDS = 900
CATCHUP_MAX_CELLS = 2000
CURSOR_MAX_FUTURE_SECONDS = 300

SUBSCRIBER_QUEUE_MAX = 500
LIVE_MAX_STREAMS = 300              # per process
LIVE_MAX_SESSIONS_PER_USER = 8      # distinct sessions per user, per process
ENRICH_WINDOW_SECONDS = 0.05

# presence (who is on which cell of a view): memory only, never stored
PRESENCE_TTL_SECONDS = 30           # an entry not refreshed for this long is gone
PRESENCE_BATCH_SECONDS = 0.1        # fan-out per view at most every 100 ms (latest per session)
PRESENCE_RATE_PER_SECOND = 8        # per-session token bucket (burst = rate); over: dropped
# per-user token bucket over all their sessions, per process (a client rotating session ids
# gets no more); burst = rate
PRESENCE_USER_RATE_PER_SECOND = 16
# entries one person holds in one view (every process); a new one drops their oldest
PRESENCE_MAX_PER_USER_VIEW = LIVE_MAX_SESSIONS_PER_USER
PRESENCE_LEAVE_PUBLISH_TIMEOUT = 0.5  # a closed stream's leave: dropped when no connection
PRESENCE_SWEEP_SECONDS = 5          # age-out pass while anything is held
PRESENCE_NAME_MAX = 60              # chip names; keeps the worst case under the payload cap
PRESENCE_LABEL_MAX = 40
PRESENCE_KEY_MAX = 96
PRESENCE_WHERE = ("table", "panel")

CHANNEL = "cadocmgr_live"
NAME_MAX = 120
PAYLOAD_MAX_BYTES = 1000
CELL_PREVIEW = NOTES_PREVIEW

UNLOCK_REASONS = ("released", "saved", "taken_over", "session_closed")
RESYNC_REASONS = ("gap", "overflow", "too_old")
# listener_down / listener_reconnect: the hub's LISTEN connection dropped (or came back after a
# gap); the client reconnects with its cursor and the stream catches up, access checked again
BYE_REASONS = ("max_age", "access", "shutdown", "view_gone", "replaced", "listener_down",
               "listener_reconnect")

_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_EVENT_RE = re.compile(r"^[a-z_]+$")
_PRESENCE_KEY_RE = re.compile(r"^[A-Za-z0-9_:.~-]{1,%d}$" % PRESENCE_KEY_MAX)

# ------------------------------------------------------------------ NOTIFY payloads

_STR_KEYS = frozenset("pcilnshrbowex")
_INT_KEYS = frozenset("vtyga")
_KEYS = _STR_KEYS | _INT_KEYS
# kind -> keys it must carry (besides k and p)
_REQUIRED = {
    "cell": ("c", "i", "v"),
    "lock": ("c", "i", "l", "s", "h", "t"),
    "unlock": ("c", "i", "l", "r"),
    "columns": ("o",),
    "view": ("w",),
    "presence": ("w", "s", "h", "a"),
}
KINDS = tuple(_REQUIRED)


def _check(kind: Any, fields: dict) -> str | None:
    """None when `fields` (short keys, `k` excluded) are a valid payload of `kind`, else why."""
    if kind not in _REQUIRED:
        return "kind"
    if not isinstance(fields.get("p"), str) or not fields["p"]:
        return "project"
    for key, value in fields.items():
        if key not in _KEYS:
            return "key"
        if key in _STR_KEYS and not isinstance(value, str):
            return "type"
        if key in _INT_KEYS and (not isinstance(value, int) or isinstance(value, bool)):
            return "type"
    for key in _REQUIRED[kind]:
        if key not in fields:
            return "missing"
    if kind == "unlock" and fields["r"] not in UNLOCK_REASONS:
        return "reason"
    if kind == "columns":
        if fields["o"] not in ("project", "view"):
            return "scope"
        if fields["o"] == "view" and not fields.get("w"):
            return "view"
    if kind == "presence":
        if fields.get("g") == 1:
            return None
        if "g" in fields:
            return "leave"
        if fields.get("x") not in PRESENCE_WHERE:
            return "where"
    return None


def encode(kind: str, **fields) -> str:
    """The NOTIFY payload text of one event (short keys, module docstring). Names are cut to
    `NAME_MAX` characters. ValueError on an unknown kind / key, a wrong type or a missing
    key, and ValueError("payload_too_large") at `PAYLOAD_MAX_BYTES` or more (an explicit
    raise, not an assert, so `python -O` keeps it)."""
    clean = {k: (v[:NAME_MAX] if k in ("n", "b") and isinstance(v, str) else v)
             for k, v in fields.items() if v is not None}
    problem = _check(kind, clean)
    if problem is not None:
        raise ValueError(f"bad_payload:{problem}")
    raw = orjson.dumps({"k": kind, **clean})
    if len(raw) >= PAYLOAD_MAX_BYTES:
        raise ValueError("payload_too_large")
    return raw.decode()


def decode(text: Any) -> dict | None:
    """The payload dict (short keys, `k` included), or None for anything that is not a valid
    payload; that is logged once with its length only, never its text."""
    try:
        data = orjson.loads(text) if isinstance(text, (str, bytes)) else None
    except orjson.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        fields = {k: v for k, v in data.items() if k != "k"}
        if _check(data.get("k"), fields) is None:
            return data
    length = len(text) if isinstance(text, (str, bytes)) else -1
    logger.warning("live: ignored a bad notify payload (len=%d)", length)
    return None


# ------------------------------------------------------------------ leases and ids

def new_lease() -> str:
    """A fresh lease id: 32 url-safe characters, made by the server only."""
    return secrets.token_urlsafe(24)


def lock_id(lease: str) -> str:
    """The public id of a lease (events, answers): 16 hex characters of its sha256."""
    return hashlib.sha256(lease.encode()).hexdigest()[:16]


def holder_hash(holder_key: str) -> str:
    """16 hex characters of sha256(holder_key): payloads carry this, never the key."""
    return hashlib.sha256(holder_key.encode()).hexdigest()[:16]


def valid_session(session: Any) -> bool:
    """A client tab session id: 16-64 of [A-Za-z0-9_-]."""
    return isinstance(session, str) and bool(_SESSION_RE.match(session))


def session_hash(session: str) -> str:
    """16 hex characters of sha256(session): presence payloads and events carry this (the
    entry's `key`), never the session itself."""
    return hashlib.sha256(session.encode()).hexdigest()[:16]


def person_key(holder_hash_: str) -> str:
    """8 hex characters per person for the browser (same person = same presence colour on every
    screen); derived from the holder hash with its own prefix, so it is not the holder hash."""
    return hashlib.sha256(b"presence-person:" + holder_hash_.encode()).hexdigest()[:8]


def valid_presence_key(text: Any) -> bool:
    """A presence item (row key) or column key: 1-96 of [A-Za-z0-9_:.~-] (shape only; the
    server never reads the row)."""
    return isinstance(text, str) and bool(_PRESENCE_KEY_RE.match(text))


def valid_label(text: Any) -> bool:
    """A presence row label: 1-40 printable characters (display only)."""
    return (isinstance(text, str) and 0 < len(text) <= PRESENCE_LABEL_MAX
            and text.isprintable())


# ------------------------------------------------------------------ client JSON

def row_payload(row: dict) -> dict:
    """A stored lock row ({column_id, item_id, lease_id, holder_key, holder_name, session_id,
    ttl_ms, ...}) in payload form (short keys), without the lease or the key."""
    out = {"c": row["column_id"], "i": row["item_id"], "l": lock_id(row["lease_id"]),
           "s": row.get("session_id") or "", "h": holder_hash(row["holder_key"]),
           "t": int(row.get("ttl_ms") or 0)}
    if row.get("project_id"):
        out["p"] = row["project_id"]
    if row.get("holder_name") is not None:
        out["n"] = row["holder_name"]
    return out


def lock_notify(row: dict) -> str:
    """The `lock` payload of a stored lock row (acquire, renew, take-over): no lease or key."""
    return encode("lock", **row_payload(row))


def unlock_notify(row: dict, reason: str, *, by_name: str | None = None,
                  by_you: bool = False, version: int | None = None) -> str:
    """The `unlock` payload of a removed lock row: its lockId, the old holder's session and
    hash; `b` (+ `y` = the taker had the old holder's key) for a take-over, `v` = the saved
    version for a save."""
    return encode("unlock", p=row["project_id"], c=row["column_id"], i=row["item_id"],
                  l=lock_id(row["lease_id"]), r=reason, s=row.get("session_id") or "",
                  h=holder_hash(row["holder_key"]),
                  b=by_name if reason == "taken_over" else None,
                  y=1 if reason == "taken_over" and by_you else None,
                  v=version if reason == "saved" else None)


def cell_notify(project_id: str, column_id: str, item_id: str, version: int) -> str:
    """The `cell` payload of a written NYA value."""
    return encode("cell", p=project_id, c=column_id, i=item_id, v=version)


def columns_notify(project_id: str, scope: str, view_id: str | None) -> str:
    """The `columns` payload of an NYA column write: project scope, or a view's columns."""
    return encode("columns", p=project_id, o=scope, w=view_id if scope == "view" else None)


def view_notify(project_id: str, view_id: str) -> str:
    """The `view` payload of a written (created, updated, deleted, reordered) view."""
    return encode("view", p=project_id, w=view_id)


def presence_notify(*, project_id: str, view_id: str, session_hash: str, holder_hash: str,
                    name: str | None, item: str | None, label: str | None,
                    column: str | None, where: str | None, leave: bool, at_ms: int) -> str:
    """The `presence` payload of one tab's position (or its leave: `where` not needed)."""
    return encode("presence", p=project_id, w=view_id, s=session_hash, h=holder_hash,
                  n=name[:PRESENCE_NAME_MAX] if isinstance(name, str) else None,
                  i=item, e=label, c=column, x=None if leave else where,
                  g=1 if leave else None, a=at_ms)


def presence_json(payload: dict, viewer_hash: str | None) -> dict:
    """A presence entry as a viewer sees it: {key, person, name, item, label, column, where,
    otherTab} (`otherTab` = the viewer in another tab); a leave -> {key, leave: true}. No
    holder hash or session ever."""
    if payload.get("g") == 1:
        return {"key": payload["s"], "leave": True}
    return {"key": payload["s"], "person": person_key(payload["h"]),
            "name": who(payload.get("n")), "item": payload.get("i"),
            "label": payload.get("e"), "column": payload.get("c"), "where": payload["x"],
            "otherTab": viewer_hash is not None and payload["h"] == viewer_hash}


def _mine(payload: dict, viewer_session: str | None, viewer_hash: str | None) -> tuple[bool, bool]:
    """(you, otherTab): you = the viewer's session AND holder; otherTab = the viewer's holder
    in another session."""
    same_holder = viewer_hash is not None and payload.get("h") == viewer_hash
    same_session = viewer_session is not None and payload.get("s") == viewer_session
    return same_holder and same_session, same_holder and not same_session


def lock_json(payload: dict, viewer_session: str | None, viewer_hash: str | None) -> dict:
    """`Lock` as a viewer sees it: {columnId, itemId, name, you, otherTab, ttlMs, lockId}.
    An allow-list: no lease, holder key, holder hash or session ever. `payload` is a decoded
    `lock` payload or `row_payload(row)`."""
    you, other_tab = _mine(payload, viewer_session, viewer_hash)
    return {"columnId": payload["c"], "itemId": payload["i"], "name": who(payload.get("n")),
            "you": you, "otherTab": other_tab, "ttlMs": int(payload.get("t") or 0),
            "lockId": payload["l"]}


def lock_answer(row: dict, *, viewer_session: str, viewer_key: str,
                max_hold_ms: int | None = None) -> dict:
    """The acquire / take-over REST answer to the holder: `Lock` + its `lease` (only here)
    and `maxHoldMs`."""
    out = lock_json(row_payload(row), viewer_session, holder_hash(viewer_key))
    out["lease"] = row["lease_id"]
    if max_hold_ms is not None:
        out["maxHoldMs"] = max_hold_ms
    return out


def locked_json(row: dict | None, *, viewer_session: str | None, viewer_key: str) -> dict:
    """The 423 body: {error: "locked", name, ttlMs, otherTab}; `row` None = the lock went in
    between (a teammate, no time left)."""
    if row is None:
        return {"error": "locked", "name": who(None), "ttlMs": 0, "otherTab": False}
    view = lock_json(row_payload(row), viewer_session, holder_hash(viewer_key))
    return {"error": "locked", "name": view["name"], "ttlMs": view["ttlMs"],
            "otherTab": view["otherTab"]}


def unlock_json(payload: dict, viewer_session: str | None, viewer_hash: str | None) -> dict:
    """`unlock` as a viewer sees it: {columnId, itemId, lockId, reason} + `by`, `byYou`
    (taken_over: the taker had the old holder's key and the viewer is that holder) or
    `version` (saved)."""
    out = {"columnId": payload["c"], "itemId": payload["i"], "lockId": payload["l"],
           "reason": payload["r"]}
    if payload["r"] == "taken_over":
        out["by"] = who(payload.get("b"))
        out["byYou"] = bool(payload.get("y")) and viewer_hash is not None \
            and payload.get("h") == viewer_hash
    elif payload["r"] == "saved" and payload.get("v") is not None:
        out["version"] = payload["v"]
    return out


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def cell_json(cell: dict, column: dict, preview: int | None = CELL_PREVIEW) -> dict:
    """`Cell` = {columnId, key, itemId, value, version, updatedAt, updatedBy, trunc} of a
    stored cell ({itemId, value, version, updatedAt, updatedByName[, trunc]}); Notes cut to
    `preview` characters (`trunc`), the writer by display name only."""
    value, cut = preview_text(column.get("type"), cell.get("value"), preview)
    return {"columnId": column["id"], "key": column_key(column["id"]),
            "itemId": cell["itemId"], "value": value, "version": cell.get("version"),
            "updatedAt": _iso(cell.get("updatedAt")),
            "updatedBy": who(cell.get("updatedByName")),
            "trunc": bool(cut or cell.get("trunc"))}


# ------------------------------------------------------------------ cursors

def format_cursor(at: datetime) -> str:
    """A stream cursor: the server's UTC time as ISO text (aware only)."""
    if at.tzinfo is None:
        raise ValueError("naive cursor")
    return at.astimezone(timezone.utc).isoformat()


def parse_cursor(text: Any, now: datetime) -> datetime | str | None:
    """A client's `since`: aware UTC datetime; None for garbage, a time without an offset or
    more than 5 min ahead of `now`; "too_old" when older than `CATCHUP_MAX_AGE_SECONDS`."""
    if not isinstance(text, str) or not text or len(text) > 64:
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    at = at.astimezone(timezone.utc)
    if at > now + timedelta(seconds=CURSOR_MAX_FUTURE_SECONDS):
        return None
    if at < now - timedelta(seconds=CATCHUP_MAX_AGE_SECONDS):
        return "too_old"
    return at


def catchup_since(cursor: datetime) -> datetime:
    """Where a catch-up reads from: the cursor minus the lookback (late commits, skew)."""
    return cursor - timedelta(seconds=CATCHUP_LOOKBACK_SECONDS)


# ------------------------------------------------------------------ SSE

PING = b": ping\n\n"


def frame(event: str, data: Any, retry: int | None = None) -> bytes:
    """One SSE frame: `event:`, optional `retry:`, one `data:` line of compact JSON (orjson
    escapes newlines, so it is always one line; datetimes as isoformat), blank line."""
    if not isinstance(event, str) or not _EVENT_RE.match(event):
        raise ValueError("bad event name")
    out = b"event: " + event.encode() + b"\n"
    if retry is not None:
        out += b"retry: " + str(int(retry)).encode() + b"\n"
    body = orjson.dumps(data, default=_iso_default, option=orjson.OPT_PASSTHROUGH_DATETIME)
    return out + b"data: " + body + b"\n\n"


def _iso_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError


def stream_max_seconds() -> float:
    """A stream's random max age (bye max_age), so streams opened together don't all
    reconnect together."""
    return random.uniform(STREAM_MAX_SECONDS_MIN, STREAM_MAX_SECONDS_MAX)


def shutdown_retry_ms() -> int:
    """The `retry:` of a `bye{shutdown}`: random, spreads the reconnect wave of a deploy."""
    return random.randint(*SHUTDOWN_RETRY_MS)
