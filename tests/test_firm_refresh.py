"""The firm list's Entra refresh (backend/firm_refresh.py): refresher, `due` and the daily loop,
against the in-memory store (the lease / fence semantics are the contract tests' part) and a
stub Graph directory. Fixture people are invented."""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from backend import firm_refresh as frf
from backend.entra_directory import GraphError, ListResult
from backend.entra_people import EntraUser
from backend.firm_refresh import FirmDirectoryRefresher, FirmRefreshLoop, due
from tests.fakes import InMemoryStore

PT = ZoneInfo("America/Los_Angeles")
SETTINGS = SimpleNamespace(firm_directory_source="graph", firm_directory_refresh_hour=5,
                           firm_email_domains=frozenset({"example-test.com"}))


def _oid(n: int) -> str:
    return f"0a1b2c3d-0000-4000-8000-{n:012d}"


def _user(n: int, *, enabled=True) -> EntraUser:
    return EntraUser(oid=_oid(n), upn=f"zq{n}@example-test.com", mail=f"zq{n}@example-test.com",
                     display_name=f"Zelda Quill{n}", given_name="Zelda", surname=f"Quill{n}",
                     job_title="Engineer", department="Structures", account_enabled=enabled,
                     user_type="Member", created_at=None)


class StubDirectory:
    """`list_users` returns `pages` (lists of users) one by one through `on_page`, or raises."""

    def __init__(self, *pages, fail_on: int | None = None, error: Exception | None = None):
        self.pages = [list(p) for p in pages] or [[]]
        self.fail_on = fail_on
        self.error = error or GraphError("graph_failed", 500)
        self.calls: list[dict] = []

    def list_users(self, *, priority="low", max_pages=100, deadline_s=240, on_page=None,
                   on_wait=None):
        self.calls.append({"priority": priority, "deadline_s": deadline_s})
        users = []
        for i, p in enumerate(self.pages, start=1):
            if self.fail_on == i:
                raise self.error
            users.extend(p)
            if on_page:
                on_page(i)
        return ListResult(users=users, skipped={"guest": 1}, pages=len(self.pages),
                          complete=True)


@pytest.fixture(params=["memory_store", "pg_store"])
def store(request):
    """The in-memory store and (PG_TEST_DB set, no -n) the Postgres store: the refresher's
    lease, fence and apply against both."""
    return request.getfixturevalue(request.param)


def make(clock, directory=None, *, settings=SETTINGS, holder="host:1:abcd", store=None):
    store = store if store is not None else InMemoryStore(now=clock)
    directory = directory or StubDirectory([_user(1), _user(2)])
    r = FirmDirectoryRefresher(store, lambda: directory, settings, now=clock, holder=holder)
    return SimpleNamespace(store=store, directory=directory, r=r)


def _imported(store):
    return sorted(p["upn"] for p in store.list_firm_people() if p["source"] == "entra")


def test_run_applies_plan_and_finishes_ok(clock, store):
    env = make(clock, store=store)
    out = env.r.run(trigger="admin", by="admin@example-test.com")
    assert out["status"] == "ok" and out["error"] is None
    assert out["counts"]["adds"] == 2 and out["counts"]["written"]["adds"] == 2
    assert out["counts"]["skipped"] == {"guest": 1} and out["counts"]["pages"] == 1
    assert _imported(env.store) == ["zq1@example-test.com", "zq2@example-test.com"]
    assert env.directory.calls[0]["priority"] == "high"
    state = env.store.firm_refresh_state()
    assert state["running"] is False and state["lastStatus"] == "ok"
    assert state["lastSuccessAt"] is not None and state["lastTrigger"] == "admin"
    assert state["lastCounts"]["written"]["adds"] == 2
    # a second run writes nothing (idempotent) and is a background (low priority) read
    again = env.r.run(trigger="schedule", by="system")
    assert again["status"] == "ok" and again["counts"]["written"]["adds"] == 0
    assert env.directory.calls[1]["priority"] == "low"


