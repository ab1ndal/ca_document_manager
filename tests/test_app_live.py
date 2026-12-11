"""NYA cell edit locks, lock-aware value writes and the live stream of a view
(backend/app_live.py; plan docs/superpowers/plans/2026-12-06-cell-lock-live-updates.md, Task 4).
InMemoryStore + TestClient: the stream tests run the lifespan (`with TestClient(...)`), which
feeds the hub from the store's `add_live_listener` (MemoryListener)."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from datetime import timedelta

import pytest

from backend import app as app_mod
from backend import app_internal as ai
from backend import app_live
from backend import cell_locks as cl
from backend import live, runtime
from backend.app import RedactOAuthQuery, create_app
from backend.auth import User
from fastapi.testclient import TestClient
from tests import fixtures as fx
from tests.fakes import InMemoryStore
from tests.test_app import (AUTH, BASE, OUTSIDER_AUTH, PM_AUTH, P, SETTINGS, USER, FakeValidator,
                            FakePool, _NoListener, make)
from tests.test_app_conditions import EMPTY, new_view
from tests.test_app_internal import col, list_on, rows
from tests.test_app_internal import VOID, conditions
from tests.test_app_conditions_submittal import _env as submittal_env
from tests.test_app_submittals import KEY as SID, KEY3 as SID3, boot  # table row keys
from tests.test_app_submittals import _fresh_caches  # noqa: F401 - autouse fixture
from tests.test_app_submittals import create as create_sub
from tests.test_app_submittals import list_on as list_on_sub

pytestmark = pytest.mark.timeout(60)

R1 = fx.RFI_05887["id"]
S1 = "sessionAAAAAAAAAAAA1"  # Ursula's tab
S2 = "sessionBBBBBBBBBBBB2"  # Ursula's other tab
S3 = "sessionCCCCCCCCCCCC3"  # Pam's tab
S4 = "sessionDDDDDDDDDDDD4"
BY = "admin@nya.com"


@pytest.fixture
def env(clock):
    e = conditions(make(clock, views=False, rfis=[*fx.real_rfis(), VOID]))
    e.clock = clock
    col(e)  # project-scope "Hot" (nya:hot), listed on INC 3
    list_on(e, "inc-3", "nya:hot")
    return e


@pytest.fixture
def senv(clock):
    """RFIs and submittals switched on, the submittal views and records seeded."""
    e = submittal_env(clock)
    boot(e)
    return e


@pytest.fixture
def fast(monkeypatch):
    """Small stream intervals: a ping every 50 ms, so a reader never blocks long."""
    monkeypatch.setattr(app_live, "PING_SECONDS", 0.05)
    monkeypatch.setattr(app_live, "STREAM_TICK_SECONDS", 30.0)
    monkeypatch.setattr(app_live, "STREAM_ACCESS_RECHECK_SECONDS", 30.0)
    monkeypatch.setattr(app_live, "STREAM_MAX_SECONDS", 30.0)
    monkeypatch.setattr(app_live, "MARK_RECHECK_JITTER_SECONDS", 0)


# ====================================================================== helpers

def lock_url(view="inc-3", tail=""):
    return f"{BASE}/views/{view}/cell-locks{tail}"


def acquire(env_or_http, *, item=R1, column="hot", session=S1, headers=AUTH, view="inc-3"):
    http = getattr(env_or_http, "http", env_or_http)
    return http.post(lock_url(view), headers=headers,
                     json={"itemId": item, "columnId": column, "session": session})


def renew(http, lease, *, item=R1, column="hot", headers=AUTH):
    return http.post(lock_url(tail="/renew"), headers=headers,
                     json={"itemId": item, "columnId": column, "lease": lease})


def release(http, lease, *, item=R1, column="hot", headers=AUTH):
    return http.post(lock_url(tail="/release"), headers=headers,
                     json={"itemId": item, "columnId": column, "lease": lease})


def take_over(http, *, item=R1, column="hot", session=S3, headers=PM_AUTH, view="inc-3"):
    return http.post(lock_url(view, "/take-over"), headers=headers,
                     json={"itemId": item, "columnId": column, "session": session})


def put_value(http, value, *, lease=None, session=None, view="inc-3", item=R1, column="hot",
              expected=None, headers=AUTH):
    body = {"rfiId": item, "columnId": column, "value": value, "expectedVersion": expected}
    if lease is not None:
        body["lease"] = lease
    if session is not None:
        body["session"] = session
    return http.put(f"{BASE}/views/{view}/internal-values", headers=headers, json=body)


def audits(store, action):
    return [a for a in store.list_audit(P, limit=1000) if a["action"] == action]


def stream_url(view="inc-3"):
    return f"{BASE}/views/{view}/live"


def frames(resp):
    """(event, data, retry) of an SSE body as it arrives; `: ping` -> ("ping", None, None)."""
    ev = data = retry = None
    for line in resp.iter_lines():
        if line.startswith(":"):
            yield "ping", None, None
            continue
        if line == "":
            if ev is not None:
                yield ev, json.loads(data), retry
            ev = data = retry = None
            continue
        name, _, value = line.partition(": ")
        if name == "event":
            ev = value
        elif name == "data":
            data = value
        elif name == "retry":
            retry = int(value)


class Live:
    """A reader of one open stream."""

    def __init__(self, resp):
        self.resp = resp
        self.it = frames(resp)
        self.seen: list[tuple[str, object]] = []

    def next(self, timeout: float = 5.0, pings: bool = False):
        deadline = time.monotonic() + timeout
        for ev, data, retry in self.it:
            if ev == "ping" and not pings:
                assert time.monotonic() < deadline, "timed out waiting for an event"
                continue
            self.seen.append((ev, data))
            return ev, data, retry
        raise AssertionError("stream ended")

    def until(self, name: str, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while True:
            ev, data, retry = self.next(timeout=max(0.01, deadline - time.monotonic()))
            if ev == name:
                return data, retry

    def quiet(self) -> list[tuple[str, object]]:
        """Every event before the next ping (a ping comes only after PING_SECONDS of
        silence, so anything queued arrives first)."""
        out = []
        while True:
            ev, data, _ = self.next(pings=True)
            if ev == "ping":
                return out
            out.append((ev, data))


def open_stream(c, *, view="inc-3", session=S3, headers=PM_AUTH, since=None, extra=None):
    params = {"session": session}
    if since is not None:
        params["since"] = since
    return c.stream("GET", stream_url(view), headers={**headers, **(extra or {})},
                    params=params)


# ====================================================================== lock routes

def test_acquire_ok(env):
    r = acquire(env)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["columnId"] == "hot" and body["itemId"] == R1 and body["name"] == "Ursula"
    assert body["you"] is True and body["otherTab"] is False and body["ttlMs"] == 20000
    assert body["lockId"] == cl.lock_id(body["lease"]) and body["maxHoldMs"] == 900000
    [row] = env.store.list_cell_locks(P, ["hot"])
    assert row["holder_key"] == "oid-user|user@nya.com" and row["view_id"] == "inc-3"


def test_locked_body_names_holder_only(env):
    assert acquire(env).status_code == 200
    r = acquire(env, session=S3, headers=PM_AUTH)
    assert r.status_code == 423
    assert r.json() == {"error": "locked", "name": "Ursula", "ttlMs": 20000, "otherTab": False}
    assert "@" not in r.text and "oid-" not in r.text and S1 not in r.text
    mine = acquire(env, session=S2)  # the same person's other tab
    assert mine.status_code == 423 and mine.json()["otherTab"] is True


def test_renew_ok_and_lost_reasons(env):
    lease = acquire(env).json()["lease"]
    env.clock.advance(seconds=7)
    r = renew(env.http, lease)
    assert r.status_code == 200 and r.json() == {"ttlMs": 20000}
    # expired
    env.clock.advance(seconds=21)
    r = renew(env.http, lease)
    assert r.status_code == 410 and r.json() == {"error": "lock_lost", "reason": "expired"}
    # taken over
    lease = acquire(env).json()["lease"]
    assert take_over(env.http).status_code == 200
    r = renew(env.http, lease)
    assert r.status_code == 410
    assert r.json() == {"error": "lock_lost", "reason": "taken_over", "name": "Pam"}


def test_renew_lost_after_max_hold(env):
    lease = acquire(env).json()["lease"]
    for _ in range(200):
        env.clock.advance(seconds=19)
        r = renew(env.http, lease)
        if r.status_code != 200:
            break
    assert r.status_code == 410 and r.json() == {"error": "lock_lost", "reason": "max_hold"}


def test_release_204_and_idempotent(env):
    lease = acquire(env).json()["lease"]
    assert release(env.http, lease).status_code == 204
    assert env.store.list_cell_locks(P, ["hot"]) == []
    assert release(env.http, lease).status_code == 204
    assert release(env.http, "unknown-lease").status_code == 204


def test_release_needs_holder_key(env):
    lease = acquire(env).json()["lease"]
    assert release(env.http, lease, headers=PM_AUTH).status_code == 204  # not Pam's
    assert len(env.store.list_cell_locks(P, ["hot"])) == 1


def test_take_over_by_pm_audited(env):
    assert acquire(env).status_code == 200
    r = take_over(env.http)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Pam" and body["you"] is True and body["lease"]
    [row] = env.store.list_cell_locks(P, ["hot"])
    assert row["holder_key"] == "oid-pm|pm@nya.com"
    [a] = audits(env.store, "cell_lock_taken_over")
    d = a["detail"]
    assert (d["column"], d["columnName"], d["view"], d["viewName"]) == ("hot", "Hot", "inc-3",
                                                                       "INC 3")
    assert (d["rfi"], d["rfiNumber"], d["from"], d["to"]) == (R1, "05887", "Ursula", "Pam")


def test_take_over_by_staff_refused(env):
    assert acquire(env, session=S3, headers=PM_AUTH).status_code == 200
    r = take_over(env.http, session=S1, headers=AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    assert env.store.list_cell_locks(P, ["hot"])[0]["holder_key"] == "oid-pm|pm@nya.com"


def test_edit_here_by_staff_not_audited(env):
    assert acquire(env).status_code == 200
    r = take_over(env.http, session=S2, headers=AUTH)  # own lock from another tab
    assert r.status_code == 200 and r.json()["you"] is True
    assert env.store.list_cell_locks(P, ["hot"])[0]["session_id"] == S2
    assert audits(env.store, "cell_lock_taken_over") == []


def test_edit_here_race_never_takes_a_teammates_lock(env, monkeypatch):
    # Staff saw their own lock ("Edit here"); before the take-over ran, that tab saved and Pam
    # took the cell: the store judges the holder on the row it locks and refuses
    store = env.store
    lease = acquire(env).json()["lease"]
    mine = store.list_cell_locks(P, ["hot"])[0]["holder_key"]
    real = store.take_over_cell_lock

    def raced(*a, **kw):
        store.release_cell_lock(P, column_id="hot", item_id=R1, lease_id=lease,
                                holder_key=mine)
        assert acquire(env, session=S3, headers=PM_AUTH).status_code == 200
        return real(*a, **kw)

    monkeypatch.setattr(store, "take_over_cell_lock", raced)
    r = take_over(env.http, session=S2, headers=AUTH)
    assert r.status_code == 403 and r.json() == {"error": "forbidden"}
    assert store.list_cell_locks(P, ["hot"])[0]["holder_key"] == "oid-pm|pm@nya.com"
    assert audits(store, "cell_lock_taken_over") == []


def test_take_over_nothing_to_take_404(env):
    r = take_over(env.http)
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_take_over_private_view_audit_has_no_view_name(env):
    assert acquire(env).status_code == 200  # Ursula, through INC 3
    mine = new_view(env, PM_AUTH, name="Pam only")
    assert mine.status_code == 201, mine.text
    vid = mine.json()["id"]
    list_on(env, vid, "nya:hot")
    r = take_over(env.http, view=vid)
    assert r.status_code == 200, r.text
    [a] = audits(env.store, "cell_lock_taken_over")
    assert a["detail"]["view"] is None and a["detail"]["viewName"] is None
    assert "Pam only" not in json.dumps(a["detail"])


def test_lock_target_refusals(env):
    other = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH,
                          json={"name": "Cold", "type": "text", "scope": "project"})
    assert other.status_code == 201
    r = acquire(env, column="cold")  # a project column INC 3 does not list
    assert r.status_code == 403 and r.json() == {"error": "column_not_in_view"}
    r = acquire(env, item=VOID["id"])  # stored, never listed (void)
    assert r.status_code == 409 and r.json() == {"error": "not_in_view"}
    assert acquire(env, item="no-such-rfi").status_code == 404
    assert acquire(env, column="nope").status_code == 404
    assert acquire(env, view="nope").status_code == 404
    hot = next(c for c in env.store.list_internal_columns(P) if c["id"] == "hot")
    assert env.http.post(f"{BASE}/internal-columns/hot/archive", headers=PM_AUTH,
                         json={"version": hot["version"]}).status_code == 200
    r = acquire(env)
    assert r.status_code == 409 and r.json() == {"error": "column_archived"}
    assert env.store.list_cell_locks(P, ["hot", "cold"]) == []


def test_lock_bad_session_400(env):
    for bad in ("short", "has space in it 0001", "x" * 65):
        r = acquire(env, session=bad)
        assert r.status_code in (400, 422), (bad, r.text)
    r = acquire(env, session="short")
    assert r.status_code == 400 and r.json() == {"error": "bad_session"}
    r = put_value(env.http, "x", session="bad session")
    assert r.status_code == 400 and r.json() == {"error": "bad_session"}
    assert env.store.list_cell_locks(P, ["hot"]) == []


def test_lock_body_oversize_ids_refused(env):
    for body in ({"itemId": "x" * 65, "columnId": "hot", "session": S1},
                 {"itemId": R1, "columnId": "Bad Id!", "session": S1},
                 {"itemId": "", "columnId": "hot", "session": S1}):
        r = env.http.post(lock_url(), headers=AUTH, json=body)
        assert 400 <= r.status_code < 500, (body, r.status_code)
    r = env.http.post(lock_url(tail="/renew"), headers=AUTH,
                      json={"itemId": R1, "columnId": "hot", "lease": "l" * 65})
    assert 400 <= r.status_code < 500
    assert env.store.list_cell_locks(P, ["hot"]) == []


def test_cell_locks_get(env):
    assert acquire(env).status_code == 200
    r = env.http.get(lock_url(), headers=PM_AUTH)
    assert r.status_code == 200
    [lock] = r.json()["locks"]
    assert lock["name"] == "Ursula" and lock["you"] is False and "lease" not in lock
    mine = env.http.get(lock_url(), headers=AUTH, params={"session": S1}).json()["locks"]
    assert mine[0]["you"] is True
    other_tab = env.http.get(lock_url(), headers=AUTH, params={"session": S2}).json()
    assert other_tab["locks"][0]["otherTab"] is True


def test_cell_locks_get_private_view_404(env):
    mine = new_view(env, AUTH, name="Mine only").json()
    list_on(env, mine["id"], "nya:hot")
    assert env.http.get(lock_url(mine["id"]), headers=AUTH).status_code == 200
    r = env.http.get(lock_url(mine["id"]), headers=PM_AUTH)
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_lock_routes_live_off_503(env):
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    for r in (acquire(env), renew(env.http, "x"), release(env.http, "x"), take_over(env.http),
              env.http.get(lock_url(), headers=AUTH)):
        assert r.status_code == 503 and r.json() == {"error": "live_off"}


# ====================================================================== kind-aware targets

def _sub_column(senv):
    r = create_sub(senv, itemKind="submittal")
    assert r.status_code == 201, r.text
    list_on_sub(senv, "sub-inc-3", "nya:engr")


def test_lock_save_and_event_on_submittal_view(senv, fast):
    _sub_column(senv)
    with TestClient(senv.app) as c:
        with open_stream(c, view="sub-inc-3") as rs, open_stream(c, view="inc-3",
                                                                 session=S4) as rr:
            sub, rfi = Live(rs), Live(rr)
            hello, _ = sub.until("hello")
            assert hello["columns"] == ["engr"]
            assert rfi.until("hello")[0]["columns"] == []
            got = acquire(c, view="sub-inc-3", item=SID, column="engr")
            assert got.status_code == 200, got.text
            lock, _ = sub.until("lock")
            assert lock["itemId"] == SID and lock["name"] == "Ursula"
            w = put_value(c, "AB", view="sub-inc-3", item=SID, column="engr",
                          lease=got.json()["lease"])
            assert w.status_code == 200, w.text
            cells, _ = sub.until("cells")
            assert [(x["itemId"], x["value"]) for x in cells["cells"]] == [(SID, "AB")]
            unlock, _ = sub.until("unlock")
            assert unlock["reason"] == "saved" and unlock["version"] == w.json()["version"]
            assert rfi.quiet() == []  # the RFI view's stream got nothing
    assert senv.store.list_cell_locks(P, ["engr"]) == []


def test_lock_rfi_id_on_submittal_column_refused(senv):
    _sub_column(senv)
    r = acquire(senv, view="sub-inc-3", item=R1, column="engr")
    assert r.status_code == 404
    r = acquire(senv, view="sub-inc-3", item=SID3, column="engr")
    assert r.status_code == 409 and r.json() == {"error": "not_in_view"}
    assert senv.store.list_cell_locks(P, ["engr"]) == []


def test_lock_column_kind_mismatch_refused(senv):
    _sub_column(senv)
    assert senv.http.post(f"{BASE}/internal-columns", headers=PM_AUTH,
                          json={"name": "Hot", "type": "text",
                                "scope": "project"}).status_code == 201
    r = acquire(senv, view="sub-inc-3", item=SID, column="hot")  # an RFI column
    assert r.status_code == 409 and r.json() == {"error": "column_not_in_view"}
    r = acquire(senv, view="inc-3", item=R1, column="engr")  # the reverse
    assert r.status_code == 409 and r.json() == {"error": "column_not_in_view"}
    assert senv.store.list_cell_locks(P, ["engr", "hot"]) == []


def test_check_cell_target_shared(env, monkeypatch):
    calls: list[str] = []
    real = ai._check_cell_target

    def spy(store, ctx, saved, column_id, item_id):
        calls.append(column_id)
        return real(store, ctx, saved, column_id, item_id)

    monkeypatch.setattr(ai, "_check_cell_target", spy)
    assert put_value(env.http, "x").status_code == 200
    assert env.http.get(f"{BASE}/views/inc-3/internal-values?rfiId={R1}",
                        headers=AUTH).status_code == 200
    assert acquire(env).status_code == 200
    assert take_over(env.http).status_code == 200
    assert calls == ["hot", None, "hot", "hot"]


# ====================================================================== caches

def test_lock_routes_never_prewarm(env, monkeypatch):
    kicks: list = []
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm",
                        lambda *a, **kw: kicks.append(a))
    lease = acquire(env).json()["lease"]
    assert renew(env.http, lease).status_code == 200
    taken = take_over(env.http).json()["lease"]
    assert release(env.http, taken, headers=PM_AUTH).status_code == 204
    assert kicks == []
    for tail in ("", "/renew", "/release", "/take-over"):
        assert runtime._NO_PREWARM.match(f"views/x/cell-locks{tail}"), tail


def test_lock_routes_keep_generation(env):
    def marks():
        return env.store.view_generation(P), env.store.internal_stamp(P)

    before = marks()
    lease = acquire(env).json()["lease"]
    assert marks() == before
    assert renew(env.http, lease).status_code == 200 and marks() == before
    taken = take_over(env.http).json()["lease"]
    assert marks() == before
    assert release(env.http, taken, headers=PM_AUTH).status_code == 204
    assert marks() == before


# ====================================================================== lock-aware writes

def test_put_value_423_when_other_holds(env):
    assert acquire(env, session=S3, headers=PM_AUTH).status_code == 200
    r = put_value(env.http, "mine", session=S1)
    assert r.status_code == 423
    assert r.json() == {"error": "locked", "name": "Pam", "ttlMs": 20000, "otherTab": False}
    assert env.store.count_internal_values(P) == {}
    assert audits(env.store, "internal_value_set") == []


def test_put_value_with_lease_releases_and_emits_unlock_saved(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            lease = acquire(c).json()["lease"]
            assert s.until("lock")[0]["name"] == "Ursula"
            w = put_value(c, "done", lease=lease)
            assert w.status_code == 200, w.text
            cells, _ = s.until("cells")
            assert [(x["columnId"], x["itemId"], x["value"], x["updatedBy"])
                    for x in cells["cells"]] == [("hot", R1, "done", "Ursula")]
            unlock, _ = s.until("unlock")
            assert unlock == {"columnId": "hot", "itemId": R1, "lockId": cl.lock_id(lease),
                              "reason": "saved", "version": w.json()["version"]}
            kinds = [ev for ev, _ in s.seen]
            assert kinds.index("cells") < kinds.index("unlock")
    assert env.store.list_cell_locks(P, ["hot"]) == []


def test_put_value_lockless_ok_when_free(env):
    r = put_value(env.http, "old tab")  # no lease, no session (an old frontend)
    assert r.status_code == 200 and r.json()["value"] == "old tab"


def test_put_value_same_session_without_lease_ok(env):
    assert acquire(env).status_code == 200
    r = put_value(env.http, "mine", session=S1)
    assert r.status_code == 200
    assert env.store.list_cell_locks(P, ["hot"]) == []  # the save freed it


def test_live_off_ignores_locks(env):
    assert acquire(env, session=S3, headers=PM_AUTH).status_code == 200
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    r = put_value(env.http, "anyway")
    assert r.status_code == 200 and r.json()["value"] == "anyway"


# ====================================================================== stream: refusals

def _refused(r, status, error):
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == {"error": error}


def test_stream_live_off_503(env):
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    with TestClient(env.app) as c:
        _refused(c.get(stream_url(), headers=AUTH, params={"session": S1}), 503, "live_off")


def test_stream_unauthenticated_401_before_live_off(env):
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    r = env.http.get(stream_url(), params={"session": S1})
    _refused(r, 401, "unauthenticated")


def test_stream_busy_503(env):
    with TestClient(env.app) as c:
        env.app.state.live._max_streams = 0
        _refused(c.get(stream_url(), headers=AUTH, params={"session": S1}), 503, "live_busy")


def test_stream_cap_429(env):
    with TestClient(env.app) as c:
        hub = env.app.state.live
        loop = asyncio.new_event_loop()
        try:
            for i in range(cl.LIVE_MAX_SESSIONS_PER_USER):
                hub.subscribe(live.Subscriber.new(
                    pid=P, view_id="inc-3", kind="rfi", session=f"otherSession{i:08d}",
                    user_key="oid-user|user@nya.com", columns=["hot"], loop=loop))
            _refused(c.get(stream_url(), headers=AUTH, params={"session": S1}), 429,
                     "too_many_streams")
        finally:
            loop.close()


def test_stream_view_not_visible_404(env):
    mine = new_view(env, AUTH, name="Mine only").json()
    with TestClient(env.app) as c:
        _refused(c.get(stream_url(mine["id"]), headers=PM_AUTH, params={"session": S3}), 404,
                 "not_found")
        _refused(c.get(stream_url("nope"), headers=PM_AUTH, params={"session": S3}), 404,
                 "not_found")


def test_stream_bad_session_400(env):
    with TestClient(env.app) as c:
        # an over-long one too: 400 bad_session (the client renews it), never a 422
        for params in ({"session": "short"}, {}, {"session": "x" * 300}):
            _refused(c.get(stream_url(), headers=AUTH, params=params), 400, "bad_session")
        r = c.get(lock_url(), headers=AUTH, params={"session": "x" * 300})
        assert r.status_code == 400 and r.json() == {"error": "bad_session"}


def test_stream_refusals_never_event_stream(env):
    with TestClient(env.app) as c:
        r = c.get(stream_url(), headers=AUTH, params={"session": "short"})
        assert not r.headers["content-type"].startswith("text/event-stream")


# ====================================================================== stream: frames

def test_stream_hello_then_snapshot(env, fast):
    assert acquire(env, session=S3, headers=PM_AUTH).status_code == 200
    with TestClient(env.app) as c:
        with open_stream(c, session=S1, headers=AUTH) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["cache-control"] == "no-cache, no-transform"
            assert r.headers["x-accel-buffering"] == "no"
            ev, hello, _ = Live(r).next()
            assert ev == "hello"
            assert hello["session"] == S1 and hello["liveOff"] is False
            assert hello["now"] == env.clock().isoformat()
            assert hello["columns"] == ["hot"] and hello["coveredFrom"] is None
            assert hello["columnsStamp"] == env.store.internal_columns_stamp(P, "rfi")
            [lock] = hello["locks"]
            assert lock["name"] == "Pam" and lock["you"] is False and "lease" not in lock


def test_stream_frames_arrive_before_end(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            assert s.next()[0] == "hello"  # the body is still open: nothing buffers it
            assert s.next(pings=True)[0] == "ping"


def test_stream_not_gzipped(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c, extra={"Accept-Encoding": "gzip"}) as r:
            assert "content-encoding" not in r.headers
            assert r.headers["content-type"].startswith("text/event-stream")
            assert Live(r).next()[0] == "hello"


def test_hello_coverage_fields(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            hello, _ = Live(r).until("hello")
        assert set(hello) >= {"columns", "columnsStamp", "coveredFrom"}
        assert hello["coveredFrom"] is None
        since = hello["now"]
        with open_stream(c, since=since) as r:
            assert Live(r).until("hello")[0]["coveredFrom"] == since
        old = (env.clock() - timedelta(minutes=16)).isoformat()
        with open_stream(c, since=old) as r:
            s = Live(r)
            assert s.until("hello")[0]["coveredFrom"] is None


def test_stream_catchup_since(env, fast):
    env.clock.advance(seconds=120)  # the column's creation is outside the lookback
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            since = Live(r).until("hello")[0]["now"]
        env.clock.advance(seconds=5)
        assert put_value(c, "while away").status_code == 200
        with open_stream(c, since=since) as r:
            s = Live(r)
            hello, _ = s.until("hello")
            assert hello["coveredFrom"] == since
            ev, cells, _ = s.next()
            assert ev == "cells" and cells["until"] == env.clock().isoformat()
            assert [(x["itemId"], x["value"]) for x in cells["cells"]] == [(R1, "while away")]
            assert s.quiet() == []  # no column change in the gap: no columns frame


def test_stream_too_old_resync(env, fast):
    old = (env.clock() - timedelta(minutes=16)).isoformat()
    with TestClient(env.app) as c:
        with open_stream(c, since=old) as r:
            s = Live(r)
            assert s.next()[0] == "hello"
            ev, data, _ = s.next()
            assert (ev, data) == ("resync", {"reason": "too_old"})
        with open_stream(c, since="not a time") as r:
            s = Live(r)
            s.until("hello")
            assert s.next()[:2] == ("resync", {"reason": "too_old"})


def test_stream_filters_unlisted_columns(env, fast):
    cold = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH,
                         json={"name": "Cold", "type": "text", "scope": "project"})
    assert cold.status_code == 201
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            assert s.until("hello")[0]["columns"] == ["hot"]
            env.store.set_internal_value(P, column_id="cold", rfi_id=R1, value="secret",
                                         expected_version=None, by=BY, by_name="Ada",
                                         audit={})
            assert put_value(c, "seen").status_code == 200
            cells, _ = s.until("cells")
            assert [x["columnId"] for x in cells["cells"]] == ["hot"]
            assert "secret" not in json.dumps(s.seen)


# ====================================================================== stream: endings

def test_stream_bye_on_access_loss(env, fast, monkeypatch):
    monkeypatch.setattr(app_live, "STREAM_ACCESS_RECHECK_SECONDS", 0.1)
    with TestClient(env.app) as c:
        with open_stream(c, session=S1, headers=AUTH) as r:
            s = Live(r)
            s.until("hello")
            assert env.store.remove_member(P, USER.upn, BY)
            data, retry = s.until("bye")
            assert data == {"reason": "access"} and retry == cl.BYE_RETRY_MS


def test_stream_bye_max_age(env, fast, monkeypatch):
    monkeypatch.setattr(app_live, "STREAM_MAX_SECONDS", 0.3)
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            data, retry = s.until("bye")
            assert data == {"reason": "max_age"} and retry == 2000
            with pytest.raises(AssertionError, match="stream ended"):
                s.next()
    for _ in range(50):
        assert cl.STREAM_MAX_SECONDS_MIN <= cl.stream_max_seconds() <= cl.STREAM_MAX_SECONDS_MAX


def test_stream_ends_at_token_expiry(env, fast):
    class Expiring(FakeValidator):
        def validate(self, raw):
            return dataclasses.replace(super().validate(raw), exp=time.time() + 1)

    env.app.state.validator = Expiring()
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            started = time.monotonic()
            data, _ = s.until("bye", timeout=5)
            assert data == {"reason": "max_age"} and time.monotonic() - started < 2


def _team_view(env, c):
    """Ursula's shared view listing nya:hot."""
    v = c.post(f"{BASE}/views", headers=AUTH, json={
        "name": "Team view", "visibility": "shared", "filter": EMPTY, "query": "",
        "columns": ["title"]})
    assert v.status_code == 201, v.text
    list_on(env, v.json()["id"], "nya:hot")
    return env.store.get_view_def(P, v.json()["id"])


