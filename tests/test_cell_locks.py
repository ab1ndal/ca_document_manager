"""Pure cell lock and live event rules (backend/cell_locks.py)."""
import logging
import pathlib
import re
from datetime import datetime, timedelta, timezone

import orjson
import pytest

from backend import cell_locks as cl

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
ID64 = "x" * 64
KEY = "oid-1|maria@nya.com"
LEASE = "L" * 32


def lock_payload(**kw):
    base = {"p": "p1", "c": "hot", "i": "r1", "n": "Maria Lopez", "s": "sess-aaaaaaaaaaaaaa",
            "h": cl.holder_hash(KEY), "l": cl.lock_id(LEASE), "t": 20000}
    base.update(kw)
    return cl.decode(cl.encode("lock", **base))


# ---------------------------------------------------------------- constants

def test_constants():
    assert cl.LOCK_TTL_SECONDS == 20
    assert cl.LOCK_MAX_HOLD_SECONDS == 900
    assert cl.LOCK_HEARTBEAT_SECONDS < cl.LOCK_TTL_SECONDS / 2
    assert cl.LOCK_MAX_PER_USER == 4
    assert cl.LOCK_IDLE_SECONDS == 30
    assert cl.LOCK_STREAM_CLOSE_GRACE_SECONDS == 10
    assert cl.CATCHUP_LOOKBACK_SECONDS == 30
    assert cl.CATCHUP_MAX_AGE_SECONDS == 900
    assert cl.CATCHUP_MAX_CELLS == 2000
    assert cl.SUBSCRIBER_QUEUE_MAX == 500
    assert cl.PING_SECONDS == 15
    assert cl.STREAM_TICK_SECONDS == 60
    assert cl.STREAM_ACCESS_RECHECK_SECONDS == 60
    assert (cl.STREAM_MAX_SECONDS_MIN, cl.STREAM_MAX_SECONDS_MAX) == (480, 720)
    assert cl.LIVE_MAX_STREAMS == 300 and cl.LIVE_MAX_SESSIONS_PER_USER == 8
    assert cl.CHANNEL == "cadocmgr_live"


# ---------------------------------------------------------------- NOTIFY payloads

def test_notify_payload_roundtrip_and_small():
    long_name = "N" * 200
    cases = [
        ("cell", {"p": ID64, "c": ID64, "i": ID64, "v": 12}),
        ("lock", {"p": ID64, "c": ID64, "i": ID64, "n": long_name, "s": ID64,
                  "h": cl.holder_hash(KEY), "l": cl.lock_id(LEASE), "t": 20000}),
        ("unlock", {"p": ID64, "c": ID64, "i": ID64, "l": cl.lock_id(LEASE), "r": "saved",
                    "v": 7, "s": ID64, "h": cl.holder_hash(KEY)}),
        ("unlock", {"p": ID64, "c": ID64, "i": ID64, "l": cl.lock_id(LEASE),
                    "r": "taken_over", "b": long_name, "y": 1, "s": ID64,
                    "h": cl.holder_hash(KEY)}),
        ("columns", {"p": ID64, "o": "view", "w": ID64}),
        ("columns", {"p": ID64, "o": "project"}),
        ("view", {"p": ID64, "w": ID64}),
    ]
    for kind, fields in cases:
        text = cl.encode(kind, **fields)
        assert len(text.encode()) < 1000, kind
        got = cl.decode(text)
        assert got["k"] == kind
        for key, value in fields.items():
            if key in ("n", "b"):
                assert got[key] == value[:120] and len(got[key]) == 120
            else:
                assert got[key] == value
    assert cl.decode(cl.encode("unlock", **cases[2][1]))["v"] == 7


def test_encode_refuses_unknown_kind_or_key():
    with pytest.raises(ValueError):
        cl.encode("nope", p="p1")
    with pytest.raises(ValueError):
        cl.encode("cell", p="p1", c="c", i="i", v=1, lease=LEASE)
    with pytest.raises(ValueError):
        cl.encode("cell", c="c", i="i", v=1)  # no project


def test_encode_too_large_raises():
    with pytest.raises(ValueError, match="payload_too_large"):
        cl.encode("cell", p="p1", c="c" * 2000, i="r1", v=1)


