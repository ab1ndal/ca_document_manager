"""The live hub (`backend.live.LiveHub`) on the in-memory store: fan-out of lock / unlock /
cell / columns / view events to subscriber queues, enrichment batches, the held `unlock{saved}`
(council C3), caps, the session sweep, the listener's down / up state and shutdown. Events reach the hub
through `MemoryListener` (the fake store's `add_live_listener`), as NOTIFY does on Postgres.

Each test runs its own asyncio loop (`_run`): subscriber queues belong to a loop, and the hub
reaches them only through `loop.call_soon_threadsafe`."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import timedelta

import orjson
import pytest

from backend import cell_locks as cl
from backend import live
from backend.errors import LiveBusy, LiveOff, TooManyStreams
from tests.test_store_contract import (
    LK_A,
    LK_B,
    P,
    S_A,
    S_A2,
    S_B,
    _ic_col,
    _lk,
    _lk_save,
    _lk_setup,
)

S_C = "sessionC-0000000001"
LK_C = "oid-c|cy@nya.com"


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


@pytest.fixture
def store(memory_store):
    return memory_store


@pytest.fixture
def make_hub(store, clock):
    made = []

    def make(**kw):
        kw.setdefault("flush_window_s", 0)
        kw.setdefault("sweep_delay_s", 0)
        hub = live.LiveHub(store, clock=clock, **kw)
        listener = live.MemoryListener(store, hub.on_notify)
        listener.start()
        made.append((hub, listener))
        return hub

    yield make
    for hub, listener in made:
        listener.stop()
        hub.close()


@pytest.fixture
def hub(make_hub):
    return make_hub()


def _sub(*, session=S_C, key=LK_C, view="inc-3", columns=("hot",), pid=P, kind="rfi",
         queue_max=cl.SUBSCRIBER_QUEUE_MAX):
    return live.Subscriber.new(pid=pid, view_id=view, kind=kind, session=session,
                               user_key=key, columns=columns, queue_max=queue_max)


async def _take(sub, n=1, timeout=3.0) -> list:
    out = []
    for _ in range(n):
        out.append(await asyncio.wait_for(sub.queue.get(), timeout))
    return out


async def _quiet(*subs, wait=0.15) -> None:
    """Nothing (more) arrives at these subscribers."""
    await asyncio.sleep(wait)
    for sub in subs:
        assert sub.queue.empty(), [e.name for e in sub.queue._queue]


async def _drain(sub, wait=0.15) -> list:
    await asyncio.sleep(wait)
    out = []
    while not sub.queue.empty():
        out.append(sub.queue.get_nowait())
    return out


def _frame_data(ev) -> dict:
    """The JSON `data:` of a queued event's SSE frame (what the client reads)."""
    for line in ev.frame.split(b"\n"):
        if line.startswith(b"data: "):
            return orjson.loads(line[6:])
    raise AssertionError(ev.frame)


# ---------------------------------------------------------------- cells


def test_cell_event_reaches_subscribers_of_listed_columns_only(hub, store):
    col = _lk_setup(store)

    async def body():
        a, b = _sub(columns={"hot"}), _sub(session=S_B, key=LK_B, columns={"other"})
        hub.subscribe(a)
        hub.subscribe(b)
        _lk_save(store, col, "r1", "x")
        (ev,) = await _take(a)
        assert ev.name == "cells"
        data = _frame_data(ev)
        assert [(c["columnId"], c["itemId"], c["value"], c["version"], c["key"])
                for c in data["cells"]] == [("hot", "r1", "x", 1, "nya:hot")]
        assert data["cells"][0]["updatedBy"] == "Ann" and data["until"]
        await _quiet(a, b)

    _run(body())


def test_cell_events_batched_one_read(make_hub, store, monkeypatch):
    hub = make_hub(flush_window_s=0.3)
    col = _lk_setup(store)
    calls = []
    real = store.internal_cells

    def spy(pid, pairs, preview):
        calls.append(sorted(pairs))
        return real(pid, pairs, preview)

    monkeypatch.setattr(store, "internal_cells", spy)

    async def body():
        a = _sub()
        hub.subscribe(a)
        for n in range(5):
            _lk_save(store, col, f"r{n}", "x")
        (ev,) = await _take(a)
        assert sorted(c["itemId"] for c in _frame_data(ev)["cells"]) == [
            "r0", "r1", "r2", "r3", "r4"]
        await _quiet(a)

    _run(body())
    assert len(calls) == 1 and len(calls[0]) == 5