def test_run_result_has_numbers_and_codes_only(clock, caplog):
    caplog.set_level(logging.DEBUG)
    env = make(clock)
    out = env.r.run(trigger="admin", by="admin@example-test.com")
    text = repr(out) + caplog.text
    for n in (1, 2):
        u = _user(n)
        for value in (u.oid, u.upn, u.display_name, u.surname):
            assert value not in text
    assert "firm_refresh status=ok trigger=admin pages=1 adds=2" in caplog.text


def test_run_skipped_while_lease_held(clock, store):
    env = make(clock, store=store)
    assert env.store.claim_firm_refresh("other:2:ffff", trigger="admin")
    assert env.r.run(trigger="admin", by="a@example-test.com") == {"status": "skipped",
                                                                    "reason": "running"}
    assert env.directory.calls == [] and _imported(env.store) == []
    assert env.store.firm_refresh_state()["running"] is True  # the other holder's lease stays


def test_run_skipped_when_graph_off_except_cli(clock):
    env = make(clock, settings=replace_source("off"))
    assert env.r.run(trigger="admin", by="a@example-test.com") == {"status": "skipped",
                                                                    "reason": "graph_off"}
    assert env.r.run(trigger="schedule", by="system")["reason"] == "graph_off"
    assert env.directory.calls == []
    assert env.r.run(trigger="cli", by="a@example-test.com")["status"] == "ok"


def replace_source(source):
    return SimpleNamespace(**{**vars(SETTINGS), "firm_directory_source": source})


def test_lease_released_on_exception(clock, monkeypatch, store):
    env = make(clock, store=store)

    def boom():
        raise RuntimeError("database went away")

    monkeypatch.setattr(env.store, "firm_refresh_rows", boom)
    out = env.r.run(trigger="admin", by="a@example-test.com")
    assert out == {"status": "error", "counts": {"pages": 1}, "warnings": [],
                   "error": "refresh_failed"}
    state = env.store.firm_refresh_state()
    assert state["running"] is False and state["lastStatus"] == "error"
    assert state["lastError"] == "refresh_failed" and state["lastSuccessAt"] is None
    assert env.store.claim_firm_refresh("next:1:0000", trigger="admin")  # free again


def test_lease_released_when_directory_cannot_be_built(clock):
    store = InMemoryStore(now=clock)

    def factory():
        raise RuntimeError("no azure")

    r = FirmDirectoryRefresher(store, factory, SETTINGS, now=clock, holder="h:1:1")
    assert r.run(trigger="admin", by="a@x.com")["error"] == "refresh_failed"
    assert store.firm_refresh_state()["running"] is False


@pytest.mark.parametrize("code", ["graph_forbidden", "graph_no_credential", "graph_throttled",
                                  "graph_timeout", "graph_bad_next_link"])
def test_graph_error_recorded_as_code(clock, code, store):
    env = make(clock, StubDirectory([_user(1)], fail_on=1, error=GraphError(code, 403)),
               store=store)
    out = env.r.run(trigger="admin", by="a@example-test.com")
    assert out["status"] == "error" and out["error"] == code
    state = env.store.firm_refresh_state()
    assert (state["running"], state["lastStatus"], state["lastError"]) == (False, "error", code)
    assert _imported(env.store) == []


def test_partial_read_applies_nothing(clock, store):
    """A failure on page 2 after page 1 was read: nothing from page 1 is written."""
    env = make(clock, StubDirectory([_user(1)], [_user(2)], fail_on=2), store=store)
    out = env.r.run(trigger="schedule", by="system")
    assert out["status"] == "error" and out["error"] == "graph_failed"
    assert _imported(env.store) == [] and env.store.list_firm_people() == []


def test_lease_renewed_per_page(clock, monkeypatch):
    env = make(clock, StubDirectory([_user(1)], [_user(2)], [_user(3)]))
    renewals = []
    real = env.store.renew_firm_refresh

    def renew(holder, lease_seconds=120):
        renewals.append((holder, lease_seconds))
        return real(holder, lease_seconds)

    monkeypatch.setattr(env.store, "renew_firm_refresh", renew)
    assert env.r.run(trigger="admin", by="a@x.com")["status"] == "ok"
    assert renewals == [("host:1:abcd", 120)] * 4  # 3 pages + just before the apply