def test_notify_payload_has_no_upn_or_lease():
    texts = [
        cl.encode("lock", p="p1", c="hot", i="r1", n="Maria Lopez", s="sess-aaaaaaaaaaaaaa",
                  h=cl.holder_hash(KEY), l=cl.lock_id(LEASE), t=20000),
        cl.encode("unlock", p="p1", c="hot", i="r1", l=cl.lock_id(LEASE), r="taken_over",
                  b="Glen", y=1, s="sess-aaaaaaaaaaaaaa", h=cl.holder_hash(KEY)),
    ]
    for text in texts:
        assert KEY not in text and "maria@nya.com" not in text and "oid-1" not in text
        assert LEASE not in text
        assert cl.decode(text)["h"] == cl.holder_hash(KEY)
    assert re.fullmatch(r"[0-9a-f]{16}", cl.holder_hash(KEY))
    assert cl.holder_hash(KEY) != cl.holder_hash("oid-2|glen@nya.com")
    assert re.fullmatch(r"[0-9a-f]{16}", cl.lock_id(LEASE))


def test_decode_bad_payload_logs_length_only(caplog):
    caplog.set_level(logging.WARNING, logger="backend.cell_locks")
    secret = '{"k":"cell","p":"secret-project"'  # truncated JSON
    for bad in (secret, "not json", "[]", '{"k":"nope","p":"p"}', '{"k":"cell"}',
                '{"k":"cell","p":5}', "", None, '{"k":"cell","p":"p","zz":1}'):
        assert cl.decode(bad) is None
    assert "secret-project" not in caplog.text
    assert "len=" in caplog.text


# ---------------------------------------------------------------- leases and ids

def test_new_lease():
    leases = {cl.new_lease() for _ in range(50)}
    assert len(leases) == 50
    for lease in leases:
        assert len(lease) >= 32 and re.fullmatch(r"[A-Za-z0-9_-]+", lease)


def test_valid_session():
    assert cl.valid_session("a" * 16) and cl.valid_session("A-b_" * 16)
    for bad in ("a" * 15, "a" * 65, "a b" * 8, None, 5, "ä" * 16):
        assert not cl.valid_session(bad)


# ---------------------------------------------------------------- client JSON

ALLOWED_LOCK_KEYS = {"columnId", "itemId", "name", "you", "otherTab", "ttlMs", "lockId"}


def test_lock_json_viewer():
    payload = lock_payload()
    me = cl.lock_json(payload, "sess-aaaaaaaaaaaaaa", cl.holder_hash(KEY))
    assert me == {"columnId": "hot", "itemId": "r1", "name": "Maria Lopez", "you": True,
                  "otherTab": False, "ttlMs": 20000, "lockId": cl.lock_id(LEASE)}
    # same session, another holder: not mine (a session id alone proves nothing)
    other_holder = cl.lock_json(payload, "sess-aaaaaaaaaaaaaa", cl.holder_hash("oid-2|x"))
    assert other_holder["you"] is False and other_holder["otherTab"] is False
    # my own other tab
    tab = cl.lock_json(payload, "sess-bbbbbbbbbbbbbb", cl.holder_hash(KEY))
    assert tab["you"] is False and tab["otherTab"] is True
    # someone else
    other = cl.lock_json(payload, "sess-cccccccccccccc", cl.holder_hash("oid-2|x"))
    assert other["you"] is False and other["otherTab"] is False
    for out in (me, other_holder, tab, other):
        assert set(out) == ALLOWED_LOCK_KEYS
        text = orjson.dumps(out).decode()
        assert LEASE not in text and KEY not in text and "sess-" not in text
        assert cl.holder_hash(KEY) not in text