def test_saved_unlock_after_cells_with_slow_read(hub, store, monkeypatch):
    col = _lk_setup(store)
    real = store.internal_cells

    def slow(pid, pairs, preview):
        time.sleep(0.5)
        return real(pid, pairs, preview)

    monkeypatch.setattr(store, "internal_cells", slow)

    async def body():
        a, b = _sub(), _sub(session=S_A2, key=LK_A)  # a third party; the holder's other tab
        hub.subscribe(a)
        hub.subscribe(b)
        row = _lk(store)  # Ann, session S_A
        await _take(a)
        await _take(b)
        _lk_save(store, col, "r1", "x", lease=row["lease_id"])
        other = _lk(store, item="r2", key=LK_B, name="Bo", session=S_B)
        store.release_cell_lock(P, column_id="hot", item_id="r2", lease_id=other["lease_id"],
                                holder_key=LK_B)
        for sub in (a, b):
            got = await _take(sub, 4)
            assert [e.name for e in got] == ["lock", "unlock", "cells", "unlock"]
            assert got[0].data["itemId"] == "r2" and got[1].data["reason"] == "released"
            assert [c["itemId"] for c in got[2].data["cells"]] == ["r1"]
            assert got[3].data == {"columnId": "hot", "itemId": "r1",
                                   "lockId": cl.lock_id(row["lease_id"]), "reason": "saved",
                                   "version": 1}
        await _quiet(a, b)

    _run(body())


def test_saved_unlock_without_pending_cell_immediate(hub, store, monkeypatch):
    col = _lk_setup(store)
    _lk_save(store, col, "r1", "x")
    calls = []
    real = store.internal_cells
    monkeypatch.setattr(store, "internal_cells",
                        lambda *a: calls.append(a) or real(*a))

    async def body():
        a = _sub()
        hub.subscribe(a)
        row = _lk(store)
        await _take(a)
        _lk_save(store, col, "r1", "x", 1, lease=row["lease_id"])  # no-op save: no `cell`
        (ev,) = await _take(a, timeout=0.5)
        assert ev.name == "unlock" and ev.data["reason"] == "saved"
        assert ev.data["version"] == 1
        await _quiet(a)

    _run(body())
    assert calls == []


def test_notes_preview_and_trunc(hub, store):
    _lk_setup(store)
    notes = _ic_col(store, "Remarks", type_="notes")

    async def body():
        a = _sub(columns={notes["id"]})
        hub.subscribe(a)
        _lk_save(store, notes, "r1", "y" * 250)
        (ev,) = await _take(a)
        (cell,) = ev.data["cells"]
        assert cell["value"] == "y" * cl.CELL_PREVIEW and cell["trunc"] is True
        _lk_save(store, notes, "r2", "short")
        (ev,) = await _take(a)
        assert ev.data["cells"][0]["trunc"] is False

    _run(body())


def test_enrichment_failure_becomes_resync(hub, store, monkeypatch, caplog):
    col = _lk_setup(store)

    def boom(*a):
        raise TimeoutError("pool timeout")

    monkeypatch.setattr(store, "internal_cells", boom)

    async def body():
        a, b = _sub(), _sub(session=S_B, key=LK_B, view="inc-2", columns={"zzz"})
        hub.subscribe(a)
        hub.subscribe(b)
        with caplog.at_level(logging.WARNING, logger="backend.live"):
            _lk_save(store, col, "r1", "x")
            for sub in (a, b):
                (ev,) = await _take(sub)
                assert ev.name == "resync" and ev.data == {"reason": "gap"}
        assert any("enrich" in r.getMessage() and P in r.getMessage() for r in caplog.records)

    _run(body())
    stats = hub.stats()
    assert stats.enrich_failures_1h == 1 and stats.resyncs_1h == 2


def test_unknown_project_dropped_without_read(hub, store, monkeypatch):
    calls = []
    monkeypatch.setattr(store, "internal_cells", lambda *a: calls.append(a) or {})

    async def body():
        a = _sub()
        hub.subscribe(a)
        hub.on_notify(cl.cell_notify("other-project", "hot", "r1", 1))
        hub.on_notify(cl.encode("lock", p="other-project", c="hot", i="r1", l="x" * 16,
                                s=S_A, h="h" * 16, t=20000))
        await _quiet(a)

    _run(body())
    assert calls == []


def test_bad_payload_ignored(hub):
    async def body():
        a = _sub()
        hub.subscribe(a)
        for text in ("garbage", '{"k":"cell"}', '{"k":"nope","p":"x"}', "", None, b"\xff"):
            hub.on_notify(text)
        await _quiet(a)

    _run(body())


# ---------------------------------------------------------------- locks


def test_lock_event_you_only_for_own_session_and_holder(hub, store):
    _lk_setup(store)

    async def body():
        mine = _sub(session=S_A, key=LK_A)
        same_session_other_holder = _sub(session=S_A, key=LK_B, view="inc-2")
        hub.subscribe(mine)
        hub.subscribe(same_session_other_holder)
        row = _lk(store)
        (ev,) = await _take(mine)
        assert ev.name == "lock" and ev.data["you"] is True and ev.data["otherTab"] is False
        (ev2,) = await _take(same_session_other_holder)
        assert ev2.data["you"] is False and ev2.data["otherTab"] is False
        for e in (ev, ev2):
            assert set(e.data) == {"columnId", "itemId", "name", "you", "otherTab", "ttlMs",
                                   "lockId"}
            assert e.data["lockId"] == cl.lock_id(row["lease_id"])
            assert row["lease_id"].encode() not in e.frame
            assert b"ann@nya.com" not in e.frame and S_A.encode() not in e.frame

    _run(body())