def test_throttled_page_renews_the_lease_through_retry_after_waits(clock):
    """Two 429s with Retry-After 60 then the page: 120 s of waits on one page (inside the 240 s
    deadline) outlast a 120 s lease renewed only per page; the waits renew it, so the read is
    applied (not `lease_lost`)."""
    from backend.entra_directory import GraphDirectory
    from tests.test_entra_directory import FakeCredential, Resp, StubSession, _graph_user, page

    mono = SimpleNamespace(t=1_000.0)
    wall = SimpleNamespace(t=1_000.0)

    def sleep(s):
        mono.t += s
        wall.t += s
        clock.advance(seconds=s)

    session = StubSession(Resp(429, headers={"Retry-After": "60"}),
                          Resp(429, headers={"Retry-After": "60"}), page([_graph_user(1)]))
    graph = GraphDirectory(FakeCredential(lambda: wall.t), session=session, sleep=sleep,
                           clock=lambda: mono.t, wall=lambda: wall.t)
    store = InMemoryStore(now=clock)
    r = FirmDirectoryRefresher(store, lambda: graph, SETTINGS, now=clock, holder="host:1:abcd")
    out = r.run(trigger="admin", by="a@example-test.com")
    assert out["status"] == "ok" and out["error"] is None, out
    assert out["counts"]["written"]["adds"] == 1
    assert store.firm_refresh_state()["lastStatus"] == "ok"


def test_unexpected_failure_logs_type_and_sqlstate_only(clock, caplog, monkeypatch):
    """A database error during the apply can carry a UPN / object id in its text and DETAIL:
    the log names the type and SQLSTATE only."""
    caplog.set_level(logging.DEBUG)
    env = make(clock)

    class UniqueViolation(Exception):
        sqlstate = "23505"

    def boom(plan, **kw):
        raise UniqueViolation(f"duplicate key: Key (entra_oid)=({_oid(1)}) zq1@example-test.com")

    monkeypatch.setattr(env.store, "apply_firm_refresh", boom)
    out = env.r.run(trigger="admin", by="a@example-test.com")
    assert out["error"] == "refresh_failed"
    assert "UniqueViolation sqlstate=23505" in caplog.text
    assert _oid(1) not in caplog.text and "zq1@" not in caplog.text
    assert "Traceback" not in caplog.text


def test_lease_lost_mid_read_applies_nothing_and_warns(clock):
    env = make(clock, StubDirectory([_user(1)], [_user(2)]))
    real = env.store.renew_firm_refresh
    calls = []

    def renew(holder, lease_seconds=120):
        calls.append(1)
        if len(calls) == 2:
            clock.advance(seconds=600)  # the lease ran out; someone else took it
            assert env.store.claim_firm_refresh("other:9:9999", trigger="admin")
        return real(holder, lease_seconds)

    env.store.renew_firm_refresh = renew
    out = env.r.run(trigger="admin", by="a@x.com")
    assert out["status"] == "warning" and out["error"] == "lease_lost"
    assert _imported(env.store) == []
    state = env.store.firm_refresh_state()
    assert state["lastStatus"] == "warning" and state["lastError"] == "lease_lost"
    assert state["running"] is True  # the other holder's lease is untouched


def test_apply_refused_after_lease_lost(clock, monkeypatch):
    env = make(clock)
    monkeypatch.setattr(env.store, "apply_firm_refresh",
                        lambda plan, **kw: {"status": "lease_lost"})
    out = env.r.run(trigger="admin", by="a@x.com")
    assert out["error"] == "lease_lost" and env.store.firm_refresh_state()["lastError"] == \
        "lease_lost"


def test_missing_guard_run_ends_warning(clock, store):
    env = make(clock, StubDirectory([_user(n) for n in range(1, 13)]), store=store)
    assert env.r.run(trigger="admin", by="a@x.com")["status"] == "ok"
    env.directory.pages = [[_user(1)]]  # the tenant suddenly lists one of twelve
    out = env.r.run(trigger="admin", by="a@x.com")
    assert out["status"] == "warning" and out["warnings"]
    assert out["counts"]["written"]["missing"] == 0


