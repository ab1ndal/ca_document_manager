"""Store contract tests, run against InMemoryStore and PostgresStore (PG_TEST_DB).

Postgres variants are marked `db` and skip when PG_TEST_DB is unset.
"""
from __future__ import annotations

import dataclasses
import os
import threading
import time
from datetime import timedelta

import pytest

from backend.rfi_columns import parse_ts
from backend.errors import AccAuthExpired, AccError, Conflict
from backend.store import OPEN_STATUSES, Decision, StoredRfi
from tests import fixtures as fx
from tests.fakes import InMemoryStore

P = fx.PROJECT_ID
ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


def ok(sig="sig"):
    return lambda row: (sig, True)


# ====================================================================== credentials

def test_replace_connection_atomic_and_clears_states(store, clock):
    assert store.get_credentials() is None
    assert store.get_acc_identity() is None
    state, nonce = store.create_oauth_state("admin-oid")

    v1 = store.replace_connection("at", "rt", 3600, ME, "NYA")
    creds = store.get_credentials()
    assert (creds.access_token, creds.refresh_token, creds.expires_at) == (
        "at", "rt", clock() + timedelta(seconds=3600))
    assert isinstance(creds.version, int)
    assert store.get_acc_identity() == {"user_id": ME, "name": "NYA", "connected": True,
                                        "version": v1}
    assert store.consume_oauth_state(state, nonce) is None  # pending states were deleted

    v2 = store.replace_connection("at2", "rt2", 60, OTHER, "Other")
    assert v2 > v1
    assert store.get_credentials().version > creds.version
    assert store.get_acc_identity()["user_id"] == OTHER

    state, nonce = store.create_oauth_state("admin-oid")
    v3 = store.clear_connection()
    assert v3 > v2
    assert store.get_credentials() is None
    assert store.get_acc_identity() == {"user_id": OTHER, "name": "Other", "connected": False,
                                        "version": v3}
    assert store.consume_oauth_state(state, nonce) is None


def test_refresh_locked_newer_version_no_call(store, clock):
    store.replace_connection("at", "rt", 3600, ME, "NYA")
    v = store.get_credentials().version
    calls = []

    def do_refresh(rt):
        calls.append(rt)
        return {"access_token": "at2", "expires_in": 60}

    # caller holds an older version: someone already refreshed, no call
    assert store.refresh_locked(v - 1, do_refresh) == store.get_credentials()
    assert calls == []

    clock.advance(seconds=10)
    new = store.refresh_locked(v, do_refresh)
    assert calls == ["rt"]
    assert new.version > v
    assert (new.access_token, new.refresh_token) == ("at2", "rt")  # refresh token kept
    assert new.expires_at == clock() + timedelta(seconds=60)
    assert store.get_credentials() == new

    # a second caller with the same stale version gets the refreshed credentials
    assert store.refresh_locked(v, do_refresh) == new
    assert calls == ["rt"]

    rotated = store.refresh_locked(new.version, lambda rt: {
        "access_token": "at3", "refresh_token": "rt3", "expires_in": 60})
    assert (rotated.access_token, rotated.refresh_token) == ("at3", "rt3")

    store.clear_connection()
    with pytest.raises(AccAuthExpired):
        store.refresh_locked(rotated.version, do_refresh)


def test_refresh_invalid_grant_clears_committed(store, request):
    store.replace_connection("at", "rt", 3600, ME, "NYA")
    v = store.get_credentials().version

    def do_refresh(rt):
        raise AccAuthExpired()

    with pytest.raises(AccAuthExpired):
        store.refresh_locked(v, do_refresh)
    assert store.get_credentials() is None  # read on a fresh connection: committed
    ident = store.get_acc_identity()
    assert ident["connected"] is False and ident["user_id"] == ME


def test_transient_refresh_error_keeps_credentials(store):
    store.replace_connection("at", "rt", 3600, ME, "NYA")
    before = store.get_credentials()
    v = before.version

    def do_refresh(rt):
        raise AccError(503, "unavailable")

    with pytest.raises(AccError):
        store.refresh_locked(v, do_refresh)
    assert store.get_credentials() == before
    assert store.get_acc_identity()["connected"] is True


def test_refresh_does_not_bump_generation(store, request):
    """Credentials.version bumps on every credential write; the connection generation
    (identity version) only on replace_connection / clear_connection."""
    gen1 = store.replace_connection("at", "rt", 3600, ME, "NYA")
    assert store.get_acc_identity()["version"] == gen1
    c1 = store.get_credentials()

    c2 = store.refresh_locked(c1.version, lambda rt: {"access_token": "a2", "expires_in": 60})
    c3 = store.refresh_locked(c2.version, lambda rt: {"access_token": "a3", "expires_in": 60})
    assert c1.version < c2.version < c3.version
    assert store.get_acc_identity()["version"] == gen1  # refresh never fences a sync

    gen2 = store.replace_connection("b", "rb", 3600, ME, "NYA")
    assert gen2 > gen1
    c4 = store.get_credentials()
    assert c4.version > c3.version  # a reconnect never reuses a credentials version
    assert store.refresh_locked(c3.version, lambda rt: pytest.fail("stale")) == c4

    gen3 = store.clear_connection()
    assert gen3 > gen2 and store.get_acc_identity()["version"] == gen3
    store.replace_connection("c", "rc", 3600, ME, "NYA")
    assert store.get_credentials().version > c4.version