def test_other_tab_flag(hub, store):
    _lk_setup(store)

    async def body():
        other_tab, stranger = _sub(session=S_A2, key=LK_A), _sub()
        hub.subscribe(other_tab)
        hub.subscribe(stranger)
        _lk(store)
        (ev,) = await _take(other_tab)
        assert ev.data["otherTab"] is True and ev.data["you"] is False
        (ev,) = await _take(stranger)
        assert ev.data["otherTab"] is False and ev.data["you"] is False
        assert ev.data["name"] == "Ann" and ev.data["ttlMs"] == 20000

    _run(body())


def test_take_over_unlock_by_you_only_for_old_holder(hub, store):
    _lk_setup(store)

    async def body():
        holder, stranger = _sub(session=S_A, key=LK_A), _sub()
        hub.subscribe(holder)
        hub.subscribe(stranger)
        _lk(store)
        await _take(holder)
        await _take(stranger)
        store.take_over_cell_lock(P, column_id="hot", item_id="r1", by_key=LK_A,
                                  by_name="Ann", session_id=S_A2, view_id="inc-3",
                                  lease_id=cl.new_lease(), ttl_s=20, max_per_user=4,
                                  audit={"column": "hot"})
        unlock, lock = await _take(holder, 2)
        assert unlock.data["reason"] == "taken_over" and unlock.data["byYou"] is True
        assert lock.name == "lock" and lock.data["otherTab"] is True
        unlock, _ = await _take(stranger, 2)
        assert unlock.data["byYou"] is False and unlock.data["by"] == "Ann"

    _run(body())


def test_lock_event_variants_built_once(store, monkeypatch):
    _lk_setup(store)
    row = store.acquire_cell_lock(P, column_id="hot", item_id="r1", lease_id=cl.new_lease(),
                                  holder_key=LK_A, holder_name="Ann", session_id=S_A,
                                  view_id="inc-3", ttl_s=20, max_hold_s=900, max_per_user=4)
    text = cl.lock_notify(row)

    class Counting:
        n = 0
        OPT_PASSTHROUGH_DATETIME = orjson.OPT_PASSTHROUGH_DATETIME
        JSONDecodeError = orjson.JSONDecodeError
        loads = staticmethod(orjson.loads)

        @classmethod
        def dumps(cls, *a, **k):
            cls.n += 1
            return orjson.dumps(*a, **k)

    async def body():
        subs = [_sub(session=S_A, key=LK_A), _sub(session=S_A2, key=LK_A)]
        subs += [_sub(session=f"sessionX-{n:012d}", key=f"oid-{n}|u{n}@nya.com")
                 for n in range(98)]
        hub_ = live.LiveHub(store, clock=store.now, flush_window_s=0, sweep_delay_s=0,
                            max_sessions_per_user=8, max_streams=200)
        try:
            for s in subs:
                hub_.subscribe(s)
            monkeypatch.setattr(cl, "orjson", Counting)
            hub_.on_notify(text)
            got = [(await _take(s))[0] for s in subs]
        finally:
            monkeypatch.undo()
            hub_.close()
        assert Counting.n <= 3
        assert got[0].data["you"] and got[1].data["otherTab"]
        assert len({id(e) for e in got}) <= 3

    _run(body())


# ---------------------------------------------------------------- columns + view


def test_columns_event_to_all_project_subscribers(hub):
    async def body():
        a, b = _sub(), _sub(session=S_B, key=LK_B, view="inc-2", columns={"x"})
        other = _sub(session=S_A, key=LK_A, pid="other-project")
        for s in (a, b, other):
            hub.subscribe(s)
        hub.on_notify(cl.columns_notify(P, "project", None))
        for s in (a, b):
            (ev,) = await _take(s)
            assert ev.type == live.COLUMNS and ev.frame is None
        await _quiet(other)

    _run(body())


def test_view_scope_columns_event_only_to_that_view(hub):
    # also: a private view's column event never reaches other views' streams
    async def body():
        a, b = _sub(view="inc-3"), _sub(session=S_B, key=LK_B, view="inc-2")
        hub.subscribe(a)
        hub.subscribe(b)
        hub.on_notify(cl.columns_notify(P, "view", "inc-3"))
        (ev,) = await _take(a)
        assert ev.type == live.COLUMNS
        await _quiet(b)

    _run(body())


test_private_view_column_event_not_sent_to_other_views = \
    test_view_scope_columns_event_only_to_that_view