# --- CSV

HEADER = "Object ID,User principal name,Display name,Given name,Surname,Account enabled\n"


def _csv(*users: EntraUser) -> bytes:
    lines = [HEADER] + [f"{u.oid},{u.upn},{u.display_name},{u.given_name},{u.surname},"
                        f"{'Yes' if u.account_enabled else 'No'}\n" for u in users]
    return "".join(lines).encode("utf-8")


def test_csv_preview_writes_nothing(clock):
    env = make(clock, settings=replace_source("off"))
    out = env.r.run_csv(_csv(_user(1), _user(2)), by="a@x.com", confirm=False)
    assert out["status"] == "preview"
    p = out["preview"]
    assert p["counts"]["adds"] == 2 and p["adds"] == ["Zelda Quill1", "Zelda Quill2"]
    assert env.store.list_firm_people() == []
    assert env.store.firm_refresh_state()["lastStatus"] is None  # no lease, no result


def test_csv_preview_lists_newly_disabled_by_name(clock):
    env = make(clock, settings=replace_source("off"))
    env.r.run_csv(_csv(_user(1), _user(2)), by="a@x.com", confirm=True)
    out = env.r.run_csv(_csv(_user(1), _user(2, enabled=False)), by="a@x.com", confirm=False)
    assert out["preview"]["disabled"] == ["Zelda Quill2"]
    assert _user(2).oid not in repr(out)


def test_csv_apply_never_marks_missing(clock, store):
    env = make(clock, settings=replace_source("off"), store=store)
    first = env.r.run_csv(_csv(*[_user(n) for n in range(1, 7)]), by="a@x.com", confirm=True)
    assert first["status"] == "ok" and first["applied"]["adds"] == 6
    out = env.r.run_csv(_csv(_user(1)), by="a@x.com", confirm=True)
    assert out["applied"]["missing"] == 0
    assert all(p["entraState"] != "missing" for p in env.store.list_firm_people())
    state = env.store.firm_refresh_state()
    assert state["lastTrigger"] == "csv" and state["running"] is False


def test_csv_confirm_replans_from_current_rows(clock, store):
    env = make(clock, settings=replace_source("off"), store=store)
    data = _csv(_user(1), _user(2), _user(3))
    preview = env.r.run_csv(data, by="a@x.com", confirm=False)
    assert preview["preview"]["counts"]["adds"] == 3
    env.r.run_csv(_csv(_user(1)), by="a@x.com", confirm=True)  # someone else applied one
    out = env.r.run_csv(data, by="a@x.com", confirm=True)
    assert out["preview"]["counts"]["adds"] == 2 and out["applied"]["adds"] == 2


def test_csv_confirm_skipped_while_lease_held(clock):
    env = make(clock)
    assert env.store.claim_firm_refresh("other:2:ffff", trigger="admin")
    out = env.r.run_csv(_csv(_user(1)), by="a@x.com", confirm=True)
    assert out == {"status": "skipped", "reason": "running"}
    assert env.store.list_firm_people() == []


def test_csv_bad_file_raises_format_error(clock):
    from backend.entra_people import CsvFormatError
    env = make(clock)
    with pytest.raises(CsvFormatError) as e:
        env.r.run_csv(b"Name,Phone\nZelda,1\n", by="a@x.com", confirm=True)
    assert e.value.code == "missing_columns"
    assert env.store.firm_refresh_state()["running"] is False


# --- due