# ====================================================================== oauth state

def test_oauth_state_single_use_expiry_and_nonce(store, clock):
    s, n = store.create_oauth_state("oid-1")
    assert isinstance(s, str) and isinstance(n, str) and s != n
    assert store.consume_oauth_state(s, "wrong") is None
    assert store.consume_oauth_state(s, n) is None  # consumed by the mismatching attempt

    s, n = store.create_oauth_state("oid-1")
    assert store.consume_oauth_state(s, n) == "oid-1"
    assert store.consume_oauth_state(s, n) is None

    s, n = store.create_oauth_state("oid-2")
    clock.advance(seconds=600)
    assert store.consume_oauth_state(s, n) == "oid-2"  # exactly at expiry is still valid

    s, n = store.create_oauth_state("oid-3")
    clock.advance(seconds=601)
    assert store.consume_oauth_state(s, n) is None

    s, n = store.create_oauth_state("oid-4")
    assert store.consume_oauth_state(s, "") is None
    assert store.consume_oauth_state("unknown", "x") is None


# ====================================================================== config

def test_config_scoped(store):
    assert store.get_config(P, "increments") is None
    value = {"INC 3": {"searchTerm": "INC3", "fields": ["title", "status"]}, "n": [1, 2.5, None]}
    store.set_config(P, "increments", value)
    got = store.get_config(P, "increments")
    assert got == value
    got["INC 3"]["fields"].append("x")  # callers get a copy
    assert store.get_config(P, "increments") == value
    assert store.get_config("other-project", "increments") is None
    assert store.get_config(P, "rfi_types") is None

    store.set_config(P, "increments", {"replaced": True})
    assert store.get_config(P, "increments") == {"replaced": True}
    store.set_config("other-project", "increments", [1])
    assert store.get_config("other-project", "increments") == [1]
    assert store.get_config(P, "increments") == {"replaced": True}


# ====================================================================== decisions

def test_decision_cas_create_update_clear(store, clock):
    d1 = store.decide_atomic(P, 3, "r1", "accepted", None, "sig", ok(), "oid|upn")
    assert d1 == Decision("r1", 3, "accepted", "sig", 1, clock(), "oid|upn")
    with pytest.raises(Conflict):  # "never existed" is no longer true
        store.decide_atomic(P, 3, "r1", "rejected", None, "sig", ok(), "oid|upn")

    clock.advance(minutes=1)
    d2 = store.decide_atomic(P, 3, "r1", "rejected", 1, "sig", ok(), "oid2|upn2")
    assert (d2.decision, d2.version, d2.decided_at, d2.decided_by) == (
        "rejected", 2, clock(), "oid2|upn2")

    d3 = store.decide_atomic(P, 3, "r1", None, 2, "sig", ok(), "oid|upn")
    assert (d3.decision, d3.version) == (None, 3)
    assert store.get_decisions(P, 3) == {"r1": d3}  # tombstone kept
    assert store.get_decisions(P, 4) == {}
    assert store.get_decisions("other-project", 3) == {}

    d4 = store.decide_atomic(P, 4, "r1", "accepted", None, "sig", ok(), "oid|upn")
    assert d4.version == 1
    assert store.get_decisions(P, 3) == {"r1": d3}
    assert store.get_decisions(P, 4) == {"r1": d4}

    with pytest.raises(ValueError):
        store.decide_atomic(P, 3, "r1", "maybe", 3, "sig", ok(), "oid|upn")


def test_decision_aba_after_clear(store):
    store.decide_atomic(P, 3, "r1", "accepted", None, "sig", ok(), "a|a")  # v1
    store.decide_atomic(P, 3, "r1", None, 1, "sig", ok(), "a|a")  # clear -> v2
    d3 = store.decide_atomic(P, 3, "r1", "accepted", 2, "sig", ok(), "a|a")  # recreate -> v3
    assert d3.version == 3
    with pytest.raises(Conflict):  # a writer still expecting v1
        store.decide_atomic(P, 3, "r1", "rejected", 1, "sig", ok(), "b|b")
    with pytest.raises(Conflict):  # nor "no row ever"
        store.decide_atomic(P, 3, "r1", "rejected", None, "sig", ok(), "b|b")
    assert store.get_decisions(P, 3)["r1"] == d3


def test_decide_atomic_rejects_signature_or_ineligible(store, rfi_factory):
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    seen = []

    def evaluate(result):
        def ev(row):
            seen.append(row)
            return result
        return ev

    with pytest.raises(Conflict):
        store.decide_atomic(P, 3, r["id"], "accepted", None, "expected", evaluate(("other", True)),
                            "a|a")
    assert isinstance(seen[-1], StoredRfi) and seen[-1].data["id"] == r["id"]
    with pytest.raises(Conflict):
        store.decide_atomic(P, 3, r["id"], "accepted", None, "expected",
                            evaluate(("expected", False)), "a|a")
    with pytest.raises(Conflict):
        store.decide_atomic(P, 3, "missing", "accepted", None, "expected",
                            evaluate((None, False)), "a|a")
    assert seen[-1] is None
    n = len(seen)
    with pytest.raises(ValueError):
        store.decide_atomic(P, 3, r["id"], "bogus", None, "expected",
                            evaluate(("expected", True)), "a|a")
    assert len(seen) == n  # rejected before evaluating
    assert store.get_decisions(P, 3) == {}

    d = store.decide_atomic(P, 3, r["id"], "accepted", None, "expected",
                            evaluate(("expected", True)), "a|a")
    assert d.version == 1