def test_view_notify_reaches_that_view_only(hub):
    async def body():
        a, b = _sub(view="inc-3"), _sub(session=S_B, key=LK_B, view="inc-2")
        hub.subscribe(a)
        hub.subscribe(b)
        hub.on_notify(cl.view_notify(P, "inc-3"))
        got = await _drain(a)
        assert [e.type for e in got] == [live.RECHECK]
        await _quiet(b, wait=0)

    _run(body())


# ---------------------------------------------------------------- queues and caps


def test_overflow_becomes_single_resync(hub, store):
    _lk_setup(store)

    async def body():
        a = _sub(queue_max=3)
        hub.subscribe(a)
        for n in range(4):
            _lk(store, item=f"r{n}", key=f"oid-{n}|u{n}@nya.com", session=f"sess-{n:014d}")
        got = await _drain(a)
        assert [(e.name, e.data) for e in got] == [("resync", {"reason": "overflow"})]
        _lk(store, item="r9", key=LK_B, session=S_B)
        (ev,) = await _take(a)
        assert ev.name == "lock"  # the stream goes on after the resync

    _run(body())
    assert hub.stats().overflows_1h == 1


def test_unsubscribe_idempotent_frees_cap(make_hub):
    hub = make_hub(max_streams=1)

    async def body():
        a = _sub()
        hub.subscribe(a)
        with pytest.raises(LiveBusy):
            hub.subscribe(_sub(session=S_B, key=LK_B))
        hub.unsubscribe(a)
        hub.unsubscribe(a)
        assert hub.stats().subscribers == 0
        hub.subscribe(_sub(session=S_B, key=LK_B))
        assert hub.stats().subscribers == 1

    _run(body())


def test_same_session_view_replaces_older_subscriber(hub):
    async def body():
        old, new = _sub(session=S_A, key=LK_A), _sub(session=S_A, key=LK_A)
        hub.subscribe(old)
        hub.subscribe(new)
        (ev,) = await _take(old)
        assert ev.type == live.BYE and ev.data == {"reason": "replaced"}
        assert b"retry: 2000" in ev.frame
        assert hub.stats().subscribers == 1
        hub.unsubscribe(old)  # the replaced stream's teardown: a no-op
        assert hub.stats().subscribers == 1
        # another view of the same session is its own stream
        hub.subscribe(_sub(session=S_A, key=LK_A, view="inc-2"))
        assert hub.stats().subscribers == 2
        # 8 distinct sessions of one user are allowed (S_A counts), a 9th is refused
        for n in range(7):
            hub.subscribe(_sub(session=f"sessionA-9{n:011d}", key=LK_A))
        with pytest.raises(TooManyStreams):
            hub.subscribe(_sub(session="sessionA-overflow01", key=LK_A))
        # a known session of that user is not a new one
        hub.subscribe(_sub(session=S_A, key=LK_A, view="inc-4"))

    _run(body())


def test_stream_caps(make_hub):
    hub = make_hub(max_streams=3, max_sessions_per_user=2)

    async def body():
        hub.subscribe(_sub(session=S_A, key=LK_A))
        hub.subscribe(_sub(session=S_A2, key=LK_A))
        with pytest.raises(TooManyStreams):  # per user (distinct sessions)
            hub.subscribe(_sub(session="sessionA-0000000003", key=LK_A))
        hub.subscribe(_sub(session=S_B, key=LK_B))
        with pytest.raises(LiveBusy):  # per process
            hub.subscribe(_sub(session=S_C, key=LK_C))
        assert hub.stats().subscribers == 3

    _run(body())


def test_disabled_hub_refuses(store):
    hub = live.LiveHub(store, enabled=False)

    async def body():
        with pytest.raises(LiveOff):
            hub.subscribe(_sub())

    _run(body())
    hub.on_notify(cl.view_notify(P, "inc-3"))  # ignored, no error
    assert hub.stats().subscribers == 0 and hub.stats().enabled is False
    hub.close()


def test_begin_shutdown_sends_bye_and_refuses_new(hub):
    async def body():
        a, b = _sub(), _sub(session=S_B, key=LK_B)
        hub.subscribe(a)
        hub.subscribe(b)
        hub.begin_shutdown()
        for s in (a, b):
            (ev,) = await _take(s)
            assert ev.type == live.BYE and ev.data == {"reason": "shutdown"}
            retry = int(ev.frame.split(b"retry: ")[1].split(b"\n")[0])
            assert 1000 <= retry <= 8000
        with pytest.raises(LiveBusy):
            hub.subscribe(_sub(session=S_A, key=LK_A))
        assert hub.stats().shutting_down is True

    _run(body())


# ---------------------------------------------------------------- session sweep