def test_stream_bye_when_view_made_private(env, fast):
    with TestClient(env.app) as c:
        view = _team_view(env, c)
        with open_stream(c, view=view["id"]) as r:  # Pam watches Ursula's shared view
            s = Live(r)
            assert s.until("hello")[0]["columns"] == ["hot"]
            p = c.put(f"{BASE}/views/{view['id']}", headers=AUTH,
                      json={"version": view["version"], "visibility": "private"})
            assert p.status_code == 200, p.text
            data, _ = s.until("bye", timeout=3)  # at once, not after the 60 s recheck
            assert data == {"reason": "view_gone"}


def test_stream_bye_when_view_deleted(env, fast):
    with TestClient(env.app) as c:
        view = _team_view(env, c)
        with open_stream(c, view=view["id"]) as r:
            s = Live(r)
            s.until("hello")
            d = c.delete(f"{BASE}/views/{view['id']}?version={view['version']}", headers=AUTH)
            assert d.status_code == 204, d.text
            assert s.until("bye", timeout=3)[0] == {"reason": "view_gone"}


def test_stream_unsubscribe_deterministic(env, fast):
    with TestClient(env.app) as c:
        hub = env.app.state.live
        for _ in range(20):
            with open_stream(c, session=S1, headers=AUTH) as r:
                Live(r).until("hello")
            assert hub.stats().subscribers == 0
        for i in range(8):
            with open_stream(c, session=f"abortedSession{i:06d}", headers=AUTH) as r:
                Live(r).until("hello")
        assert hub.stats().subscribers == 0
        with open_stream(c, session="theNinthSession00001", headers=AUTH) as r:
            assert r.status_code == 200
            Live(r).until("hello")


