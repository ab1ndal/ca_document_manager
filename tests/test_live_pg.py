"""Live updates across processes (`backend.live.PgListener` + `LiveHub`) on the local Postgres
test database: NOTIFY delivery between two hubs, the listener's drop and return, stop, the
LISTEN connection's application name, and nothing on rollback. Postgres only (skipped without
`PG_TEST_DB`); run without -n."""
from __future__ import annotations

import asyncio
import dataclasses
import time
from datetime import UTC, datetime

import pytest

from backend import cell_locks as cl
from backend import live
from tests import fixtures as fx
from tests.test_store_contract import LK_A, LK_B, P, S_B, _lk, _lk_save, _lk_setup

S_C = "sessionC-0000000001"
LK_C = "oid-c|cy@nya.com"
APP_NAME = "ca-document-manager-live"


@pytest.fixture
def settings(pg_store, monkeypatch):
    """The test database's settings (as the `pg_store` fixture builds them)."""
    import os

    from backend.settings import Settings

    monkeypatch.setenv("TOKEN_ENC_KEYS", fx.TEST_TOKEN_KEY)
    resolved = Settings.from_env(require_entra=False)
    return dataclasses.replace(resolved, pg_db=os.environ["PG_TEST_DB"])


@pytest.fixture
def real_now(clock):
    """Writes stamp `updated_at` with the store's clock; the listener's cursor is real time."""
    clock.set(datetime.now(UTC))
    return clock


@pytest.fixture
def hubs(pg_store, settings, real_now):
    made = []

    def make(**listener_kw):
        listener_kw.setdefault("pass_seconds", 0.5)  # quick teardown (stop ends the pass)
        held = {}
        hub = live.LiveHub(pg_store, clock=lambda: datetime.now(UTC), flush_window_s=0.05,
                           sweep_delay_s=0, listening=False,
                           listener_ok_at=lambda: held["listener"].last_ok_at)
        listener = live.PgListener(settings, hub.on_notify, hub.on_reconnect,
                                   on_down=hub.on_listener_down, **listener_kw)
        held["listener"] = listener
        listener.start()
        assert listener.wait_listening(10), listener.status()
        made.append((hub, listener))
        return hub, listener

    yield make
    for hub, listener in made:
        listener.stop()
        hub.close()


def _sub(*, session=S_C, key=LK_C, columns=("hot",)):
    return live.Subscriber.new(pid=P, view_id="inc-3", kind="rfi", session=session,
                               user_key=key, columns=columns)