def test_session_sweep_after_grace_spares_renewed(hub, store, clock):
    _lk_setup(store)

    async def body():
        stale_sub = _sub(session=S_A, key=LK_A)
        hub.subscribe(stale_sub)
        _lk(store, item="r1")  # Ann, S_A: not renewed after this
        clock.advance(seconds=cl.LOCK_STREAM_CLOSE_GRACE_SECONDS + 1)
        hub.unsubscribe(stale_sub)
        await asyncio.sleep(0.2)
        assert store.list_cell_locks(P, ["hot"]) == []

        fresh_sub = _sub(session=S_B, key=LK_B)
        hub.subscribe(fresh_sub)
        row = _lk(store, item="r2", key=LK_B, name="Bo", session=S_B)
        clock.advance(seconds=cl.LOCK_STREAM_CLOSE_GRACE_SECONDS + 1)
        store.renew_cell_lock(P, column_id="hot", item_id="r2", lease_id=row["lease_id"],
                              holder_key=LK_B, ttl_s=20, max_hold_s=900)
        hub.unsubscribe(fresh_sub)
        await asyncio.sleep(0.2)
        assert [r["item_id"] for r in store.list_cell_locks(P, ["hot"])] == ["r2"]

    _run(body())


def test_session_sweep_skipped_when_session_still_subscribed(make_hub, store, clock,
                                                             monkeypatch):
    hub = make_hub(sweep_delay_s=0.3)
    _lk_setup(store)
    calls = []
    real = store.release_session_locks
    monkeypatch.setattr(store, "release_session_locks",
                        lambda *a, **k: calls.append(a) or real(*a, **k))

    async def body():
        first = _sub(session=S_A, key=LK_A)
        hub.subscribe(first)
        _lk(store)
        clock.advance(seconds=cl.LOCK_STREAM_CLOSE_GRACE_SECONDS + 1)
        hub.unsubscribe(first)
        hub.subscribe(_sub(session=S_A, key=LK_A, view="inc-2"))  # a view switch, in grace
        await asyncio.sleep(0.6)

    _run(body())
    assert calls == []
    assert [r["item_id"] for r in store.list_cell_locks(P, ["hot"])] == ["r1"]


# ---------------------------------------------------------------- listener reconnect


def test_listener_down_ends_streams_and_refuses_new(make_hub):
    # while the LISTEN connection is down, other processes' events are lost: no stream may
    # look live (its ticks would move the client's cursor past them)
    hub = make_hub()

    async def body():
        a, b = _sub(), _sub(session=S_B, key=LK_B, view="inc-2")
        hub.subscribe(a)
        hub.subscribe(b)
        hub.on_listener_down()
        for s in (a, b):
            (ev,) = await _take(s)
            assert ev.type == live.BYE and ev.data == {"reason": "listener_down"}
            assert b"retry: " in ev.frame
        assert hub.listening is False
        with pytest.raises(LiveBusy):
            hub.subscribe(_sub(session=S_A, key=LK_A))

    _run(body())


def test_listener_reconnect_ends_open_streams_and_accepts_again(make_hub, clock):
    # catch-up happens through each stream's own reconnect (access, view and columns checked
    # again, values since its cursor, a lock snapshot read after it subscribed)
    hub = make_hub(listening=False)

    async def body():
        with pytest.raises(LiveBusy):  # not LISTENing yet (startup)
            hub.subscribe(_sub())
        hub.on_reconnect(clock())
        a = _sub()
        hub.subscribe(a)
        await _quiet(a)
        hub.on_reconnect(clock())  # back after a gap this stream may have missed events in
        (ev,) = await _take(a)
        assert ev.type == live.BYE and ev.data == {"reason": "listener_reconnect"}
        hub.subscribe(_sub(session=S_A, key=LK_A))

    _run(body())


def test_cursor_never_past_listener_ok_at(store, clock):
    ok = {"at": None}
    hub = live.LiveHub(store, clock=clock, listener_ok_at=lambda: ok["at"])
    try:
        assert hub.cursor_now() == clock()
        ok["at"] = clock() - timedelta(seconds=4)
        assert hub.cursor_now() == ok["at"]
        ok["at"] = clock() + timedelta(seconds=4)
        assert hub.cursor_now() == clock()
    finally:
        hub.close()


def test_other_users_stream_with_same_session_not_replaced(hub):
    async def body():
        mine, theirs = _sub(session=S_A, key=LK_A), _sub(session=S_A, key=LK_B)
        hub.subscribe(mine)
        hub.subscribe(theirs)
        await _quiet(mine)
        assert hub.stats().subscribers == 2

    _run(body())


def test_shutdown_hook_runs_once_set():
    seen = []
    live.set_shutdown_hook(lambda: seen.append(1))
    try:
        live.run_shutdown_hook()
    finally:
        live.set_shutdown_hook(None)
    live.run_shutdown_hook()  # none set: nothing happens
    assert seen == [1]