def test_lock_json_from_store_row():
    row = {"project_id": "p1", "column_id": "hot", "item_id": "r1", "lease_id": LEASE,
           "holder_key": KEY, "holder_name": "Maria Lopez", "session_id": "sess-aaaaaaaaaaaaaa",
           "view_id": "inc-3", "ttl_ms": 15000}
    payload = cl.row_payload(row)
    assert "lease_id" not in payload and LEASE not in orjson.dumps(payload).decode()
    assert KEY not in orjson.dumps(payload).decode()
    out = cl.lock_json(payload, "sess-aaaaaaaaaaaaaa", cl.holder_hash(KEY))
    assert out == {"columnId": "hot", "itemId": "r1", "name": "Maria Lopez", "you": True,
                   "otherTab": False, "ttlMs": 15000, "lockId": cl.lock_id(LEASE)}
    # the REST answer to the holder adds the lease (and only there)
    mine = cl.lock_answer(row, viewer_session="sess-aaaaaaaaaaaaaa", viewer_key=KEY,
                          max_hold_ms=900000)
    assert mine["lease"] == LEASE and mine["maxHoldMs"] == 900000 and mine["you"] is True
    assert set(mine) == ALLOWED_LOCK_KEYS | {"lease", "maxHoldMs"}


def test_locked_json_for_refusals():
    row = {"column_id": "hot", "item_id": "r1", "lease_id": LEASE, "holder_key": KEY,
           "holder_name": "  ", "session_id": "sess-aaaaaaaaaaaaaa", "ttl_ms": 9000}
    body = cl.locked_json(row, viewer_session="sess-bbbbbbbbbbbbbb", viewer_key=KEY)
    assert body == {"error": "locked", "name": "A teammate", "ttlMs": 9000, "otherTab": True}
    assert cl.locked_json(None, viewer_session="x", viewer_key=KEY) == {
        "error": "locked", "name": "A teammate", "ttlMs": 0, "otherTab": False}


def test_unlock_json_by_you():
    taken = cl.decode(cl.encode("unlock", p="p1", c="hot", i="r1", l=cl.lock_id(LEASE),
                                r="taken_over", b="Maria Lopez", y=1,
                                s="sess-aaaaaaaaaaaaaa", h=cl.holder_hash(KEY)))
    old_holder = cl.unlock_json(taken, "sess-aaaaaaaaaaaaaa", cl.holder_hash(KEY))
    assert old_holder == {"columnId": "hot", "itemId": "r1", "lockId": cl.lock_id(LEASE),
                          "reason": "taken_over", "by": "Maria Lopez", "byYou": True}
    other = cl.unlock_json(taken, "sess-cccccccccccccc", cl.holder_hash("oid-2|x"))
    assert other["byYou"] is False and other["by"] == "Maria Lopez"
    # a take-over by someone else is never "by you"
    by_glen = cl.decode(cl.encode("unlock", p="p1", c="hot", i="r1", l=cl.lock_id(LEASE),
                                  r="taken_over", b="Glen", s="sess-aaaaaaaaaaaaaa",
                                  h=cl.holder_hash(KEY)))
    assert cl.unlock_json(by_glen, "sess-aaaaaaaaaaaaaa", cl.holder_hash(KEY))["byYou"] is False
    saved = cl.decode(cl.encode("unlock", p="p1", c="hot", i="r1", l=cl.lock_id(LEASE),
                                r="saved", v=4, s="sess-aaaaaaaaaaaaaa",
                                h=cl.holder_hash(KEY)))
    out = cl.unlock_json(saved, "x", "y")
    assert out == {"columnId": "hot", "itemId": "r1", "lockId": cl.lock_id(LEASE),
                   "reason": "saved", "version": 4}
    for o in (old_holder, other, out):
        text = orjson.dumps(o).decode()
        assert "sess-" not in text and cl.holder_hash(KEY) not in text


def test_lock_json_name_fallback():
    for name in (None, "", "   "):
        payload = lock_payload(n=name) if name is not None else cl.decode(cl.encode(
            "lock", p="p1", c="hot", i="r1", s="sess-aaaaaaaaaaaaaa",
            h=cl.holder_hash(KEY), l=cl.lock_id(LEASE), t=20000))
        assert cl.lock_json(payload, "x", "y")["name"] == "A teammate"
    assert cl.lock_json(lock_payload(n="  Glen "), "x", "y")["name"] == "Glen"


def test_who_moved_but_still_exported():
    from backend import app_internal
    from backend import internal_columns as ic
    assert app_internal.who is ic.who and app_internal.TEAMMATE == ic.TEAMMATE == "A teammate"
    assert ic.who(" Maria ") == "Maria" and ic.who(None) == "A teammate" and ic.who(3) == \
        "A teammate"