def _pt(y, m, d, h, mi=0) -> datetime:
    return datetime(y, m, d, h, mi, tzinfo=PT).astimezone(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


@pytest.mark.parametrize("now, state, expected", [
    (_pt(2026, 6, 10, 4, 59), {}, False),  # before the hour
    (_pt(2026, 6, 10, 5, 0), {}, True),  # never ran
    (_pt(2026, 6, 10, 23, 30), {"lastSuccessAt": _iso(_pt(2026, 6, 9, 5, 1))}, True),
    (_pt(2026, 6, 10, 6, 0), {"lastSuccessAt": _iso(_pt(2026, 6, 10, 5, 1))}, False),
    # a success late on the Pacific day before (already the next UTC day) still counts as before
    (_pt(2026, 6, 10, 5, 0), {"lastSuccessAt": _iso(_pt(2026, 6, 9, 23, 0))}, True),
    (_pt(2026, 6, 10, 6, 0), {"running": True}, False),
    # an error an hour ago at most: wait; more than an hour: retry
    (_pt(2026, 6, 10, 6, 0), {"lastStatus": "error", "lastError": "graph_forbidden",
                              "lastFinishedAt": _iso(_pt(2026, 6, 10, 5, 30))}, False),
    (_pt(2026, 6, 10, 6, 31), {"lastStatus": "error", "lastError": "graph_forbidden",
                               "lastFinishedAt": _iso(_pt(2026, 6, 10, 5, 30))}, True),
    (_pt(2026, 6, 10, 6, 0), {"lastStatus": "warning", "lastError": "lease_lost",
                              "lastFinishedAt": _iso(_pt(2026, 6, 10, 5, 50))}, False),
    # DST starts 2026-03-08 (02:00 PST -> 03:00 PDT): 05:00 PDT = 12:00 UTC
    (datetime(2026, 3, 8, 11, 59, tzinfo=timezone.utc), {}, False),
    (datetime(2026, 3, 8, 12, 0, tzinfo=timezone.utc), {}, True),
    (datetime(2026, 3, 8, 12, 0, tzinfo=timezone.utc),
     {"lastSuccessAt": "2026-03-08T07:59:00+00:00"}, True),  # 23:59 PST on Mar 7
    # DST ends 2026-11-01 (02:00 PDT -> 01:00 PST): 05:00 PST = 13:00 UTC
    (datetime(2026, 11, 1, 12, 59, tzinfo=timezone.utc), {}, False),
    (datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc), {}, True),
    (datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc),
     {"lastSuccessAt": "2026-11-01T07:30:00+00:00"}, False),  # 00:30 PDT, the same date
    (datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc),
     {"lastSuccessAt": "2026-11-01T06:30:00+00:00"}, True),  # 23:30 PDT on Oct 31
])
def test_due_pacific_hour_and_daily(now, state, expected):
    assert due(state, now=now, hour=5, source="graph") is expected


def test_due_never_when_source_off():
    assert due({}, now=_pt(2026, 6, 10, 12), hour=5, source="off") is False


def test_health_stale_and_codes():
    now = _pt(2026, 6, 10, 12)
    h = frf.health({}, source="graph", now=now)
    assert h["stale"] is True and h["running"] is False and h["counts"] == {}
    ok = {"lastSuccessAt": _iso(now - timedelta(hours=35)), "lastStatus": "ok",
          "lastCounts": {"adds": 1}}
    assert frf.health(ok, source="graph", now=now)["stale"] is False
    assert frf.health({**ok, "lastSuccessAt": _iso(now - timedelta(hours=37))},
                      source="graph", now=now)["stale"] is True
    assert frf.health({}, source="off", now=now)["stale"] is False


# --- loop


class CountingRefresher:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail
        self.now = lambda: _pt(2026, 6, 10, 6)

    def run(self, *, trigger, by):
        self.calls += 1
        assert (trigger, by) == ("schedule", "system")
        if self.fail:
            raise RuntimeError("boom")
        return {"status": "ok"}


class StateStore:
    def __init__(self, state=None, fail=False):
        self.state = state or {}
        self.fail = fail
        self.reads = 0

    def firm_refresh_state(self):
        self.reads += 1
        if self.fail:
            raise RuntimeError("db down")
        return self.state


def test_loop_tick_runs_only_when_due():
    r = CountingRefresher()
    loop = FirmRefreshLoop(r, StateStore(), SETTINGS)
    assert loop.tick() == {"status": "ok"} and r.calls == 1
    done = StateStore({"lastSuccessAt": _iso(_pt(2026, 6, 10, 5, 1))})
    assert FirmRefreshLoop(r, done, SETTINGS).tick() is None and r.calls == 1