async def _next(sub, name, timeout):
    """The next queued event named `name` (others skipped)."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(name)
        ev = await asyncio.wait_for(sub.queue.get(), left)
        if ev.name == name:
            return ev


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


def _app_backends(pg_store) -> list[int]:
    with pg_store._pool.connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT pid FROM pg_stat_activity WHERE application_name = %s"
            " AND datname = current_database()", (APP_NAME,)).fetchall()]


def test_two_hubs_share_events(pg_store, hubs):
    col = _lk_setup(pg_store)
    hub1, _ = hubs()
    hub2, _ = hubs()

    async def body():
        sub = _sub()
        hub2.subscribe(sub)
        t0 = time.monotonic()
        await asyncio.to_thread(_lk_save, pg_store, col, "r1", "x")
        ev = await _next(sub, "cells", 2)
        assert time.monotonic() - t0 < 2
        assert [(c["itemId"], c["value"], c["version"]) for c in ev.data["cells"]] == [
            ("r1", "x", 1)]

    _run(body())
    assert hub1.stats().subscribers == 0


def test_lock_events_cross_hub(pg_store, hubs):
    _lk_setup(pg_store)
    hubs()
    hub2, _ = hubs()

    async def body():
        mine, other = _sub(session=S_B, key=LK_B), _sub()
        hub2.subscribe(mine)
        hub2.subscribe(other)
        row = await asyncio.to_thread(_lk, pg_store, "r1", key=LK_B, name="Bo", session=S_B)
        ev = await _next(mine, "lock", 2)
        assert ev.data["you"] is True and ev.data["lockId"] == cl.lock_id(row["lease_id"])
        ev = await _next(other, "lock", 2)
        assert ev.data["you"] is False and ev.data["name"] == "Bo"
        await asyncio.to_thread(pg_store.release_cell_lock, P, column_id="hot", item_id="r1",
                                lease_id=row["lease_id"], holder_key=LK_B)
        ev = await _next(other, "unlock", 2)
        assert ev.data["reason"] == "released"

    _run(body())


def test_listener_drop_ends_streams_then_accepts_again(pg_store, hubs, real_now):
    # a dropped LISTEN connection: open streams end (`bye{listener_down}`; the client
    # reconnects with its cursor and catches up through the stream route), new ones are
    # refused until the listener is back, then events flow again
    from backend.errors import LiveBusy

    col = _lk_setup(pg_store)
    real_now.set(datetime.now(UTC))
    hub, listener = hubs(pass_seconds=0.5, backoff=(0.3, 0.5))

    async def body():
        sub = _sub()
        hub.subscribe(sub)
        reconnects = listener.reconnects
        with pg_store._pool.connection() as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                         " WHERE application_name = %s AND datname = current_database()",
                         (APP_NAME,))
        ev = await _next(sub, "bye", 5)
        assert ev.data == {"reason": "listener_down"}
        hub.unsubscribe(sub)
        if not hub.listening:
            with pytest.raises(LiveBusy):
                hub.subscribe(_sub(session=S_B, key=LK_B))
        assert hub.cursor_now() <= datetime.now(UTC)
        deadline = time.monotonic() + 5
        while listener.reconnects == reconnects and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert listener.reconnects > reconnects and listener.status()["state"] == "listening"
        assert hub.listening
        again = _sub()
        hub.subscribe(again)
        real_now.set(datetime.now(UTC))
        await asyncio.to_thread(_lk_save, pg_store, col, "r2", "after")
        ev = await _next(again, "cells", 3)
        assert [c["itemId"] for c in ev.data["cells"]] == ["r2"]

    _run(body())


def test_listener_stop_joins_quickly(pg_store, settings):
    listener = live.PgListener(settings, lambda text: None, lambda since: None)
    listener.start()
    assert listener.wait_listening(10)
    t0 = time.monotonic()
    listener.stop()
    assert time.monotonic() - t0 < 6
    assert not listener.thread.is_alive()
    assert listener.status()["state"] == "stopped"
    deadline = time.monotonic() + 3
    while _app_backends(pg_store) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _app_backends(pg_store) == []  # the listener thread closed its own connection


def test_listen_connection_app_name(pg_store, hubs):
    hubs()
    assert len(_app_backends(pg_store)) == 1


def test_no_event_on_rollback(pg_store, settings):
    got = []
    listener = live.PgListener(settings, got.append, lambda since: None, pass_seconds=0.2)
    listener.start()
    try:
        assert listener.wait_listening(10)
        with pg_store._pool.connection() as conn:
            with conn.transaction(force_rollback=True):
                conn.execute("SELECT pg_notify(%s, %s)",
                             (cl.CHANNEL, cl.view_notify(P, "rolled-back")))
            conn.execute("SELECT pg_notify(%s, %s)", (cl.CHANNEL, cl.view_notify(P, "kept")))
            conn.commit()
        deadline = time.monotonic() + 3
        while not got and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
    finally:
        listener.stop()
    assert [cl.decode(t)["w"] for t in got] == ["kept"]


def test_lock_ops_reach_other_hub_without_moving_stamp(pg_store, hubs):
    _lk_setup(pg_store)
    hub, _ = hubs()
    before = pg_store.internal_stamp(P)

    async def body():
        sub = _sub()
        hub.subscribe(sub)
        row = await asyncio.to_thread(_lk, pg_store, "r1", key=LK_A)
        await _next(sub, "lock", 2)
        return row

    _run(body())
    assert pg_store.internal_stamp(P) == before