# ====================================================================== rfis

def test_search_upsert_preserves_detail_fields(store, rfi_factory):
    r = rfi_factory(customAttributes=[fx.increment_attr(3)], draftResponses=[{"id": "d1"}],
                    previousStatus="draft")
    assert store.upsert_detail_rows(P, [r]) == 1
    assert store.upsert_detail_rows(P, [r]) == 0  # unchanged
    assert store.open_without_detail(P) == []

    search_row = {k: v for k, v in r.items()
                  if k not in ("customAttributes", "draftResponses", "previousStatus")}
    search_row["title"] = "Renamed"
    assert store.upsert_search_rows(P, [search_row]) == 1
    stored = store.get_rfi(P, r["id"])
    assert stored.data["title"] == "Renamed"
    assert stored.data["customAttributes"] == r["customAttributes"]
    assert stored.data["draftResponses"] == [{"id": "d1"}]
    assert stored.data["previousStatus"] == "draft"
    assert stored.has_detail is True
    assert store.upsert_search_rows(P, [search_row]) == 0  # merged data unchanged

    # a detail upsert replaces data wholesale
    detail = {**r, "title": "Detail title"}
    del detail["previousStatus"]
    assert store.upsert_detail_rows(P, [detail]) == 1
    assert store.get_rfi(P, r["id"]).data == detail

    fresh = {k: v for k, v in rfi_factory().items() if k != "customAttributes"}
    assert store.upsert_search_rows(P, [fresh]) == 1
    got = store.get_rfi(P, fresh["id"])
    assert got.has_detail is False and got.data == fresh
    assert got.acc_updated_at == parse_ts(fresh["updatedAt"])
    assert got.first_seen_at is not None and got.deleted_at is None
    assert store.open_without_detail(P) == [fresh["id"]]
    assert store.get_rfi(P, "nope") is None


def test_upsert_batches_and_counts(store, rfi_factory):
    rows = [rfi_factory() for _ in range(620)]  # spans more than one 500-row batch
    assert store.upsert_search_rows(P, rows) == 620
    assert store.upsert_search_rows(P, rows) == 0
    changed = [{**rows[0], "title": "x"}, {**rows[555], "title": "y"}]
    assert store.upsert_search_rows(P, changed) == 2
    assert store.all_ids(P) == {r["id"] for r in rows}
    assert store.upsert_search_rows(P, []) == 0


def test_became_candidate_at_on_transition_only(store, clock, rfi_factory):
    t0 = clock()
    early = rfi_factory(status="open")
    store.upsert_search_rows("early", [early])  # no connected identity yet: not a candidate
    assert store.get_rfi("early", early["id"]).became_candidate_at is None

    store.replace_connection("at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed")
    store.upsert_search_rows(P, [r])
    stored = store.get_rfi(P, r["id"])
    assert stored.became_candidate_at is None and stored.first_seen_at == t0
    assert store.candidate_ids(P, ME) == set()

    t1 = clock.advance(minutes=5)
    store.upsert_search_rows(P, [{**r, "status": "open"}])
    assert store.get_rfi(P, r["id"]).became_candidate_at == t1
    assert store.candidate_ids(P, ME) == {r["id"]}

    clock.advance(minutes=5)
    store.upsert_detail_rows(P, [{**r, "status": "openRev1", "title": "x"}])  # still candidate
    stored = store.get_rfi(P, r["id"])
    assert stored.became_candidate_at == t1 and stored.first_seen_at == t0
    assert [c.data["id"] for c in store.open_candidates(P, ME)] == [r["id"]]

    clock.advance(minutes=5)
    store.upsert_search_rows(P, [{**r, "status": "open", "assignedTo": [{"id": OTHER}]}])
    assert store.get_rfi(P, r["id"]).became_candidate_at == t1  # not cleared
    assert store.candidate_ids(P, ME) == set()
    assert store.candidate_ids(P, OTHER) == {r["id"]}

    t4 = clock.advance(minutes=5)
    store.upsert_search_rows(P, [{**r, "status": "openRev2", "assignedTo": [{"id": ME}]}])
    assert store.get_rfi(P, r["id"]).became_candidate_at == t4

    # brand-new candidate rows get first_seen_at == became_candidate_at == now
    t5 = clock.advance(minutes=1)
    n = rfi_factory(status="open")
    store.upsert_search_rows(P, [n])
    got = store.get_rfi(P, n["id"])
    assert got.first_seen_at == t5 and got.became_candidate_at == t5
    assert store.candidate_ids(P, ME) == {r["id"], n["id"]}
    # candidacy is computed from current columns; became_candidate_at only on a write
    assert store.candidate_ids("early", ME) == {early["id"]}
    assert store.get_rfi("early", early["id"]).became_candidate_at is None