def test_stream_same_session_view_replaces(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as first:
            a = Live(first)
            a.until("hello")
            with open_stream(c) as second:
                assert second.status_code == 200
                # Keep the reader: httpx2 closes a stream whose half-read line
                # iterator is garbage collected.
                b = Live(second)
                b.until("hello")
                data, retry = a.until("bye")
                assert data == {"reason": "replaced"} and retry == 2000
                assert env.app.state.live.stats().subscribers == 1


# ====================================================================== stream: columns

def _view_columns(env, view_id):
    v = env.store.get_view_def(P, view_id)
    return v, list(v["columns"])


def test_stream_filter_shrinks_when_column_removed_from_view(env, fast):
    cold = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH,
                         json={"name": "Cold", "type": "text", "scope": "project"})
    assert cold.status_code == 201
    list_on(env, "inc-3", "nya:cold")
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            assert s.until("hello")[0]["columns"] == ["cold", "hot"]
            v, cols = _view_columns(env, "inc-3")
            p = c.put(f"{BASE}/views/inc-3", headers=PM_AUTH, json={
                "version": v["version"], "columns": [x for x in cols
                                                     if x.get("key") != "nya:hot"]})
            assert p.status_code == 200, p.text
            data, _ = s.until("columns")
            assert data["columns"] == ["cold"]
            env.store.set_internal_value(P, column_id="hot", rfi_id=R1, value="hidden now",
                                         expected_version=None, by=BY, by_name="Ada",
                                         audit={})
            assert put_value(c, "visible", column="cold").status_code == 200
            cells, _ = s.until("cells")
            assert [x["columnId"] for x in cells["cells"]] == ["cold"]
            assert "hidden now" not in json.dumps(s.seen)