def test_cell_json():
    column = {"id": "notes1", "type": "notes"}
    cell = {"itemId": "r1", "value": "x" * 250, "version": 3,
            "updatedAt": NOW, "updatedByName": None}
    out = cl.cell_json(cell, column)
    assert out == {"columnId": "notes1", "key": "nya:notes1", "itemId": "r1",
                   "value": "x" * 200, "version": 3, "updatedAt": NOW.isoformat(),
                   "updatedBy": "A teammate", "trunc": True}
    short = cl.cell_json({**cell, "value": "hi", "updatedByName": "Glen"}, column)
    assert short["value"] == "hi" and short["trunc"] is False and short["updatedBy"] == "Glen"
    # a value the store already cut keeps its flag
    pre = cl.cell_json({**cell, "value": "x" * 200, "trunc": True}, column)
    assert pre["trunc"] is True
    # a cleared cell (tombstone)
    gone = cl.cell_json({**cell, "value": None, "updatedAt": "2026-12-06T15:00:00+00:00"},
                        {"id": "hot", "type": "choice"})
    assert gone["value"] is None and gone["trunc"] is False
    assert gone["updatedAt"] == "2026-12-06T15:00:00+00:00"


# ---------------------------------------------------------------- cursors

def test_parse_cursor():
    got = cl.parse_cursor("2026-12-06T10:00:00-05:00", NOW)
    assert got == NOW and got.tzinfo is not None and got.utcoffset() == timedelta(0)
    assert cl.parse_cursor("2026-12-06T14:59:00Z", NOW) == NOW - timedelta(minutes=1)
    for bad in (None, "", "garbage", "2026-12-06T14:59:00", "x" * 200, 5,
                (NOW + timedelta(minutes=6)).isoformat()):
        assert cl.parse_cursor(bad, NOW) is None
    assert cl.parse_cursor((NOW + timedelta(minutes=4)).isoformat(), NOW) is not None
    old = NOW - timedelta(seconds=cl.CATCHUP_MAX_AGE_SECONDS + 1)
    assert cl.parse_cursor(old.isoformat(), NOW) == "too_old"
    edge = NOW - timedelta(seconds=cl.CATCHUP_MAX_AGE_SECONDS)
    assert cl.parse_cursor(edge.isoformat(), NOW) == edge


def test_format_cursor_roundtrip():
    text = cl.format_cursor(NOW)
    assert cl.parse_cursor(text, NOW) == NOW
    with pytest.raises(ValueError):
        cl.format_cursor(datetime(2026, 12, 6))  # naive


def test_catchup_since():
    assert cl.catchup_since(NOW) == NOW - timedelta(seconds=30)


# ---------------------------------------------------------------- SSE frames

def test_frame_format():
    assert cl.frame("tick", {"now": "t"}) == b'event: tick\ndata: {"now":"t"}\n\n'
    assert cl.frame("bye", {"reason": "shutdown"}, retry=2500) == (
        b'event: bye\nretry: 2500\ndata: {"reason":"shutdown"}\n\n')
    # one data line, even with newlines in a value; datetimes as isoformat
    out = cl.frame("cells", {"v": "a\nb", "at": NOW})
    assert out.count(b"\ndata: ") == 1 and out.endswith(b"\n\n")
    assert b"a\\nb" in out and NOW.isoformat().encode() in out
    assert cl.PING == b": ping\n\n"
    with pytest.raises(ValueError):
        cl.frame("bad name", {})


def test_stream_max_seconds_random_in_range():
    seen = {cl.stream_max_seconds() for _ in range(50)}
    assert all(480 <= s <= 720 for s in seen) and len(seen) > 1
    assert all(1000 <= cl.shutdown_retry_ms() <= 8000 for _ in range(50))


def test_no_io_imports():
    src = pathlib.Path(cl.__file__).read_text(encoding="utf-8")
    for mod in ("psycopg", "fastapi", "starlette", "backend.app", "backend.pg_store"):
        assert not re.search(rf"^\s*(from|import)\s+{re.escape(mod)}\b", src, re.M), mod