def test_open_without_detail(store, rfi_factory):
    a, b = rfi_factory(status="open"), rfi_factory(status="openRev1")
    closed = rfi_factory(status="closed")
    detailed = rfi_factory(status="open")
    gone = rfi_factory(status="open")
    store.upsert_search_rows(P, [b, a, closed, gone])
    store.upsert_detail_rows(P, [detailed])
    store.mark_deleted(P, {gone["id"]})
    assert store.open_without_detail(P) == sorted([a["id"], b["id"]])
    assert store.open_without_detail("other-project") == []


def test_mark_deleted_and_undelete(store, clock, rfi_factory):
    store.replace_connection("at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r1, r2 = rfi_factory(status="open"), rfi_factory(status="open")
    store.upsert_search_rows(P, [r1, r2])
    t1 = clock.advance(minutes=1)
    assert store.mark_deleted(P, {r1["id"], "missing"}) == 1
    assert store.mark_deleted(P, {r1["id"]}) == 0
    assert store.mark_deleted(P, set()) == 0
    assert store.all_ids(P) == {r2["id"]}
    assert store.candidate_ids(P, ME) == {r2["id"]}
    assert [c.data["id"] for c in store.open_candidates(P, ME)] == [r2["id"]]
    deleted = store.get_rfi(P, r1["id"])
    assert deleted.deleted_at == t1

    t2 = clock.advance(minutes=1)
    assert store.upsert_search_rows(P, [r1]) == 1  # same data, but deleted -> undeleted
    back = store.get_rfi(P, r1["id"])
    assert back.deleted_at is None
    assert back.first_seen_at == t0
    assert back.became_candidate_at == t2  # deleted -> live candidate is a transition
    assert store.all_ids(P) == {r1["id"], r2["id"]}
    assert store.all_ids("other-project") == set()


# ====================================================================== sync state

KEYS = {"last_started_at", "last_finished_at", "last_success_at", "heartbeat_at", "watermark",
        "status", "counts", "warnings", "error"}


def test_sync_state_success_vs_error_and_interrupted(store, clock):
    assert store.get_sync_state(P, "incremental") is None
    with pytest.raises(ValueError):
        store.get_sync_state(P, "weekly")
    with pytest.raises(ValueError):
        store.start_sync(P, "weekly")

    t0 = clock()
    store.start_sync(P, "incremental")
    st = store.get_sync_state(P, "incremental")
    assert set(st) == KEYS
    assert st == {"last_started_at": t0, "last_finished_at": None, "last_success_at": None,
                  "heartbeat_at": t0, "watermark": None, "status": "running", "counts": {},
                  "warnings": [], "error": None}

    t1 = clock.advance(seconds=30)
    store.heartbeat(P, "incremental")
    assert store.get_sync_state(P, "incremental")["heartbeat_at"] == t1

    w1 = t0 - timedelta(minutes=2)
    t2 = clock.advance(seconds=30)
    store.finish_sync(P, "incremental", "ok", {"upserted": 3}, [], None, w1)
    st = store.get_sync_state(P, "incremental")
    assert (st["status"], st["last_finished_at"], st["last_success_at"], st["watermark"],
            st["counts"], st["error"]) == ("ok", t2, t2, w1, {"upserted": 3}, None)

    t3 = clock.advance(minutes=5)
    store.start_sync(P, "incremental")
    clock.advance(seconds=5)
    store.finish_sync(P, "incremental", "error", {"upserted": 0}, ["w"], "boom", None)
    st = store.get_sync_state(P, "incremental")
    assert st["status"] == "error" and st["error"] == "boom"
    assert st["last_success_at"] == t2 and st["watermark"] == w1  # unchanged
    assert st["warnings"] == ["w"] and st["last_started_at"] == t3

    clock.advance(minutes=5)
    store.start_sync(P, "incremental")  # previous run finished: no interruption
    st = store.get_sync_state(P, "incremental")
    assert st["status"] == "running" and st["counts"] == {} and st["warnings"] == []
    assert st["error"] == "boom"  # last error stays visible until the run finishes

    t5 = clock.advance(minutes=5)
    store.start_sync(P, "incremental")  # previous run never finished
    st = store.get_sync_state(P, "incremental")
    assert st["status"] == "running" and st["error"] == "interrupted"
    assert st["last_finished_at"] == t5 and st["last_started_at"] == t5

    t6 = clock.advance(minutes=1)
    w2 = t5 - timedelta(minutes=1)
    store.finish_sync(P, "incremental", "warning", {}, ["quarantined"], None, w2)
    st = store.get_sync_state(P, "incremental")
    assert (st["status"], st["error"], st["last_success_at"], st["watermark"],
            st["warnings"]) == ("warning", None, t6, w2, ["quarantined"])

    # finish without a start creates the row; kinds and projects are separate
    store.finish_sync(P, "full", "ok", {}, [], None, None)
    full = store.get_sync_state(P, "full")
    assert set(full) == KEYS and full["last_success_at"] == t6 and full["watermark"] is None
    assert store.get_sync_state("other-project", "full") is None


def test_sync_health_stale_and_running(store, clock):
    assert store.sync_health(P) == {"running": False, "lastIncrementalSuccessAt": None,
                                    "lastFullSuccessAt": None, "lastError": None, "stale": True}
    store.start_sync(P, "incremental")
    assert store.sync_health(P)["running"] is True
    clock.advance(seconds=121)
    assert store.sync_health(P)["running"] is False  # heartbeat too old
    store.heartbeat(P, "incremental")
    assert store.sync_health(P)["running"] is True
    t_inc = clock.advance(seconds=10)
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    h = store.sync_health(P)
    assert h["running"] is False and h["stale"] is True  # no full success yet
    assert h["lastIncrementalSuccessAt"] == t_inc.isoformat()

    store.start_sync(P, "full")
    t_full = clock.advance(seconds=10)
    store.finish_sync(P, "full", "ok", {}, [], None, None)
    h = store.sync_health(P)
    assert h == {"running": False, "lastIncrementalSuccessAt": t_inc.isoformat(),
                 "lastFullSuccessAt": t_full.isoformat(), "lastError": None, "stale": False}

    clock.advance(minutes=31)
    assert store.sync_health(P)["stale"] is True
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    assert store.sync_health(P)["stale"] is False
    clock.advance(hours=36, seconds=1)
    store.finish_sync(P, "incremental", "ok", {}, [], None, None)
    assert store.sync_health(P)["stale"] is True  # full success older than 36 h

    clock.advance(minutes=1)
    store.finish_sync(P, "incremental", "error", {}, [], "inc failed", None)
    clock.advance(minutes=1)
    store.finish_sync(P, "full", "error", {}, [], "full failed", None)
    assert store.sync_health(P)["lastError"] == "full failed"
    clock.advance(minutes=1)
    store.finish_sync(P, "incremental", "error", {}, [], "inc again", None)
    assert store.sync_health(P)["lastError"] == "inc again"
    assert store.sync_health("other-project")["lastError"] is None


# ====================================================================== visits

def test_visits_monotonic(store, clock):
    t0 = clock()
    assert store.get_last_seen(P, "oid", "INC 3") is None
    store.set_last_seen(P, "oid", "INC 3", t0)
    assert store.get_last_seen(P, "oid", "INC 3") == t0
    store.set_last_seen(P, "oid", "INC 3", t0 - timedelta(hours=1))
    assert store.get_last_seen(P, "oid", "INC 3") == t0
    t1 = t0 + timedelta(minutes=5)
    store.set_last_seen(P, "oid", "INC 3", t1)
    assert store.get_last_seen(P, "oid", "INC 3") == t1
    assert store.get_last_seen(P, "oid", "INC 4") is None
    assert store.get_last_seen(P, "oid2", "INC 3") is None
    assert store.get_last_seen("other-project", "oid", "INC 3") is None


# ====================================================================== locks (both)

def test_sync_lock_basic(store):
    with store.try_sync_lock(P) as lock:
        assert lock is not None and lock.alive()
        with store.try_sync_lock(P) as again:
            assert again is None
    with store.try_sync_lock(P) as lock:
        assert lock is not None


# ====================================================================== lookups

def test_protocol_methods_implemented(store):
    from backend.store import Store
    members = [m for m in dir(Store) if not m.startswith("_")]
    missing = [m for m in members if not callable(getattr(store, m, None))]
    assert missing == []


def test_merge_people_ranked_sources(store):
    assert store.get_people(P) == {}
    assert store.merge_people(P, {"A1": "Ann (seed)", "B1": "Bob"}, "seed") == 2
    assert store.get_people(P) == {"A1": "Ann (seed)", "B1": "Bob"}
    # same rank overwrites; unchanged values are not counted
    assert store.merge_people(P, {"A1": "Ann Seed", "B1": "Bob"}, "seed") == 1
    # higher rank overwrites
    assert store.merge_people(P, {"A1": "Ann Attach", "C1": "Cy"}, "attachment") == 2
    assert store.get_people(P) == {"A1": "Ann Attach", "B1": "Bob", "C1": "Cy"}
    # lower rank never overwrites a higher one, but fills gaps
    assert store.merge_people(P, {"A1": "Ann Seed again", "D1": "Di"}, "seed") == 1
    assert store.get_people(P)["A1"] == "Ann Attach"
    assert store.merge_people(P, {"A1": "Ann Export"}, "export") == 1
    assert store.merge_people(P, {"A1": "Ann Attach 2"}, "attachment") == 0
    assert store.get_people(P)["A1"] == "Ann Export"
    # equal-rank change counts; re-sending identical values does not
    assert store.merge_people(P, {"C1": "Cy Two"}, "attachment") == 1
    assert store.merge_people(P, {"C1": "Cy Two"}, "attachment") == 0
    # blank ids/names are ignored; names are trimmed
    assert store.merge_people(P, {"": "x", "E1": "  ", "F1": " Fay "}, "attachment") == 1
    assert store.get_people(P)["F1"] == "Fay"
    assert "E1" not in store.get_people(P)
    # project scoped
    assert store.get_people("other-project") == {}
    assert store.merge_people(P, {}, "seed") == 0
    with pytest.raises(ValueError):
        store.merge_people(P, {"Z": "z"}, "guess")


def test_merge_people_large_batch(store):
    people = {f"U{i:05d}": f"User {i}" for i in range(1200)}
    assert store.merge_people(P, people, "attachment") == 1200
    assert store.get_people(P) == people


def test_locations_map(store):
    assert store.get_locations(P) == {}
    store.set_locations(P, {"n1": "Level 1", "n2": "Level 1 › Area A"})
    got = store.get_locations(P)
    assert got == {"n1": "Level 1", "n2": "Level 1 › Area A"}
    got["n3"] = "x"  # callers get a copy
    assert "n3" not in store.get_locations(P)
    store.set_locations(P, {"n1": "Level 1"})  # replaced, not merged
    assert store.get_locations(P) == {"n1": "Level 1"}
    assert store.get_locations("other-project") == {}


def test_attachment_crawl_signatures(store):
    assert store.get_crawl_signatures(P) == {}
    store.set_crawl_signatures(P, {"r1": "2|t1", "r2": "1|t2"})
    store.set_crawl_signatures(P, {"r1": "3|t3"})  # merged, newest wins
    assert store.get_crawl_signatures(P) == {"r1": "3|t3", "r2": "1|t2"}
    assert store.get_crawl_signatures(P, ids=["r2", "nope"]) == {"r2": "1|t2"}
    assert store.get_crawl_signatures(P, ids=[]) == {}
    store.set_crawl_signatures(P, {})
    assert store.get_crawl_signatures("other-project") == {}
    many = {f"x{i}": f"{i}|t" for i in range(1100)}
    store.set_crawl_signatures(P, many)
    assert len(store.get_crawl_signatures(P)) == 1102


def test_people_activity_source_and_companies(store):
    assert store.get_companies(P) == {}
    assert store.merge_people(P, {"A1": "Ann"}, "activity", companies={"A1": "Acme"}) == 1
    assert store.get_people(P) == {"A1": "Ann"}
    assert store.get_companies(P) == {"A1": "Acme"}
    # activity ranks with attachment: equal rank overwrites
    assert store.merge_people(P, {"A1": "Ann Lee"}, "attachment") == 1
    assert store.get_companies(P) == {"A1": "Acme"}  # no company given: kept
    assert store.merge_people(P, {"A1": "Ann Export"}, "export") == 1
    # a lower rank never overwrites the name, but fills a missing company
    assert store.merge_people(P, {"B1": "Bo"}, "export") == 1
    assert store.merge_people(P, {"A1": "Ann act", "B1": "Bo act"}, "activity",
                              companies={"A1": "Other Co", "B1": "Bo Co", "Z9": "nobody"}) == 0
    assert store.get_people(P) == {"A1": "Ann Export", "B1": "Bo"}
    assert store.get_companies(P) == {"A1": "Acme", "B1": "Bo Co"}
    # blank companies ignored; project scoped
    store.merge_people(P, {"C1": "Cy"}, "activity", companies={"C1": "  "})
    assert "C1" not in store.get_companies(P)
    assert store.get_companies("other-project") == {}


def test_activity_signatures_and_derived(store):
    t1 = parse_ts("2026-01-02T03:04:05Z")
    assert store.get_activity_signatures(P) == {}
    assert store.get_rfi_derived(P, ["r1"]) == {}
    store.set_activity_results(P, {"r1": ("u1", t1), "r2": ("u2", None)})
    assert store.get_activity_signatures(P) == {"r1": "u1", "r2": "u2"}
    assert store.get_activity_signatures(P, ids=["r2", "x"]) == {"r2": "u2"}
    assert store.get_activity_signatures(P, ids=[]) == {}
    store.set_attachment_names(P, {"r1": ["SSK-01.pdf", "a.pdf"], "r3": ["b.pdf"]})
    store.set_activity_results(P, {"r1": ("u1b", t1)})
    got = store.get_rfi_derived(P, ["r1", "r2", "r3", "nope"])
    assert got["r1"] == {"receivedAt": t1, "attachmentNames": ["SSK-01.pdf", "a.pdf"]}
    assert got["r2"] == {"receivedAt": None, "attachmentNames": []}
    assert got["r3"] == {"receivedAt": None, "attachmentNames": ["b.pdf"]}
    assert "nope" not in got
    assert store.get_activity_signatures(P, ids=["r1", "r3"]) == {"r1": "u1b"}
    store.set_attachment_names(P, {"r1": []})
    assert store.get_rfi_derived(P, ["r1"])["r1"]["attachmentNames"] == []
    assert store.get_rfi_derived(P, []) == {}
    assert store.get_rfi_derived("other-project", ["r1"]) == {}
    many = {f"x{i}": (f"s{i}", None) for i in range(1100)}
    store.set_activity_results(P, many)
    assert len(store.get_activity_signatures(P)) == 1102  # r1, r2 + 1100


def test_attribute_labels_merge_never_delete(store):
    assert store.get_attribute_labels(P) == {"attributes": {}, "options": {}}
    n = store.merge_attribute_labels(P, {"a1": "14 - Impact"}, {"a1": {"o1": "Rebar", "o2": "Stairs"}})
    assert n == {"attributes": 1, "options": 2}
    n = store.merge_attribute_labels(P, {"a2": "Other"}, {"a1": {"o2": "Stairs", "o3": "Misc"}})
    assert n == {"attributes": 1, "options": 1}
    n = store.merge_attribute_labels(P, {"a1": "14 - Impact To Ongoing Work"}, {"a1": {"o1": "Rebar!"}})
    assert n == {"attributes": 1, "options": 1}
    assert store.get_attribute_labels(P) == {
        "attributes": {"a1": "14 - Impact To Ongoing Work", "a2": "Other"},
        "options": {"a1": {"o1": "Rebar!", "o2": "Stairs", "o3": "Misc"}}}
    assert store.merge_attribute_labels(P, {"": "x", "a3": " "}, {"a1": {"": "y"}}) == {
        "attributes": 0, "options": 0}
    assert store.get_attribute_labels("other-project") == {"attributes": {}, "options": {}}


def test_list_rfis_live_only(store):
    r1, r2 = fx.make_rfi(), fx.make_rfi(status="closed")
    store.upsert_detail_rows(P, [r1, r2])
    store.mark_deleted(P, {r1["id"]})
    got = store.list_rfis(P)
    assert [r["id"] for r in got] == [r2["id"]]
    assert got[0]["status"] == "closed"
    assert store.list_rfis("other-project") == []


# ====================================================================== Postgres only

@pytest.fixture
def second_pg_store(pg_store, clock):
    """Another PostgresStore on its own pool (max 2 connections) against PG_TEST_DB."""
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.settings import Settings

    settings = dataclasses.replace(Settings.from_env(require_entra=False),
                                   pg_db=os.environ["PG_TEST_DB"])
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        yield PostgresStore(pool, now=clock)
    finally:
        pool.close()


def test_refresh_serialised_across_two_store_instances(pg_store, second_pg_store):
    v = pg_store.replace_connection("at", "rt", 3600, ME, "NYA")
    calls = []
    calls_lock = threading.Lock()
    barrier = threading.Barrier(8)
    results, errors = [], []

    def do_refresh(rt):
        with calls_lock:
            calls.append(rt)
        time.sleep(0.5)
        return {"access_token": "fresh", "expires_in": 3600}

    def worker(i):
        s = pg_store if i % 2 == 0 else second_pg_store
        try:
            barrier.wait()
            results.append(s.refresh_locked(v, do_refresh))
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    assert len(calls) == 1
    assert len(results) == 8
    assert len({r.version for r in results}) == 1
    assert results[0].version > v and results[0].access_token == "fresh"
    assert second_pg_store.get_credentials() == results[0]


def test_sync_lock_exclusive_released_on_exception_and_reusable(pg_store, second_pg_store):
    with pg_store.try_sync_lock(P) as lock:
        assert lock is not None and lock.alive()
        with second_pg_store.try_sync_lock(P) as other:
            assert other is None  # held by another session
        with second_pg_store.try_sync_lock("other-project") as other:
            assert other is not None  # keyed per project

    with pytest.raises(RuntimeError):
        with pg_store.try_sync_lock(P) as lock:
            assert lock is not None
            raise RuntimeError("sync crashed")

    with second_pg_store.try_sync_lock(P) as lock:  # released despite the exception
        assert lock is not None and lock.alive()
    with pg_store.try_sync_lock(P) as lock:
        assert lock is not None


def test_sync_lock_dead_connection_not_alive(pg_store):
    with pg_store.try_sync_lock(P) as lock:
        assert lock.alive()
        lock._conn.close()  # simulate the lock connection dropping
        assert lock.alive() is False
    with pg_store.try_sync_lock(P) as lock:  # the closed connection was discarded
        assert lock is not None and lock.alive()



# ====================================================================== projects, members, audit

def test_create_and_get_project(store, clock):
    p = store.create_project("ucsf-1", "UCSF", "acc", "a@nyase.com")
    assert p["id"] == "ucsf-1" and p["name"] == "UCSF" and p["connector"] == "acc"
    assert p["status"] == "setup" and p["connector_settings"] == {}
    assert p["item_kinds"] == ["rfi"]
    assert p["scope"] == {"kind": "assigned_to_connection", "statuses": list(OPEN_STATUSES)}
    assert store.get_project("ucsf-1") == p
    assert store.get_project("nope-1") is None
    store.create_project("abc-2", "Alpha", "acc", "a@nyase.com")
    assert [x["name"] for x in store.list_projects()] == ["Alpha", "UCSF"]
    assert [a["action"] for a in store.list_audit("ucsf-1")] == ["project_created"]


@pytest.mark.parametrize("bad", ["UCSF", "a", "-x"])
def test_create_project_rejects_bad_id(store, bad):
    with pytest.raises(ValueError):
        store.create_project(bad, "X", "acc", "a@nyase.com")


def test_create_project_bad_connector_and_duplicate(store):
    with pytest.raises(ValueError):
        store.create_project("ucsf-1", "X", "nope", "a@nyase.com")
    store.create_project("ucsf-1", "X", "acc", "a@nyase.com")
    with pytest.raises(ValueError):
        store.create_project("ucsf-1", "Y", "acc", "a@nyase.com")


def test_update_project_allowed_keys(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "a@nyase.com")
    clock.advance(minutes=1)
    scope = {"kind": "assigned_to_connection", "statuses": ["open"]}
    p = store.update_project("ucsf-1", {"name": "New", "status": "active", "scope": scope},
                             "b@nyase.com")
    assert (p["name"], p["status"], p["scope"]) == ("New", "active", scope)
    assert store.get_project("ucsf-1") == p
    for bad in ({"connector": "acc"}, {"connector_settings": {}}, {"status": "weird"}, {}):
        with pytest.raises(ValueError):
            store.update_project("ucsf-1", bad, "b@nyase.com")
    assert store.list_audit("ucsf-1")[0]["action"] == "project_updated"


def test_unknown_project_raises_keyerror(store):
    with pytest.raises(KeyError):
        store.upsert_member("nope-1", "a@nyase.com", "pm", "x@nyase.com")
    with pytest.raises(KeyError):
        store.update_project("nope-1", {"name": "N"}, "x@nyase.com")


def test_upsert_member_add_then_role_change_audited(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    m = store.upsert_member("ucsf-1", "A.B@nyase.com", "staff", "x@nyase.com")
    assert m["email"] == "a.b@nyase.com" and m["role"] == "staff"
    m = store.upsert_member("ucsf-1", "a.b@nyase.com", "pm", "y@nyase.com")
    assert m["role"] == "pm"
    assert len(store.list_members("ucsf-1")) == 1
    audit = store.list_audit("ucsf-1")
    assert [a["action"] for a in audit] == ["role_changed", "member_added", "project_created"]
    with pytest.raises(ValueError):
        store.upsert_member("ucsf-1", "a@nyase.com", "admin", "x@nyase.com")


def test_member_role_matches_alias_and_links_oid(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "A.B@nyase.com", "pm", "x@nyase.com")
    assert store.member_role("ucsf-1", "oid-1", {"a.b@nyase.com", "ab@nyase.com"},
                             "Ann B") == "pm"
    assert store.member_role("ucsf-1", "oid-1", set()) == "pm"
    assert store.member_role("ucsf-1", "oid-2", {"zz@nyase.com"}) is None
    assert store.member_role("nope-1", "oid-1", set()) is None
    (m,) = store.list_members("ucsf-1")
    assert m["status"] == "Active" and m["name"] == "Ann B"


def test_member_email_match_ignored_when_linked_to_other_oid(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com")
    assert store.member_role("ucsf-1", "o1", {"a@nyase.com"}) == "pm"  # links o1
    assert store.member_role("ucsf-1", "o2", {"a@nyase.com"}) is None
    assert store.memberships("o2", {"a@nyase.com"}) == {}
    assert store.memberships("o1", {"a@nyase.com"}) == {"ucsf-1": "pm"}
    assert store.member_role("ucsf-1", "o1", set()) == "pm"


def test_member_lookup_skips_blank_emails(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com")
    emails = [None, "", "  ", "A@nyase.com"]
    assert store.member_role("ucsf-1", "o1", emails) == "staff"
    assert store.memberships("o1", emails) == {"ucsf-1": "staff"}
    assert store.memberships("o9", [None, ""]) == {}


def test_list_members_shape_has_no_ids(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com")
    (m,) = store.list_members("ucsf-1")
    assert set(m) == {"email", "name", "role", "status", "addedAt", "addedBy"}
    assert m["status"] == "Invited" and m["addedBy"] == "x@nyase.com"
    assert store.list_members("nope-1") == []


def test_memberships(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.create_project("abc-2", "ABC", "acc", "x@nyase.com")
    store.create_project("zzz-3", "ZZZ", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com")
    store.upsert_member("abc-2", "a@nyase.com", "staff", "x@nyase.com")
    store.upsert_member("zzz-3", "other@nyase.com", "pm", "x@nyase.com")
    assert store.memberships("oid-1", {"a@nyase.com"}) == {"ucsf-1": "pm", "abc-2": "staff"}
    assert store.memberships("oid-9", {"nobody@nyase.com"}) == {}


def test_remove_member(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com")
    assert store.remove_member("ucsf-1", "A@nyase.com", "y@nyase.com") is True
    assert store.remove_member("ucsf-1", "a@nyase.com", "y@nyase.com") is False
    assert store.list_members("ucsf-1") == []
    assert store.list_audit("ucsf-1")[0]["action"] == "member_removed"


def test_list_audit_newest_first(store, clock):
    store.add_audit(None, "x@nyase.com", "global_thing", {"k": 1})
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    for i in range(3):
        clock.advance(seconds=1)
        store.add_audit("ucsf-1", "x@nyase.com", f"a{i}", {"i": i})
    log = store.list_audit("ucsf-1", limit=2)
    assert [a["action"] for a in log] == ["a2", "a1"]
    assert log[0]["by"] == "x@nyase.com" and log[0]["detail"] == {"i": 2} and "at" in log[0]
    assert all(a["action"] != "global_thing" for a in store.list_audit("ucsf-1"))


def test_migrate_concurrent_idempotent(pg_store, second_pg_store):
    from backend import db

    pools = [pg_store._pool, second_pg_store._pool]
    errors = []
    barrier = threading.Barrier(2)

    def run(pool):
        try:
            barrier.wait()
            db.migrate(pool)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=run, args=(p,)) for p in pools]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    db.migrate(pools[0])
    with pools[0].connection() as conn:
        rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert [r[0] for r in rows] == [m[0] for m in db.MIGRATIONS]