def test_columns_event_refreshes_filter(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            v = env.store.get_view_def(P, "inc-3")
            made = c.post(f"{BASE}/internal-columns", headers=PM_AUTH, json={
                "name": "Cold", "type": "text", "scope": "project",
                "addTo": {"viewId": "inc-3", "version": v["version"]}})
            assert made.status_code == 201, made.text
            data, _ = s.until("columns")
            assert "cold" in data["columns"]
            assert put_value(c, "new col", column="cold").status_code == 200
            cells, _ = s.until("cells")
            assert [(x["columnId"], x["value"]) for x in cells["cells"]] == [("cold",
                                                                              "new col")]


def test_view_put_listing_project_column_starts_delivery(env, fast):
    cold = env.http.post(f"{BASE}/internal-columns", headers=PM_AUTH,
                         json={"name": "Cold", "type": "text", "scope": "project"})
    assert cold.status_code == 201
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            assert s.until("hello")[0]["columns"] == ["hot"]
            v, cols = _view_columns(env, "inc-3")
            p = c.put(f"{BASE}/views/inc-3", headers=PM_AUTH, json={
                "version": v["version"], "columns": [*cols, {"key": "nya:cold",
                                                             "enabled": True}]})
            assert p.status_code == 200, p.text
            data, _ = s.until("columns", timeout=3)
            assert sorted(data["columns"]) == ["cold", "hot"]
            assert put_value(c, "flows", column="cold").status_code == 200
            cells, _ = s.until("cells")
            assert [x["columnId"] for x in cells["cells"]] == ["cold"]


def test_view_rename_sends_no_columns_frame(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            s.until("hello")
            v = env.store.get_view_def(P, "inc-3")
            p = c.put(f"{BASE}/views/inc-3", headers=PM_AUTH,
                      json={"version": v["version"], "name": "INC 3 renamed"})
            assert p.status_code == 200, p.text
            assert put_value(c, "after rename").status_code == 200
            cells, _ = s.until("cells")
            assert [x["value"] for x in cells["cells"]] == ["after rename"]
            assert "columns" not in [ev for ev, _ in s.seen]


def test_catchup_sends_columns_after_gap(env, fast):
    env.clock.advance(seconds=120)
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            hello, _ = Live(r).until("hello")
        env.clock.advance(seconds=5)
        hot = next(x for x in env.store.list_internal_columns(P) if x["id"] == "hot")
        p = c.patch(f"{BASE}/internal-columns/hot", headers=PM_AUTH,
                    json={"version": hot["version"], "name": "Hotter"})
        assert p.status_code == 200, p.text
        with open_stream(c, since=hello["now"]) as r:
            s = Live(r)
            again, _ = s.until("hello")
            assert again["columnsStamp"] != hello["columnsStamp"]
            assert s.next()[0] == "cells"
            ev, data, _ = s.next()
            assert ev == "columns" and data["columns"] == ["hot"]
            assert data["columnsStamp"] == again["columnsStamp"]


def test_access_recheck_recomputes_columns(env, fast, monkeypatch):
    monkeypatch.setattr(app_live, "STREAM_ACCESS_RECHECK_SECONDS", 0.2)
    with TestClient(env.app) as c:
        with open_stream(c) as r:
            s = Live(r)
            assert s.until("hello")[0]["columns"] == ["hot"]
            env.app.state.live_listener.stop()  # no live event: only the recheck sees it
            v, cols = _view_columns(env, "inc-3")
            env.store.update_view(P, "inc-3", {"columns": [x for x in cols
                                                           if x.get("key") != "nya:hot"]},
                                  v["version"], BY)
            data, _ = s.until("columns", timeout=3)
            assert data["columns"] == []


# ====================================================================== rows answer

def test_rows_answer_has_internalReadAt_and_columnsStamp(env):
    body = rows(env, fields="title,nya:hot")
    assert body["internalReadAt"] == env.clock().isoformat()
    assert body["internalColumnsStamp"] == env.store.internal_columns_stamp(P, "rfi")
    assert "internalReadAt" not in rows(env, fields="title")


# ====================================================================== logs

def test_session_redacted_in_request_log(env, caplog):
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1", "GET",
                                f"{stream_url()}?session={S1}&since=x", "1.1", 200), None)
    assert RedactOAuthQuery().filter(record)
    assert S1 not in record.getMessage() and "session=***" in record.getMessage()
    with caplog.at_level(logging.INFO, logger="backend.request"):
        assert env.http.get(lock_url(), headers=AUTH, params={"session": S1}).status_code \
            == 200
    assert caplog.records and all(S1 not in str(getattr(r, "data", "")) + r.getMessage()
                                  for r in caplog.records)