def test_loop_skips_until_db_ready():
    store = StateStore()
    ready = {"v": False}
    loop = FirmRefreshLoop(CountingRefresher(), store, SETTINGS, ready=lambda: ready["v"])
    assert loop.tick() is None and store.reads == 0
    ready["v"] = True
    assert loop.tick() == {"status": "ok"} and store.reads == 1


def test_loop_survives_exceptions(caplog):
    for refresher, store in ((CountingRefresher(fail=True), StateStore()),
                             (CountingRefresher(), StateStore(fail=True))):
        loop = FirmRefreshLoop(refresher, store, SETTINGS, every=0.01).start()
        deadline = time.monotonic() + 5
        while store.reads < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        loop.stop()
        assert store.reads >= 3  # kept ticking after the failures
    assert "firm_refresh loop tick failed" in caplog.text


def test_loop_stops_promptly():
    store = StateStore({"running": True})
    loop = FirmRefreshLoop(CountingRefresher(), store, SETTINGS, every=3600).start()
    deadline = time.monotonic() + 5
    while store.reads < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    started = time.monotonic()
    loop.stop()
    assert time.monotonic() - started < 1.0
    assert not loop._thread.is_alive()


def test_start_loop_only_for_graph():
    r = CountingRefresher()
    assert frf.start_loop(r, StateStore({"running": True}), replace_source("off")) is None
    loop = frf.start_loop(r, StateStore({"running": True}), SETTINGS, every=3600)
    try:
        assert loop is not None and loop._thread.daemon
    finally:
        loop.stop()


def _app(clock, source, monkeypatch):
    from backend.app import create_app
    from tests.test_app import SETTINGS as APP_SETTINGS, FakeValidator
    settings = replace(APP_SETTINGS, firm_directory_source=source)
    started = []
    real = frf.start_loop

    def spy(*a, **kw):
        loop = real(*a, **kw)
        started.append(loop)
        return loop

    monkeypatch.setattr(frf, "start_loop", spy)
    app = create_app(settings=settings, store=InMemoryStore(now=clock),
                     validator=FakeValidator(), now=clock, sync_every=0)
    return app, started


def test_loop_not_started_when_source_off(clock, monkeypatch):
    app, started = _app(clock, "off", monkeypatch)
    with TestClient(app):
        assert app.state.firm_refresh_loop is None
        assert isinstance(app.state.firm_refresher, FirmDirectoryRefresher)
    assert started == [None]


def test_loop_started_and_stopped_with_graph(clock, monkeypatch):
    app, started = _app(clock, "graph", monkeypatch)
    with TestClient(app):
        loop = app.state.firm_refresh_loop
        assert loop is not None and loop._thread.is_alive()
    assert not loop._thread.is_alive()  # stopped in the lifespan's finally


def test_admin_health_has_firm_directory(clock, monkeypatch):
    from tests.test_app import ADMIN_AUTH, make as make_app
    env = make_app(clock)
    body = env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()
    assert body["firmDirectory"] == {"source": "off", "running": False, "lastStatus": None,
                                     "lastError": None, "lastSuccessAt": None,
                                     "lastFinishedAt": None, "counts": {}, "stale": False}
    env.app.state.settings = replace(env.app.state.settings, firm_directory_source="graph")
    assert env.store.claim_firm_refresh("h:1:1", trigger="admin")
    assert env.store.finish_firm_refresh("h:1:1", status="error", counts={"pages": 0},
                                         error="graph_forbidden")
    fd = env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()["firmDirectory"]
    assert (fd["source"], fd["lastStatus"], fd["lastError"], fd["stale"]) == \
        ("graph", "error", "graph_forbidden", True)

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(env.store, "firm_refresh_state", boom)
    body = env.http.get("/api/admin/health", headers=ADMIN_AUTH).json()
    assert body["firmDirectory"] == {"source": "graph", "error": "unavailable"}
    assert body["projects"]  # the rest of the answer stays