def test_hub_threads_named_and_closed(make_hub, store):
    hub = make_hub(flush_window_s=0.05)
    col = _lk_setup(store)

    async def body():
        hub.subscribe(_sub())
        _lk_save(store, col, "r1", "x")
        await asyncio.sleep(0.2)

    _run(body())
    assert any(t.name.startswith("live") for t in threading.enumerate())
    hub.close()
    hub.close()  # idempotent


class _FakeConn:
    """A LISTEN connection stand-in: `notifies` hands out queued payloads, then waits out
    its timeout; `die()` makes the next call fail like a dropped socket."""

    def __init__(self, payloads=()):
        self.payloads = list(payloads)
        self.executed: list[str] = []
        self.closed_on: str | None = None
        self.dead = False

    def execute(self, sql):
        if self.dead:
            raise OSError("server closed the connection")
        self.executed.append(sql)

    def notifies(self, timeout):
        if self.dead:
            raise OSError("server closed the connection")
        while self.payloads:
            yield type("N", (), {"payload": self.payloads.pop(0)})()
        time.sleep(timeout)

    def close(self):
        self.closed_on = threading.current_thread().name


def test_pg_listener_reconnects_with_catch_up_and_stops(clock):
    first, second = _FakeConn(["one"]), _FakeConn(["two"])
    conns = [first, second]
    got, since_seen, downs = [], [], []

    def connect():
        if not conns:
            raise OSError("refused")
        return conns.pop(0)

    listener = live.PgListener(None, got.append, since_seen.append, pass_seconds=0.05,
                               backoff=(0.01, 0.05), connect=connect, clock=clock,
                               on_down=lambda: downs.append(listener.state))
    started = listener.last_ok_at
    listener.start()
    try:
        assert listener.wait_listening(3)
        deadline = time.monotonic() + 3
        while got != ["one"] and time.monotonic() < deadline:
            time.sleep(0.01)
        ok_at = listener.last_ok_at
        first.dead = True
        while got != ["one", "two"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert got == ["one", "two"]
        assert listener.reconnects == 1
        lookback = timedelta(seconds=cl.CATCHUP_LOOKBACK_SECONDS)
        # the first LISTEN too (the hub accepts streams from then on), then after the gap
        assert since_seen[1:] == [ok_at - lookback]
        assert len(since_seen) == 2 and (started is None or since_seen[0] <= clock())
        assert downs == ["reconnecting"]  # once, when the LISTENing connection died
        assert first.closed_on == "live-listener"  # closed by its own thread
        assert second.executed[0] == "LISTEN " + cl.CHANNEL
    finally:
        t0 = time.monotonic()
        listener.stop()
    assert time.monotonic() - t0 < 1 and not listener.thread.is_alive()
    assert listener.status()["state"] == "stopped" and second.closed_on == "live-listener"


def test_pg_listener_first_connect_failure_catches_up_from_start(clock):
    conns = [None, _FakeConn()]
    since_seen, downs = [], []

    def connect():
        conn = conns.pop(0)
        if conn is None:
            raise OSError("refused")
        return conn

    listener = live.PgListener(None, lambda t: None, since_seen.append, pass_seconds=0.05,
                               backoff=(0.01, 0.05), connect=connect, clock=clock,
                               on_down=lambda: downs.append(1))
    listener.start()
    started = listener.last_ok_at
    try:
        assert listener.wait_listening(3)
    finally:
        listener.stop()
    assert since_seen == [started - timedelta(seconds=cl.CATCHUP_LOOKBACK_SECONDS)]
    assert downs == []  # never LISTENed before the failure: nothing to end


def test_memory_listener_stop_silences(store, clock):
    got = []
    listener = live.MemoryListener(store, got.append)
    listener.start()
    col = _lk_setup(store)
    _lk_save(store, col, "r1", "x")
    listener.stop()
    _lk_save(store, col, "r1", "y", 1)
    assert [cl.decode(t)["k"] for t in got if cl.decode(t)["k"] == "cell"] == ["cell"]


# ---------------------------------------------------------------- presence


class _Mono:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _here(hub, *, session=S_A, key=LK_A, view="inc-3", item="r1", column="nya:hot",
          name="Ann", leave=False, pid=P, label="05887"):
    hub.publish_presence(pid=pid, view_id=view, session=session, user_key=key, name=name,
                         item=None if leave else item, label=None if leave else label,
                         column=None if leave else column,
                         where=None if leave else "table", leave=leave)


def _presence_frames(events) -> list[dict]:
    return [_frame_data(e) for e in events if e.name == "presence"]


def test_presence_reaches_same_view_others_not_sender_or_other_views(make_hub):
    hub = make_hub(presence_batch_s=0)

    async def body():
        sender = _sub(session=S_A, key=LK_A, columns=())
        other_tab = _sub(session=S_A2, key=LK_A, columns=())
        bo = _sub(session=S_B, key=LK_B, columns=())
        elsewhere = _sub(session=S_C, key=LK_C, view="inc-2", columns=())
        for s in (sender, other_tab, bo, elsewhere):
            hub.subscribe(s)
        _here(hub)
        (ev,) = await _take(bo)
        assert ev.name == "presence"
        [entry] = _frame_data(ev)["entries"]
        assert entry == {"key": cl.session_hash(S_A), "person": cl.person_key(cl.holder_hash(LK_A)),
                         "name": "Ann", "item": "r1", "label": "05887", "column": "nya:hot",
                         "where": "table", "otherTab": False}
        assert "snapshot" not in _frame_data(ev)
        (mine,) = await _take(other_tab)
        assert _frame_data(mine)["entries"][0]["otherTab"] is True
        await _quiet(sender, elsewhere)

    _run(body())


def test_presence_batched_latest_per_session(make_hub):
    hub = make_hub(presence_batch_s=0.1)

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        for item in ("r1", "r2", "r3"):
            _here(hub, item=item)
        _here(hub, session=S_C, key=LK_C, name="Cy", item="r9")
        events = await _drain(bo, wait=0.4)
        [frame] = _presence_frames(events)
        assert sorted((e["name"], e["item"]) for e in frame["entries"]) == [
            ("Ann", "r3"), ("Cy", "r9")]

    _run(body())


def test_presence_kept_without_local_stream_and_snapshotted(make_hub):
    hub = make_hub(presence_batch_s=0)

    async def body():
        _here(hub)  # nobody here watches P yet
        _here(hub, session=S_B, key=LK_B, name="Bo", view="inc-2")
        assert hub.stats().presence_entries == 2
        me = _sub(session=S_C, key=LK_C, columns=())
        hub.subscribe(me)
        (ev,) = await _take(me)
        data = _frame_data(ev)
        assert data["snapshot"] is True
        assert [(e["name"], e["item"]) for e in data["entries"]] == [("Ann", "r1")]
        # own session left out of its snapshot; nobody else there: no snapshot frame at all
        alone = _sub(session=S_B, key=LK_B, view="inc-2", columns=())
        hub.subscribe(alone)
        await _quiet(alone)

    _run(body())


def test_presence_positions_never_dropped_by_another_clock(make_hub, clock):
    """`a` comes from the clock of the process that served the post: a later position stamped
    by a slower clock still replaces the held one; only leaves are compared by time."""
    hub = make_hub(presence_batch_s=0)
    _here(hub, item="r1")
    clock.advance(seconds=-2)  # the next post served by a process 2 s behind
    _here(hub, item="r2")
    [(payload, _)] = hub._presence[(P, "inc-3")].values()
    assert payload["i"] == "r2"


def test_presence_leave_only_by_its_holder(make_hub):
    hub = make_hub(presence_batch_s=0)
    _here(hub)
    _here(hub, key=LK_B, leave=True)  # someone else naming that session
    assert hub.stats().presence_entries == 1
    assert hub.holds_presence(P, "inc-3", S_A, LK_A) is True
    assert hub.holds_presence(P, "inc-3", S_A, LK_B) is False
    _here(hub, leave=True)
    assert hub.stats().presence_entries == 0


def test_presence_snapshot_queued_under_the_hub_lock(make_hub):
    """The snapshot is queued before the lock is let go, so a batch flushed meanwhile (a leave)
    always lands after it (the client replaces its state with a snapshot: no ghost)."""
    hub = make_hub(presence_batch_s=0)
    _here(hub)
    seen: list = []
    real = hub._deliver

    def deliver(sub, ev):
        if ev.name == "presence":
            seen.append(hub._lock.locked())
        real(sub, ev)

    hub._deliver = deliver

    async def body():
        hub.subscribe(_sub(session=S_B, key=LK_B, columns=()))

    _run(body())
    assert seen == [True]


def test_presence_age_out_sends_leave(make_hub):
    mono = _Mono()
    hub = make_hub(presence_batch_s=0, mono=mono)

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        _here(hub)
        await _take(bo)
        mono.t += cl.PRESENCE_TTL_SECONDS - 1
        hub.presence_sweep()
        await _quiet(bo)
        mono.t += 1
        hub.presence_sweep()
        (ev,) = await _take(bo)
        assert _frame_data(ev)["entries"] == [{"key": cl.session_hash(S_A), "leave": True}]
        assert hub.stats().presence_entries == 0

    _run(body())


def test_presence_leave_and_stale_leave(make_hub, clock):
    hub = make_hub(presence_batch_s=0)

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        stale = cl.presence_notify(project_id=P, view_id="inc-3",
                                   session_hash=cl.session_hash(S_A),
                                   holder_hash=cl.holder_hash(LK_A), name=None, item=None,
                                   label=None, column=None, where=None, leave=True,
                                   at_ms=hub._now_ms())
        clock.advance(seconds=1)
        _here(hub)
        await _take(bo)
        hub.publish(stale)  # a leave from before the entry's last update: ignored
        await _quiet(bo)
        assert hub.stats().presence_entries == 1
        _here(hub, leave=True)
        (ev,) = await _take(bo)
        assert _frame_data(ev)["entries"] == [{"key": cl.session_hash(S_A), "leave": True}]
        assert hub.stats().presence_entries == 0

    _run(body())


def test_presence_stream_close_publishes_leave_unless_back(make_hub, clock):
    hub = make_hub(presence_batch_s=0, sweep_delay_s=0.2)

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        ann = _sub(session=S_A, key=LK_A, columns=())
        hub.subscribe(ann)
        _here(hub)
        await _take(bo)
        clock.advance(seconds=1)
        hub.unsubscribe(ann)
        again = _sub(session=S_A, key=LK_A, columns=())  # a reconnect within the grace
        hub.subscribe(again)
        await _quiet(bo, wait=0.4)
        assert hub.stats().presence_entries == 1
        hub.unsubscribe(again)
        (ev,) = await _take(bo)
        assert _frame_data(ev)["entries"] == [{"key": cl.session_hash(S_A), "leave": True}]

    _run(body())


def test_presence_close_skipped_when_refreshed_after_close(make_hub, clock):
    hub = make_hub(presence_batch_s=0, sweep_delay_s=0.2)
    published = []
    real = hub._publish
    hub._publish = lambda text: published.append(cl.decode(text)) or real(text)

    async def body():
        ann = _sub(session=S_A, key=LK_A, columns=())
        hub.subscribe(ann)
        _here(hub)
        hub.unsubscribe(ann)
        clock.advance(seconds=1)
        _here(hub)  # back through another process: newer than the close
        await asyncio.sleep(0.4)

    _run(body())
    assert [p.get("g") for p in published] == [None, None]
    assert hub.stats().presence_entries == 1


def test_presence_listener_down_clears(make_hub):
    hub = make_hub(presence_batch_s=0)
    _here(hub)
    assert hub.stats().presence_entries == 1
    hub.on_listener_down()
    assert hub.stats().presence_entries == 0


def test_presence_rate_limit_per_session(make_hub):
    mono = _Mono()
    hub = make_hub(mono=mono)
    allowed = [hub.allow_presence(S_A, LK_A) for _ in range(cl.PRESENCE_RATE_PER_SECOND + 3)]
    assert allowed.count(True) == cl.PRESENCE_RATE_PER_SECOND
    assert hub.allow_presence(S_A2, LK_A) is True  # its own session bucket, same user
    mono.t += 0.25
    assert [hub.allow_presence(S_A, LK_A) for _ in range(3)] == [True, True, False]
    stats = hub.stats()
    assert stats.presence_dropped_1h == 4
    mono.t += 61
    hub.presence_sweep()
    assert hub._buckets == {}


def test_presence_rate_limit_per_user_across_rotating_sessions(make_hub):
    """A client inventing a new session id per update gets no more than the user bucket."""
    mono = _Mono()
    hub = make_hub(mono=mono)
    n = cl.PRESENCE_USER_RATE_PER_SECOND + 5
    allowed = [hub.allow_presence(f"rotating-session-{i:06d}", LK_A) for i in range(n)]
    assert allowed.count(True) == cl.PRESENCE_USER_RATE_PER_SECOND
    assert hub.allow_presence("rotating-session-other", LK_B) is True  # another person
    assert hub.stats().presence_dropped_1h == 5


def test_presence_entries_capped_per_user_and_view(make_hub):
    """Every process keeps at most PRESENCE_MAX_PER_USER_VIEW entries of one person in a view;
    a new one drops their oldest (watchers get its leave), others' entries stay."""
    mono = _Mono()
    hub = make_hub(presence_batch_s=0, mono=mono)
    cap = cl.PRESENCE_MAX_PER_USER_VIEW

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        _here(hub, session=S_C, key=LK_C, name="Cy")
        sessions = [f"flood-session-{i:06d}" for i in range(cap + 2)]
        for s in sessions:
            mono.t += 1
            _here(hub, session=s)
        assert hub.stats().presence_entries == cap + 1  # Ann's cap + Cy
        events = await _drain(bo, wait=0.3)
        leaves = {e["key"] for f in _presence_frames(events) for e in f["entries"]
                  if e.get("leave")}
        assert leaves == {cl.session_hash(s) for s in sessions[:2]}
        held = hub._presence[(P, "inc-3")]
        assert cl.session_hash(S_C) in held
        assert {cl.session_hash(s) for s in sessions[2:]} <= set(held)

    _run(body())


def test_presence_stats_in_out(make_hub):
    hub = make_hub(presence_batch_s=0)

    async def body():
        bo = _sub(session=S_B, key=LK_B, columns=())
        hub.subscribe(bo)
        _here(hub)
        await _take(bo)

    _run(body())
    stats = hub.stats()
    assert (stats.presence_in_1h, stats.presence_out_1h, stats.presence_entries) == (1, 1, 1)