def test_renew_route_not_logged_when_fast(env, caplog):
    lease = acquire(env).json()["lease"]
    route = "/api/projects/{pid}/views/{view}/cell-locks/renew"

    def renew_lines():
        return [r for r in caplog.records if r.name == "backend.request"
                and getattr(r, "data", {}).get("route") == route]

    with caplog.at_level(logging.INFO, logger="backend.request"):
        assert renew(env.http, lease).status_code == 200
        assert renew_lines() == []
        env.clock.advance(seconds=30)
        assert renew(env.http, lease).status_code == 410  # failing: logged
        assert [r.data["status"] for r in renew_lines()] == [410]


# ====================================================================== lifespan

def _fake_pools(monkeypatch, clock, events=None):
    pools: list = []

    class Pool(FakePool):
        def close(self, *a, **kw):
            super().close()
            if events is not None:
                events.append("pool.close")

    def make_pool(settings, **kw):
        p = Pool()
        pools.append((p, kw))
        return p

    monkeypatch.setattr(app_mod.db, "make_pool", make_pool)
    monkeypatch.setattr(app_mod.db, "migrate", lambda p: None)
    monkeypatch.setattr(app_mod, "PostgresStore", lambda p, **kw: InMemoryStore(now=clock))
    return pools


def test_live_off_builds_no_listener_or_pool(monkeypatch, clock):
    pools = _fake_pools(monkeypatch, clock)
    built: list = []
    monkeypatch.setattr(app_mod.live, "PgListener", lambda *a, **kw: built.append(a))
    app = create_app(settings=dataclasses.replace(SETTINGS, live_updates=False),
                     validator=FakeValidator(), sync_every=0)
    with TestClient(app) as c:
        assert len(pools) == 3 and "live" not in app.state.pools
        assert built == [] and app.state.live_listener is None
        assert app.state.live.enabled is False
        r = c.get(stream_url(), headers=AUTH, params={"session": S1})
        assert r.status_code == 503 and r.json() == {"error": "live_off"}


def test_lifespan_stops_live_before_pools(monkeypatch, clock):
    events: list[str] = []
    _fake_pools(monkeypatch, clock, events)

    class Listener(_NoListener):
        def stop(self, timeout=None):
            events.append("listener.stop")

    monkeypatch.setattr(app_mod.live, "PgListener", Listener)
    real_begin, real_close = live.LiveHub.begin_shutdown, live.LiveHub.close

    def begin(self):
        events.append("hub.begin_shutdown")
        real_begin(self)

    def close(self, *a, **kw):
        events.append("hub.close")
        real_close(self, *a, **kw)

    monkeypatch.setattr(live.LiveHub, "begin_shutdown", begin)
    monkeypatch.setattr(live.LiveHub, "close", close)
    app = create_app(settings=SETTINGS, validator=FakeValidator(), sync_every=0)
    with TestClient(app):
        assert app.state.live.enabled
        assert live._shutdown_hook is not None
    assert events[:3] == ["hub.begin_shutdown", "listener.stop", "hub.close"]
    assert events[3:] == ["pool.close"] * 4
    assert live._shutdown_hook is None


def test_injected_store_lifespan_uses_memory_listener(env):
    with TestClient(env.app):
        assert isinstance(env.app.state.live_listener, live.MemoryListener)
        assert env.app.state.live.enabled and env.app.state.live.store is env.store
    assert env.app.state.live.stats().shutting_down


def test_user_exp_field_default():
    assert User("o", "u", "n").exp is None


def test_lock_item_id_max_96(env):
    key = "s" * 88 + "~12"
    assert acquire(env, item=key).status_code != 422
    assert acquire(env, item="s" * 97).status_code == 422
    assert renew(env.http, "lease-x", item="s" * 97).status_code == 422



def test_cell_lock_per_revision_row(clock):
    """Two revision rows of one submittal are two cells: each can be locked at once."""
    from backend.submittal_revisions import row_key
    from tests.test_app_submittals import SID as SUB_ID, _two_revisions
    e = _two_revisions(clock)
    _sub_column(e)
    a = acquire(e, view="sub-inc-3", item=row_key(SUB_ID, 1), column="engr", session=S1)
    b = acquire(e, view="sub-inc-3", item=row_key(SUB_ID, 2), column="engr", session=S3,
                headers=PM_AUTH)
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    c = acquire(e, view="sub-inc-3", item=row_key(SUB_ID, 1), column="engr", session=S4,
                headers=PM_AUTH)
    assert c.status_code == 423, c.text


# ====================================================================== presence

def presence_url(view="inc-3"):
    return f"{BASE}/views/{view}/presence"


def post_presence(http, *, session=S1, headers=AUTH, view="inc-3", **body):
    body.setdefault("item", R1)
    body.setdefault("label", "05887")
    body.setdefault("column", "nya:hot")
    body.setdefault("where", "table")
    return http.post(presence_url(view), headers=headers, json={"session": session, **body})


def test_presence_reaches_other_streams_never_the_sender(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c, session=S3, headers=PM_AUTH) as r:
            s = Live(r)
            s.until("hello")
            assert post_presence(c, session=S3, headers=PM_AUTH).status_code == 204  # own
            r2 = post_presence(c, session=S1, item=R1, column="title", label="05887")
            assert r2.status_code == 204 and r2.content == b""
            data, _ = s.until("presence")
            assert data["entries"] == [{
                "key": cl.session_hash(S1),
                "person": cl.person_key(cl.holder_hash("oid-user|user@nya.com")),
                "name": "Ursula", "item": R1, "label": "05887", "column": "title",
                "where": "table", "otherTab": False}]
            assert S1 not in json.dumps(s.seen)
            assert post_presence(c, session=S1, leave=True, where=None, item=None,
                                 label=None, column=None).status_code == 204
            data, _ = s.until("presence")
            assert data["entries"] == [{"key": cl.session_hash(S1), "leave": True}]


def test_presence_snapshot_for_a_new_stream(env, fast):
    with TestClient(env.app) as c:
        assert post_presence(c, session=S1, where="panel", column=None).status_code == 204
        with open_stream(c, session=S3, headers=PM_AUTH) as r:
            s = Live(r)
            assert s.next()[0] == "hello"
            ev, data, _ = s.next()
            assert ev == "presence" and data["snapshot"] is True
            [entry] = data["entries"]
            assert (entry["where"], entry["item"], entry["column"]) == ("panel", R1, None)


def test_presence_only_stream_in_a_view_without_nya_columns(env, fast):
    with TestClient(env.app) as c:
        with open_stream(c, view="inc-2", session=S3, headers=PM_AUTH) as r:
            s = Live(r)
            hello, _ = s.until("hello")
            assert hello["columns"] == [] and hello["locks"] == []
            assert hello["coveredFrom"] is None
            assert post_presence(c, view="inc-2", session=S1, column="title").status_code == 204
            data, _ = s.until("presence")
            assert [e["column"] for e in data["entries"]] == ["title"]
            assert post_presence(c, view="inc-3", session=S1).status_code == 204
            assert s.quiet() == []  # another view's presence never reaches this one


def test_presence_refusals(env):
    mine = new_view(env, AUTH, name="Mine only").json()
    with TestClient(env.app) as c:
        _refused(post_presence(c, session="short"), 400, "bad_session")
        _refused(post_presence(c, view=mine["id"], session=S3, headers=PM_AUTH), 404,
                 "not_found")
        _refused(post_presence(c, view="nope"), 404, "not_found")
        _refused(post_presence(c, headers=OUTSIDER_AUTH, session=S4), 403, "forbidden")
        assert post_presence(c, headers={}).status_code == 401
        for bad in ({"item": "has space"}, {"item": "x" * 97}, {"column": "a/b"},
                    {"where": "sidebar"}, {"where": None}, {"session": "x" * 65}):
            r = post_presence(c, **bad)
            assert 400 <= r.status_code < 500, (bad, r.status_code)
        assert env.app.state.live.stats().presence_in_1h == 0
        # a label is display only: one the server would not show is left out, never refused
        for i, label in enumerate(("x" * 41, "two\nlines", "", "a\u00a0b")):
            assert post_presence(c, session=f"label-session-{i:06d}",
                                 label=label).status_code == 204
    env.app.state.settings = dataclasses.replace(SETTINGS, live_updates=False)
    _refused(post_presence(env.http), 503, "live_off")


def test_presence_rate_limited_per_session_still_204(env, monkeypatch):
    with TestClient(env.app) as c:
        hub = env.app.state.live
        monkeypatch.setattr(hub, "_mono", lambda: 5000.0)  # no refill during the burst
        codes = [post_presence(c).status_code for _ in range(cl.PRESENCE_RATE_PER_SECOND + 3)]
        assert codes == [204] * (cl.PRESENCE_RATE_PER_SECOND + 3)
        stats = hub.stats()
        assert stats.presence_in_1h == cl.PRESENCE_RATE_PER_SECOND
        assert stats.presence_dropped_1h == 3
        assert post_presence(c, session=S2).status_code == 204  # its own bucket
        assert hub.stats().presence_in_1h == cl.PRESENCE_RATE_PER_SECOND + 1


def test_presence_view_read_cached_and_skipped_over_the_limit(env, monkeypatch):
    """The buckets run before the view read and a passed check is remembered a while: a burst
    of positions costs one view read; a leave needs none and no token."""
    with TestClient(env.app) as c:
        hub = env.app.state.live
        monkeypatch.setattr(hub, "_mono", lambda: 5000.0)  # no refill during the burst
        reads: list = []
        real = ai._visible_view
        monkeypatch.setattr(ai, "_visible_view",
                            lambda *a, **k: (reads.append(1), real(*a, **k))[1])
        for _ in range(cl.PRESENCE_RATE_PER_SECOND + 3):
            assert post_presence(c).status_code == 204
        assert len(reads) == 1
        assert hub.stats().presence_entries == 1
        # over the limit, the leave still goes out (else the person lingers)
        assert post_presence(c, leave=True, where=None, item=None, column=None,
                             label=None).status_code == 204
        assert hub.stats().presence_entries == 0
        assert len(reads) == 1
        # a leave of a session with no entry publishes nothing
        before = hub.stats().presence_in_1h
        assert post_presence(c, session=S2, leave=True, where=None).status_code == 204
        assert hub.stats().presence_in_1h == before


def test_presence_never_prewarms_or_moves_generation(env, monkeypatch):
    kicks: list = []
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm",
                        lambda *a, **kw: kicks.append(a))
    before = env.store.view_generation(P), env.store.internal_stamp(P)
    with TestClient(env.app) as c:
        assert post_presence(c).status_code == 204
        assert post_presence(c, leave=True).status_code == 204
    assert kicks == []
    assert (env.store.view_generation(P), env.store.internal_stamp(P)) == before
    assert runtime._NO_PREWARM.match("views/x/presence")


def test_pg_publisher_notifies_on_a_request_connection():
    executed: list = []

    class Conn:
        def execute(self, sql, params):
            executed.append((sql, params))

    class Pool:
        def connection(self, timeout=None):
            executed.append(("timeout", timeout))
            from contextlib import nullcontext
            return nullcontext(Conn())

    app_mod._pg_publisher(Pool())("payload")
    assert executed == [("timeout", app_mod.REQUEST_CHECKOUT_TIMEOUT),
                        ("SELECT pg_notify(%s, %s)", (cl.CHANNEL, "payload"))]


def test_postgres_hub_publishes_through_the_request_pool(monkeypatch, clock):
    pools = _fake_pools(monkeypatch, clock)
    monkeypatch.setattr(app_mod.live, "PgListener", _NoListener)
    sent: list = []
    monkeypatch.setattr(app_mod, "_pg_publisher",
                        lambda pool, timeout=app_mod.REQUEST_CHECKOUT_TIMEOUT:
                        (lambda text: sent.append((pool, timeout, text))))
    app = create_app(settings=SETTINGS, validator=FakeValidator(), sync_every=0)
    with TestClient(app):
        hub = app.state.live
        hub.publish("x")
        hub._publish_leave("leave")  # a closed stream's leave: short checkout, same pool
        request = app.state.pools["request"]
        assert sent == [(request, app_mod.REQUEST_CHECKOUT_TIMEOUT, "x"),
                        (request, cl.PRESENCE_LEAVE_PUBLISH_TIMEOUT, "leave")]
    assert len(pools) == 4


def test_presence_route_not_logged_when_ok(env, caplog):
    route = "/api/projects/{pid}/views/{view}/presence"

    def lines():
        return [r for r in caplog.records if r.name == "backend.request"
                and getattr(r, "data", {}).get("route") == route]

    with TestClient(env.app) as c, caplog.at_level(logging.INFO, logger="backend.request"):
        assert post_presence(c).status_code == 204
        assert lines() == []
        assert post_presence(c, session="short").status_code == 400  # failing: logged
        assert [r.data["status"] for r in lines()] == [400]
