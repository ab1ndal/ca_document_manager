"""Store contract tests, run against InMemoryStore and PostgresStore (PG_TEST_DB).

Postgres variants are marked `db` and skip when PG_TEST_DB is unset.
"""
from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from datetime import timedelta

import pytest

from backend.rfi_columns import parse_ts
from backend.errors import AccAuthExpired, AccError, Conflict
from backend.secrets_box import PREFIX, SecretBox, TokenCryptoError, generate_key
from backend.store import OPEN_STATUSES, STALE_SIGNATURE, StoredRfi, ViewDecision
from backend.submittal_revisions import row_key
from tests import fixtures as fx
from tests.fakes import InMemoryStore, force_conditions_mode, force_highlight_source

P = fx.PROJECT_ID
ME = fx.NYA_USER_ID
OTHER = fx.OTHER_USER_ID
# get_rfi_derived's involvement keys before anything marks or groups the RFI (migration 12)
INV0 = {"nyaFirstSeenAt": None, "nyaLastSeenAt": None, "nyaSeenSource": None,
        "nyaSeenAccount": None, "viewGroup": None, "detailStale": False, "openRoundAt": None}


@pytest.fixture(params=["memory_store", pytest.param("pg_store", marks=pytest.mark.db)])
def store(request):
    return request.getfixturevalue(request.param)


def ok(sig="sig"):
    return lambda row: (sig, True)


# ====================================================================== credentials

def test_replace_connection_atomic_and_clears_states(store, clock):
    assert store.get_credentials(P) is None
    assert store.get_acc_identity(P) is None
    state, nonce = store.create_oauth_state(P, "admin-oid", "admin@nya.com")
    t0 = clock()

    v1 = store.replace_connection(P, "at", "rt", 3600, ME, "NYA", email="nya@acc.com",
                                  by="admin@nya.com")
    creds = store.get_credentials(P)
    assert (creds.access_token, creds.refresh_token, creds.expires_at) == (
        "at", "rt", clock() + timedelta(seconds=3600))
    assert isinstance(creds.version, int)
    assert store.get_acc_identity(P) == {
        "user_id": ME, "name": "NYA", "email": "nya@acc.com", "connected": True,
        "version": v1, "connected_at": t0.isoformat(), "connected_by": "admin@nya.com"}
    assert store.consume_oauth_state(state, nonce) is None  # pending states were deleted

    clock.advance(minutes=1)
    v2 = store.replace_connection(P, "at2", "rt2", 60, OTHER, "Other")
    assert v2 > v1
    assert store.get_credentials(P).version > creds.version
    ident = store.get_acc_identity(P)
    assert (ident["user_id"], ident["email"], ident["connected_by"]) == (OTHER, "", "system")
    assert ident["connected_at"] == clock().isoformat()

    state, nonce = store.create_oauth_state(P, "admin-oid", "admin@nya.com")
    v3 = store.clear_connection(P, by="admin@nya.com")
    assert v3 > v2
    assert store.get_credentials(P) is None
    assert store.get_acc_identity(P) == {
        "user_id": OTHER, "name": "Other", "email": "", "connected": False, "version": v3,
        "connected_at": clock().isoformat(), "connected_by": "system"}
    assert store.consume_oauth_state(state, nonce) is None
    actions = [(a["action"], a["by"]) for a in store.list_audit(P)]
    assert actions == [("disconnected", "admin@nya.com"), ("connected", "system"),
                       ("connected", "admin@nya.com")]


def test_replace_connection_without_user_then_identified(store, clock):
    """Connect-before-identify: tokens stored with no platform user; never a candidate user."""
    v1 = store.replace_connection(P, "at", "rt", 3600, None, "", by="admin@nya.com")
    assert store.get_credentials(P).access_token == "at"
    assert store.get_acc_identity(P) is None  # no connected user yet
    assert store.list_audit(P)[0]["action"] == "connected"
    v2 = store.set_connection_user(P, ME, "NYA", "nya@acc.com", "admin@nya.com")
    assert v2 > v1
    ident = store.get_acc_identity(P)
    assert (ident["user_id"], ident["name"], ident["connected"]) == (ME, "NYA", True)


def test_connection_generation_without_identified_user(store, clock):
    """The generation is readable before anyone is identified (0 without any connection)."""
    assert store.connection_generation(P) == 0
    g1 = store.replace_connection(P, "at", "rt", 3600, None, "", by="admin@nya.com")
    assert store.get_acc_identity(P) is None
    assert store.connection_generation(P) == g1
    g2 = store.set_connection_user(P, ME, "NYA", "", "admin@nya.com")
    assert store.connection_generation(P) == g2 == store.get_acc_identity(P)["version"]


def _picked(store, pid=P, platform="plat-a"):
    store.create_project(pid, "Picked", "acc", "admin@nya.com")
    store.set_platform_project(pid, "b.hub", platform, "Plat", "US", "admin@nya.com")
    return pid


def test_set_connection_user_compare_and_set(store, clock):
    """F1: an identity proven before the pick/connection changed is never published."""
    pid = _picked(store, "cas-1")
    store.replace_connection(pid, "at", "rt", 3600, None, "", by="admin@nya.com")
    gen = store.connection_generation(pid)
    audit0 = store.list_audit(pid)
    # the pick changed while identifying -> rejected, nothing written, no audit
    store.set_platform_project(pid, "b.hub", "plat-b", "Plat B", "US", "admin@nya.com")
    audit1 = store.list_audit(pid)
    assert len(audit1) == len(audit0) + 1
    with pytest.raises(ValueError, match="connection_changed"):
        store.set_connection_user(pid, ME, "NYA", "", "admin@nya.com",
                                  expect_platform="plat-a", expect_generation=gen)
    assert store.get_acc_identity(pid) is None
    assert store.list_audit(pid) == audit1
    # the generation moved (another connect/identify) -> rejected
    gen = store.connection_generation(pid)
    store.replace_connection(pid, "at2", "rt2", 3600, None, "", by="admin@nya.com")
    with pytest.raises(ValueError, match="connection_changed"):
        store.set_connection_user(pid, ME, "NYA", "", "admin@nya.com",
                                  expect_platform="plat-b", expect_generation=gen)
    assert store.get_acc_identity(pid) is None
    # unchanged (the "b." prefix is normalized) -> published
    gen = store.connection_generation(pid)
    g = store.set_connection_user(pid, ME, "NYA", "n@acc.com", "admin@nya.com",
                                  expect_platform="b.plat-b", expect_generation=gen)
    assert g > gen and store.get_acc_identity(pid)["user_id"] == ME
    assert store.list_audit(pid)[0]["action"] == "connection_user_set"


def test_replace_connection_compare_and_set(store, clock):
    """F1/F2: a verified (re)connect is stored only when nothing changed while verifying."""
    pid = _picked(store, "cas-2")
    store.replace_connection(pid, "at", "rt", 3600, None, "", by="admin@nya.com")
    store.set_connection_user(pid, ME, "NYA", "", "admin@nya.com")
    gen = store.connection_generation(pid)
    creds, ident = store.get_credentials(pid), store.get_acc_identity(pid)
    state, nonce = store.create_oauth_state(pid, "oid", "admin@nya.com")
    audit0 = store.list_audit(pid)
    for kw in ({"expect_platform": "plat-x", "expect_generation": gen},
               {"expect_platform": "plat-a", "expect_generation": gen - 1}):
        with pytest.raises(ValueError, match="connection_changed"):
            store.replace_connection(pid, "at-b", "rt-b", 3600, OTHER, "Other",
                                     by="admin@nya.com", **kw)
        assert store.get_credentials(pid) == creds
        assert store.get_acc_identity(pid) == ident
        assert store.connection_generation(pid) == gen
        assert store.list_audit(pid) == audit0
    assert store.consume_oauth_state(state, nonce) is not None  # pending states kept
    g = store.replace_connection(pid, "at-b", "rt-b", 3600, OTHER, "Other",
                                 by="admin@nya.com", expect_platform="b.plat-a",
                                 expect_generation=gen)
    assert g > gen and store.get_acc_identity(pid)["user_id"] == OTHER
    assert store.get_credentials(pid).access_token == "at-b"
    # a first connect (no connection row yet) expects generation 0
    pid2 = _picked(store, "cas-3")
    with pytest.raises(ValueError, match="connection_changed"):
        store.replace_connection(pid2, "at", "rt", 3600, ME, "NYA",
                                 expect_platform="plat-a", expect_generation=1)
    assert store.get_credentials(pid2) is None and store.connection_generation(pid2) == 0
    store.replace_connection(pid2, "at", "rt", 3600, ME, "NYA",
                             expect_platform="plat-a", expect_generation=0)
    assert store.get_acc_identity(pid2)["user_id"] == ME


def test_pg_refresh_lock_is_per_project():
    """F6: the in-process refresh lock (held across the token HTTP call) is per project, so
    one hung refresh never stalls the other projects (no database needed)."""
    from backend.pg_store import PostgresStore
    pg = PostgresStore(None)
    a, b = pg._refresh_lock_for("proj-a"), pg._refresh_lock_for("proj-b")
    assert a is pg._refresh_lock_for("proj-a") and a is not b
    held, release = threading.Event(), threading.Event()

    def hung_refresh():
        with a:
            held.set()
            release.wait(5)
    t = threading.Thread(target=hung_refresh)
    t.start()
    assert held.wait(5)
    try:
        assert b.acquire(timeout=1)  # project B's refresh is not blocked by A's
        b.release()
        assert not a.acquire(blocking=False)  # A itself stays serialized
    finally:
        release.set()
        t.join(5)


def test_refresh_locked_newer_version_no_call(store, clock):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    v = store.get_credentials(P).version
    calls = []

    def do_refresh(rt):
        calls.append(rt)
        return {"access_token": "at2", "expires_in": 60}

    # caller holds an older version: someone already refreshed, no call
    assert store.refresh_locked(P, v - 1, do_refresh) == store.get_credentials(P)
    assert calls == []

    clock.advance(seconds=10)
    new = store.refresh_locked(P, v, do_refresh)
    assert calls == ["rt"]
    assert new.version > v
    assert (new.access_token, new.refresh_token) == ("at2", "rt")  # refresh token kept
    assert new.expires_at == clock() + timedelta(seconds=60)
    assert store.get_credentials(P) == new

    # a second caller with the same stale version gets the refreshed credentials
    assert store.refresh_locked(P, v, do_refresh) == new
    assert calls == ["rt"]

    rotated = store.refresh_locked(P, new.version, lambda rt: {
        "access_token": "at3", "refresh_token": "rt3", "expires_in": 60})
    assert (rotated.access_token, rotated.refresh_token) == ("at3", "rt3")

    store.clear_connection(P)
    with pytest.raises(AccAuthExpired):
        store.refresh_locked(P, rotated.version, do_refresh)


def test_refresh_invalid_grant_clears_committed(store, request):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    v = store.get_credentials(P).version

    def do_refresh(rt):
        raise AccAuthExpired()

    with pytest.raises(AccAuthExpired):
        store.refresh_locked(P, v, do_refresh)
    assert store.get_credentials(P) is None  # read on a fresh connection: committed
    ident = store.get_acc_identity(P)
    assert ident["connected"] is False and ident["user_id"] == ME


def test_transient_refresh_error_keeps_credentials(store):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    before = store.get_credentials(P)
    v = before.version

    def do_refresh(rt):
        raise AccError(503, "unavailable")

    with pytest.raises(AccError):
        store.refresh_locked(P, v, do_refresh)
    assert store.get_credentials(P) == before
    assert store.get_acc_identity(P)["connected"] is True


def test_refresh_does_not_bump_generation(store, request):
    """Credentials.version bumps on every credential write; the connection generation
    (identity version) only on replace_connection / clear_connection."""
    gen1 = store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    assert store.get_acc_identity(P)["version"] == gen1
    c1 = store.get_credentials(P)

    c2 = store.refresh_locked(P, c1.version, lambda rt: {"access_token": "a2", "expires_in": 60})
    c3 = store.refresh_locked(P, c2.version, lambda rt: {"access_token": "a3", "expires_in": 60})
    assert c1.version < c2.version < c3.version
    assert store.get_acc_identity(P)["version"] == gen1  # refresh never fences a sync

    gen2 = store.replace_connection(P, "b", "rb", 3600, ME, "NYA")
    assert gen2 > gen1
    c4 = store.get_credentials(P)
    assert c4.version > c3.version  # a reconnect never reuses a credentials version
    assert store.refresh_locked(P, c3.version, lambda rt: pytest.fail("stale")) == c4

    gen3 = store.clear_connection(P)
    assert gen3 > gen2 and store.get_acc_identity(P)["version"] == gen3
    store.replace_connection(P, "c", "rc", 3600, ME, "NYA")
    assert store.get_credentials(P).version > c4.version


# ====================================================================== tokens at rest

def _raw_tokens(store, pid):
    """The stored (access, refresh) values exactly as kept at rest."""
    if isinstance(store, InMemoryStore):
        return store.raw_tokens(pid)
    with store._pool.connection() as conn:
        row = conn.execute("SELECT access_token, refresh_token FROM acc_credentials"
                           " WHERE id = %s", (pid,)).fetchone()
    return tuple(row) if row else None


def _set_raw_tokens(store, pid, access, refresh):
    """Overwrite the stored values as-is (e.g. a legacy plaintext row)."""
    if isinstance(store, InMemoryStore):
        return store.set_raw_tokens(pid, access, refresh)
    with store._pool.connection() as conn:
        conn.execute("UPDATE acc_credentials SET access_token = %s, refresh_token = %s"
                     " WHERE id = %s", (access, refresh, pid))


def _use_box(store, box):
    """Point the store at other keys (as a restart with a changed TOKEN_ENC_KEYS would)."""
    store._box = box


def _connection_snapshot(store, pid):
    return (store.get_credentials(pid), store.connection_generation(pid),
            [a["action"] for a in store.list_audit(pid)])


def test_tokens_are_encrypted_at_rest(store):
    store.replace_connection(P, "at-secret", "rt-secret", 3600, ME, "NYA")
    raw = _raw_tokens(store, P)
    assert all(v.startswith(PREFIX) for v in raw)
    assert not any("secret" in v for v in raw)
    assert raw[0] != raw[1]
    creds = store.get_credentials(P)
    assert (creds.access_token, creds.refresh_token) == ("at-secret", "rt-secret")

    new = store.refresh_locked(P, creds.version, lambda rt: {
        "access_token": "at-2", "refresh_token": "rt-2", "expires_in": 3600})
    assert (new.access_token, new.refresh_token) == ("at-2", "rt-2")
    raw2 = _raw_tokens(store, P)
    assert all(v.startswith(PREFIX) for v in raw2) and raw2 != raw
    assert store.get_credentials(P) == new


def test_legacy_plaintext_tokens_read_and_are_sealed_on_next_write(store):
    store.replace_connection(P, "x", "y", 3600, ME, "NYA")
    _set_raw_tokens(store, P, "at-plain", "rt-plain")  # a row written before encryption
    creds = store.get_credentials(P)
    assert (creds.access_token, creds.refresh_token) == ("at-plain", "rt-plain")
    calls = []

    def do_refresh(rt):
        calls.append(rt)
        return {"access_token": "at-new", "expires_in": 3600}  # refresh token kept

    new = store.refresh_locked(P, creds.version, do_refresh)
    assert calls == ["rt-plain"]
    assert (new.access_token, new.refresh_token) == ("at-new", "rt-plain")
    assert all(v.startswith(PREFIX) for v in _raw_tokens(store, P))
    assert store.get_credentials(P) == new


def test_reseal_tokens_seals_legacy_rows_idempotently(store):
    store.replace_connection(P, "x", "y", 3600, ME, "NYA")
    store.replace_connection("proj-2", "at2", "rt2", 3600, ME, "NYA")
    _set_raw_tokens(store, P, "at-plain", "rt-plain")
    before = _connection_snapshot(store, P)
    other_raw = _raw_tokens(store, "proj-2")

    assert store.reseal_tokens(dry_run=True) == {"rows": 2, "resealed": 1, "unreadable": 0}
    assert _raw_tokens(store, P) == ("at-plain", "rt-plain")  # dry run writes nothing

    assert store.reseal_tokens() == {"rows": 2, "resealed": 1, "unreadable": 0}
    assert all(v.startswith(PREFIX) for v in _raw_tokens(store, P))
    assert _raw_tokens(store, "proj-2") == other_raw  # already current: untouched
    # same tokens, same credential version and generation, nothing audited
    assert _connection_snapshot(store, P) == before
    assert store.reseal_tokens() == {"rows": 2, "resealed": 0, "unreadable": 0}


def test_key_rotation_and_unknown_key(store):
    old, new, stranger = generate_key(), generate_key(), generate_key()
    _use_box(store, SecretBox([old]))
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    before = _connection_snapshot(store, P)

    _use_box(store, SecretBox([new, old]))  # new key first, old still decrypts
    assert _connection_snapshot(store, P) == before
    assert store.reseal_tokens(dry_run=True)["resealed"] == 1
    assert store.reseal_tokens()["resealed"] == 1
    assert store.reseal_tokens()["resealed"] == 0

    _use_box(store, SecretBox([new]))  # the old key can now be dropped
    assert _connection_snapshot(store, P) == before

    _use_box(store, SecretBox([stranger]))
    with pytest.raises(TokenCryptoError) as e:
        store.get_credentials(P)
    sealed = _raw_tokens(store, P)[0]
    assert sealed[len(PREFIX):] not in str(e.value) and new not in str(e.value)
    assert store.reseal_tokens() == {"rows": 1, "resealed": 0, "unreadable": 1}
    with pytest.raises(TokenCryptoError):
        store.refresh_locked(P, before[0].version, lambda rt: pytest.fail("refreshed"))
    _use_box(store, SecretBox([new]))
    assert _connection_snapshot(store, P) == before  # nothing was changed meanwhile


def test_store_without_key_reads_plaintext_but_never_writes(store):
    store.replace_connection(P, "x", "y", 3600, ME, "NYA")
    _set_raw_tokens(store, P, "at-plain", "rt-plain")
    before = _connection_snapshot(store, P)
    _use_box(store, SecretBox())
    assert store.get_credentials(P).access_token == "at-plain"
    with pytest.raises(TokenCryptoError):
        store.replace_connection(P, "at2", "rt2", 3600, ME, "NYA")
    with pytest.raises(TokenCryptoError):  # before calling ACC: its new token would be lost
        store.refresh_locked(P, before[0].version, lambda rt: pytest.fail("refreshed"))
    with pytest.raises(TokenCryptoError):
        store.reseal_tokens()
    assert store.reseal_tokens(dry_run=True)["resealed"] == 0
    assert _connection_snapshot(store, P) == before
    assert _raw_tokens(store, P) == ("at-plain", "rt-plain")


# ====================================================================== oauth state

def test_oauth_state_single_use_expiry_and_nonce(store, clock):
    s, n = store.create_oauth_state(P, "oid-1", "one@nya.com")
    assert isinstance(s, str) and isinstance(n, str) and s != n
    assert store.consume_oauth_state(s, "wrong") is None
    assert store.consume_oauth_state(s, n) is None  # consumed by the mismatching attempt

    s, n = store.create_oauth_state(P, "oid-1", "one@nya.com")
    assert store.consume_oauth_state(s, n) == (P, "oid-1", "one@nya.com", ())
    assert store.consume_oauth_state(s, n) is None

    s, n = store.create_oauth_state(P, "oid-2", "two@nya.com")
    clock.advance(seconds=600)
    assert store.consume_oauth_state(s, n) == (P, "oid-2", "two@nya.com", ())  # at expiry: valid

    s, n = store.create_oauth_state(P, "oid-3", "three@nya.com")
    clock.advance(seconds=601)
    assert store.consume_oauth_state(s, n) is None

    s, n = store.create_oauth_state(P, "oid-4", "four@nya.com")
    assert store.consume_oauth_state(s, "") is None
    assert store.consume_oauth_state("unknown", "x") is None


def test_oauth_state_keeps_both_verified_claims(store):
    """F5: the initiating admin's verified claims (preferred_username and upn) are kept with
    the state, lower-cased and de-duplicated, for the callback's admin re-check."""
    s, n = store.create_oauth_state(P, "oid-1", "Alias@nya.com",
                                    ["Alias@nya.com", " Admin@NYA.com ", "alias@nya.com"])
    assert store.consume_oauth_state(s, n) == (P, "oid-1", "Alias@nya.com",
                                               ("admin@nya.com", "alias@nya.com"))


def test_oauth_state_per_project(store):
    """Connecting (or disconnecting) project A keeps B's pending state; a state without a
    project is never valid."""
    a, b = "proj-a", "proj-b"
    sa, na = store.create_oauth_state(a, "oid-a", "a@nya.com")
    sb, nb = store.create_oauth_state(b, "oid-b", "b@nya.com")
    store.replace_connection(a, "at", "rt", 3600, ME, "NYA")
    assert store.consume_oauth_state(sa, na) is None  # A's pending states were deleted
    sa, na = store.create_oauth_state(a, "oid-a", "a@nya.com")
    store.clear_connection(a)
    assert store.consume_oauth_state(sa, na) is None
    assert store.consume_oauth_state(sb, nb) == (b, "oid-b", "b@nya.com", ())

    s, n = store.create_oauth_state(None, "oid-x", "x@nya.com")
    assert store.consume_oauth_state(s, n) is None


def test_connections_isolated_per_project(store, clock):
    a, b = "proj-a", "proj-b"
    ga = store.replace_connection(a, "at-a", "rt-a", 3600, ME, "NYA", email="nya@acc.com")
    assert store.get_credentials(b) is None and store.get_acc_identity(b) is None
    gb = store.replace_connection(b, "at-b", "rt-b", 3600, OTHER, "Other")
    assert store.get_credentials(a).access_token == "at-a"
    assert store.get_credentials(b).access_token == "at-b"
    assert store.get_acc_identity(a)["user_id"] == ME
    assert store.get_acc_identity(b)["user_id"] == OTHER

    # refreshing A leaves B's credentials and both generations alone
    cb = store.get_credentials(b)
    ca = store.refresh_locked(a, store.get_credentials(a).version,
                              lambda rt: {"access_token": "at-a2", "expires_in": 60})
    assert ca.access_token == "at-a2" and store.get_credentials(b) == cb
    assert store.get_acc_identity(a)["version"] == ga
    assert store.get_acc_identity(b)["version"] == gb

    # disconnecting A keeps B connected
    store.clear_connection(a)
    assert store.get_credentials(a) is None and store.get_credentials(b) == cb
    assert store.get_acc_identity(a)["connected"] is False
    assert store.get_acc_identity(b)["connected"] is True
    with pytest.raises(AccAuthExpired):
        store.refresh_locked(a, ca.version, lambda rt: pytest.fail("no credentials"))

    # an expired refresh token on B disconnects only B (audited as the system)
    def dead(rt):
        raise AccAuthExpired()

    with pytest.raises(AccAuthExpired):
        store.refresh_locked(b, cb.version, dead)
    assert store.get_credentials(b) is None
    assert store.get_acc_identity(b)["connected"] is False
    assert store.list_audit(b)[0]["action"] == "disconnected"
    assert store.list_audit(b)[0]["by"] == "system"


def test_set_connection_user_bumps_generation(store, clock):
    g1 = store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    creds = store.get_credentials(P)
    g2 = store.set_connection_user(P, OTHER, "Other", "other@acc.com", "admin@nya.com")
    assert g2 > g1
    ident = store.get_acc_identity(P)
    assert (ident["user_id"], ident["name"], ident["email"], ident["version"]) == (
        OTHER, "Other", "other@acc.com", g2)
    assert ident["connected"] is True
    assert store.get_credentials(P) == creds  # tokens untouched
    assert store.list_audit(P)[0]["action"] == "connection_user_set"
    with pytest.raises(KeyError):
        store.set_connection_user("nobody", OTHER, "Other", "", "admin@nya.com")


def test_candidate_stamp_uses_row_project_identity(store, clock, rfi_factory):
    a, b = "proj-a", "proj-b"
    store.replace_connection(a, "at", "rt", 3600, ME, "NYA")
    store.replace_connection(b, "at", "rt", 3600, OTHER, "Other")
    mine = rfi_factory(status="open", assignedTo=[{"id": ME}])
    theirs = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    t0 = clock()
    for pid in (a, b):
        store.upsert_search_rows(pid, [mine])
        store.upsert_detail_rows(pid, [theirs])
    assert store.get_rfi(a, mine["id"]).became_candidate_at == t0
    assert store.get_rfi(a, theirs["id"]).became_candidate_at is None
    assert store.get_rfi(b, mine["id"]).became_candidate_at is None
    assert store.get_rfi(b, theirs["id"]).became_candidate_at == t0

    t1 = clock.advance(minutes=1)  # reassigned to B's user: a transition in B only
    store.upsert_search_rows(b, [{**mine, "assignedTo": [{"id": OTHER}]}])
    store.upsert_search_rows(a, [{**mine, "assignedTo": [{"id": OTHER}]}])
    assert store.get_rfi(b, mine["id"]).became_candidate_at == t1
    assert store.get_rfi(a, mine["id"]).became_candidate_at == t0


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
    d1 = store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "sig", ok(), "oid|upn")
    assert d1 == ViewDecision("r1", "inc-3", "accepted", "sig", 1, clock(), "oid|upn")
    with pytest.raises(Conflict):  # "never existed" is no longer true
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", None, "sig", ok(), "oid|upn")

    clock.advance(minutes=1)
    d2 = store.decide_view_atomic(P, "inc-3", "r1", "rejected", 1, "sig", ok(), "oid2|upn2")
    assert (d2.decision, d2.version, d2.decided_at, d2.decided_by) == (
        "rejected", 2, clock(), "oid2|upn2")

    d3 = store.decide_view_atomic(P, "inc-3", "r1", None, 2, "sig", ok(), "oid|upn")
    assert (d3.decision, d3.version) == (None, 3)
    assert store.get_view_decisions(P, "inc-3") == {"r1": d3}  # tombstone kept
    assert store.get_view_decisions(P, "inc-4") == {}
    assert store.get_view_decisions("other-project", "inc-3") == {}

    d4 = store.decide_view_atomic(P, "inc-4", "r1", "accepted", None, "sig", ok(), "oid|upn")
    assert d4.version == 1
    assert store.get_view_decisions(P, "inc-3") == {"r1": d3}
    assert store.get_view_decisions(P, "inc-4") == {"r1": d4}

    with pytest.raises(ValueError):
        store.decide_view_atomic(P, "inc-3", "r1", "maybe", 3, "sig", ok(), "oid|upn")


def test_decision_aba_after_clear(store):
    store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "sig", ok(), "a|a")  # v1
    store.decide_view_atomic(P, "inc-3", "r1", None, 1, "sig", ok(), "a|a")  # clear -> v2
    d3 = store.decide_view_atomic(P, "inc-3", "r1", "accepted", 2, "sig", ok(), "a|a")  # recreate -> v3
    assert d3.version == 3
    with pytest.raises(Conflict):  # a writer still expecting v1
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", 1, "sig", ok(), "b|b")
    with pytest.raises(Conflict):  # nor "no row ever"
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", None, "sig", ok(), "b|b")
    assert store.get_view_decisions(P, "inc-3")["r1"] == d3


def test_decide_view_atomic_rejects_signature_or_ineligible(store, rfi_factory):
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    seen = []

    def evaluate(result):
        def ev(row):
            seen.append(row)
            return result
        return ev

    with pytest.raises(Conflict):
        store.decide_view_atomic(P, "inc-3", r["id"], "accepted", None, "expected", evaluate(("other", True)),
                                 "a|a")
    assert isinstance(seen[-1], StoredRfi) and seen[-1].data["id"] == r["id"]
    with pytest.raises(Conflict):
        store.decide_view_atomic(P, "inc-3", r["id"], "accepted", None, "expected",
                                 evaluate(("expected", False)), "a|a")
    with pytest.raises(Conflict):
        store.decide_view_atomic(P, "inc-3", "missing", "accepted", None, "expected",
                                 evaluate((None, False)), "a|a")
    assert seen[-1] is None
    n = len(seen)
    with pytest.raises(ValueError):
        store.decide_view_atomic(P, "inc-3", r["id"], "bogus", None, "expected",
                                 evaluate(("expected", True)), "a|a")
    assert len(seen) == n  # rejected before evaluating
    assert store.get_view_decisions(P, "inc-3") == {}

    d = store.decide_view_atomic(P, "inc-3", r["id"], "accepted", None, "expected",
                                 evaluate(("expected", True)), "a|a")
    assert d.version == 1


def test_every_decision_write_is_audited_same_tx(store, clock, rfi_factory):
    """P3: the decision table keeps only the last decided_by/at; every accept / reject / clear
    also writes one audit_log row (old -> new) in the same transaction; a refused write
    (Conflict) writes none."""
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    rid = r["id"]

    def decisions_audit():
        return [(a["by"], a["detail"]) for a in reversed(store.list_audit(P))
                if a["action"] == "decision_set"]

    store.decide_view_atomic(P, "inc-3", rid, "accepted", None, "sig", ok(), "a|a")
    store.decide_view_atomic(P, "inc-3", rid, "rejected", 1, "sig", ok(), "b|b")
    store.decide_view_atomic(P, "inc-3", rid, None, 2, "sig", ok(), "a|a")
    store.decide_view_atomic(P, "inc-4", rid, "accepted", None, "v", ok("v"), "c|c")
    with pytest.raises(Conflict):  # stale version: nothing written, nothing audited
        store.decide_view_atomic(P, "inc-4", rid, "rejected", None, "v", ok("v"), "c|c")
    with pytest.raises(Conflict):  # refused evaluate: nothing audited either
        store.decide_view_atomic(P, "inc-3", rid, "accepted", 3, "sig", ok("other"), "a|a")

    assert decisions_audit() == [
        ("a|a", {"view": "inc-3", "rfi": rid, "from": None, "to": "accepted"}),
        ("b|b", {"view": "inc-3", "rfi": rid, "from": "accepted", "to": "rejected"}),
        ("a|a", {"view": "inc-3", "rfi": rid, "from": "rejected", "to": None}),
        ("c|c", {"view": "inc-4", "rfi": rid, "from": None, "to": "accepted"}),
    ]
    assert all(a["action"] != "decision_set" for a in store.list_audit("other-project"))


# ====================================================================== rfis

def test_rfi_versions_move_with_row_and_derived_writes(store, clock, rfi_factory):
    """T8: `rfi_versions` / `rfi_rows_versioned` (incremental view builds re-read only rows
    whose version moved). Not asserted: whether an identical-content write keeps the version
    (the stores differ there; only "a change moves it" is the contract)."""
    a, b, c = (rfi_factory(status="open") for _ in range(3))
    store.upsert_detail_rows(P, [a, b, c])
    v0 = store.rfi_versions(P)
    assert set(v0) == {a["id"], b["id"], c["id"]}
    assert all(isinstance(v, str) and v for v in v0.values())
    assert store.rfi_versions(P) == v0  # stable across reads
    assert store.rfi_versions("other-project") == {}

    # rows read with their version: as rfi_versions lists them; ids filter; ids=[] -> {}
    rows = store.rfi_rows_versioned(P, None)
    assert {rid: v for rid, (v, _, _) in rows.items()} == v0
    assert all(isinstance(row, StoredRfi) and row.data["id"] == rid
               and isinstance(in_scope, bool) for rid, (_, row, in_scope) in rows.items())
    some = store.rfi_rows_versioned(P, [a["id"], "missing"])
    assert set(some) == {a["id"]} and some[a["id"]][0] == v0[a["id"]]
    assert store.rfi_rows_versioned(P, []) == {}

    # a changed row moves its version only
    clock.advance(minutes=1)
    store.upsert_detail_rows(P, [dict(a, title="changed", updatedAt=fx.iso(clock()))])
    v1 = store.rfi_versions(P)
    assert v1[a["id"]] != v0[a["id"]]
    assert (v1[b["id"]], v1[c["id"]]) == (v0[b["id"]], v0[c["id"]])
    assert store.rfi_rows_versioned(P, [a["id"]])[a["id"]][0] == v1[a["id"]]

    # a derived-row write (history-inaccessible mark) moves that RFI's version
    clock.advance(minutes=1)
    store.set_history_inaccessible(P, [b["id"]])
    v2 = store.rfi_versions(P)
    assert v2[b["id"]] != v1[b["id"]]
    assert (v2[a["id"]], v2[c["id"]]) == (v1[a["id"]], v1[c["id"]])

    # deleted rows are omitted by both reads
    store.mark_deleted(P, {c["id"]})
    assert set(store.rfi_versions(P)) == {a["id"], b["id"]}
    assert set(store.rfi_rows_versioned(P, None)) == {a["id"], b["id"]}
    assert store.rfi_rows_versioned(P, [c["id"]]) == {}


def test_full_versioned_reads_page_through_a_cursor(store, clock, rfi_factory, monkeypatch):
    """A full read (`ids=None`) of `rfi_rows_versioned` / `item_rows_versioned` is FETCHed in
    pages from a server-side cursor (each page its own statement under statement_timeout)
    and answers exactly what the one-statement read by ids answers."""
    if not hasattr(store, "_pool"):
        pytest.skip("Postgres paging")
    import psycopg

    from backend import pg_store

    rfis = [rfi_factory(status="open") for _ in range(7)]
    store.upsert_detail_rows(P, rfis)
    _sub_store(store)
    sids = [f"s{i}" for i in range(5)]
    store.upsert_submittals(P, [_sub(i, number=i, parties=[BALL_NYA], took_part=True,
                                     group=1, revisions=[_rv(0, cur=False, mark=clock(), group=1),
                                                         _rv(1, mark=clock(), group=1)])
                                for i in sids], now=clock())
    monkeypatch.setattr(pg_store, "FULL_READ_PAGE_ROWS", 2)
    fetches = []
    real = psycopg.ServerCursor.fetchmany

    def counting(self, size=0):
        page = real(self, size)
        fetches.append(len(page))
        return page

    monkeypatch.setattr(psycopg.ServerCursor, "fetchmany", counting)
    full = store.rfi_rows_versioned(P, None)
    assert fetches == [2, 2, 2, 1, 0]
    assert full == store.rfi_rows_versioned(P, [r["id"] for r in rfis])
    assert store.item_rows_versioned(P, "rfi", None) == full
    fetches.clear()
    subs = store.item_rows_versioned(P, "submittal", None)
    assert fetches == [2, 2, 1, 0, 2, 2, 2, 2, 2, 0]  # 5 items, then 10 revision rows
    assert len(subs) == 10
    assert subs == store.item_rows_versioned(P, "submittal", list(subs))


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

    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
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




def test_get_rfis_bulk(store, rfi_factory):
    a, b, gone = rfi_factory(status="open"), rfi_factory(status="closed"), rfi_factory()
    store.upsert_search_rows(P, [a, b, gone])
    store.upsert_detail_rows(P, [a])
    store.mark_deleted(P, {gone["id"]})
    got = store.get_rfis(P, [a["id"], b["id"], gone["id"], "missing"])
    assert got == {r["id"]: store.get_rfi(P, r["id"]) for r in (a, b, gone)}
    assert got[gone["id"]].deleted_at is not None and got[a["id"]].has_detail
    assert store.get_rfis(P, []) == {} and store.get_rfis("other-project", [a["id"]]) == {}


def _found(store, number, project=P, **kw):
    return [(kind, row.data["customIdentifier"]) for kind, row in
            store.find_rfis_by_number(project, number, **kw)]


def test_find_rfis_by_number(store):
    idents = ["02027", "02027.1", "02020", "02021", "02029", "2027A", "00202", "1"]
    rows = {i: fx.make_rfi(customIdentifier=i, status="closed") for i in idents}
    store.upsert_search_rows(P, list(rows.values()))
    # exact first (leading zeros optional), then the same number with a suffix
    assert _found(store, "02027") == [("exact", "02027"), ("suffix", "02027.1")]
    assert _found(store, "2027") == [("exact", "02027"), ("suffix", "02027.1")]
    assert _found(store, " 002027.1 ") == [("exact", "02027.1")]
    assert _found(store, "202") == [("exact", "00202")]  # 00202 is RFI 202
    assert _found(store, "2027a") == [("exact", "2027A")]  # case-insensitive
    # a zero-led text shorter than the stored number is the start of a number, not RFI 202:
    # prefix matches, shortest first, then byte order
    assert _found(store, "0202") == [("prefix", "00202"), ("prefix", "02020"),
                                     ("prefix", "02021"), ("prefix", "02027"),
                                     ("prefix", "02029"), ("prefix", "2027A"),
                                     ("prefix", "02027.1")]
    assert _found(store, "9") == []
    # LIKE wildcards in the text are literal
    assert _found(store, "202_") == [] and _found(store, "20%") == []
    row = store.find_rfis_by_number(P, "02027")[0][1]
    assert row == store.get_rfi(P, rows["02027"]["id"])


def test_find_rfis_by_number_limit_deleted_and_other_project(store):
    many = [fx.make_rfi(customIdentifier=f"3{n:03d}") for n in range(15)]
    store.upsert_search_rows(P, many)
    found = _found(store, "3")
    assert len(found) == 10 and found[:2] == [("prefix", "3000"), ("prefix", "3001")]
    assert len(_found(store, "3", limit=3)) == 3
    gone, theirs = fx.make_rfi(customIdentifier="04444"), fx.make_rfi(customIdentifier="04444")
    store.upsert_search_rows(P, [gone])
    store.mark_deleted(P, {gone["id"]})
    store.upsert_search_rows("other-project", [theirs])
    assert _found(store, "4444") == []
    assert _found(store, "4444", project="other-project") == [("exact", "04444")]
    blank = fx.make_rfi(customIdentifier=None)
    store.upsert_search_rows(P, [blank])
    assert blank["id"] not in [r.data["id"] for _, r in store.find_rfis_by_number(P, "3")]


def test_mark_history_stale(store, rfi_factory):
    from datetime import datetime, timezone
    when = datetime(2026, 3, 3, tzinfo=timezone.utc)
    read, never, crawled, gone = (rfi_factory(status="open") for _ in range(4))
    store.upsert_search_rows(P, [read, never, crawled, gone])
    store.set_activity_log(P, {read["id"]: ("sig-1", when, [{"id": "e1", "model": "rfi"}])})
    store.set_crawl_signatures(P, {crawled["id"]: "2|t", read["id"]: "1|t"})
    assert store.stale_history_ids(P) == set()
    store.mark_history_stale(P, [read["id"], never["id"], gone["id"]])
    store.mark_deleted(P, {gone["id"]})
    assert store.stale_history_ids(P) == {read["id"], never["id"]}  # live only
    assert store.get_history_signatures(P, [read["id"]])[read["id"]][0] == STALE_SIGNATURE
    assert store.get_rfi_derived(P, [read["id"]])[read["id"]]["receivedAt"] == when  # kept
    assert store.get_rfi_history(P, read["id"])["activity"] == [{"id": "e1", "model": "rfi"}]
    crawl = store.get_crawl_signatures(P)
    assert crawl[read["id"]] == STALE_SIGNATURE and crawl[crawled["id"]] == "2|t"
    assert never["id"] not in crawl  # never crawled: nothing to mark
    store.mark_history_stale(P, [])
    # a successful read clears it
    store.set_activity_log(P, {read["id"]: ("sig-2", when, [])})
    store.set_activity_log(P, {never["id"]: ("sig-3", None, [])})
    store.set_crawl_signatures(P, {read["id"]: "1|t"})
    assert store.stale_history_ids(P) == set()
    assert store.stale_history_ids("other-project") == set()


def test_mark_history_stale_without_attachments(store, rfi_factory):
    """`attachments=False` marks the activity log stale only: the attachment crawl signature
    is kept (a change such as assignedTo cannot touch the folder)."""
    a = rfi_factory(status="open")
    store.upsert_search_rows(P, [a])
    store.set_activity_log(P, {a["id"]: ("sig-1", None, [])})
    store.set_crawl_signatures(P, {a["id"]: "2|t"})
    assert store.stale_history_ids(P) == set()
    store.mark_history_stale(P, [a["id"]], attachments=False)
    assert store.get_history_signatures(P, [a["id"]])[a["id"]][0] == STALE_SIGNATURE
    assert store.get_crawl_signatures(P)[a["id"]] == "2|t"
    assert store.stale_history_ids(P) == {a["id"]}
    store.mark_history_stale(P, [a["id"]])  # default: the crawl too
    assert store.get_crawl_signatures(P)[a["id"]] == STALE_SIGNATURE


def test_mark_deleted_and_undelete(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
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
    from datetime import datetime as _dt, timezone as _tz
    clock.set(_dt(2026, 11, 25, 20, 0, tzinfo=_tz.utc))  # 12:00 PT: inside the sync hours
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


def test_set_last_seen_returns_previous_and_stored(store, clock):
    c1 = clock().replace(microsecond=123456)
    assert store.set_last_seen(P, "oid", "INC 3", c1) == (None, c1)
    c2 = c1 + timedelta(minutes=5)
    assert store.set_last_seen(P, "oid", "INC 3", c2) == (c1, c2)
    c0 = c1 - timedelta(hours=1)  # backwards: nothing moves
    assert store.set_last_seen(P, "oid", "INC 3", c0) == (c2, c2)
    assert store.get_last_seen(P, "oid", "INC 3") == c2
    # the client echoes the ISO string: it must round-trip microsecond-exact
    assert parse_ts(c2.isoformat()) == store.get_last_seen(P, "oid", "INC 3")


def test_undo_last_seen_restores_previous(store, clock):
    c1 = clock()
    c2 = c1 + timedelta(minutes=5, microseconds=7)
    store.set_last_seen(P, "oid", "INC 3", c1)
    previous, stored = store.set_last_seen(P, "oid", "INC 3", c2)
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=stored, previous=previous) is True
    assert store.get_last_seen(P, "oid", "INC 3") == c1
    # a second undo with the same values finds a different mark: nothing changes
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=stored, previous=previous) is False
    assert store.get_last_seen(P, "oid", "INC 3") == c1


def test_undo_last_seen_without_previous_removes_mark(store, clock):
    previous, stored = store.set_last_seen(P, "oid", "INC 3", clock())
    assert previous is None
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=stored, previous=None) is True
    assert store.get_last_seen(P, "oid", "INC 3") is None
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=stored, previous=None) is False


def test_undo_last_seen_refused_when_mark_moved(store, clock):
    a = clock()
    b = a + timedelta(minutes=1)
    prev_a, stored_a = store.set_last_seen(P, "oid", "INC 3", a)
    store.set_last_seen(P, "oid", "INC 3", b)  # another tab moved it on
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=stored_a, previous=prev_a) is False
    assert store.get_last_seen(P, "oid", "INC 3") == b


def test_undo_last_seen_never_moves_forward(store, clock):
    a = clock()
    store.set_last_seen(P, "oid", "INC 3", a)
    later = a + timedelta(hours=1)
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=a, previous=later) is False
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=a, previous=a) is False
    assert store.get_last_seen(P, "oid", "INC 3") == a


def test_undo_last_seen_other_user_untouched(store, clock):
    a = clock()
    store.set_last_seen(P, "oid", "INC 3", a)
    store.set_last_seen(P, "oid2", "INC 3", a)
    store.set_last_seen("other-project", "oid", "INC 3", a)
    assert store.undo_last_seen(P, "oid", "INC 3", cutoff=a, previous=None) is True
    assert store.get_last_seen(P, "oid2", "INC 3") == a
    assert store.get_last_seen("other-project", "oid", "INC 3") == a
    assert store.get_last_seen(P, "oid", "INC 4") is None


@pytest.mark.db
def test_first_mark_survives_a_concurrent_mark_and_undo(pg_store, clock, monkeypatch):
    """Our INSERT loses to a concurrent first mark, which is undone (deleted) before we read
    it back: the mark is inserted again (previous None), never a crash."""
    from contextlib import contextmanager

    real_tx = pg_store._tx
    t = clock()
    key = (P, "oid", "INC 3")

    def other(sql):
        with pg_store._pool.connection() as c:  # its own transaction, committed on exit
            c.execute(sql, (*key, t - timedelta(minutes=5)) if "%s, %s, %s, %s" in sql
                      else key)

    class Conn:
        def __init__(self, conn):
            self._conn, self._step = conn, 0

        def execute(self, sql, *args):
            if sql.startswith("INSERT INTO user_visits") and self._step == 0:
                self._step = 1
                other("INSERT INTO user_visits (project_id, user_oid, view, last_seen_at)"
                      " VALUES (%s, %s, %s, %s)")  # the concurrent first mark commits
                out = self._conn.execute(sql, *args)  # loses: DO NOTHING
                other("DELETE FROM user_visits"  # ... and its Undo deletes it
                      " WHERE project_id = %s AND user_oid = %s AND view = %s")
                return out
            return self._conn.execute(sql, *args)

    @contextmanager
    def tx():
        with real_tx() as conn:
            yield Conn(conn)

    monkeypatch.setattr(pg_store, "_tx", tx)
    assert pg_store.set_last_seen(P, "oid", "INC 3", t) == (None, t)
    monkeypatch.setattr(pg_store, "_tx", real_tx)
    assert pg_store.get_last_seen(P, "oid", "INC 3") == t


@pytest.mark.db
def test_concurrent_first_marks_never_both_report_none(pg_store, clock):
    """Two first marks at once: only one may report previous=None; the other's previous is
    the winner's mark, so its Undo restores that mark instead of deleting the row."""
    from backend import pg_store as pg_store_mod

    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    t = clock()
    cutoffs = [t, t + timedelta(seconds=1)]
    barrier = threading.Barrier(2)
    results: list = [None, None]
    errors: list = []

    def mark(i, store):
        try:
            barrier.wait(timeout=10)
            results[i] = store.set_last_seen(P, "oid", "INC 3", cutoffs[i])
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)

    threads = [threading.Thread(target=mark, args=(i, s))
               for i, s in enumerate((pg_store, second))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    assert not errors
    nones = [r for r in results if r[0] is None]
    assert len(nones) == 1
    winner = nones[0]
    loser = next(r for r in results if r is not winner)
    assert loser[0] == winner[1]
    undoable = loser[1] > loser[0]  # the loser moved the winner's mark on
    assert pg_store.undo_last_seen(P, "oid", "INC 3", cutoff=loser[1],
                                   previous=loser[0]) is undoable
    assert pg_store.get_last_seen(P, "oid", "INC 3") == winner[1]  # never deleted


# ====================================================================== locks (both)

def test_sync_lock_basic(store):
    with store.try_sync_lock(P) as lock:
        assert lock is not None and lock.alive()
        with store.try_sync_lock(P) as again:
            assert again is None
    with store.try_sync_lock(P) as lock:
        assert lock is not None
    with store.try_sync_lock(P, timeout=0.5) as lock:  # an explicit checkout timeout is accepted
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


def test_fill_people_companies_only_fills_missing(store):
    """Only a missing company of a stored person: the name, its rank and a known company
    stay; unknown ids and blanks ignored; a repeat writes nothing (generation unchanged)."""
    store.merge_people(P, {"A1": "Ann", "B1": "Bo"}, "activity", companies={"B1": "Bo Co"})
    assert store.fill_people_companies(P, {"A1": "Acme", "B1": "Other", "Z9": "Nobody",
                                           "": "x"}) == 1
    assert store.get_people(P) == {"A1": "Ann", "B1": "Bo"}
    assert store.get_companies(P) == {"A1": "Acme", "B1": "Bo Co"}
    # the name's rank is untouched: an equal-rank source still renames
    assert store.merge_people(P, {"A1": "Ann Lee"}, "activity") == 1
    gen = store.view_generation(P)
    assert store.fill_people_companies(P, {"A1": "Acme"}) == 0
    assert store.fill_people_companies(P, {}) == 0
    assert store.view_generation(P) == gen
    assert store.fill_people_companies("other-project", {"A1": "Acme"}) == 0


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
    v2 = {"receivedAtV2": None, "receivedDefHash": None, "attachmentFiles": None, **INV0}
    assert got["r1"] == {"receivedAt": t1, "attachmentNames": ["SSK-01.pdf", "a.pdf"], **v2}
    assert got["r2"] == {"receivedAt": None, "attachmentNames": [], **v2}
    assert got["r3"] == {"receivedAt": None, "attachmentNames": ["b.pdf"], **v2}
    assert "nope" not in got
    assert store.get_activity_signatures(P, ids=["r1", "r3"]) == {"r1": "u1b"}
    store.set_attachment_names(P, {"r1": []})
    assert store.get_rfi_derived(P, ["r1"])["r1"]["attachmentNames"] == []
    assert store.get_rfi_derived(P, []) == {}
    assert store.get_rfi_derived("other-project", ["r1"]) == {}
    many = {f"x{i}": (f"s{i}", None) for i in range(1100)}
    store.set_activity_results(P, many)
    assert len(store.get_activity_signatures(P)) == 1102  # r1, r2 + 1100


def test_attachment_files(store):
    """Per-file records (real name, response tie) are stored next to the folder names; a
    names-only write clears them (they described another listing)."""
    files = [{"file": "5c84c8fa-0392-4b0b-a175-59178229cd8c.pdf", "name": "RFI-5369-NYA SSK.pdf",
              "kind": "response", "responseId": "resp-1", "createdBy": "U1",
              "createdAt": None},
             {"file": "L2 HSS support.pdf", "name": None, "kind": None, "responseId": None,
              "createdBy": None, "createdAt": None}]
    store.set_attachment_names(P, {"r1": [f["file"] for f in files], "r2": ["a.pdf"]},
                               files={"r1": files})
    got = store.get_rfi_derived(P, ["r1", "r2"])
    assert got["r1"]["attachmentNames"] == [f["file"] for f in files]
    assert got["r1"]["attachmentFiles"] == files
    assert got["r2"]["attachmentFiles"] is None
    store.set_activity_results(P, {"r1": ("u1", None)})  # other writes keep them
    assert store.get_rfi_derived(P, ["r1"])["r1"]["attachmentFiles"] == files
    store.set_attachment_names(P, {"r1": ["b.pdf"]})
    assert store.get_rfi_derived(P, ["r1"])["r1"] == {
        "receivedAt": None, "attachmentNames": ["b.pdf"], "receivedAtV2": None,
        "receivedDefHash": None, "attachmentFiles": None, **INV0}
    assert store.get_rfi_derived("other-project", ["r1"]) == {}


def test_history_signatures_treat_old_format_log_as_unread(store):
    a, b, c = "old-a", "new-b", "old-c"
    store.set_activity_log(P, {a: ("sig-a", None, [{"id": "1", "verb": "create"}]),
                               c: ("sig-c", None, [{"id": "1", "model": "rfi"}, {"id": "2"}])})
    store.set_rfi_comments(P, {a: ("c", [])})
    store.set_activity_log(P, {b: ("sig-b", None, [{"id": "1", "model": "rfi"}])})
    assert store.get_history_signatures(P, [a, b, c]) == {a: (None, "c"), b: ("sig-b", None)}
    # the stored entries themselves are kept
    assert store.get_rfi_history(P, a)["activity"] == [{"id": "1", "verb": "create"}]


def test_activity_log_and_comments_history(store):
    t1 = parse_ts("2026-01-02T03:04:05Z")
    assert store.get_history_signatures(P, ["r1"]) == {}
    assert store.get_rfi_history(P, "r1") == {"activity": None, "comments": None}
    acts = [{"id": "a1", "published": "2026-01-01T00:00:00Z", "verb": "create", "model": "rfi",
             "actor": {"id": "U1", "displayName": "Ann"}, "differences": [],
             "rfi": {"title": "T é"}}]
    store.set_activity_log(P, {"r1": ("u1", t1, acts), "r2": ("u2", None, [])})
    assert store.get_activity_signatures(P, ids=["r1", "r2"]) == {"r1": "u1", "r2": "u2"}
    assert store.get_rfi_derived(P, ["r1"])["r1"]["receivedAt"] == t1
    assert store.get_rfi_history(P, "r1") == {"activity": acts, "comments": None}
    assert store.get_rfi_history(P, "r2") == {"activity": [], "comments": None}
    assert store.get_history_signatures(P, ["r1", "r2", "x"]) == {
        "r1": ("u1", None), "r2": ("u2", None)}
    # a signature written without entries (legacy path) is not a stored log
    store.set_activity_results(P, {"r3": ("u3", None)})
    assert store.get_history_signatures(P, ["r3"]) == {}
    # set_activity_results keeps stored entries
    store.set_activity_results(P, {"r1": ("u1", t1)})
    assert store.get_rfi_history(P, "r1")["activity"] == acts
    comments = [{"id": "c1", "body": "Looks fine", "createdBy": "U2",
                 "createdAt": "2026-01-03T00:00:00Z", "source": "web"}]
    store.set_rfi_comments(P, {"r1": ("u1|1", comments), "r4": ("u4|0", [])})
    assert store.get_history_signatures(P, ["r1", "r4"]) == {
        "r1": ("u1", "u1|1"), "r4": (None, "u4|0")}
    assert store.get_rfi_history(P, "r1") == {"activity": acts, "comments": comments}
    assert store.get_rfi_history(P, "r4") == {"activity": None, "comments": []}
    # replaced when re-read
    acts2 = acts + [{"id": "a2", "published": "2026-01-05T00:00:00Z", "verb": "update",
                     "model": "rfi"}]
    store.set_activity_log(P, {"r1": ("u1b", None, acts2)})
    store.set_rfi_comments(P, {"r1": ("u1b|0", [])})
    assert store.get_rfi_history(P, "r1") == {"activity": acts2, "comments": []}
    assert store.get_rfi_derived(P, ["r1"])["r1"]["receivedAt"] is None
    # attachment names and other projects untouched
    store.set_attachment_names(P, {"r1": ["a.pdf"]})
    assert store.get_rfi_history(P, "r1")["activity"] == acts2
    assert store.get_rfi_history("other-project", "r1") == {"activity": None, "comments": None}
    assert store.get_history_signatures("other-project", ["r1"]) == {}
    assert store.get_history_signatures(P, []) == {}
    store.set_activity_log(P, {})
    store.set_rfi_comments(P, {})
    many = {f"x{i}": (f"s{i}", None, [{"id": i, "model": "rfi"}]) for i in range(1100)}
    store.set_activity_log(P, many)
    store.set_rfi_comments(P, {k: (v[0], []) for k, v in many.items()})
    sigs = store.get_history_signatures(P, list(many))
    assert len(sigs) == 1100 and sigs["x7"] == ("s7", "s7")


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


def test_list_custom_attributes_live_only(store):
    attrs = [{"id": "a1", "values": ["x"]}]
    r1 = fx.make_rfi(customIdentifier="001", customAttributes=attrs)
    r2 = fx.make_rfi(customIdentifier="002", customAttributes=attrs)
    r3 = fx.make_rfi(customIdentifier="003")
    r3.pop("customAttributes", None)
    store.upsert_detail_rows(P, [r1, r2, r3])
    store.mark_deleted(P, {r1["id"]})
    got = sorted(store.list_custom_attributes(P))
    assert got == [("002", attrs), ("003", [])]
    assert store.list_custom_attributes("other-project") == []


def test_rfi_data_version_moves_only_on_row_writes(store, clock):
    v0 = store.get_rfi_data_version(P)
    r1, r2 = fx.make_rfi(), fx.make_rfi()
    clock.advance(seconds=1)
    store.upsert_detail_rows(P, [r1, r2])
    v1 = store.get_rfi_data_version(P)
    assert v1 != v0
    clock.advance(seconds=1)
    assert store.upsert_detail_rows(P, [r1, r2]) == 0  # unchanged data: nothing written
    assert store.upsert_search_rows(P, [{"id": r1["id"], "title": r1["title"]}]) == 0
    assert store.get_rfi_data_version(P) == v1
    clock.advance(seconds=1)
    store.upsert_detail_rows(P, [{**r1, "title": "changed"}])
    v2 = store.get_rfi_data_version(P)
    assert v2 != v1
    clock.advance(seconds=1)
    store.mark_deleted(P, {r2["id"]})
    v3 = store.get_rfi_data_version(P)
    assert v3 != v2
    clock.advance(seconds=1)
    store.mark_deleted(P, {r2["id"]})  # already deleted: no write
    assert store.get_rfi_data_version(P) == v3
    clock.advance(seconds=1)
    store.upsert_detail_rows(P, [r2])  # comes back
    assert store.get_rfi_data_version(P) != v3
    assert store.get_rfi_data_version("other-project") == store.get_rfi_data_version("none")


def test_view_generation_moves_on_view_input_writes_only(store, clock):
    from tests.test_views_conditions import BY
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = fx.make_rfi()
    store.upsert_detail_rows(P, [r])
    seen = {store.view_generation(P)}

    def moved(label):
        g = store.view_generation(P)
        assert g not in seen, label
        seen.add(g)

    # reads never move it
    g = store.view_generation(P)
    store.get_rfi(P, r["id"]), store.get_project(P), store.list_views(P, "rfi", None)
    store.get_rfi_derived(P, [r["id"]]), store.view_rows(P, None), store.sync_health(P)
    assert store.view_generation(P) == g
    # writes views never read never move it
    _, stored = store.set_last_seen(P, "oid-1", "inc-3", clock())
    assert store.undo_last_seen(P, "oid-1", "inc-3", cutoff=stored, previous=None)
    store.start_sync(P, "incremental")
    store.heartbeat(P, "incremental")
    store.finish_sync(P, "incremental", "ok", {}, [], None, clock())
    store.add_audit(P, BY, "x", {})
    store.set_crawl_signatures(P, {r["id"]: "sig"})
    assert store.view_generation(P) == g
    # every view input moves it
    clock.advance(seconds=1)
    store.upsert_detail_rows(P, [{**r, "title": "changed"}])
    moved("rfi data")
    store.set_activity_log(P, {r["id"]: ("s1", None, [])})
    moved("derived row")
    store.set_config(P, "rfi_types", {"t": "Type"})
    moved("config")
    v = store.get_settings_doc(P, "tag_sets:rfi")["version"]
    store.put_settings_doc(P, "tag_sets:rfi", [fx.LEGACY_TAG_SET], v, BY)
    moved("settings doc")
    view = store.create_view(P, "rfi", fx.legacy_view(3), BY)
    moved("view")
    store.decide_view_atomic(P, view["id"], r["id"], "accepted", None, "sig",
                             lambda _rfi: ("sig", True), BY)
    moved("view decision")
    store.set_conditions_mode(P, "conditions", BY)
    moved("project row")
    store.merge_people(P, {"u1": "Una"}, "activity")
    moved("people")
    store.mark_deleted(P, {r["id"]})
    moved("deleted")
    assert store.view_generation(P) == store.view_generation(P)


def test_history_bookkeeping_keeps_view_generation(store, clock):
    """Attempt stamps live outside the view inputs; re-marking an already inaccessible RFI
    writes nothing. Only a change of the mark (set from none, cleared) moves the generation."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = fx.make_rfi()
    store.upsert_detail_rows(P, [r])
    g = store.view_generation(P)
    store.set_history_attempted(P, [r["id"]])
    assert store.history_attempted(P, [r["id"]]) == {r["id"]: clock()}
    clock.advance(minutes=10)
    store.set_history_attempted(P, [r["id"], "never-stored"])
    assert store.history_attempted(P, [r["id"]]) == {r["id"]: clock()}
    assert store.view_generation(P) == g
    store.set_history_inaccessible(P, [r["id"]])  # a new mark is a view input change
    marked = store.get_rfi(P, r["id"]).history_inaccessible_at
    assert marked == clock()
    assert store.view_generation(P) != g
    g = store.view_generation(P)
    clock.advance(minutes=10)
    store.set_history_inaccessible(P, [r["id"]])  # already marked: no write
    assert store.view_generation(P) == g
    assert store.get_rfi(P, r["id"]).history_inaccessible_at == marked
    store.set_activity_log(P, {r["id"]: ("s1", None, [])})  # a read clears the mark
    assert store.get_rfi(P, r["id"]).history_inaccessible_at is None
    assert store.view_generation(P) != g


def test_prewarm_recents_config_keeps_view_generation(store, clock):
    """The view pre-warm's stored recents are no view input: writing them (changed or not)
    leaves view_generation unchanged; an ordinary config key still moves it."""
    from backend.store import PREWARM_RECENT_KEY, VIEW_GENERATION_SKIP_CONFIG

    assert PREWARM_RECENT_KEY in VIEW_GENERATION_SKIP_CONFIG
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    g = store.view_generation(P)
    value = {"v": 1, "groups": [{"view": "inc-3", "group": "closed", "fields": None,
                                 "at": 1800000000}]}
    store.set_config(P, PREWARM_RECENT_KEY, value)
    store.set_config(P, PREWARM_RECENT_KEY, value)
    store.set_config(P, PREWARM_RECENT_KEY, {**value, "groups": []})
    assert store.view_generation(P) == g
    assert store.get_config(P, PREWARM_RECENT_KEY) == {**value, "groups": []}
    store.set_config(P, "locations", {"a": "b"})
    assert store.view_generation(P) != g


def test_item_kind_check_config_keeps_view_generation(store, clock):
    """The document-type read checks (`item_kind_check:<kind>`) are no view input: writing
    them moves neither the RFI nor the submittal generation."""
    from backend.store import VIEW_GENERATION_SKIP_CONFIG

    for key in ("item_kind_check:rfi", "item_kind_check:submittal"):
        assert key in VIEW_GENERATION_SKIP_CONFIG
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    g_rfi = store.view_generation(P)
    g_sub = store.view_generation(P, "submittal")
    store.set_config(P, "item_kind_check:rfi", {"ok": True, "code": None, "at": "t1"})
    store.set_config(P, "item_kind_check:submittal",
                     {"ok": False, "code": "submittals_forbidden", "at": "t2"})
    assert store.view_generation(P) == g_rfi
    assert store.view_generation(P, "submittal") == g_sub


def test_token_refresh_keeps_view_generation(store, clock):
    """The hourly ACC token refresh is no view input (the views read the identity, not the
    tokens): it leaves view_generation unchanged, so built views and memos stay warm. A
    reconnect, a disconnect and a refresh that finds the token dead (disconnects) move it."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    g = store.view_generation(P)
    v = store.get_credentials(P).version
    clock.advance(seconds=10)
    new = store.refresh_locked(P, v, lambda rt: {"access_token": "at2", "refresh_token": "rt2",
                                                 "expires_in": 3600})
    store.refresh_locked(P, new.version, lambda rt: {"access_token": "at3", "expires_in": 60})
    assert store.view_generation(P) == g
    store.replace_connection(P, "at4", "rt4", 3600, ME, "NYA")  # reconnect
    assert store.view_generation(P) != g
    g = store.view_generation(P)
    store.clear_connection(P)
    assert store.view_generation(P) != g
    store.replace_connection(P, "at5", "rt5", 3600, ME, "NYA")
    g = store.view_generation(P)

    def dead(rt):
        raise AccAuthExpired()

    with pytest.raises(AccAuthExpired):
        store.refresh_locked(P, store.get_credentials(P).version, dead)
    assert store.get_acc_identity(P)["connected"] is False
    assert store.view_generation(P) != g


def test_identical_repeat_writes_keep_view_generation(store, clock):
    """Every sync re-writes the same lookups (config, people, catalog, derived history): a
    write whose content is already stored is no write at all, so the views stay warm."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = fx.make_rfi()
    rid = r["id"]
    store.upsert_detail_rows(P, [r])
    at = clock()
    entries = [{"model": "rfi", "action": "update", "published": "2026-01-01T00:00:00Z",
                "user": {"id": "u1"}}]
    files = {rid: [{"name": "a.pdf", "folderName": "a.pdf"}]}
    found = {ATTR: _df({"options"}, {OPT1})}

    def writes(stamp: str) -> None:
        store.set_config(P, "rfi_types", {"t1": "Type 1"})
        store.set_config(P, "rfi_types_at", stamp)  # bookkeeping: never a view input
        store.set_locations(P, {"loc-1": "Level 1"})
        store.merge_people(P, {"u1": "Una", "u2": "Udo"}, "activity",
                           companies={"u1": "Acme"})
        store.merge_people(P, {"u1": "Una", "u2": "Udo"}, "attachment")  # same rank
        store.record_discovered(P, "rfi", found, clock())
        store.set_catalog_names(P, "rfi", "sync", {}, {}, "sync")
        store.set_activity_log(P, {rid: ("s1", at, entries)})
        store.set_rfi_comments(P, {rid: ("c1", [{"body": "hi"}])})
        store.set_attachment_names(P, {rid: ["a.pdf"]}, files=files)
        store.set_activity_results(P, {rid: ("s1", at)})
        store.set_received_v2(P, {rid: (at, "h1")})

    writes("first")
    g = store.view_generation(P)
    clock.advance(minutes=10)
    writes("second")
    assert store.view_generation(P) == g
    store.mark_history_stale(P, [rid])
    assert store.view_generation(P) != g
    g = store.view_generation(P)
    store.mark_history_stale(P, [rid])  # already stale
    assert store.view_generation(P) == g
    assert store.get_config(P, "rfi_types_at") == "second"
    assert store.get_companies(P) == {"u1": "Acme"}
    # a real change still moves it
    store.merge_people(P, {"u1": "Una"}, "activity", companies={"u1": "Other Co"})
    assert store.view_generation(P) != g
    assert store.get_companies(P) == {"u1": "Other Co"}


def test_syncs_that_find_nothing_new_keep_view_generation(store, clock):
    """Repeated syncs over an unchanged ACC project (people with companies in the activity
    logs, custom fields and options, RFI types, locations) leave the view generation alone."""
    from backend.sync import NO_PICK_CHECK, run_sync
    from tests.fakes import FakeAcc

    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    attr = "9a1b2c3d-0000-4000-8000-0000000000aa"
    rfis = [fx.make_rfi(customAttributes=[fx.increment_attr(3),
                                          {"id": attr, "values": ["opt-x"]}],
                        commentsCount=0)
            for _ in range(3)]
    rfis.append(fx.make_rfi(status="closed", commentsCount=0))
    acc = FakeAcc(rfis, types=fx.RFI_TYPES, now=clock)
    for r in rfis:
        acc.activities[r["id"]] = [{
            "id": f"a-{r['id']}", "published": "2026-03-01T08:00:00Z", "verb": "update",
            "actor": {"id": "ACT1", "displayName": "Ann", "objectType": "user",
                      "companyName": "Acme"},
            "differences": [{"propertyName": "assignedTo", "oldValue": [],
                             "newValue": [{"id": ME, "type": "user"}]}], "rfi": {}}]
    for mode in ("full", "incremental", "incremental"):
        assert run_sync(acc, store, P, mode, now=clock, expect_platform=NO_PICK_CHECK)[
            "status"] in ("ok", "warning")
        clock.advance(minutes=10)
    g = store.view_generation(P)
    for mode in ("incremental", "incremental"):
        clock.advance(minutes=70)  # past the RFI types' re-read age
        res = run_sync(acc, store, P, mode, now=clock, expect_platform=NO_PICK_CHECK)
        assert res["status"] in ("ok", "warning"), res
        assert store.view_generation(P) == g, (mode, res["counts"])


def test_background_incremental_with_only_inaccessible_rfis_keeps_view_generation(
        store, clock):
    """A scheduled incremental that re-reads only RFIs ACC still refuses (and finds nothing
    changed in ACC) leaves the view generation alone: no view cache is emptied."""
    from backend.errors import AccError
    from backend.sync import NO_PICK_CHECK, run_sync
    from tests.fakes import FakeAcc

    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    rfis = [fx.make_rfi(status="closed", commentsCount=0) for _ in range(3)]
    acc = FakeAcc(rfis, types=fx.RFI_TYPES, now=clock)
    no_view = AccError(403, '{"title":"no view permission on rfi","status":403}')
    for r in rfis:
        acc.activities[r["id"]] = no_view
    assert run_sync(acc, store, P, "full", now=clock,
                    expect_platform=NO_PICK_CHECK)["status"] in ("ok", "warning")
    assert store.view_health(P)["history_inaccessible"] == 3
    clock.advance(minutes=10)
    run_sync(acc, store, P, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    g = store.view_generation(P)
    acc.calls.clear()
    clock.advance(hours=24)  # past the per-RFI retry back-off
    res = run_sync(acc, store, P, "incremental", now=clock, expect_platform=NO_PICK_CHECK)
    assert res["status"] in ("ok", "warning"), res
    assert sorted(a for n, a in acc.calls if n == "rfi_activities") == sorted(
        r["id"] for r in rfis)
    assert store.view_generation(P) == g




def test_candidate_stamp_uses_only_the_projects_own_connection(store, clock):
    """No legacy fallback: a 'global' connection never stamps another project's candidates."""
    store.replace_connection("global", "at", "rt", 3600, ME, "NYA")
    r = fx.make_rfi(status="open")
    store.upsert_search_rows(P, [r])
    assert store.get_rfi(P, r["id"]).became_candidate_at is None


# ====================================================================== Postgres only

@pytest.fixture
def second_pg_store(pg_store, clock):
    """Another PostgresStore on its own pool (max 2 connections) against PG_TEST_DB."""
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    settings = dataclasses.replace(Settings.from_env(require_entra=False),
                                   pg_db=os.environ["PG_TEST_DB"])
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        yield PostgresStore(pool, now=clock, box=SecretBox.from_settings(settings))
    finally:
        pool.close()


def test_refresh_serialised_across_two_store_instances(pg_store, second_pg_store):
    v = pg_store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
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
            results.append(s.refresh_locked(P, v, do_refresh))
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
    assert second_pg_store.get_credentials(P) == results[0]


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


def test_sync_lock_checkout_timeout_yields_none(second_pg_store):
    """An exhausted pool makes a lock attempt with `timeout` give up quickly (None), not raise."""
    pool = second_pg_store._pool
    held = [pool.getconn() for _ in range(pool.max_size)]
    try:
        t0 = time.monotonic()
        with second_pg_store.try_sync_lock(P, timeout=0.2) as lock:
            assert lock is None
        assert time.monotonic() - t0 < 2.0
    finally:
        for c in held:
            pool.putconn(c)
    with second_pg_store.try_sync_lock(P, timeout=0.2) as lock:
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
    assert p["scope"] == {"rfi": {"v": 1, "kind": "rfi", "root": {"all": []}}}  # NYA_SCOPE (closed RFIs)
    assert store.get_project("ucsf-1") == p
    assert store.get_project("nope-1") is None
    store.create_project("abc-2", "Alpha", "acc", "a@nyase.com")
    assert [x["name"] for x in store.list_projects()] == ["Alpha", "UCSF"]
    assert [a["action"] for a in store.list_audit("ucsf-1")] == ["project_created"]


@pytest.mark.parametrize("bad", ["UCSF", "a", "-x"])
def test_create_project_rejects_bad_id(store, bad):
    with pytest.raises(ValueError):
        store.create_project(bad, "X", "acc", "a@nyase.com")


def test_create_project_rejects_reserved_global_id(store):
    with pytest.raises(ValueError, match="reserved"):
        store.create_project("global", "Global", "acc", "a@nyase.com")
    assert store.get_project("global") is None


def test_clear_connection_user(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    assert store.clear_connection_user("ucsf-1", "y@nyase.com") is False  # nothing to clear
    store.replace_connection("ucsf-1", "at", "rt", 3600, ME, "NYA", email="n@acc.com",
                             by="x@nyase.com")
    assert store.clear_connection_user("ucsf-1", "y@nyase.com") is True
    assert store.get_acc_identity("ucsf-1") is None  # unidentified: never syncable
    assert store.get_credentials("ucsf-1").access_token == "at"  # tokens kept
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["action"], entry["by"]) == ("connection_user_cleared", "y@nyase.com")
    assert store.clear_connection_user("ucsf-1", "y@nyase.com") is False
    store.set_connection_user("ucsf-1", OTHER, "Other", "", "y@nyase.com")  # identify again
    assert store.get_acc_identity("ucsf-1")["user_id"] == OTHER


def test_changed_platform_pick_clears_identity_atomically(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.replace_connection("ucsf-1", "at", "rt", 3600, ME, "NYA", email="n@acc.com",
                             by="x@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    assert store.get_acc_identity("ucsf-1") is None  # cleared by the pick, before any identify
    store.set_connection_user("ucsf-1", ME, "NYA", "n@acc.com", "y@nyase.com")
    gen = store.get_acc_identity("ucsf-1")
    # the same pick (also with "b.") keeps the identity and audits no clear
    store.set_platform_project("ucsf-1", HUB, f"b.{PLAT_A}", "Project A2", "US",
                               "y@nyase.com")
    assert store.get_acc_identity("ucsf-1") == gen
    assert store.list_audit("ucsf-1")[0]["action"] == "platform_project_set"
    assert store.get_credentials("ucsf-1").access_token == "at"  # tokens kept throughout
    # a changed pick: clear audited right after platform_project_set
    store.set_platform_project("ucsf-1", HUB, PLAT_B, "Project B", "US", "y@nyase.com")
    assert store.get_acc_identity("ucsf-1") is None
    log = [(a["action"], a["by"]) for a in store.list_audit("ucsf-1")[:2]]
    assert log == [("connection_user_cleared", "y@nyase.com"),
                   ("platform_project_set", "y@nyase.com")]
    # nobody identified: a changed pick audits no clear
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    assert store.list_audit("ucsf-1")[0]["action"] == "platform_project_set"

def _set_raw_settings(store, pid, settings):
    if hasattr(store, "_pool"):
        from psycopg.types.json import Jsonb
        with store._pool.connection() as conn:
            conn.execute("UPDATE projects SET connector_settings = %s WHERE id = %s",
                         (Jsonb(settings), pid))
    else:
        store._projects[pid]["connector_settings"] = settings


def test_set_platform_project_legacy_b_prefixed_stored_id_is_same(store, rfi_factory):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    _set_raw_settings(store, "ucsf-1", {"project_id": f"b.{PLAT_A}"})  # legacy shape
    store.upsert_detail_rows("ucsf-1", [rfi_factory(status="closed")])  # locked
    p = store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    assert p["connector_settings"]["project_id"] == PLAT_A
    assert store.list_audit("ucsf-1")[0]["detail"]["changed"] is False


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


def test_delete_project_hides_it_and_keeps_data(store, clock):
    """Soft delete (migration 28): unknown to every project read, data and audit kept, the id
    stays taken; a second delete or an unknown id -> KeyError."""
    store.create_project("ucsf-1", "UCSF", "acc", "a@nyase.com")
    store.create_project("abc-2", "Alpha", "acc", "a@nyase.com")
    store.set_config("ucsf-1", "some_key", {"kept": True})
    clock.advance(minutes=1)
    assert store.delete_project("ucsf-1", "admin@nyase.com") is None
    assert store.get_project("ucsf-1") is None
    assert [p["id"] for p in store.list_projects()] == ["abc-2"]
    assert [p["id"] for p in store.list_projects(include_deleted=True)] == ["abc-2", "ucsf-1"]
    assert store.get_config("ucsf-1", "some_key") == {"kept": True}
    audit = store.list_audit("ucsf-1")
    assert audit[0]["action"] == "project_deleted" and audit[0]["by"] == "admin@nyase.com"
    assert audit[0]["detail"] == {"name": "UCSF", "status": "setup"}
    assert [a["action"] for a in audit] == ["project_deleted", "project_created"]
    with pytest.raises(KeyError):
        store.delete_project("ucsf-1", "admin@nyase.com")
    with pytest.raises(KeyError):
        store.delete_project("nope-1", "admin@nyase.com")
    with pytest.raises(ValueError, match="already exists"):
        store.create_project("ucsf-1", "UCSF again", "acc", "a@nyase.com")
    assert store.get_project("abc-2")["name"] == "Alpha"


def test_unknown_project_raises_keyerror(store):
    with pytest.raises(KeyError):
        store.upsert_member("nope-1", "a@nyase.com", "pm", "x@nyase.com", create_firm_person=True)
    with pytest.raises(KeyError):
        store.update_project("nope-1", {"name": "N"}, "x@nyase.com")


def test_upsert_member_add_then_role_change_audited(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    m = store.upsert_member("ucsf-1", "A.B@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    assert m["email"] == "a.b@nyase.com" and m["role"] == "staff"
    m = store.upsert_member("ucsf-1", "a.b@nyase.com", "pm", "y@nyase.com", create_firm_person=True)
    assert m["role"] == "pm"
    assert len(store.list_members("ucsf-1")) == 1
    audit = store.list_audit("ucsf-1")
    assert [a["action"] for a in audit] == ["role_changed", "member_added", "project_created"]
    with pytest.raises(ValueError):
        store.upsert_member("ucsf-1", "a@nyase.com", "admin", "x@nyase.com", create_firm_person=True)


@pytest.mark.parametrize("bad", ["", "  ", "no-at-sign", "a@b", "a b@nyase.com", "@nyase.com",
                                 "a@@nyase.com", "x" * 250 + "@nyase.com"])
def test_upsert_member_rejects_bad_email(store, bad):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    with pytest.raises(ValueError) as e:
        store.upsert_member("ucsf-1", bad, "staff", "x@nyase.com", create_firm_person=True)
    assert "email" in str(e.value)
    assert store.list_members("ucsf-1") == []


def test_member_role_matches_alias_and_links_oid(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "A.B@nyase.com", "pm", "x@nyase.com", create_firm_person=True)
    assert store.member_role("ucsf-1", "oid-1", {"a.b@nyase.com", "ab@nyase.com"},
                             "Ann B") == "pm"
    assert store.member_role("ucsf-1", "oid-1", set()) == "pm"
    assert store.member_role("ucsf-1", "oid-2", {"zz@nyase.com"}) is None
    assert store.member_role("nope-1", "oid-1", set()) is None
    (m,) = store.list_members("ucsf-1")
    assert m["status"] == "Active" and m["name"] == "Ann B"


def test_member_email_match_ignored_when_linked_to_other_oid(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com", create_firm_person=True)
    assert store.member_role("ucsf-1", "o1", {"a@nyase.com"}) == "pm"  # links o1
    assert store.member_role("ucsf-1", "o2", {"a@nyase.com"}) is None
    assert store.memberships("o2", {"a@nyase.com"}) == {}
    assert store.memberships("o1", {"a@nyase.com"}) == {"ucsf-1": "pm"}
    assert store.member_role("ucsf-1", "o1", set()) == "pm"


def test_member_lookup_skips_blank_emails(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    emails = [None, "", "  ", "A@nyase.com"]
    assert store.member_role("ucsf-1", "o1", emails) == "staff"
    assert store.memberships("o1", emails) == {"ucsf-1": "staff"}
    assert store.memberships("o9", [None, ""]) == {}


def test_list_members_shape(store, clock):
    """The old keys plus the directory ones (Task 3); `personId` is the staff row id (the
    routes return it to managers only), never an object id or a firm person id."""
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com",
                        create_firm_person=True)
    (m,) = store.list_members("ucsf-1")
    assert set(m) == {"email", "name", "initials", "role", "status", "addedAt", "addedBy",
                      "personId", "projectStatus", "firmStatus", "signIn", "addressable"}
    assert m["status"] == "Invited" and m["addedBy"] == "x@nyase.com"
    assert (m["projectStatus"], m["firmStatus"], m["signIn"], m["addressable"]) == (
        "active", "active", "invited", True)
    assert m["personId"] == store.list_directory("ucsf-1")[0]["id"]
    assert store.list_members("nope-1") == []


def test_memberships(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.create_project("abc-2", "ABC", "acc", "x@nyase.com")
    store.create_project("zzz-3", "ZZZ", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com", create_firm_person=True)
    store.upsert_member("abc-2", "a@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    store.upsert_member("zzz-3", "other@nyase.com", "pm", "x@nyase.com", create_firm_person=True)
    assert store.memberships("oid-1", {"a@nyase.com"}) == {"ucsf-1": "pm", "abc-2": "staff"}
    assert store.memberships("oid-9", {"nobody@nyase.com"}) == {}


def test_remove_member_marks_inactive_keeps_row_and_initials(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com", name="Ann Bee",
                        create_firm_person=True)
    assert store.remove_member("ucsf-1", "A@nyase.com", "y@nyase.com") is True
    n = len(store.list_audit("ucsf-1"))
    assert store.remove_member("ucsf-1", "a@nyase.com", "y@nyase.com") is True  # no write
    assert len(store.list_audit("ucsf-1")) == n
    assert store.remove_member("ucsf-1", "zz@nyase.com", "y@nyase.com") is False
    (m,) = store.list_members("ucsf-1")
    assert (m["email"], m["projectStatus"], m["initials"]) == ("a@nyase.com", "inactive", "AB")
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["action"], entry["detail"]) == (
        "person_inactivated", {"person": m["personId"], "kind": "staff", "initials": "AB"})
    assert store.member_role("ucsf-1", "o1", {"a@nyase.com"}) is None  # no role while inactive
    # the initials stay reserved for them: an outside person cannot take AB
    with pytest.raises(ValueError, match="initials_taken"):
        store.add_directory_person("ucsf-1", "outside_person", name="Al Bix", initials="AB",
                                   by="pm@nyase.com")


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


def test_refresh_invalid_grant_disconnect_audited_by_system(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.replace_connection("ucsf-1", "at", "rt", 3600, ME, "NYA", by="x@nyase.com")
    version = store.get_credentials("ucsf-1").version

    def dead(refresh_token):
        raise AccAuthExpired()

    with pytest.raises(AccAuthExpired):
        store.refresh_locked("ucsf-1", version, dead)
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["action"], entry["by"]) == ("disconnected", "system")


# ====================================================================== platform project

HUB = "b.0a1b2c3d-hub"
PLAT_A = "11111111-2222-3333-4444-555555555555"
PLAT_B = "66666666-7777-8888-9999-000000000000"


def _lookups(store, pid, clock, rfi_id="rfi-1"):
    """Platform-project lookups plus the project's own increments config."""
    store.set_config(pid, "increments", {"INC 1": {"searchTerm": "x"}})
    store.set_config(pid, "rfi_types", fx.RFI_TYPES)
    store.set_config(pid, "rfi_types_at", clock().isoformat())
    store.set_locations(pid, {"loc-1": "Level 1"})
    store.set_config(pid, "locations_at", clock().isoformat())
    store.merge_people(pid, {OTHER: "Other Person"}, "export", {OTHER: "Other Co"})
    store.set_crawl_signatures(pid, {rfi_id: "crawl-sig"})
    store.set_activity_results(pid, {rfi_id: ("act-sig", clock())})
    store.set_activity_log(pid, {rfi_id: ("act-sig", clock(), [{"id": "a1"}])})
    store.set_rfi_comments(pid, {rfi_id: ("com-sig", [{"id": "c1"}])})
    store.set_attachment_names(pid, {rfi_id: ["Sheet.pdf"]})
    store.merge_attribute_labels(pid, {"attr-1": "Increment"}, {"attr-1": {"o1": "INC 3"}})


def _has_lookups(store, pid) -> dict:
    return {
        "rfi_types": store.get_config(pid, "rfi_types") is not None,
        "rfi_types_at": store.get_config(pid, "rfi_types_at") is not None,
        "locations": bool(store.get_locations(pid)),
        "locations_at": store.get_config(pid, "locations_at") is not None,
        "people": bool(store.get_people(pid)),
        "crawl": bool(store.get_crawl_signatures(pid)),
        "derived": bool(store.get_rfi_derived(pid, ["rfi-1"])),
        "history": bool(store.get_history_signatures(pid, ["rfi-1"])),
        "labels": bool(store.get_attribute_labels(pid)["attributes"]),
    }


def test_set_platform_project_saves_settings_and_audits(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    clock.advance(minutes=1)
    p = store.set_platform_project("ucsf-1", HUB, f"b.{PLAT_A}", " Project A ", "US",
                                   "y@nyase.com")
    assert p["connector_settings"] == {"hub_id": HUB, "project_id": PLAT_A,  # "b." stripped
                                       "name": "Project A", "region": "US"}
    assert p["updated_by"] == "y@nyase.com" and p["updated_at"] == clock()
    assert store.get_project("ucsf-1") == p
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["action"], entry["by"]) == ("platform_project_set", "y@nyase.com")
    assert PLAT_A not in str(entry["detail"]) and HUB not in str(entry["detail"])  # no raw ids
    assert entry["detail"]["name"] == "Project A"


@pytest.mark.parametrize("hub, pid, name, region", [
    ("", PLAT_A, "A", "US"), (HUB, "", "A", "US"), (HUB, "b.", "A", "US"),
    (HUB, PLAT_A, " ", "US"), (HUB, PLAT_A, "A", ""), (HUB, PLAT_A, None, None)])
def test_set_platform_project_requires_every_field(store, hub, pid, name, region):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    with pytest.raises(ValueError) as e:
        store.set_platform_project("ucsf-1", hub, pid, name, region, "y@nyase.com")
    assert str(e.value) != "platform_project_locked"
    assert store.get_project("ucsf-1")["connector_settings"] == {}
    with pytest.raises(KeyError):
        store.set_platform_project("nope-1", HUB, PLAT_A, "A", "US", "y@nyase.com")


@pytest.mark.parametrize("data", ["rfis", "sync_state"])
def test_set_platform_project_locked_once_data_exists(store, clock, rfi_factory, data):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    if data == "rfis":
        store.upsert_detail_rows("ucsf-1", [rfi_factory(status="closed")])
    else:
        store.start_sync("ucsf-1", "incremental")
    _lookups(store, "ucsf-1", clock)
    before = store.get_project("ucsf-1")
    for new in (PLAT_B, f"b.{PLAT_B}"):
        with pytest.raises(ValueError, match="^platform_project_locked$"):
            store.set_platform_project("ucsf-1", HUB, new, "Project B", "US", "z@nyase.com")
    assert store.get_project("ucsf-1") == before
    assert all(_has_lookups(store, "ucsf-1").values())
    # the same platform project (with or without "b.") may still be renamed
    p = store.set_platform_project("ucsf-1", HUB, f"b.{PLAT_A}", "Project A2", "US",
                                   "z@nyase.com")
    assert p["connector_settings"]["name"] == "Project A2"
    assert all(_has_lookups(store, "ucsf-1").values())  # same project: lookups kept


def test_set_platform_project_change_clears_lookups_when_unlocked(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.create_project("abc-2", "ABC", "acc", "x@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    _lookups(store, "ucsf-1", clock)
    _lookups(store, "abc-2", clock)
    p = store.set_platform_project("ucsf-1", HUB, PLAT_B, "Project B", "EMEA", "y@nyase.com")
    assert p["connector_settings"]["project_id"] == PLAT_B
    assert not any(_has_lookups(store, "ucsf-1").values())
    assert store.get_config("ucsf-1", "increments") == {"INC 1": {"searchTerm": "x"}}
    assert all(_has_lookups(store, "abc-2").values())  # other projects untouched
    assert store.project_row_counts("ucsf-1") == {
        "app_config": 1, "review_decisions": 0, "rfis": 0, "sync_state": 0, "user_visits": 0,
        "people": 0, "attachment_crawl": 0, "rfi_derived": 0, "attribute_labels": 0,
        "catalog_fields": 0, "catalog_options": 0, "catalog_versions": 0, "views": 0,
        "view_decisions": 0, "highlight_rules": 0, "internal_columns": 0,
        "internal_values": 0, "directory_initials": 0, "directory_people": 0,
        "submittals": 0, "submittal_derived": 0, "submittal_crawl": 0, "submittal_lookups": 0,
        "submittal_sync_state": 0, "item_kind_state": 0, "submittal_revisions": 0}


def test_set_platform_project_locked_while_sync_lock_held(store):
    """A sync holding the lock is about to write rows: the platform project cannot change."""
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    with store.try_sync_lock("ucsf-1") as lock:
        assert lock is not None
        with pytest.raises(ValueError, match="^platform_project_locked$"):
            store.set_platform_project("ucsf-1", HUB, PLAT_B, "Project B", "US", "y@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_B, "Project B", "US", "y@nyase.com")


# ====================================================================== register existing

LEGACY = "0e3f6c8a-1b2d-4c5e-9f70-1a2b3c4d5e6f"  # shaped like an ACC project id
SEED = {"SEEDUSER0001": "Seed One", "SEEDUSER0002": "Seed Two", OTHER: "Seed Other"}


def _legacy(store, clock, rfi_factory):
    """Today's single-project state: the 'global' connection and data rows under LEGACY."""
    store.replace_connection("global", "at-g", "rt-g", 3600, ME, "NYA")
    cv = store.get_credentials("global").version
    store.refresh_locked("global", cv, lambda rt: {"access_token": "at-g2", "expires_in": 600})
    store.set_config(LEGACY, "increments", {"INC 3": {"searchTerm": "INC3"}})
    store.set_config(LEGACY, "rfi_types", fx.RFI_TYPES)
    a, b = rfi_factory(status="open"), rfi_factory(status="closed")
    store.upsert_detail_rows(LEGACY, [a, b])
    store.decide_view_atomic(LEGACY, "inc-legacy", a["id"], "accepted", None, "sig", ok(),
                             "oid|u@nya.com")
    store.start_sync(LEGACY, "full")
    store.finish_sync(LEGACY, "full", "ok", {"changed": 2}, [], None, clock())
    store.set_last_seen(LEGACY, "oid-u", "INC 3", clock())
    store.merge_people(LEGACY, SEED, "seed")
    store.merge_people(LEGACY, {OTHER: "Real Other"}, "export", {OTHER: "Other Co"})
    store.set_crawl_signatures(LEGACY, {a["id"]: "crawl-sig"})
    store.set_activity_results(LEGACY, {a["id"]: ("act-sig", clock())})
    store.set_activity_log(LEGACY, {a["id"]: ("act-sig", clock(), [{"id": "a1"}])})
    store.set_rfi_comments(LEGACY, {a["id"]: ("com-sig", [{"id": "c1", "body": "x"}])})
    store.set_attachment_names(LEGACY, {a["id"]: ["Sheet A-101.pdf"]})
    store.merge_attribute_labels(LEGACY, {"attr-1": "Increment"}, {"attr-1": {"o1": "INC 3"}})
    store.set_locations(LEGACY, {"loc-1": "Level 1"})
    clock.advance(minutes=5)
    return a, b


def _dump(store, pid):
    ids = sorted(store.all_ids(pid))
    return {
        "config": {k: store.get_config(pid, k) for k in ("increments", "rfi_types")},
        "rfis": {i: store.get_rfi(pid, i) for i in ids},
        "decisions": store.get_view_decisions(pid, "inc-legacy"),
        "sync": {k: store.get_sync_state(pid, k) for k in ("incremental", "full")},
        "visit": store.get_last_seen(pid, "oid-u", "INC 3"),
        "people": store.get_people(pid),
        "companies": store.get_companies(pid),
        "locations": store.get_locations(pid),
        "crawl": store.get_crawl_signatures(pid),
        "activity": store.get_activity_signatures(pid),
        "derived": store.get_rfi_derived(pid, ids),
        "history": {i: store.get_rfi_history(pid, i) for i in ids},
        "labels": store.get_attribute_labels(pid),
    }


def _raw(store, pid):
    """Postgres only: every column of every row under `pid` in the 9 data tables."""
    from backend.store import PROJECT_DATA_TABLES

    if not hasattr(store, "_pool"):
        return None
    out = {}
    with store._pool.connection() as conn:
        for table in PROJECT_DATA_TABLES:
            rows = conn.execute(f"SELECT * FROM {table} WHERE project_id = %s", (pid,)).fetchall()
            out[table] = sorted(repr(r) for r in rows)
    return out


def test_register_existing_relabels_connection_keeps_tokens(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    creds, ident = store.get_credentials("global"), store.get_acc_identity("global")
    res = store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert res["connectionRelabeled"] is True
    assert store.get_credentials(LEGACY) == creds  # same tokens, expiry and version
    assert store.get_acc_identity(LEGACY) == ident  # same user and generation
    assert store.get_credentials("global") is None
    assert store.get_acc_identity("global") is None

    p = store.get_project(LEGACY)
    assert (p["name"], p["status"], p["connector"]) == ("Hospital", "active", "acc")
    assert p["connector_settings"] == {"project_id": LEGACY}
    (audit,) = [a for a in store.list_audit(LEGACY) if a["action"] != "decision_set"]
    assert (audit["action"], audit["by"]) == ("project_registered", "admin@nya.com")

    # the relabeled connection keeps refreshing and fencing as before
    new = store.refresh_locked(LEGACY, creds.version,
                               lambda rt: {"access_token": "at-3", "expires_in": 60})
    assert new.version > creds.version and new.refresh_token == "rt-g"
    assert store.get_acc_identity(LEGACY)["version"] == ident["version"]


def test_register_existing_changes_no_data_rows(store, clock, rfi_factory):
    a, _ = _legacy(store, clock, rfi_factory)
    before, raw_before = _dump(store, LEGACY), _raw(store, LEGACY)
    res = store.register_existing(LEGACY, "Hospital", "admin@nya.com", SEED)
    assert _dump(store, LEGACY) == before
    assert _raw(store, LEGACY) == raw_before
    assert res["seedPeople"] == 0  # already stored (or overridden by a better source)
    counts = res["rowsUnderProject"]
    assert set(counts) == {"app_config", "review_decisions", "rfis", "sync_state",
                           "user_visits", "people", "attachment_crawl", "rfi_derived",
                           "attribute_labels", "catalog_fields", "catalog_options",
                           "catalog_versions", "views", "view_decisions", "highlight_rules",
                           "internal_columns", "internal_values", "directory_initials",
                           "directory_people"}
    assert counts["rfis"] == 2 and counts["view_decisions"] == 1
    assert counts["people"] == 3 and counts["sync_state"] == 1
    # candidates are still stamped with the (relabeled) connected user
    clock.advance(minutes=1)
    fresh = rfi_factory(status="open")
    store.upsert_search_rows(LEGACY, [fresh])
    assert store.get_rfi(LEGACY, fresh["id"]).became_candidate_at == clock()


def test_register_existing_seeds_people(store, clock, rfi_factory):
    store.replace_connection("global", "at", "rt", 3600, ME, "NYA")
    store.merge_people(LEGACY, {OTHER: "Exported Name"}, "export")
    res = store.register_existing(LEGACY, "Hospital", "admin@nya.com", SEED)
    assert res["seedPeople"] == 2
    assert store.get_people(LEGACY) == {"SEEDUSER0001": "Seed One", "SEEDUSER0002": "Seed Two",
                                        OTHER: "Exported Name"}  # a seed never overrides
    assert res["rowsUnderProject"]["people"] == 1  # counted before seeding


def test_register_existing_twice_raises(store, clock, rfi_factory):
    with pytest.raises(ValueError):  # nothing to register: no connection, no data
        store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert store.get_project(LEGACY) is None
    _legacy(store, clock, rfi_factory)
    with pytest.raises(ValueError):
        store.register_existing("Not An Id", "Hospital", "admin@nya.com", {})
    with pytest.raises(ValueError):
        store.register_existing(LEGACY, "  ", "admin@nya.com", {})
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    creds = store.get_credentials(LEGACY)
    with pytest.raises(ValueError):
        store.register_existing(LEGACY, "Again", "admin@nya.com", {})
    assert store.get_project(LEGACY)["name"] == "Hospital"
    assert store.get_credentials(LEGACY) == creds


def test_register_existing_data_only(store, clock, rfi_factory):
    store.upsert_detail_rows(LEGACY, [rfi_factory()])
    res = store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert res["connectionRelabeled"] is False and res["rowsUnderProject"]["rfis"] == 1
    assert store.get_acc_identity(LEGACY) is None


def test_unregister_refuses_with_second_project(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.create_project("other-1", "Other", "acc", "admin@nya.com")
    with pytest.raises(ValueError):
        store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is not None and store.get_credentials(LEGACY) is not None


def test_unregister_restores_global_row(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    creds, ident = store.get_credentials("global"), store.get_acc_identity("global")
    before = _dump(store, LEGACY)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is None
    assert store.get_credentials("global") == creds
    assert store.get_acc_identity("global") == ident
    assert store.get_credentials(LEGACY) is None and store.get_acc_identity(LEGACY) is None
    assert _dump(store, LEGACY) == before
    with pytest.raises(KeyError):
        store.unregister_existing(LEGACY, "admin@nya.com")
    # and it can be registered again
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert store.get_credentials(LEGACY) == creds


def test_unregister_drops_the_field_catalog(store, clock, rfi_factory):
    """Catalog rows reference the project row: unregistering removes them with it."""
    from backend.store import DiscoveredField
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.record_discovered(LEGACY, "rfi", {"attr-1": DiscoveredField({"options"}, {"o1"})},
                            clock())
    store.update_catalog_field(LEGACY, "rfi", "title", hidden=True, expected_version=1,
                               by="admin@nya.com")
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is None
    assert store.get_catalog(LEGACY, "rfi") == {"version": 0, "fields": [], "options": []}
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert store.get_catalog(LEGACY, "rfi")["version"] == 0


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


# ------------------------------------------------------------ member initials

def _initials(store, pid="ucsf-1") -> dict[str, str]:
    return {m["email"]: m["initials"] for m in store.list_members(pid)}


def test_member_added_with_name_gets_default_initials(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    m = store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", name=" Ann  Bee ", create_firm_person=True)
    assert m["name"] == "Ann  Bee" and m["initials"] == "AB"
    assert store.list_audit("ucsf-1")[0]["detail"] == {"person": m["personId"], "role": "staff",
                                                       "initials": "AB"}
    m = store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com",
                            create_firm_person=True)
    assert m["name"] == "" and m["initials"] == ""
    assert store.list_audit("ucsf-1")[0]["detail"] == {"person": m["personId"], "role": "staff"}


def test_member_initials_conflict_chain(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.create_project("abc-2", "ABC", "acc", "x@nyase.com")
    for email in ["a", "b", "c", "d"]:
        store.upsert_member("ucsf-1", f"{email}@nyase.com", "staff", "x@nyase.com",
                            name="Eleanor Siow", create_firm_person=True)
    assert _initials(store) == {"a@nyase.com": "ES", "b@nyase.com": "ESI",
                                "c@nyase.com": "ESIO", "d@nyase.com": "ES2"}
    # per project: another project starts over
    m = store.upsert_member("abc-2", "a@nyase.com", "staff", "x@nyase.com", name="Eleanor Siow", create_firm_person=True)
    assert m["initials"] == "ES"


def test_existing_member_name_and_initials_never_overwritten(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", name="Ann Bee", create_firm_person=True)
    m = store.upsert_member("ucsf-1", "a@nyase.com", "pm", "x@nyase.com", name="Zed Yu", create_firm_person=True)
    assert (m["name"], m["initials"], m["role"]) == ("Ann Bee", "AB", "pm")
    # an unnamed member gets the name (and initials) on a later add
    store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    m = store.upsert_member("ucsf-1", "b@nyase.com", "staff", "y@nyase.com", name="Zed Yu", create_firm_person=True)
    assert (m["name"], m["initials"]) == ("Zed Yu", "ZY")
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["by"], entry["action"], entry["detail"]) == (
        "y@nyase.com", "member_name_filled",
        {"email": "b@nyase.com", "nameSet": True, "initials": "ZY"})


def test_sign_in_name_derives_initials_once(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", name="Ann Bee", create_firm_person=True)
    store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    assert store.member_role("ucsf-1", "o2", {"b@nyase.com"}, "Alan Brown") == "staff"
    assert _initials(store)["b@nyase.com"] == "ABR"  # AB is taken
    # a later sign-in never changes either
    store.set_member_initials("ucsf-1", "b@nyase.com", "al", "x@nyase.com")
    assert store.member_role("ucsf-1", "o2", {"b@nyase.com"}, "Someone Else") == "staff"
    assert _initials(store)["b@nyase.com"] == "AL"


def test_sign_in_without_name_leaves_initials_empty(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    assert store.member_role("ucsf-1", "o1", {"a@nyase.com"}, "") == "staff"
    assert _initials(store)["a@nyase.com"] == ""


def test_set_member_initials_manual_unique_and_audited(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", name="Ann Bee", create_firm_person=True)
    store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com", name="Cy Dee", create_firm_person=True)
    m = store.set_member_initials("ucsf-1", "B@nyase.com", " xy ", "y@nyase.com")
    assert m["initials"] == "XY" and m["email"] == "b@nyase.com"
    entry = store.list_audit("ucsf-1")[0]
    assert entry["action"] == "person_initials_override"
    assert entry["detail"] == {"person": m["personId"], "kind": "staff", "initials": "XY"}
    with pytest.raises(ValueError, match="initials_taken"):
        store.set_member_initials("ucsf-1", "b@nyase.com", "ab", "y@nyase.com")
    for bad in ["", "ABCDE", "A1"]:
        with pytest.raises(ValueError):
            store.set_member_initials("ucsf-1", "b@nyase.com", bad, "y@nyase.com")
    # unchanged: no audit; its own value is not a conflict
    n = len(store.list_audit("ucsf-1"))
    assert store.set_member_initials("ucsf-1", "b@nyase.com", "XY", "y@nyase.com")["initials"] == "XY"
    assert len(store.list_audit("ucsf-1")) == n
    with pytest.raises(KeyError):
        store.set_member_initials("ucsf-1", "zz@nyase.com", "ZZ", "y@nyase.com")
    with pytest.raises(KeyError):
        store.set_member_initials("nope-1", "a@nyase.com", "ZZ", "y@nyase.com")
    # a manual value is never changed; a new member with that default gets the extended form
    m = store.upsert_member("ucsf-1", "c@nyase.com", "staff", "x@nyase.com", name="Xavier Yates", create_firm_person=True)
    assert m["initials"] == "XYA" and _initials(store)["b@nyase.com"] == "XY"


def test_fill_member_name(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com", name="Ann Bee", create_firm_person=True)
    out = store.fill_member_name("ucsf-1", "A@nyase.com", "Al Bo", "cli@nyase.com")
    assert out == {"email": "a@nyase.com", "nameSet": True, "initials": "ABO"}
    entry = store.list_audit("ucsf-1")[0]
    assert (entry["action"], entry["by"]) == ("member_name_filled", "cli@nyase.com")
    # already named and initialled: nothing changes, no audit
    n = len(store.list_audit("ucsf-1"))
    out = store.fill_member_name("ucsf-1", "b@nyase.com", "Other Name", "cli@nyase.com")
    assert out == {"email": "b@nyase.com", "nameSet": False, "initials": ""}
    assert len(store.list_audit("ucsf-1")) == n
    assert {m["email"]: m["name"] for m in store.list_members("ucsf-1")}["b@nyase.com"] == "Ann Bee"
    with pytest.raises(KeyError):
        store.fill_member_name("ucsf-1", "zz@nyase.com", "Zed", "cli@nyase.com")
    with pytest.raises(ValueError):
        store.fill_member_name("ucsf-1", "a@nyase.com", "x" * 201, "cli@nyase.com")


def test_fill_member_name_derives_from_the_stored_name(store):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.upsert_member("ucsf-1", "a@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    store.upsert_member("ucsf-1", "b@nyase.com", "staff", "x@nyase.com", create_firm_person=True)
    # a sign-in name with no letters gives no initials
    store.member_role("ucsf-1", "o1", {"a@nyase.com"}, "123")
    assert _initials(store)["a@nyase.com"] == ""
    out = store.fill_member_name("ucsf-1", "a@nyase.com", "Ann Bee", "cli@nyase.com")
    assert out == {"email": "a@nyase.com", "nameSet": False, "initials": ""}  # name kept
    # a named member without initials (named before initials existed) gets them
    _set_member_raw(store, "ucsf-1", "b@nyase.com", "Bo Cy")
    out = store.fill_member_name("ucsf-1", "b@nyase.com", "Ignored Name", "cli@nyase.com")
    assert out == {"email": "b@nyase.com", "nameSet": False, "initials": "BC"}


def _set_member_raw(store, pid, email, name):
    """A display name with no initials, as rows named before initials existed are."""
    if isinstance(store, InMemoryStore):
        store._members[(pid, email)]["display_name"] = name
        return
    with store._tx() as conn:
        conn.execute("UPDATE project_members SET display_name = %s"
                     " WHERE project_id = %s AND user_key = %s", (name, pid, email))


# ====================================================================== field catalog

CP = "cat-1"  # catalog tables reference projects(id): the project must exist
ATTR, ATTR2 = "a0000000-0000-0000-0000-000000000001", "a0000000-0000-0000-0000-000000000002"
OPT1, OPT2 = "b0000000-0000-0000-0000-000000000001", "b0000000-0000-0000-0000-000000000002"


def _cat_project(store, pid=CP):
    store.create_project(pid, "Catalog", "acc", "x@nyase.com")
    return pid


def _df(kinds=(), options=(), name=None):
    from backend.store import DiscoveredField
    return DiscoveredField(kinds=set(kinds), options=set(options), name=name)


def _fields(store, pid=CP):
    return {f["field_key"]: f for f in store.get_catalog(pid, "rfi")["fields"]}


def _options(store, pid=CP):
    return {(o["field_key"], o["option_id"]): o for o in store.get_catalog(pid, "rfi")["options"]}


def _version(store, pid=CP):
    return store.get_catalog(pid, "rfi")["version"]


def test_catalog_empty_version_0(store):
    _cat_project(store)
    assert store.get_catalog(CP, "rfi") == {"version": 0, "fields": [], "options": []}
    assert store.get_catalog("nope-1", "rfi") == {"version": 0, "fields": [], "options": []}


def test_record_discovered_inserts_and_refreshes(store, clock):
    _cat_project(store)
    t0 = clock()
    n = store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1, OPT2})}, t0)
    assert n == 3  # one field, two options
    assert _version(store) == 1
    f = _fields(store)[ATTR]
    assert f == {"field_key": ATTR, "origin": "custom", "name_sync": None, "name_import": None,
                 "name_manual": None, "value_kind": "options", "hidden": False,
                 "first_seen_at": t0, "last_seen_at": t0, "updated_at": t0, "updated_by": "sync"}
    o = _options(store)[(ATTR, OPT1)]
    assert o == {"field_key": ATTR, "option_id": OPT1, "name_sync": None, "name_import": None,
                 "name_manual": None, "hidden": False, "first_seen_at": t0, "last_seen_at": t0,
                 "updated_at": t0, "updated_by": "sync"}

    # a sighting within CATALOG_SEEN_RESOLUTION writes nothing (every sync sees the fields)
    gen = store.view_generation(CP)
    t_soon = clock.advance(minutes=10)
    assert store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, t_soon) == 0
    assert _fields(store)[ATTR]["last_seen_at"] == t0
    assert store.view_generation(CP) == gen

    t1 = clock.advance(days=1)
    assert store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, t1) == 0
    assert _version(store) == 1
    assert _fields(store)[ATTR]["last_seen_at"] == t1
    assert _fields(store)[ATTR]["first_seen_at"] == t0
    assert _fields(store)[ATTR]["updated_at"] == t0  # a seen-time refresh is not a change
    assert _options(store)[(ATTR, OPT1)]["last_seen_at"] == t1
    assert _options(store)[(ATTR, OPT2)]["last_seen_at"] == t0
    # an earlier seen_at never moves last_seen_at back
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"})}, t0)
    assert _fields(store)[ATTR]["last_seen_at"] == t1
    # a sync name is a change; built-in / reserved keys are never stored
    assert store.record_discovered(CP, "rfi", {ATTR: _df(name=" Increment "),
                                               "status": _df({"text"}),
                                               "daysOpen": _df({"number"})}, t1) == 1
    assert _fields(store)[ATTR]["name_sync"] == "Increment"
    assert set(_fields(store)) == {ATTR}
    assert _version(store) == 2
    assert store.record_discovered(CP, "rfi", {}, t1) == 0


def test_record_discovered_widens_kind(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    assert store.record_discovered(CP, "rfi", {ATTR: _df({"text"})}, clock()) == 1
    assert _fields(store)[ATTR]["value_kind"] == "text"
    store.record_discovered(CP, "rfi", {ATTR2: _df()}, clock())
    assert _fields(store)[ATTR2]["value_kind"] == "unknown"
    assert store.record_discovered(CP, "rfi", {ATTR2: _df({"date"})}, clock()) == 1
    assert _fields(store)[ATTR2]["value_kind"] == "date"
    assert store.record_discovered(CP, "rfi", {ATTR2: _df({"date"})}, clock()) == 0


def test_widen_kind_rules():
    from backend.store import widen_kind
    assert widen_kind("date", []) == "date"
    assert widen_kind("unknown", ["date"]) == "date"
    assert widen_kind("unknown", ["date", "text"]) == "text"
    assert widen_kind("options", ["options", "options"]) == "options"
    assert widen_kind("options", ["text"]) == "text"
    assert widen_kind("number", ["date"]) == "date"  # epoch-ms values recorded as numbers
    assert widen_kind("number", ["date", "number"]) == "text"
    assert widen_kind("date", ["number"]) == "text"


def test_check_catalog_name_and_fold():
    from backend.store import check_catalog_name, fold_name
    assert check_catalog_name("  Increment ") == "Increment"
    assert check_catalog_name("x" * 120) == "x" * 120
    for bad in ("", "   ", "x" * 121, "a\x07b", "a\nb", None, 3):
        with pytest.raises(ValueError):
            check_catalog_name(bad)
    assert fold_name("  INC   3 ") == "inc 3"


def test_set_catalog_names_import_never_touches_manual(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    store.update_catalog_field(CP, "rfi", ATTR, name="My Name", expected_version=1,
                               by="pm@nyase.com")
    v = _version(store)
    clock.advance(minutes=1)
    n = store.set_catalog_names(CP, "rfi", "import", {ATTR: "Increment"},
                                {ATTR: {OPT1: "INC 3"}}, "import")
    assert n == {"fields": 1, "options": 1}
    f = _fields(store)[ATTR]
    assert (f["name_import"], f["name_manual"], f["name_sync"]) == ("Increment", "My Name", None)
    assert (f["updated_at"], f["updated_by"]) == (clock(), "import")
    assert _options(store)[(ATTR, OPT1)]["name_import"] == "INC 3"
    assert _version(store) == v + 1  # one bump for the whole call
    # same names again: nothing changed, no bump
    assert store.set_catalog_names(CP, "rfi", "import", {ATTR: "Increment"},
                                   {ATTR: {OPT1: "INC 3"}}, "import") == {"fields": 0,
                                                                          "options": 0}
    assert _version(store) == v + 1
    store.set_catalog_names(CP, "rfi", "sync", {ATTR: "From ACC"}, {}, "sync")
    assert _fields(store)[ATTR]["name_sync"] == "From ACC"
    with pytest.raises(ValueError):
        store.set_catalog_names(CP, "rfi", "manual", {ATTR: "x"}, {}, "x")


def test_set_catalog_names_clear_only_when_unchanged(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    store.set_catalog_names(CP, "rfi", "sync", {ATTR: "Area"}, {ATTR: {OPT1: "A 4"}}, "sync")
    store.set_catalog_names(CP, "rfi", "import", {}, {ATTR: {OPT1: "Imp"}}, "import")
    v = _version(store)
    # a name that changed since (compare-and-clear) is kept; nothing changes, no bump
    n = store.set_catalog_names(CP, "rfi", "sync", {}, {}, "sync",
                                clear={"fields": {ATTR: "Other"}, "options": {}})
    assert n == {"fields": 0, "options": 0} and _version(store) == v
    n = store.set_catalog_names(CP, "rfi", "sync", {}, {}, "sync",
                                clear={"fields": {ATTR: "Area"},
                                       "options": {ATTR: {OPT1: "A 4"}}})
    assert n == {"fields": 1, "options": 1} and _version(store) == v + 1
    assert _fields(store)[ATTR]["name_sync"] is None
    opt = _options(store)[(ATTR, OPT1)]
    assert (opt["name_sync"], opt["name_import"]) == (None, "Imp")  # only the sync column


def test_set_catalog_names_rejects_seed(store):
    """The legacy `seed` source (fieldList.json names as manual names) is gone."""
    _cat_project(store)
    with pytest.raises(ValueError, match="unknown name source"):
        store.set_catalog_names(CP, "rfi", "seed", {ATTR: "Increment"},
                                {ATTR: {OPT1: "INC 1"}}, "seed@nyase.com")
    assert ATTR not in _fields(store) or _fields(store)[ATTR]["name_manual"] is None


def test_set_catalog_names_creates_unseen_rows(store, clock):
    _cat_project(store)
    n = store.set_catalog_names(CP, "rfi", "import", {}, {ATTR: {OPT1: "INC 1"}}, "import")
    assert n == {"fields": 0, "options": 1}
    f = _fields(store)[ATTR]  # the field row is created unnamed for its option
    assert (f["origin"], f["value_kind"], f["first_seen_at"], f["last_seen_at"],
            f["name_import"]) == ("custom", "unknown", None, None, None)
    o = _options(store)[(ATTR, OPT1)]
    assert (o["first_seen_at"], o["last_seen_at"], o["name_import"]) == (None, None, "INC 1")
    assert _version(store) == 1
    # built-in and reserved keys are never stored
    assert store.set_catalog_names(CP, "rfi", "import", {"title": "T", "anyText": "A"},
                                   {"status": {"open": "Open"}}, "import") == {"fields": 0,
                                                                               "options": 0}
    assert set(_fields(store)) == {ATTR}
    # discovery later fills the seen times
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    assert _fields(store)[ATTR]["first_seen_at"] == clock()
    assert _fields(store)[ATTR]["value_kind"] == "options"
    assert _options(store)[(ATTR, OPT1)]["first_seen_at"] == clock()


def test_set_catalog_names_skips_invalid_names(store):
    _cat_project(store)
    n = store.set_catalog_names(CP, "rfi", "import",
                                {ATTR: "", ATTR2: "x" * 121, "a3": "a\x07b"},
                                {ATTR: {OPT1: "   "}}, "import")
    assert n == {"fields": 0, "options": 0}
    assert store.get_catalog(CP, "rfi") == {"version": 0, "fields": [], "options": []}


def test_update_field_name_clear_and_hide_bump_version(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"text"})}, clock())
    store.set_catalog_names(CP, "rfi", "import", {ATTR: "Imported"}, {}, "import")
    assert _version(store) == 2
    clock.advance(minutes=1)
    v = store.update_catalog_field(CP, "rfi", ATTR, name="  Manual  ", expected_version=2,
                                   by="pm@nyase.com")
    assert v == 3 == _version(store)
    f = _fields(store)[ATTR]
    assert (f["name_manual"], f["name_import"]) == ("Manual", "Imported")
    assert (f["updated_at"], f["updated_by"]) == (clock(), "pm@nyase.com")
    v = store.update_catalog_field(CP, "rfi", ATTR, name=None, expected_version=3,
                                   by="pm@nyase.com")
    assert v == 4 and _fields(store)[ATTR]["name_manual"] is None
    v = store.update_catalog_field(CP, "rfi", ATTR, hidden=True, expected_version=4,
                                   by="pm@nyase.com")
    assert v == 5 and _fields(store)[ATTR]["hidden"] is True
    # no change: version kept, nothing audited
    n_audit = len(store.list_audit(CP))
    assert store.update_catalog_field(CP, "rfi", ATTR, hidden=True, expected_version=5,
                                      by="pm@nyase.com") == 5
    assert len(store.list_audit(CP)) == n_audit
    with pytest.raises(ValueError):
        store.update_catalog_field(CP, "rfi", ATTR, name="a\x07b", expected_version=5,
                                   by="pm@nyase.com")
    assert _version(store) == 5


def test_update_stale_version_raises_and_writes_nothing(store, clock):
    from backend.errors import StaleCatalog
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    before = store.get_catalog(CP, "rfi")
    n_audit = len(store.list_audit(CP))
    with pytest.raises(StaleCatalog) as e:
        store.update_catalog_field(CP, "rfi", ATTR, name="X", expected_version=0, by="pm")
    assert e.value.version == 1
    with pytest.raises(StaleCatalog):
        store.update_catalog_option(CP, "rfi", ATTR, OPT1, name="X", expected_version=7,
                                    by="pm")
    with pytest.raises(StaleCatalog):  # stale wins over a built-in hide too
        store.update_catalog_field(CP, "rfi", "title", hidden=True, expected_version=0,
                                   by="pm")
    assert store.get_catalog(CP, "rfi") == before
    assert len(store.list_audit(CP)) == n_audit


def test_update_duplicate_name_folded(store, clock):
    from backend.errors import DuplicateName
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"text"}), ATTR2: _df({"text"}),
                                        "a3": _df({"text"})}, clock())
    store.set_catalog_names(CP, "rfi", "import", {ATTR: "Increment", "a3": "Hidden One"}, {},
                            "import")
    v = store.update_catalog_field(CP, "rfi", "a3", hidden=True, expected_version=2, by="pm")
    with pytest.raises(DuplicateName) as e:
        store.update_catalog_field(CP, "rfi", ATTR2, name="  increment ", expected_version=v,
                                   by="pm")
    assert (e.value.name, e.value.what) == ("increment", "field")
    assert _fields(store)[ATTR2]["name_manual"] is None and _version(store) == v
    # a hidden field's name may be reused
    v = store.update_catalog_field(CP, "rfi", ATTR2, name="hidden  ONE", expected_version=v,
                                   by="pm")
    assert _fields(store)[ATTR2]["name_manual"] == "hidden  ONE"
    # un-hiding the other one now clashes
    with pytest.raises(DuplicateName):
        store.update_catalog_field(CP, "rfi", "a3", hidden=False, expected_version=v, by="pm")
    # renaming a field to its own name (other case) is fine
    v = store.update_catalog_field(CP, "rfi", ATTR, name="INCREMENT", expected_version=v,
                                   by="pm")
    assert _fields(store)[ATTR]["name_manual"] == "INCREMENT"


def test_update_duplicate_builtin_name(store, clock):
    from backend.errors import DuplicateName
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"text"})}, clock())
    with pytest.raises(DuplicateName) as e:
        store.update_catalog_field(CP, "rfi", ATTR, name="status", expected_version=1, by="pm")
    assert e.value.what == "field"
    # a hidden built-in's name is free
    v = store.update_catalog_field(CP, "rfi", "status", hidden=True, expected_version=1,
                                   by="pm")
    v = store.update_catalog_field(CP, "rfi", ATTR, name="Status", expected_version=v, by="pm")
    with pytest.raises(DuplicateName):  # and showing the built-in again clashes
        store.update_catalog_field(CP, "rfi", "status", hidden=False, expected_version=v,
                                   by="pm")


def test_update_option_duplicate_within_field_only(store, clock):
    from backend.errors import DuplicateName
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1, OPT2}),
                                        ATTR2: _df({"options"}, {OPT1})}, clock())
    store.set_catalog_names(CP, "rfi", "import", {}, {ATTR: {OPT1: "INC 3"}}, "import")
    v = _version(store)
    with pytest.raises(DuplicateName) as e:
        store.update_catalog_option(CP, "rfi", ATTR, OPT2, name=" inc  3", expected_version=v,
                                    by="pm")
    assert (e.value.name, e.value.what) == ("inc  3", "option")
    # the same name on another field's option is fine
    v = store.update_catalog_option(CP, "rfi", ATTR2, OPT1, name="INC 3", expected_version=v,
                                    by="pm")
    assert _options(store)[(ATTR2, OPT1)]["name_manual"] == "INC 3"
    # once the clashing option is hidden its name is free
    v = store.update_catalog_option(CP, "rfi", ATTR, OPT1, hidden=True, expected_version=v,
                                    by="pm")
    v = store.update_catalog_option(CP, "rfi", ATTR, OPT2, name="INC 3", expected_version=v,
                                    by="pm")
    assert _options(store)[(ATTR, OPT2)]["name_manual"] == "INC 3"
    assert _options(store)[(ATTR, OPT1)]["hidden"] is True
    assert v == _version(store)


def test_builtin_hide_only(store, clock):
    _cat_project(store)
    v = store.update_catalog_field(CP, "rfi", "title", hidden=True, expected_version=0,
                                   by="pm")
    assert v == 1
    f = _fields(store)["title"]
    assert (f["origin"], f["hidden"], f["name_manual"], f["updated_by"]) == (
        "builtin", True, None, "pm")
    v = store.update_catalog_field(CP, "rfi", "title", hidden=False, expected_version=v,
                                   by="pm")
    assert _fields(store)["title"]["hidden"] is False
    with pytest.raises(ValueError):
        store.update_catalog_field(CP, "rfi", "title", name="Subject", expected_version=v,
                                   by="pm")
    with pytest.raises(KeyError):
        store.update_catalog_option(CP, "rfi", "status", "open", hidden=True,
                                    expected_version=v, by="pm")
    # showing a built-in that was never hidden: nothing to do
    assert store.update_catalog_field(CP, "rfi", "question", hidden=False, expected_version=v,
                                      by="pm") == v
    assert "question" not in _fields(store)


def test_update_unknown_key_keyerror(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    with pytest.raises(KeyError):
        store.update_catalog_field(CP, "rfi", ATTR2, name="X", expected_version=1, by="pm")
    with pytest.raises(KeyError):
        store.update_catalog_option(CP, "rfi", ATTR, OPT2, name="X", expected_version=1,
                                    by="pm")
    with pytest.raises(KeyError):
        store.update_catalog_option(CP, "rfi", ATTR2, OPT1, name="X", expected_version=1,
                                    by="pm")
    with pytest.raises(KeyError):
        store.update_catalog_field("nope-1", "rfi", ATTR, name="X", expected_version=0,
                                   by="pm")
    assert _version(store) == 1


def test_catalog_audit_rows(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    store.set_catalog_names(CP, "rfi", "import", {ATTR: "Increment"}, {ATTR: {OPT1: "INC 3"}},
                            "import")
    clock.advance(seconds=1)
    v = store.update_catalog_field(CP, "rfi", ATTR, name="Phase", expected_version=2,
                                   by="pm@nyase.com")
    clock.advance(seconds=1)
    v = store.update_catalog_option(CP, "rfi", ATTR, OPT1, hidden=True, expected_version=v,
                                    by="pm@nyase.com")
    clock.advance(seconds=1)
    store.update_catalog_field(CP, "rfi", "title", hidden=True, expected_version=v,
                               by="pm@nyase.com")
    audit = store.list_audit(CP)[:3]
    assert [(a["action"], a["by"]) for a in audit] == [
        ("field_updated", "pm@nyase.com"), ("option_updated", "pm@nyase.com"),
        ("field_updated", "pm@nyase.com")]
    assert audit[2]["detail"] == {"key": ATTR, "before": {"name": "Increment", "hidden": False},
                                  "after": {"name": "Phase", "hidden": False}}
    assert audit[1]["detail"] == {"key": ATTR, "option": OPT1,
                                  "before": {"name": "INC 3", "hidden": False},
                                  "after": {"name": "INC 3", "hidden": True}}
    assert audit[0]["detail"] == {"key": "title", "before": {"name": "Title", "hidden": False},
                                  "after": {"name": "Title", "hidden": True}}


def test_catalog_never_deletes(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1, OPT2})}, clock())
    clock.advance(days=30)
    store.record_discovered(CP, "rfi", {ATTR2: _df({"text"})}, clock())
    v = _version(store)
    store.update_catalog_field(CP, "rfi", ATTR, hidden=True, expected_version=v, by="pm")
    store.set_catalog_names(CP, "rfi", "import", {ATTR2: "Other"}, {}, "import")
    assert set(_fields(store)) == {ATTR, ATTR2}
    assert set(_options(store)) == {(ATTR, OPT1), (ATTR, OPT2)}


def test_catalog_project_isolation(store, clock):
    _cat_project(store)
    _cat_project(store, "cat-2")
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
    store.set_catalog_names(CP, "rfi", "import", {ATTR: "Increment"}, {}, "import")
    assert store.get_catalog("cat-2", "rfi") == {"version": 0, "fields": [], "options": []}
    store.record_discovered("cat-2", "rfi", {ATTR: _df({"text"})}, clock())
    # the same name in another project is no duplicate
    store.update_catalog_field("cat-2", "rfi", ATTR, name="Increment", expected_version=1,
                               by="pm")
    assert _fields(store, CP)[ATTR]["value_kind"] == "options"
    assert _fields(store, "cat-2")[ATTR]["name_manual"] == "Increment"
    assert _fields(store, CP)[ATTR]["name_manual"] is None
    assert (_version(store, CP), _version(store, "cat-2")) == (2, 2)


def test_catalog_bad_item_kind_valueerror(store, clock):
    _cat_project(store)
    calls = [
        lambda: store.get_catalog(CP, "issue"),
        lambda: store.record_discovered(CP, "issue", {ATTR: _df({"text"})}, clock()),
        lambda: store.set_catalog_names(CP, "issue", "import", {ATTR: "X"}, {}, "import"),
        lambda: store.update_catalog_field(CP, "issue", ATTR, hidden=True,
                                           expected_version=0, by="pm"),
        lambda: store.update_catalog_option(CP, "issue", ATTR, OPT1, hidden=True,
                                            expected_version=0, by="pm"),
    ]
    for call in calls:
        with pytest.raises(ValueError):
            call()
    assert store.get_catalog(CP, "rfi") == {"version": 0, "fields": [], "options": []}


def test_catalog_writes_need_a_project(store, clock):
    with pytest.raises(KeyError):
        store.record_discovered("nope-1", "rfi", {ATTR: _df({"text"})}, clock())
    with pytest.raises(KeyError):
        store.set_catalog_names("nope-1", "rfi", "import", {ATTR: "X"}, {}, "import")


def test_platform_change_clears_catalog(store, clock):
    store.create_project("ucsf-1", "UCSF", "acc", "x@nyase.com")
    store.create_project("abc-2", "ABC", "acc", "x@nyase.com")
    store.set_platform_project("ucsf-1", HUB, PLAT_A, "Project A", "US", "y@nyase.com")
    for pid in ("ucsf-1", "abc-2"):
        store.record_discovered(pid, "rfi", {ATTR: _df({"options"}, {OPT1})}, clock())
        store.update_catalog_field(pid, "rfi", "title", hidden=True, expected_version=1,
                                   by="pm")
    # the same platform project keeps the catalog
    store.set_platform_project("ucsf-1", HUB, f"b.{PLAT_A}", "Project A2", "US", "y@nyase.com")
    assert _version(store, "ucsf-1") == 2
    store.set_platform_project("ucsf-1", HUB, PLAT_B, "Project B", "US", "y@nyase.com")
    assert store.get_catalog("ucsf-1", "rfi") == {"version": 0, "fields": [], "options": []}
    counts = store.project_row_counts("ucsf-1")
    assert (counts["catalog_fields"], counts["catalog_options"],
            counts["catalog_versions"]) == (0, 0, 0)
    assert _version(store, "abc-2") == 2 and set(_fields(store, "abc-2")) == {ATTR, "title"}
    # a locked platform project (data exists) keeps its catalog too
    store.start_sync("abc-2", "incremental")
    with pytest.raises(ValueError, match="^platform_project_locked$"):
        store.set_platform_project("abc-2", HUB, PLAT_B, "Project B", "US", "y@nyase.com")
    assert _version(store, "abc-2") == 2


def test_catalog_row_counts(store, clock):
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"options"}, {OPT1, OPT2})}, clock())
    counts = store.project_row_counts(CP)
    assert (counts["catalog_fields"], counts["catalog_options"],
            counts["catalog_versions"]) == (1, 2, 1)


def test_catalog_concurrent_updates_one_wins(store, clock):
    """Two editors holding the same version: exactly one update lands."""
    from backend.errors import StaleCatalog
    _cat_project(store)
    store.record_discovered(CP, "rfi", {ATTR: _df({"text"}), ATTR2: _df({"text"})}, clock())
    results: list = []
    start = threading.Barrier(2)

    def edit(key, name):
        start.wait()
        try:
            results.append(store.update_catalog_field(CP, "rfi", key, name=name,
                                                      expected_version=1, by="pm"))
        except StaleCatalog as e:
            results.append(e)

    threads = [threading.Thread(target=edit, args=(k, n))
               for k, n in ((ATTR, "One"), (ATTR2, "Two"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(type(r).__name__ for r in results) == ["StaleCatalog", "int"]
    assert _version(store) == 2


# ====================================================================== conditions (migration 9)

CND = "cond-1"


def test_migration_9_is_additive_and_backfills_in_scope():
    """Migration 9 is appended after 8, only adds (the old container keeps running during the
    deploy swap) and fills `rfis.in_scope` with today's rule in the migration itself."""
    import re

    from backend import db
    from backend.store import PROJECT_DATA_TABLES

    assert db.MIGRATIONS[8] == (9, db._MIGRATION_CONDITIONS)
    assert [v for v, _ in db.MIGRATIONS][:9] == list(range(1, 10))
    sql = db._MIGRATION_CONDITIONS
    assert db._BACKFILL_IN_SCOPE in sql
    assert sql.index("ADD COLUMN in_scope") < sql.index(db._BACKFILL_IN_SCOPE)
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER COLUMN", "ALTER TYPE"):
        assert re.search(rf"\b{word}\b", sql, re.I) is None, word
    assert "'open','openRev1','openRev2'" in db._BACKFILL_IN_SCOPE.replace(" ", "")
    for table in ("views", "view_decisions"):
        assert table in db.DATA_TABLES and table in PROJECT_DATA_TABLES


def test_fallback_in_scope_is_the_candidate_rule(rfi_factory):
    from backend.store import fallback_in_scope

    assert fallback_in_scope(rfi_factory(status="openRev2"), ME) is True
    assert fallback_in_scope(rfi_factory(status="closed"), ME) is False
    assert fallback_in_scope(rfi_factory(assignedTo=[{"id": OTHER}]), ME) is False
    assert fallback_in_scope(rfi_factory(), None) is False


def _set_in_scope_false(store, pid):
    """Simulate migration 9's new column before its backfill: every row out of scope."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("UPDATE rfis SET in_scope = false WHERE project_id = %s", (pid,))
    else:
        for (p, _), row in store._rfis.items():
            if p == pid:
                row.in_scope = False


def _backfill_in_scope(store):
    """Run migration 9's backfill (Postgres: the exact migration statement)."""
    if hasattr(store, "_pool"):
        from backend import db

        with store._pool.connection() as conn:
            conn.execute(db._BACKFILL_IN_SCOPE)
    else:
        store._backfill_in_scope()


def test_upsert_in_scope_legacy_rule_default(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    mine = rfi_factory(status="openRev1")
    closed = rfi_factory(status="closed")
    theirs = rfi_factory(assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [mine, closed])
    store.upsert_detail_rows(P, [theirs])
    assert store.scope_ids(P) == {mine["id"]}
    store.upsert_search_rows(P, [{**mine, "status": "closed"}])
    store.upsert_detail_rows(P, [{**theirs, "assignedTo": [{"id": ME}]}])
    assert store.scope_ids(P) == {theirs["id"]}
    store.upsert_search_rows("no-identity", [mine])  # no connected identity: nothing in scope
    assert store.scope_ids("no-identity") == set()


def test_upsert_in_scope_custom_predicate(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    x = rfi_factory(status="closed", title="X marks")
    y = rfi_factory(status="open", title="Y")
    scope = lambda data: data["title"].startswith("X")  # noqa: E731
    store.upsert_search_rows(P, [x, y], scope=scope)
    assert store.scope_ids(P) == {x["id"]}
    # a scope fn given: became_candidate_at tracks group 1 entry, not in_scope
    assert store.get_rfi(P, x["id"]).became_candidate_at is None  # closed: group 3
    assert store.get_rfi(P, y["id"]).became_candidate_at == t0  # open + NYA: group 1
    clock.advance(minutes=1)
    store.upsert_detail_rows(P, [{**y, "title": "X now"}], scope=scope)
    assert store.scope_ids(P) == {x["id"], y["id"]}
    assert store.get_rfi(P, y["id"]).became_candidate_at == t0  # stayed group 1
    # the predicate sees the merged row (search rows keep the stored fields)
    store.upsert_search_rows(P, [{"id": y["id"], "status": "closed"}],
                             scope=lambda d: d["title"] == "X now" and d["status"] == "closed")
    assert y["id"] in store.scope_ids(P)


def test_became_candidate_matches_legacy_rule(store, clock, rfi_factory):
    """Same timestamps as the old SQL (status/assignee of the stored row)."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    new_in = rfi_factory(status="open")
    out_in = rfi_factory(status="closed")
    in_in = rfi_factory(status="open")
    in_out_in = rfi_factory(status="open")
    revived = rfi_factory(status="open")
    store.upsert_search_rows(P, [new_in, out_in, in_in, in_out_in, revived])
    assert store.get_rfi(P, new_in["id"]).became_candidate_at == t0
    assert store.get_rfi(P, out_in["id"]).became_candidate_at is None
    t1 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**out_in, "status": "openRev1"},
                                 {**in_in, "title": "edited"},
                                 {**in_out_in, "assignedTo": [{"id": OTHER}]}])
    store.mark_deleted(P, {revived["id"]})
    assert store.get_rfi(P, out_in["id"]).became_candidate_at == t1
    assert store.get_rfi(P, in_in["id"]).became_candidate_at == t0
    assert store.get_rfi(P, in_out_in["id"]).became_candidate_at == t0  # not cleared
    t2 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**in_out_in, "assignedTo": [{"id": ME}]}, revived])
    assert store.get_rfi(P, in_out_in["id"]).became_candidate_at == t2
    assert store.get_rfi(P, revived["id"]).became_candidate_at == t2
    assert store.scope_ids(P) == {new_in["id"], out_in["id"], in_in["id"], in_out_in["id"],
                                  revived["id"]}


def test_upsert_after_migration_keeps_became_candidate_at(store, clock, rfi_factory):
    """Review Focus 1: the first sync after migration 9 must not mark every in-scope RFI new."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    a, b, out = rfi_factory(), rfi_factory(), rfi_factory(status="closed")
    store.upsert_search_rows(P, [a, b, out])
    # without the backfill, an edit of a row stored out of scope would stamp it "new"
    _set_in_scope_false(store, P)
    t1 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**a, "title": "edited"}])
    assert store.get_rfi(P, a["id"]).became_candidate_at == t1
    # the migration's backfill restores today's rule, so nothing joins on its next upsert
    _set_in_scope_false(store, P)
    _backfill_in_scope(store)
    assert store.scope_ids(P) == {a["id"], b["id"]}
    clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**a, "title": "edited"}, b])  # unchanged rows
    store.upsert_search_rows(P, [{**b, "title": "edited too"}])  # changed, still in scope
    store.upsert_detail_rows(P, [{**a, "title": "edited", "question": "q"}])
    assert store.get_rfi(P, a["id"]).became_candidate_at == t1
    assert store.get_rfi(P, b["id"]).became_candidate_at == t0
    assert store.get_rfi(P, out["id"]).became_candidate_at is None


def test_scope_rows_ids(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    rows = [rfi_factory(id=i) for i in ("b", "a", "C", "d")]
    store.upsert_search_rows(P, rows[:3] + [rfi_factory(id="x", status="closed")])
    store.upsert_detail_rows(P, [rows[3]])
    store.mark_deleted(P, {"b"})
    assert store.scope_ids(P) == {"a", "C", "d"}
    assert [r.data["id"] for r in store.scope_rows(P)] == ["C", "a", "d"]
    assert store.scope_ids("other-project") == set()
    assert store.scope_rows("other-project") == []


def test_rescope_newly_in_keeps_became_and_sets_hash(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    a, b = rfi_factory(status="open"), rfi_factory(status="closed", title="X b")
    gone = rfi_factory(status="closed", title="X gone")
    store.upsert_search_rows(P, [a, b, gone])
    store.mark_deleted(P, {gone["id"]})
    assert store.get_project(P)["scope_hash"] is None
    clock.advance(minutes=5)
    changed = store.rescope(P, lambda d: d["title"].startswith("X"), "hash-1")
    assert changed == 3  # a out, b in, gone in
    assert store.scope_ids(P) == {b["id"]}
    assert store.get_rfi(P, b["id"]).became_candidate_at is None  # kept: never "new"
    assert store.get_rfi(P, a["id"]).became_candidate_at == t0  # left scope: kept
    assert store.get_project(P)["scope_hash"] == "hash-1"
    assert store.get_project(P)["updated_at"] == t0  # not a project edit
    assert store.rescope(P, lambda d: d["title"].startswith("X"), "hash-1") == 0
    with pytest.raises(KeyError):
        store.rescope("nope-1", lambda d: True, "h")


def test_settings_doc_versioning_and_409(store):
    from backend.errors import StaleSettings

    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert store.get_settings_doc(CND, "received:rfi") == {"version": 0, "value": None}
    assert store.put_settings_doc(CND, "received:rfi", {"v": 1}, 0, "a@nyase.com") == 1
    assert store.get_settings_doc(CND, "received:rfi") == {"version": 1, "value": {"v": 1}}
    with pytest.raises(StaleSettings) as e:
        store.put_settings_doc(CND, "received:rfi", {"v": 2}, 0, "b@nyase.com")
    assert (e.value.version, e.value.value) == (1, {"v": 1})
    assert store.get_settings_doc(CND, "received:rfi") == {"version": 1, "value": {"v": 1}}
    assert store.put_settings_doc(CND, "received:rfi", {"v": 2}, 1, "b@nyase.com") == 2
    assert store.get_settings_doc(CND, "tag_sets:rfi") == {"version": 0, "value": None}
    assert store.put_settings_doc(CND, "tag_sets:rfi", [{"id": "inc"}], 0, "a@nyase.com") == 1
    assert store.get_settings_doc(CND, "received:rfi")["version"] == 2
    with pytest.raises(StaleSettings) as e:
        store.put_settings_doc(CND, "scope", {"v": 1}, 3, "a@nyase.com")
    assert e.value.version == 0
    with pytest.raises(ValueError):
        store.get_settings_doc(CND, "increments")
    with pytest.raises(ValueError):
        store.put_settings_doc(CND, "increments", {}, 0, "a@nyase.com")
    with pytest.raises(ValueError):
        store.put_settings_doc(CND, "scope", None, 0, "a@nyase.com")
    with pytest.raises(KeyError):
        store.put_settings_doc("nope-1", "received:rfi", {}, 0, "a@nyase.com")
    with pytest.raises(KeyError):
        store.get_settings_doc("nope-1", "scope")
    assert store.get_settings_doc("nope-1", "received:rfi") == {"version": 0, "value": None}


def test_settings_doc_audit_rows(store):
    from backend.errors import StaleSettings

    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    legacy = store.get_project(CND)["scope"]
    store.put_settings_doc(CND, "scope", {"v": 1, "kind": "rfi"}, 0, "a@nyase.com")
    store.put_settings_doc(CND, "received:rfi", {"v": 1}, 0, "b@nyase.com")
    store.put_settings_doc(CND, "tag_sets:rfi", [], 0, "c@nyase.com")
    store.put_settings_doc(CND, "tag_sets:rfi", [{"id": "inc"}], 1, "c@nyase.com")
    with pytest.raises(StaleSettings):
        store.put_settings_doc(CND, "tag_sets:rfi", [], 1, "c@nyase.com")
    got = [(a["action"], a["by"], a["detail"]) for a in store.list_audit(CND)][:4]
    assert got == [
        ("tag_sets_updated", "c@nyase.com", {"before": [], "after": [{"id": "inc"}]}),
        ("tag_sets_updated", "c@nyase.com", {"before": None, "after": []}),
        ("received_updated", "b@nyase.com", {"before": None, "after": {"v": 1}}),
        ("scope_updated", "a@nyase.com", {"before": legacy, "after": {"v": 1, "kind": "rfi"}}),
    ]


def test_scope_doc_reads_legacy_projects_scope(store):
    from backend.store import default_scope

    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert store.get_settings_doc(CND, "scope") == {"version": 0, "value": default_scope()}
    new = {"v": 1, "kind": "rfi", "root": {"all": []}}
    assert store.put_settings_doc(CND, "scope", new, 0, "a@nyase.com") == 1
    assert store.get_settings_doc(CND, "scope") == {"version": 1, "value": new}
    p = store.get_project(CND)
    assert (p["scope"], p["scope_version"]) == (new, 1)
    assert store.get_config(CND, "scope") is None  # the project row, not app_config


def test_conditions_mode_set_and_audit(store, clock, rfi_factory):
    from backend.store import CONDITIONS_MODES

    assert CONDITIONS_MODES == ("legacy", "shadow", "conditions")  # the column's values
    p = store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert (p["conditions_mode"], p["scope_version"], p["scope_hash"]) == ("conditions", 0, None)
    assert store.list_projects()[0]["conditions_mode"] == "conditions"
    force_conditions_mode(store, CND, "shadow")  # a row still on a retired mode
    assert store.get_project(CND)["conditions_mode"] == "shadow"
    got = store.set_conditions_mode(CND, "conditions", "admin@nyase.com")
    assert got["conditions_mode"] == "conditions" == store.get_project(CND)["conditions_mode"]
    (audit, *_) = store.list_audit(CND)
    assert (audit["action"], audit["by"], audit["detail"]) == (
        "conditions_mode_set", "admin@nyase.com", {"before": "shadow", "after": "conditions"})
    n = len(store.list_audit(CND))
    with pytest.raises(ValueError):
        store.set_conditions_mode(CND, "auto", "admin@nyase.com")
    assert store.get_project(CND)["conditions_mode"] == "conditions"
    assert len(store.list_audit(CND)) == n
    with pytest.raises(KeyError):
        store.set_conditions_mode("nope-1", "conditions", "admin@nyase.com")


def test_set_conditions_mode_refuses_legacy(store):
    """The legacy and shadow modes are retired: the store refuses to set them (nothing
    written, no audit row), even on a row still on one."""
    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    for row_mode in ("conditions", "legacy"):
        force_conditions_mode(store, CND, row_mode)
        n = len(store.list_audit(CND))
        for mode in ("legacy", "shadow"):
            with pytest.raises(ValueError, match="legacy mode is retired"):
                store.set_conditions_mode(CND, mode, "admin@nyase.com")
        assert store.get_project(CND)["conditions_mode"] == row_mode
        assert len(store.list_audit(CND)) == n


def test_legacy_row_reads_back_and_serves_conditions(store):
    """A row still on `legacy` (made by a direct write: the CHECK allows it until the schema
    contract) reads back as stored and is served in conditions mode."""
    from backend.conditions import project as cproject
    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    force_conditions_mode(store, CND, "legacy")
    row = store.get_project(CND)
    assert row["conditions_mode"] == "legacy"
    assert next(p for p in store.list_projects() if p["id"] == CND)["conditions_mode"] == "legacy"
    assert cproject.effective_mode(row) == "conditions"


def test_new_project_starts_in_conditions_mode(store):
    p = store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert p["conditions_mode"] == "conditions"
    assert store.get_project(CND)["conditions_mode"] == "conditions"
    assert p["highlight_source"] == "rules"


def test_new_project_has_no_views_and_default_rules(store):
    from backend.conditions import project as cproject
    from backend.conditions.history import DEFAULT_RECEIVED
    from backend.store import NYA_SCOPE

    p = store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert p["scope"] == {"rfi": NYA_SCOPE}
    assert store.get_settings_doc(CND, "received:rfi") == {"version": 0, "value": None}
    assert cproject.received_definition(store, CND) == DEFAULT_RECEIVED
    assert store.list_views(CND, "rfi", None) == []


def test_register_existing_uses_conditions_and_rules(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    p = store.get_project(LEGACY)
    assert (p["conditions_mode"], p["highlight_source"]) == ("conditions", "rules")
    store.unregister_existing(LEGACY, "admin@nya.com")  # a re-registration stays conditions
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    p = store.get_project(LEGACY)
    assert (p["conditions_mode"], p["highlight_source"]) == ("conditions", "rules")


def test_new_project_mode_audit_unchanged(store):
    store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert [a["action"] for a in store.list_audit(CND)] == ["project_created"]


def test_create_project_names_conditions_mode_in_sql(store):
    p = store.create_project(CND, "Cond", "acc", "a@nyase.com")
    assert p["conditions_mode"] == "conditions"
    if isinstance(store, InMemoryStore):
        return
    with store._pool.connection() as conn:
        default = conn.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = 'projects' AND column_name = 'conditions_mode'").fetchone()[0]
    assert default == "'legacy'::text"  # the column default is unchanged: the INSERT names it


def test_received_v2_and_backlog_order(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t1 = parse_ts("2026-01-02T03:04:05Z")

    def rfi(i, updated, **kw):
        return rfi_factory(id=i, updatedAt=f"2026-02-0{updated}T00:00:00Z", **kw)

    store.upsert_search_rows(P, [rfi("a", 1), rfi("b", 3, status="closed"), rfi("c", 2),
                                 rfi("d", 4), rfi("e", 5)])
    entries = {i: [{"id": f"{i}-1"}] for i in "abce"}
    store.set_activity_log(P, {i: ("sig", None, e) for i, e in entries.items()})
    store.set_activity_results(P, {"d": ("sig", None)})  # no stored entries: not in the backlog
    store.set_received_v2(P, {"e": (t1, "H")})
    got = store.received_backlog(P, "H", 10)
    assert list(got) == ["c", "a", "b"]  # in scope first, then newest ACC update
    assert got["c"] == entries["c"]
    assert list(store.received_backlog(P, "H", 2)) == ["c", "a"]
    assert list(store.received_backlog(P, "H2", 10)) == ["e", "c", "a", "b"]
    store.set_received_v2(P, {"a": (None, "H"), "c": (t1, "H")})
    assert list(store.received_backlog(P, "H", 10)) == ["b"]
    assert store.received_backlog("other-project", "H", 10) == {}
    store.set_received_v2(P, {})


def test_rfi_derived_new_keys(store):
    t1 = parse_ts("2026-01-02T03:04:05Z")
    t2 = parse_ts("2026-01-03T03:04:05Z")
    store.set_activity_results(P, {"r1": ("u1", t1)})
    assert store.get_rfi_derived(P, ["r1"])["r1"] == {
        "receivedAt": t1, "attachmentNames": [], "receivedAtV2": None,
        "receivedDefHash": None, "attachmentFiles": None, **INV0}
    store.set_received_v2(P, {"r1": (t2, "H"), "r2": (None, "H")})
    got = store.get_rfi_derived(P, ["r1", "r2"])
    assert got["r1"] == {"receivedAt": t1, "attachmentNames": [], "receivedAtV2": t2,
                         "receivedDefHash": "H", "attachmentFiles": None,
                         **INV0, "nyaFirstSeenAt": t2, "nyaLastSeenAt": t2,
                         "nyaSeenSource": "history"}  # history half marks it
    assert got["r2"] == {"receivedAt": None, "attachmentNames": [], "receivedAtV2": None,
                         "receivedDefHash": "H", "attachmentFiles": None, **INV0}
    store.set_activity_results(P, {"r1": ("u1b", None)})  # legacy writes keep v2
    assert store.get_rfi_derived(P, ["r1"])["r1"]["receivedAtV2"] == t2


# ====================================================================== views, view decisions

VP = "views-1"  # views reference projects(id): the project must exist
FLT = {"v": 1, "kind": "rfi", "root": {"all": []}}
BASE = {"include": {"v": 1, "kind": "rfi", "root": {"all": []}}, "review": None}


def _vproject(store, pid=VP):
    store.create_project(pid, "Views", "acc", "admin@nyase.com")
    return pid


def _shared(name, **kw):
    return {"name": name, "visibility": "shared", "owner_key": None, "filter": FLT, **kw}


def _private(name, owner, **kw):
    return {"name": name, "visibility": "private", "owner_key": owner, "filter": FLT, **kw}


def test_new_view_id_slug():
    from backend.store import VIEW_ID_RE, new_view_id

    a = new_view_id("INC 3 — Mechanical / Plumbing!")
    assert a.startswith("inc-3-mechanical-plumbing-") and VIEW_ID_RE.match(a)
    assert new_view_id("INC 3")[:-7] == "inc-3" and new_view_id("INC 3") != new_view_id("INC 3")
    assert new_view_id("   ").startswith("view-") and VIEW_ID_RE.match(new_view_id("é"))
    assert len(new_view_id("x" * 200)) == 40 + 7


def test_view_columns_checked_and_normalised_on_write(store):
    """Columns are stored as ConfigTab's field objects: known props only, in `order`,
    renumbered, one per key; junk is refused (a bad order would break the jsonb write)."""
    _vproject(store)
    cols = [{"key": "status", "label": "Status", "type": "string", "order": 3,
             "enabled": False, "category": "core", "extra": "dropped"},
            "title",
            {"key": "dueDate", "label": "Due (per ACC)", "type": "date", "order": 1,
             "enabled": True},
            {"key": "status", "order": 9, "enabled": True}]
    v = store.create_view(VP, "rfi", _shared("Cols", columns=cols), "pm@nyase.com")
    want = [{"key": "dueDate", "label": "Due (per ACC)", "type": "date", "order": 1,
             "enabled": True},
            {"key": "title", "order": 2, "enabled": True},
            {"key": "status", "label": "Status", "type": "string", "order": 3,
             "enabled": False, "category": "core"}]
    assert v["columns"] == want and store.get_view_def(VP, v["id"])["columns"] == want
    v2 = store.update_view(VP, v["id"], {"columns": want}, 1, "pm@nyase.com")
    assert v2["columns"] == want
    for bad in ([{"key": "x", "order": float("nan")}], [{"key": "x", "order": float("inf")}],
                [{"key": "x", "order": True}], [{"key": "x", "order": "1"}],
                [{"key": "x" * 201}], ["x" * 201], [{"key": "x", "label": "l" * 201}],
                [{"key": "x", "type": "t" * 201}], [{"key": "x", "label": 3}],
                [f"k{i}" for i in range(301)], [{"key": ""}], [""], [None], [{"label": "x"}]):
        with pytest.raises(ValueError):
            store.create_view(VP, "rfi", _shared("Bad", columns=bad), "pm@nyase.com")
    assert store.create_view(VP, "rfi", _shared("Many", columns=[f"k{i}" for i in range(300)]),
                             "pm@nyase.com")["columns"][-1]["order"] == 300

def test_views_crud_versions_and_409(store, clock):
    from backend.errors import StaleView

    _vproject(store)
    t0 = clock()
    v = store.create_view(VP, "rfi", _shared("  INC 3 ", id="inc-3", base_filter=BASE,
                                             query="fire", columns=["title"], position=3),
                          "pm@nyase.com")
    assert v == {"id": "inc-3", "item_kind": "rfi", "name": "INC 3", "visibility": "shared",
                 "owner_key": None, "filter": FLT, "base_filter": BASE, "query": "fire",
                 "columns": [{"key": "title", "order": 1, "enabled": True}], "position": 3,
                 "version": 1, "created_at": t0,
                 "created_by": "pm@nyase.com", "updated_at": t0, "updated_by": "pm@nyase.com"}
    assert store.get_view_def(VP, "inc-3") == v
    assert store.get_view_def(VP, "nope") is None
    assert store.get_view_def("other-1", "inc-3") is None
    auto = store.create_view(VP, "rfi", _shared("All RFIs"), "pm@nyase.com")
    assert auto["id"].startswith("all-rfis-") and auto["position"] == 4  # after the last shared
    assert (auto["query"], auto["columns"], auto["base_filter"]) == ("", [], None)
    with pytest.raises(ValueError):  # an existing id
        store.create_view(VP, "rfi", _shared("Other", id="inc-3"), "pm@nyase.com")
    for bad in (_shared(""), _shared("x" * 121), _shared("a\x00b"), _shared("Id", id="Bad Id"),
                {**_shared("Vis"), "visibility": "public"}, _private("NoOwner", None),
                _private("Base", "me@nyase.com", base_filter=BASE), _shared("F", filter=None),
                _shared("Cols", columns="title"), _shared("Q", query=None)):
        with pytest.raises(ValueError):
            store.create_view(VP, "rfi", bad, "pm@nyase.com")
    with pytest.raises(ValueError):
        store.create_view(VP, "issue", _shared("Kind"), "pm@nyase.com")
    with pytest.raises(KeyError):
        store.create_view("nope-1", "rfi", _shared("X"), "pm@nyase.com")

    clock.advance(minutes=1)
    v2 = store.update_view(VP, "inc-3", {"name": "INC 3 open", "query": ""}, 1, "b@nyase.com")
    assert (v2["name"], v2["query"], v2["version"], v2["updated_at"], v2["updated_by"],
            v2["created_at"], v2["position"]) == ("INC 3 open", "", 2, clock(), "b@nyase.com",
                                                  t0, 3)
    with pytest.raises(StaleView) as e:  # a second editor still holding version 1
        store.update_view(VP, "inc-3", {"name": "Lost"}, 1, "c@nyase.com")
    assert e.value.view == v2
    assert store.get_view_def(VP, "inc-3") == v2
    for bad in ({}, {"position": 1}, {"owner_key": "x"}, {"name": " "}):
        with pytest.raises(ValueError):
            store.update_view(VP, "inc-3", bad, 2, "b@nyase.com")
    assert store.get_view_def(VP, "inc-3") == v2
    with pytest.raises(KeyError):
        store.update_view(VP, "nope", {"name": "X"}, 1, "b@nyase.com")

    with pytest.raises(StaleView):
        store.delete_view(VP, "inc-3", 1, "b@nyase.com")
    store.delete_view(VP, "inc-3", 2, "b@nyase.com")
    assert store.get_view_def(VP, "inc-3") is None
    with pytest.raises(KeyError):
        store.delete_view(VP, "inc-3", 2, "b@nyase.com")
    assert store.project_row_counts(VP)["views"] == 1


def test_update_views_all_or_nothing(store, clock):
    from backend.errors import StaleView

    _vproject(store)
    for n in (1, 2, 3):
        store.create_view(VP, "rfi", _shared(f"INC {n}", id=f"inc-{n}", base_filter=BASE),
                          "pm@nyase.com")
    store.update_view(VP, "inc-2", {"query": "hand edit"}, 1, "pm@nyase.com")  # now v2
    snap = {v["id"]: v for v in store.list_all_views(VP, "rfi")}
    n_audit = len(store.list_audit(VP, limit=10_000))
    new_base = {**BASE, "review": FLT}
    plan = [(f"inc-{n}", {"base_filter": new_base}, 1) for n in (1, 2, 3)]

    def unchanged():
        assert {v["id"]: v for v in store.list_all_views(VP, "rfi")} == snap
        assert len(store.list_audit(VP, limit=10_000)) == n_audit

    with pytest.raises(StaleView) as e:  # inc-2 moved on: inc-1 is not written either
        store.update_views(VP, plan, "op@nyase.com")
    assert e.value.view == snap["inc-2"]
    unchanged()
    with pytest.raises(KeyError):
        store.update_views(VP, [plan[0], ("nope", {"name": "X"}, 1)], "op@nyase.com")
    unchanged()
    with pytest.raises(ValueError):  # a bad change in the last update
        store.update_views(VP, [plan[0], ("inc-3", {"position": 9}, 1)], "op@nyase.com")
    unchanged()
    with pytest.raises(ValueError):  # the same view twice
        store.update_views(VP, [plan[0], plan[0]], "op@nyase.com")
    unchanged()

    clock.advance(minutes=1)
    plan[1] = ("inc-2", {"base_filter": new_base}, 2)
    rows = store.update_views(VP, plan, "op@nyase.com")
    assert [(r["id"], r["version"], r["base_filter"], r["updated_by"], r["updated_at"])
            for r in rows] == [("inc-1", 2, new_base, "op@nyase.com", clock()),
                               ("inc-2", 3, new_base, "op@nyase.com", clock()),
                               ("inc-3", 2, new_base, "op@nyase.com", clock())]
    for r in rows:
        assert store.get_view_def(VP, r["id"]) == r
    audit = store.list_audit(VP, limit=10_000)
    new = audit[:len(audit) - n_audit]
    assert [(a["action"], a["by"], a["detail"]["id"]) for a in new] == [
        ("view_updated", "op@nyase.com", "inc-3"), ("view_updated", "op@nyase.com", "inc-2"),
        ("view_updated", "op@nyase.com", "inc-1")]
    assert store.update_views(VP, [], "op@nyase.com") == []


def test_view_names_unique_folded_shared_and_per_owner(store):
    from backend.errors import DuplicateName

    _vproject(store)
    store.create_view(VP, "rfi", _shared("INC 1", id="inc-1"), "pm")
    with pytest.raises(DuplicateName) as e:
        store.create_view(VP, "rfi", _shared(" inc  1"), "pm")
    assert (e.value.what, e.value.name) == ("view", "inc  1")
    # private names are per owner; a private name may equal a shared one
    a = store.create_view(VP, "rfi", _private("Mine", "a@nyase.com"), "a@nyase.com")
    store.create_view(VP, "rfi", _private("mine", "b@nyase.com"), "b@nyase.com")
    store.create_view(VP, "rfi", _private("INC 1", "a@nyase.com"), "a@nyase.com")
    with pytest.raises(DuplicateName):
        store.create_view(VP, "rfi", _private(" MINE ", "a@nyase.com"), "a@nyase.com")
    # renames and visibility changes are checked against the target group
    with pytest.raises(DuplicateName):
        store.update_view(VP, a["id"], {"visibility": "shared", "name": "INC  1"}, 1,
                          "a@nyase.com")
    assert store.update_view(VP, a["id"], {"name": "MINE"}, 1, "a@nyase.com")["version"] == 2
    shared = store.update_view(VP, a["id"], {"visibility": "shared"}, 2, "a@nyase.com")
    assert shared["owner_key"] == "a@nyase.com"  # the creator stays recorded
    with pytest.raises(DuplicateName):
        store.create_view(VP, "rfi", _shared("mine"), "pm")


def test_private_views_listed_only_for_owner(store):
    _vproject(store)
    store.create_view(VP, "rfi", _shared("B shared", id="b-shared", position=2), "pm")
    store.create_view(VP, "rfi", _shared("A shared", id="a-shared", position=2), "pm")
    store.create_view(VP, "rfi", _shared("Z first", id="z-first", position=0), "pm")
    store.create_view(VP, "rfi", _private("b mine", "a@nyase.com", id="a-b"), "a")
    store.create_view(VP, "rfi", _private("A mine", "a@nyase.com", id="a-a"), "a")
    store.create_view(VP, "rfi", _private("Theirs", "b@nyase.com", id="b-t"), "b")

    def ids(owner):
        return [v["id"] for v in store.list_views(VP, "rfi", owner)]

    assert ids("a@nyase.com") == ["z-first", "a-shared", "b-shared", "a-a", "a-b"]
    assert ids("b@nyase.com") == ["z-first", "a-shared", "b-shared", "b-t"]
    assert ids(None) == ids("nobody@nyase.com") == ["z-first", "a-shared", "b-shared"]
    assert store.list_views("other-1", "rfi", "a@nyase.com") == []
    with pytest.raises(ValueError):
        store.list_views(VP, "issue", None)


def test_list_all_views_any_owner(store):
    _vproject(store)
    store.create_view(VP, "rfi", _shared("Shared", id="s-1"), "pm")
    store.create_view(VP, "rfi", _private("Mine", "a@nyase.com", id="p-a"), "a")
    store.create_view(VP, "rfi", _private("Theirs", "b@nyase.com", id="b-t"), "b")
    assert [v["id"] for v in store.list_all_views(VP, "rfi")] == ["b-t", "p-a", "s-1"]
    assert store.list_all_views(VP, "rfi")[1] == store.get_view_def(VP, "p-a")
    assert store.list_all_views("other-1", "rfi") == []
    with pytest.raises(ValueError):
        store.list_all_views(VP, "issue")


def test_private_view_limit(store):
    from backend.store import MAX_PRIVATE_VIEWS

    assert MAX_PRIVATE_VIEWS == 50
    _vproject(store)
    for i in range(MAX_PRIVATE_VIEWS):
        store.create_view(VP, "rfi", _private(f"V{i}", "a@nyase.com", id=f"v{i}"), "a")
    with pytest.raises(ValueError, match="^too_many_private_views$"):
        store.create_view(VP, "rfi", _private("One more", "a@nyase.com"), "a")
    store.create_view(VP, "rfi", _private("Other owner", "b@nyase.com"), "b")
    shared = store.create_view(VP, "rfi", _shared("Shared", owner_key="a@nyase.com"), "a")
    with pytest.raises(ValueError, match="^too_many_private_views$"):
        store.update_view(VP, shared["id"], {"visibility": "private"}, 1, "a")
    assert store.update_view(VP, "v0", {"name": "Renamed"}, 1, "a")["name"] == "Renamed"
    store.delete_view(VP, "v1", 1, "a")
    store.update_view(VP, shared["id"], {"visibility": "private"}, 1, "a")
    assert len(store.list_views(VP, "rfi", "a@nyase.com")) == MAX_PRIVATE_VIEWS


def test_reorder_requires_exact_shared_set(store):
    _vproject(store)
    for i in (1, 2, 3):
        store.create_view(VP, "rfi", _shared(f"INC {i}", id=f"inc-{i}"), "pm")
    store.create_view(VP, "rfi", _private("Mine", "a@nyase.com", id="mine"), "a")
    before = store.get_view_def(VP, "inc-1")
    for bad in (["inc-3", "inc-1"], ["inc-3", "inc-1", "inc-2", "mine"],
                ["inc-3", "inc-1", "inc-1"], ["inc-3", "inc-1", "inc-2", "nope"], "inc-1"):
        with pytest.raises(ValueError):
            store.reorder_views(VP, "rfi", bad, "admin")
    store.reorder_views(VP, "rfi", ["inc-3", "inc-1", "inc-2"], "admin")
    assert [v["id"] for v in store.list_views(VP, "rfi", "a@nyase.com")] == [
        "inc-3", "inc-1", "inc-2", "mine"]
    assert store.get_view_def(VP, "inc-1")["version"] == before["version"]  # never stale
    assert store.list_audit(VP)[0]["detail"] == {"before": ["inc-1", "inc-2", "inc-3"],
                                                 "after": ["inc-3", "inc-1", "inc-2"]}
    with pytest.raises(KeyError):
        store.reorder_views("nope-1", "rfi", [], "admin")


def test_view_audit_shared_only(store):
    _vproject(store)
    n0 = len(store.list_audit(VP))
    p = store.create_view(VP, "rfi", _private("Mine", "a@nyase.com"), "a@nyase.com")
    p = store.update_view(VP, p["id"], {"query": "fire"}, 1, "a@nyase.com")
    assert len(store.list_audit(VP)) == n0  # private-only edits are not audited
    p = store.update_view(VP, p["id"], {"visibility": "shared"}, 2, "a@nyase.com")
    p = store.update_view(VP, p["id"], {"name": "Ours"}, 3, "pm@nyase.com")
    p = store.update_view(VP, p["id"], {"visibility": "private"}, 4, "a@nyase.com")
    p = store.update_view(VP, p["id"], {"name": "Mine again"}, 5, "a@nyase.com")
    store.create_view(VP, "rfi", _shared("Team", id="team"), "pm@nyase.com")
    store.reorder_views(VP, "rfi", ["team"], "admin@nyase.com")
    store.delete_view(VP, "team", 1, "admin@nyase.com")
    store.delete_view(VP, p["id"], 6, "a@nyase.com")
    audit = store.list_audit(VP)[:len(store.list_audit(VP)) - n0]
    assert [(a["action"], a["by"]) for a in audit] == [
        ("view_deleted", "admin@nyase.com"), ("views_reordered", "admin@nyase.com"),
        ("view_created", "pm@nyase.com"), ("view_updated", "a@nyase.com"),
        ("view_updated", "pm@nyase.com"), ("view_updated", "a@nyase.com")]
    keys = {"name", "visibility", "filter", "base_filter", "query", "columns"}
    assert audit[0]["detail"]["id"] == "team" and audit[0]["detail"]["after"] is None
    assert set(audit[0]["detail"]["before"]) == keys
    assert audit[2]["detail"]["before"] is None and audit[2]["detail"]["after"]["name"] == "Team"
    assert (audit[4]["detail"]["before"]["name"], audit[4]["detail"]["after"]["name"]) == (
        "Mine", "Ours")
    assert (audit[5]["detail"]["before"]["visibility"],
            audit[5]["detail"]["after"]["visibility"]) == ("private", "shared")


def test_view_decision_cas_and_conflict(store, clock):
    from backend.store import ViewDecision

    d1 = store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "s2", ok("s2"), "o|u")
    assert d1 == ViewDecision("r1", "inc-3", "accepted", "s2", 1, clock(), "o|u")
    with pytest.raises(Conflict):
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", None, "s2", ok("s2"), "o|u")
    with pytest.raises(Conflict):  # signature moved
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", 1, "s2", ok("s3"), "o|u")
    with pytest.raises(Conflict):  # not eligible
        store.decide_view_atomic(P, "inc-3", "r1", "rejected", 1, "s2",
                                 lambda row: ("s2", False), "o|u")
    clock.advance(minutes=1)
    d2 = store.decide_view_atomic(P, "inc-3", "r1", None, 1, "s2", ok("s2"), "o2|u2")
    assert (d2.decision, d2.version, d2.decided_at, d2.decided_by) == (None, 2, clock(), "o2|u2")
    assert store.get_view_decisions(P, "inc-3") == {"r1": d2}  # tombstone kept
    assert store.get_view_decisions(P, "inc-4") == {}
    assert store.get_view_decisions("other-project", "inc-3") == {}
    with pytest.raises(ValueError):
        store.decide_view_atomic(P, "inc-3", "r1", "maybe", 2, "s2", ok("s2"), "o|u")


def test_deleted_view_keeps_decisions(store):
    _vproject(store)
    v = store.create_view(VP, "rfi", _shared("INC 3", id="inc-3"), "pm")
    d = store.decide_view_atomic(VP, "inc-3", "r1", "accepted", None, "s", ok("s"), "o|u")
    store.delete_view(VP, "inc-3", v["version"], "pm")
    assert store.get_view_decisions(VP, "inc-3") == {"r1": d}
    assert store.project_row_counts(VP)["view_decisions"] == 1


def test_replace_view_decisions_idempotent(store, clock):
    from backend.store import ViewDecision

    store.decide_view_atomic(P, "inc-3", "old", "accepted", None, "s", ok("s"), "o|u")
    store.decide_view_atomic(P, "inc-4", "keep", "accepted", None, "s", ok("s"), "o|u")
    t = clock() - timedelta(days=3)
    rows = [ViewDecision("r1", "inc-3", "accepted", "a", 2, t, "x|y"),
            ViewDecision("r2", "inc-3", None, None, 5, t, "x|y")]
    assert store.replace_view_decisions(P, "inc-3", rows) == 2
    assert store.get_view_decisions(P, "inc-3") == {"r1": rows[0], "r2": rows[1]}
    assert store.replace_view_decisions(P, "inc-3", rows) == 2
    assert store.get_view_decisions(P, "inc-3") == {"r1": rows[0], "r2": rows[1]}
    assert list(store.get_view_decisions(P, "inc-4")) == ["keep"]
    for bad in ([ViewDecision("r1", "inc-4", "accepted", "a", 1, t, "x")],
                [ViewDecision("r1", "inc-3", "maybe", "a", 1, t, "x")],
                rows + [rows[0]]):
        with pytest.raises(ValueError):
            store.replace_view_decisions(P, "inc-3", bad)
    assert store.get_view_decisions(P, "inc-3") == {"r1": rows[0], "r2": rows[1]}
    assert store.replace_view_decisions(P, "inc-3", []) == 0
    assert store.get_view_decisions(P, "inc-3") == {}


def test_copy_visits_keeps_later(store, clock):
    t0 = clock()
    store.set_last_seen(P, "u1", "INC 3", t0)
    store.set_last_seen(P, "u2", "INC 3", t0)
    store.set_last_seen(P, "u2", "inc-3", t0 + timedelta(hours=1))  # already later: kept
    store.set_last_seen(P, "u3", "inc-3", t0 - timedelta(hours=1))  # earlier: advanced
    store.set_last_seen(P, "u3", "INC 3", t0)
    store.set_last_seen(P, "u1", "INC 4", t0)
    store.set_last_seen("other-project", "u1", "INC 3", t0)
    assert store.copy_visits(P, {"INC 3": "inc-3"}) == 2  # u1 inserted, u3 advanced
    assert store.get_last_seen(P, "u1", "inc-3") == t0
    assert store.get_last_seen(P, "u2", "inc-3") == t0 + timedelta(hours=1)
    assert store.get_last_seen(P, "u3", "inc-3") == t0
    assert store.get_last_seen(P, "u1", "INC 3") == t0  # copied, not moved
    assert store.get_last_seen(P, "u1", "inc-4") is None
    assert store.get_last_seen("other-project", "u1", "inc-3") is None
    assert store.copy_visits(P, {"INC 3": "inc-3"}) == 0  # idempotent
    assert store.copy_visits(P, {}) == 0


def _starter(*names):
    from backend.store import new_view_id
    return [{**_shared(n), "id": new_view_id(n), "position": i} for i, n in enumerate(names)]


def test_create_views_atomic_writes_all_with_audit(store, clock):
    _vproject(store)
    rows = store.create_views_atomic(VP, "rfi", _starter("INC 1", "INC 2", "All RFIs"), "pm",
                                     starter={"preset": "increments", "count": 3})
    assert [r["name"] for r in rows] == ["INC 1", "INC 2", "All RFIs"]
    assert [v["name"] for v in store.list_views(VP, "rfi", None)] == [
        "INC 1", "INC 2", "All RFIs"]
    audit = [(a["action"], a["detail"].get("id")) for a in store.list_audit(VP)]
    assert audit[:4] == [("views_created_from_starter", None)] + [
        ("view_created", r["id"]) for r in reversed(rows)]
    (starter,) = [a for a in store.list_audit(VP) if a["action"] == "views_created_from_starter"]
    assert starter["detail"] == {"preset": "increments", "count": 3}


def test_create_views_atomic_all_or_nothing(store, clock):
    from backend.errors import DuplicateName
    _vproject(store)
    n_audit = len(store.list_audit(VP))
    views = _starter("INC 1", "INC 2")
    views[1]["name"] = "INC 1"  # duplicate name: nothing stored
    with pytest.raises(DuplicateName):
        store.create_views_atomic(VP, "rfi", views, "pm")
    assert store.list_views(VP, "rfi", None) == []
    assert len(store.list_audit(VP)) == n_audit
    with pytest.raises(KeyError):
        store.create_views_atomic("nope-1", "rfi", _starter("A"), "pm")


def test_create_views_atomic_refuses_when_shared_views_exist(store, clock):
    from backend.errors import ViewsExist
    _vproject(store)
    store.create_view(VP, "rfi", _private("Mine", "a@nyase.com"), "a")  # private: no block
    store.create_views_atomic(VP, "rfi", _starter("A"), "pm")
    n_audit = len(store.list_audit(VP))
    with pytest.raises(ViewsExist):
        store.create_views_atomic(VP, "rfi", _starter("B"), "pm")
    assert [v["name"] for v in store.list_views(VP, "rfi", None)] == ["A"]
    assert len(store.list_audit(VP)) == n_audit
    rows = store.create_views_atomic(VP, "rfi", _starter("B"), "pm", require_no_shared=False)
    assert rows[0]["name"] == "B"


@pytest.mark.parametrize("used", ["decision", "visit"])
def test_create_views_atomic_refuses_used_id(store, clock, used):
    from backend.errors import ViewIdUsed
    _vproject(store)
    views = _starter("INC 1", "INC 2")
    if used == "decision":
        store.decide_view_atomic(VP, views[1]["id"], "r1", "accepted", None, "s", ok("s"),
                                 "o|u")
    else:
        store.set_last_seen(VP, "oid", views[1]["id"], clock())
    with pytest.raises(ViewIdUsed):
        store.create_views_atomic(VP, "rfi", views, "pm")
    assert store.list_views(VP, "rfi", None) == []


def test_starter_after_delete_has_no_old_decisions(store, clock):
    from backend.conditions import presets
    from tests.fixtures import LEGACY_TAG_SET
    _vproject(store)
    first = store.create_views_atomic(
        VP, "rfi", presets.increment_views(LEGACY_TAG_SET, None, []), "pm")
    store.decide_view_atomic(VP, first[2]["id"], "r1", "rejected", None, "s", ok("s"), "o|u")
    store.set_last_seen(VP, "oid", first[2]["id"], clock())
    for v in store.list_views(VP, "rfi", None):
        store.delete_view(VP, v["id"], v["version"], "pm")
    second = store.create_views_atomic(
        VP, "rfi", presets.increment_views(LEGACY_TAG_SET, None, []), "pm")
    assert [v["name"] for v in second] == [v["name"] for v in first]
    assert not {v["id"] for v in first} & {v["id"] for v in second}
    for v in second:
        assert store.get_view_decisions(VP, v["id"]) == {}
        assert store.get_last_seen(VP, "oid", v["id"]) is None


@pytest.mark.db
def test_create_views_atomic_concurrent_second_refused(pg_store, clock):
    from backend import pg_store as pg_store_mod
    from backend.errors import ViewsExist

    _vproject(pg_store)
    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    results: list = []

    def run(store, name):
        barrier.wait(timeout=10)
        try:
            results.append(store.create_views_atomic(VP, "rfi", _starter(name), "pm"))
        except Exception as e:  # noqa: BLE001 - checked below
            results.append(e)

    threads = [threading.Thread(target=run, args=a)
               for a in ((pg_store, "A"), (second, "B"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(type(r).__name__ for r in results) == ["ViewsExist", "list"]
    assert len(pg_store.list_views(VP, "rfi", None)) == 1
    assert any(isinstance(r, ViewsExist) for r in results)


def test_view_row_counts(store):
    _vproject(store)
    store.create_view(VP, "rfi", _shared("A"), "pm")
    store.create_view(VP, "rfi", _private("B", "a@nyase.com"), "a")
    store.decide_view_atomic(VP, "x", "r1", "accepted", None, "s", ok("s"), "o|u")
    counts = store.project_row_counts(VP)
    assert (counts["views"], counts["view_decisions"]) == (2, 1)


def test_unregister_drops_views_keeps_view_decisions(store, clock, rfi_factory):
    """Views reference the project row (as the catalog does): unregistering deletes them;
    view decisions (no foreign key, like review_decisions) stay under the project id."""
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.create_view(LEGACY, "rfi", _shared("INC 3", id="inc-3"), "admin@nya.com")
    store.create_view(LEGACY, "rfi", _private("Mine", "a@nya.com"), "a@nya.com")
    d = store.decide_view_atomic(LEGACY, "inc-3", "r1", "accepted", None, "s", ok("s"), "o|u")
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is None
    assert store.get_view_def(LEGACY, "inc-3") is None
    assert store.list_views(LEGACY, "rfi", "a@nya.com") == []
    assert store.get_view_decisions(LEGACY, "inc-3") == {"r1": d}
    counts = store.project_row_counts(LEGACY)
    assert (counts["views"], counts["view_decisions"]) == (0, 2)  # with _legacy's decision
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.create_view(LEGACY, "rfi", _shared("INC 3", id="inc-3"), "admin@nya.com")


def test_platform_change_keeps_views_and_view_decisions(store):
    """Views and their decisions are the project's own settings (like `increments`), not
    platform lookups: a platform-project change keeps them."""
    _vproject(store)
    store.set_platform_project(VP, HUB, PLAT_A, "Project A", "US", "admin@nyase.com")
    v = store.create_view(VP, "rfi", _shared("INC 3", id="inc-3"), "pm")
    d = store.decide_view_atomic(VP, "inc-3", "r1", "accepted", None, "s", ok("s"), "o|u")
    store.set_platform_project(VP, HUB, PLAT_B, "Project B", "US", "admin@nyase.com")
    assert store.get_view_def(VP, "inc-3") == v
    assert store.get_view_decisions(VP, "inc-3") == {"r1": d}


# ====================================================================== highlight rules

HP = "hl-1"  # highlight rules reference projects(id): the project must exist
HCOND = {"v": 1, "kind": "rfi",
         "root": {"all": [{"field": "status", "op": "in", "values": ["open"]}]}}
RULE_ID_RE = r"hr_[0-9a-f]{6}"


def _hproject(store, pid=HP):
    store.create_project(pid, "Highlights", "acc", "admin@nyase.com")
    return pid


def _rule(store, name, pid=HP, color="red", by="pm@nyase.com", **kw):
    return store.create_highlight_rule(pid, "rfi", name=name, color=color, condition=HCOND,
                                       by=by, **kw)


def test_migration_10_highlight_rules_is_additive():
    import re

    from backend import db
    from backend.store import PROJECT_DATA_TABLES

    assert db.MIGRATIONS[9] == (10, db._MIGRATION_HIGHLIGHT_RULES)
    sql = db._MIGRATION_HIGHLIGHT_RULES
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER TYPE"):
        assert re.search(rf"\b{word}\b", sql, re.I) is None, word
    # existing projects keep today's highlights; new ones default to rules
    assert sql.index("DEFAULT 'legacy'") < sql.index("SET DEFAULT 'rules'")
    assert "highlight_rules" in db.DATA_TABLES and "highlight_rules" in PROJECT_DATA_TABLES
    assert db.DATA_TABLES.index("highlight_rules") < db.DATA_TABLES.index("projects")


def test_migration_11_attachment_files_is_additive():
    import re

    from backend import db

    assert db.MIGRATIONS[10] == (11, db._MIGRATION_ATTACHMENT_FILES)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    sql = db._MIGRATION_ATTACHMENT_FILES
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER TYPE", "NOT NULL"):
        assert re.search(rf"{word}", sql, re.I) is None, word
    assert "ADD COLUMN attachment_files jsonb" in sql


def test_migration_13_history_unread_is_additive():
    import re

    from backend import db

    assert db.MIGRATIONS[12] == (13, db._MIGRATION_HISTORY_UNREAD)
    sql = db._MIGRATION_HISTORY_UNREAD
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER TYPE", "ALTER COLUMN"):
        assert re.search(rf"{word}", sql, re.I) is None, word
    # old code (no idea of the column) still inserts: it has a default, the trigger sets it
    assert "ADD COLUMN history_unread boolean NOT NULL DEFAULT true" in sql
    assert "BEFORE INSERT ON rfi_derived" in sql
    assert "BEFORE UPDATE OF activity_entries ON rfi_derived" in sql


def test_migration_14_history_inaccessible_is_additive():
    import re

    from backend import db

    assert db.MIGRATIONS[13] == (14, db._MIGRATION_HISTORY_INACCESSIBLE)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    sql = db._MIGRATION_HISTORY_INACCESSIBLE
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER TYPE", "ALTER COLUMN"):
        assert re.search(rf"{word}", sql, re.I) is None, word
    assert "ADD COLUMN history_inaccessible_at timestamptz" in sql


def test_migration_16_history_attempts_is_additive():
    import re

    from backend import db

    assert db.MIGRATIONS[15] == (16, db._MIGRATION_HISTORY_ATTEMPTS)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    sql = db._MIGRATION_HISTORY_ATTEMPTS
    # older code still running during a deploy keeps writing rfi_derived.history_attempted_at
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER"):
        assert re.search(rf"{word}", sql, re.I) is None, word
    assert "CREATE TABLE history_attempts" in sql
    assert "FROM rfi_derived" in sql and "history_attempted_at IS NOT NULL" in sql
    assert "history_attempts" in db.DATA_TABLES
    # bookkeeping, never a view input
    from backend.pg_store import _VIEW_GENERATION_SQL
    assert "history_attempts" not in _VIEW_GENERATION_SQL


def test_migration_17_audit_append_only_shape():
    from backend import db
    from tests.test_migrations_lint import problems

    sql = db._MIGRATION_AUDIT_APPEND_ONLY
    assert db.MIGRATIONS[16] == (17, sql)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    assert problems(sql) == []
    for part in ("BEFORE UPDATE OR DELETE ON audit_log", "FOR EACH ROW",
                 "BEFORE TRUNCATE ON audit_log", "FOR EACH STATEMENT",
                 f"current_setting('{db.AUDIT_TRUNCATE_GUC}', true) = 'on'",
                 f"current_database() ~ '{db.TEST_DB_PATTERN}'"):
        assert part in sql, part
    assert "CREATE OR REPLACE" not in sql  # a name clash fails loudly


def test_migration_17_sets_lock_timeout():
    from backend import db

    assert db._MIGRATION_AUDIT_APPEND_ONLY.lstrip().startswith("SET LOCAL lock_timeout = '5s';")


# ====================================================================== closed RFIs (migration 12)

def test_migration_12_closed_rfis_is_additive():
    import re

    from backend import db

    assert db.MIGRATIONS[11] == (12, db._MIGRATION_CLOSED_RFIS)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    sql = db._MIGRATION_CLOSED_RFIS
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE", "ALTER TYPE", "ALTER COLUMN"):
        assert re.search(rf"{word}", sql, re.I) is None, word
    # columns first, then the pin and the backfill (both in the migration itself)
    assert db._PIN_LEGACY_RECEIVED in sql and db._BACKFILL_CLOSED_RFIS in sql
    assert sql.index("ADD COLUMN detail_stale") < sql.index(db._BACKFILL_CLOSED_RFIS)
    assert "ADD COLUMN involvement_hash text" in sql


def test_migration_12_legacy_received_literal_matches():
    """Drift guard: the literal pinned by migration 12 is the old assignee-only rule."""
    from backend import db
    from backend.conditions.history import LEGACY_RECEIVED

    assert json.loads(db._LEGACY_RECEIVED_JSON) == LEGACY_RECEIVED
    assert LEGACY_RECEIVED["condition"] == {"all": [{"field": "assignedTo", "op": "in",
                                                     "values": [{"ref": "connection"}]}]}


def _reset_involvement(store, pid):
    """Simulate the state before migration 12's backfill: no derived rows at all (RFIs
    written before any crawl), so the backfill's INSERT step is exercised."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("DELETE FROM rfi_derived WHERE project_id = %s", (pid,))
    else:
        store._derived.pop(pid, None)


def _put_received_v2(store, pid, rid, received, def_hash):
    """A pre-migration received date: written raw (`set_received_v2` now also marks)."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute(
                "INSERT INTO rfi_derived (project_id, rfi_id, received_at_v2,"
                " received_def_hash, row_updated_at) VALUES (%s, %s, %s, %s, now())",
                (pid, rid, received, def_hash))
    else:
        e = store._derived_row(store._derived.setdefault(pid, {}), rid)
        e["received_v2"], e["received_def_hash"] = received, def_hash


def _migrate_12(store):
    """Run migration 12's data steps (Postgres: the exact migration statements)."""
    if hasattr(store, "_pool"):
        from backend import db

        with store._pool.connection() as conn:
            conn.execute(db._PIN_LEGACY_RECEIVED)
            conn.execute(db._BACKFILL_CLOSED_RFIS)
    else:
        store._migrate_12()


def test_migration_12_status_literals_match_constants():
    """Drift guard: the backfill's status arrays are TERMINAL_STATUSES / OPEN_STATUSES."""
    from backend import db
    from backend.store import TERMINAL_STATUSES

    def arr(values):
        return "ARRAY[" + ", ".join(f"'{v}'" for v in values) + "]"

    sql = db._BACKFILL_CLOSED_RFIS
    assert arr(TERMINAL_STATUSES) + ") THEN 3" in sql
    assert arr(OPEN_STATUSES) + ")" in sql


def test_migration_12_backfill_marks_and_groups(store, clock, rfi_factory):
    store.create_project("noid-1", "No identity", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    open_nya = rfi_factory(status="open")
    closed_v2 = rfi_factory(status="closed", assignedTo=[{"id": OTHER}])
    open_other = rfi_factory(status="openRev1", assignedTo=[{"id": OTHER}])
    answered_nya = rfi_factory(status="answered")
    rejected_nya = rfi_factory(status="rejected")
    void_other = rfi_factory(status="void", assignedTo=[{"id": OTHER}])
    rev2_nya = rfi_factory(status="openRev2")
    both = rfi_factory(status="closed")  # received in history AND assigned to NYA now
    gone_nya = rfi_factory(status="open")
    rows = [open_nya, closed_v2, open_other, answered_nya, rejected_nya, void_other, rev2_nya,
            both, gone_nya]
    store.upsert_detail_rows(P, rows)
    store.mark_deleted(P, {gone_nya["id"]})
    noid = rfi_factory(status="open")  # assigned to ME, but the project has no identity
    store.upsert_detail_rows("noid-1", [noid])
    _reset_involvement(store, P)
    _reset_involvement(store, "noid-1")
    ids = [r["id"] for r in rows]
    assert store.get_rfi_derived(P, ids) == {}
    assert store.get_rfi_derived("noid-1", [noid["id"]]) == {}
    received = clock() - timedelta(days=30)
    _put_received_v2(store, P, closed_v2["id"], received, "h1")
    _put_received_v2(store, P, both["id"], received, "h1")
    _migrate_12(store)

    d = store.get_rfi_derived(P, ids)
    assert set(d) == set(ids)  # a derived row for every stored RFI
    a, b, c, e = (d[i] for i in ids[:4])
    assert (a["viewGroup"], a["nyaSeenSource"], a["nyaSeenAccount"]) == (1, "current", ME)
    assert a["nyaFirstSeenAt"] is not None and a["nyaLastSeenAt"] is not None
    assert (b["viewGroup"], b["nyaSeenSource"], b["nyaSeenAccount"]) == (3, "history", ME)
    assert b["nyaFirstSeenAt"] == received == b["nyaLastSeenAt"]
    assert (c["viewGroup"], c["nyaFirstSeenAt"], c["nyaSeenSource"]) == (2, None, None)
    assert c["nyaSeenAccount"] is None
    assert (e["viewGroup"], e["nyaSeenSource"]) == (2, "current")
    assert all(x["detailStale"] is False for x in d.values())
    assert (d[rejected_nya["id"]]["viewGroup"], d[rejected_nya["id"]]["nyaSeenSource"]) == (
        3, "current")
    assert (d[void_other["id"]]["viewGroup"], d[void_other["id"]]["nyaFirstSeenAt"]) == (3, None)
    assert (d[rev2_nya["id"]]["viewGroup"], d[rev2_nya["id"]]["nyaSeenSource"]) == (1, "current")
    # history step runs first: the earlier sighting keeps source 'history'
    h = d[both["id"]]
    assert (h["viewGroup"], h["nyaFirstSeenAt"], h["nyaSeenSource"], h["nyaSeenAccount"]) == (
        3, received, "history", ME)
    assert h["nyaLastSeenAt"] is not None and h["nyaLastSeenAt"] > received
    # deleted rows are backfilled too (gone_from_acc counts them)
    g = d[gone_nya["id"]]
    assert (g["viewGroup"], g["nyaSeenSource"]) == (1, "current")
    assert store.view_health(P)["gone_from_acc"] == 1
    # a project without an ACC identity: no current mark, groups from status only
    n = store.get_rfi_derived("noid-1", [noid["id"]])[noid["id"]]
    assert (n["viewGroup"], n["nyaFirstSeenAt"], n["nyaSeenAccount"]) == (2, None, None)
    got = store.get_rfi(P, closed_v2["id"])
    assert (got.view_group, got.nya_first_seen_at, got.nya_seen_source) == (3, received,
                                                                             "history")
    assert store.get_rfi(P, open_other["id"]).nya_first_seen_at is None


def test_migration_12_pins_legacy_received(store):
    from backend.conditions.history import LEGACY_RECEIVED
    from backend.store import SETTINGS_AUDIT_ACTIONS

    store.create_project("pin-a", "A", "acc", "admin@nya.com")
    store.create_project("pin-b", "B", "acc", "admin@nya.com")
    mine = {"v": 1, "kind": "rfi", "when": "first_true_in_history",
            "condition": {"all": [{"field": "status", "op": "in", "values": ["open"]}]},
            "fallback": []}
    store.put_settings_doc("pin-b", "received:rfi", mine, 0, "pm@nya.com")
    _migrate_12(store)
    _migrate_12(store)  # idempotent
    assert store.get_settings_doc("pin-a", "received:rfi") == {"version": 1,
                                                               "value": LEGACY_RECEIVED}
    assert store.get_settings_doc("pin-b", "received:rfi") == {"version": 1, "value": mine}
    pins = [a for a in store.list_audit("pin-a") if a["by"] == "migration-12"]
    assert [(a["action"], a["detail"]) for a in pins] == [
        (SETTINGS_AUDIT_ACTIONS["received:rfi"], {"before": None, "after": LEGACY_RECEIVED})]
    assert not [a for a in store.list_audit("pin-b") if a["by"] == "migration-12"]


def test_stored_rfi_exposes_involvement_fields(store, rfi_factory):
    r = rfi_factory()
    store.upsert_detail_rows(P, [r])
    got = store.get_rfi(P, r["id"])
    # the upsert groups it (no identity: not involved, unmarked)
    assert (got.view_group, got.nya_first_seen_at, got.nya_seen_source) == (2, None, None)
    assert StoredRfi(data={}, first_seen_at=None, became_candidate_at=None,
                     acc_updated_at=None, has_detail=False,
                     deleted_at=None).view_group is None


def test_list_live_statuses(store, rfi_factory):
    a, b, c = (rfi_factory(status=s) for s in ("open", "answered", "weirdNew"))
    store.upsert_detail_rows(P, [a, b, c])
    store.mark_deleted(P, [c["id"]])
    assert store.list_live_statuses(P) == {"open", "answered"}
    assert store.list_live_statuses("nobody") == set()


def test_rule_checks():
    import re

    from backend.store import MAX_RULES, check_rule_color, check_rule_name, new_rule_id

    assert MAX_RULES == 30
    assert check_rule_name("  Impacting work  ") == "Impacting work"
    assert check_rule_name("x" * 60) == "x" * 60
    for bad in ("", "   ", "x" * 61, "a\x07b", None, 5):
        with pytest.raises(ValueError, match="invalid_name"):
            check_rule_name(bad)
    assert check_rule_color("amber") == "amber"
    for bad in ("pink", "", None, "Red"):
        with pytest.raises(ValueError, match="invalid_color"):
            check_rule_color(bad)
    assert re.fullmatch(RULE_ID_RE, new_rule_id())


def test_highlight_rules_empty(store):
    _hproject(store)
    assert store.list_highlight_rules(HP, "rfi") == []
    with pytest.raises(KeyError):
        store.list_highlight_rules("nope-1", "rfi")


def test_create_appends_and_audits(store, clock):
    import re

    _hproject(store)
    t0 = clock()
    a = _rule(store, "  Impacting work in field ", color="orange")
    assert re.fullmatch(RULE_ID_RE, a["id"])
    assert a == {"id": a["id"], "kind": "rfi", "name": "Impacting work in field",
                 "color": "orange", "condition": HCOND, "position": 0, "enabled": True,
                 "version": 1, "created_at": t0, "created_by": "pm@nyase.com",
                 "updated_at": t0, "updated_by": "pm@nyase.com"}
    clock.advance(minutes=1)
    b = _rule(store, "INC 3 CCD", color="blue", enabled=False, rule_id="inc3_field_ccd")
    assert (b["id"], b["position"], b["enabled"]) == ("inc3_field_ccd", 1, False)
    assert store.list_highlight_rules(HP, "rfi") == [a, b]
    with pytest.raises(ValueError):  # an existing id
        _rule(store, "Other", rule_id="inc3_field_ccd")
    with pytest.raises(KeyError):
        _rule(store, "X", pid="nope-1")
    (audit, *_) = store.list_audit(HP)
    assert (audit["action"], audit["by"]) == ("highlight_rule_created", "pm@nyase.com")
    d = audit["detail"]
    assert (d["kind"], d["id"], d["name"], d["before"]) == ("rfi", b["id"], "INC 3 CCD", None)
    assert d["after"]["id"] == b["id"] and d["after"]["color"] == "blue"
    assert d["after"]["condition"] == HCOND and d["after"]["enabled"] is False
    assert d["after"]["created_at"] == clock().isoformat()


def test_create_duplicate_name_folded(store):
    from backend.errors import DuplicateName

    _hproject(store)
    _rule(store, "Impacting work in field")
    n = len(store.list_audit(HP))
    with pytest.raises(DuplicateName) as e:
        _rule(store, "  impacting  WORK in field")
    assert e.value.what == "rule"
    assert len(store.list_highlight_rules(HP, "rfi")) == 1
    assert len(store.list_audit(HP)) == n


def test_create_31st_rule_limit(store):
    from backend.errors import RuleLimit

    _hproject(store)
    for i in range(30):
        _rule(store, f"Rule {i}")
    with pytest.raises(RuleLimit) as e:
        _rule(store, "Rule 30")
    assert e.value.limit == 30
    assert len(store.list_highlight_rules(HP, "rfi")) == 30


def test_create_invalid_name_color(store):
    _hproject(store)
    for name, color, err in (("", "red", "invalid_name"), ("x" * 61, "red", "invalid_name"),
                             ("a\x07b", "red", "invalid_name"),
                             ("Fine", "pink", "invalid_color")):
        with pytest.raises(ValueError, match=err):
            _rule(store, name, color=color)
    with pytest.raises(ValueError):  # a condition must be an object
        store.create_highlight_rule(HP, "rfi", name="C", color="red", condition=None, by="pm")
    assert store.list_highlight_rules(HP, "rfi") == []
    assert [a["action"] for a in store.list_audit(HP)] == ["project_created"]


def test_update_version_conflict_returns_current_writes_nothing(store, clock):
    from backend.errors import StaleRule

    _hproject(store)
    r = _rule(store, "Overdue")
    clock.advance(minutes=1)
    r2 = store.update_highlight_rule(HP, "rfi", r["id"], expected_version=1, by="b@nyase.com",
                                     name="Overdue now", color="amber")
    assert (r2["name"], r2["color"], r2["version"], r2["updated_at"], r2["updated_by"],
            r2["created_at"], r2["position"]) == ("Overdue now", "amber", 2, clock(),
                                                  "b@nyase.com", r["created_at"], 0)
    (audit, *_) = store.list_audit(HP)
    assert audit["action"] == "highlight_rule_updated"
    assert audit["detail"]["before"]["name"] == "Overdue"
    assert audit["detail"]["after"]["name"] == "Overdue now"
    n = len(store.list_audit(HP))
    with pytest.raises(StaleRule) as e:  # a second editor still holding version 1
        store.update_highlight_rule(HP, "rfi", r["id"], expected_version=1, by="c@nyase.com",
                                    name="Lost")
    assert e.value.current == r2
    assert store.list_highlight_rules(HP, "rfi") == [r2]
    assert len(store.list_audit(HP)) == n
    for bad in ({"name": " "}, {"color": "pink"}, {"condition": "x"}, {}):
        with pytest.raises(ValueError):
            store.update_highlight_rule(HP, "rfi", r["id"], expected_version=2, by="b", **bad)
    assert store.list_highlight_rules(HP, "rfi") == [r2]


def test_update_rename_duplicate_folded(store):
    from backend.errors import DuplicateName

    _hproject(store)
    a = _rule(store, "Alpha")
    _rule(store, "Beta")
    with pytest.raises(DuplicateName):
        store.update_highlight_rule(HP, "rfi", a["id"], expected_version=1, by="b",
                                    name=" BETA ")
    # renaming a rule to a case variant of its own name is fine
    got = store.update_highlight_rule(HP, "rfi", a["id"], expected_version=1, by="b",
                                      name="ALPHA")
    assert got["name"] == "ALPHA"


def test_update_enabled_only_audits_enabled_disabled(store):
    _hproject(store)
    r = _rule(store, "Overdue")
    off = store.update_highlight_rule(HP, "rfi", r["id"], expected_version=1, by="b",
                                      enabled=False)
    assert (off["enabled"], off["version"]) == (False, 2)
    on = store.update_highlight_rule(HP, "rfi", r["id"], expected_version=2, by="b",
                                     enabled=True, name="Overdue")  # same name: not a change
    assert (on["enabled"], on["version"]) == (True, 3)
    store.update_highlight_rule(HP, "rfi", r["id"], expected_version=3, by="b",
                                enabled=False, color="teal")
    actions = [a["action"] for a in store.list_audit(HP)][:3]
    assert actions == ["highlight_rule_updated", "highlight_rule_enabled",
                       "highlight_rule_disabled"]
    detail = store.list_audit(HP)[2]["detail"]
    assert (detail["kind"], detail["id"], detail["name"]) == ("rfi", r["id"], "Overdue")
    assert (detail["before"]["enabled"], detail["after"]["enabled"]) == (True, False)


def test_update_unknown_keyerror(store):
    _hproject(store)
    with pytest.raises(KeyError):
        store.update_highlight_rule(HP, "rfi", "hr_000000", expected_version=1, by="b",
                                    name="X")
    with pytest.raises(KeyError):
        store.update_highlight_rule("nope-1", "rfi", "hr_000000", expected_version=1, by="b",
                                    name="X")
    with pytest.raises(KeyError):
        store.delete_highlight_rule(HP, "rfi", "hr_000000", expected_version=1, by="b")


def test_delete_compacts_positions_and_audits_before(store):
    _hproject(store)
    a, b, c = (_rule(store, n) for n in ("A", "B", "C"))
    store.delete_highlight_rule(HP, "rfi", b["id"], expected_version=1, by="d@nyase.com")
    rules = store.list_highlight_rules(HP, "rfi")
    assert [(r["id"], r["position"], r["version"]) for r in rules] == [
        (a["id"], 0, 1), (c["id"], 1, 1)]
    (audit, *_) = store.list_audit(HP)
    assert (audit["action"], audit["by"]) == ("highlight_rule_deleted", "d@nyase.com")
    d = audit["detail"]
    assert (d["kind"], d["id"], d["name"], d["after"]) == ("rfi", b["id"], "B", None)
    assert d["before"]["condition"] == HCOND and d["before"]["position"] == 1
    assert _rule(store, "b")["position"] == 2  # the name is free again


def test_delete_stale_version(store):
    from backend.errors import StaleRule

    _hproject(store)
    r = _rule(store, "A")
    r2 = store.update_highlight_rule(HP, "rfi", r["id"], expected_version=1, by="b",
                                     color="gray")
    n = len(store.list_audit(HP))
    with pytest.raises(StaleRule) as e:
        store.delete_highlight_rule(HP, "rfi", r["id"], expected_version=1, by="b")
    assert e.value.current == r2
    assert store.list_highlight_rules(HP, "rfi") == [r2]
    assert len(store.list_audit(HP)) == n


def test_reorder_same_set_ok_versions_unchanged(store):
    _hproject(store)
    a, b, c = (_rule(store, n) for n in ("A", "B", "C"))
    got = store.reorder_highlight_rules(HP, "rfi", [c["id"], a["id"], b["id"]], by="r")
    assert [(r["id"], r["position"], r["version"]) for r in got] == [
        (c["id"], 0, 1), (a["id"], 1, 1), (b["id"], 2, 1)]
    assert store.list_highlight_rules(HP, "rfi") == got
    (audit, *_) = store.list_audit(HP)
    assert (audit["action"], audit["detail"]) == (
        "highlight_rule_reordered",
        {"kind": "rfi", "before": [a["id"], b["id"], c["id"]],
         "after": [c["id"], a["id"], b["id"]]})


def test_reorder_different_set_rules_changed(store):
    from backend.errors import RulesChanged

    _hproject(store)
    a, b = _rule(store, "A"), _rule(store, "B")
    current = store.list_highlight_rules(HP, "rfi")
    n = len(store.list_audit(HP))
    for ids in ([a["id"]], [a["id"], b["id"], "hr_ffffff"], [a["id"], a["id"]],
                [a["id"], a["id"], b["id"]], "nope"):
        with pytest.raises(RulesChanged) as e:
            store.reorder_highlight_rules(HP, "rfi", ids, by="r")
        assert e.value.current == current
    assert store.list_highlight_rules(HP, "rfi") == current
    assert len(store.list_audit(HP)) == n


def test_replace_rules_one_audit_keeps_ids(store):
    from backend.errors import DuplicateName, RuleLimit

    _hproject(store)
    old = _rule(store, "Old")
    n = len(store.list_audit(HP))
    given = [{"id": "impacting_field", "name": "Impacting work in field", "color": "red",
              "condition": HCOND, "enabled": True},
             {"id": "inc3_field_ccd", "name": "INC 3 CCD", "color": "blue",
              "condition": HCOND, "enabled": False}]
    assert store.replace_highlight_rules(HP, "rfi", given, by="import:flags.json") == 2
    rules = store.list_highlight_rules(HP, "rfi")
    assert [(r["id"], r["name"], r["color"], r["enabled"], r["position"], r["version"],
             r["created_by"]) for r in rules] == [
        ("impacting_field", "Impacting work in field", "red", True, 0, 1, "import:flags.json"),
        ("inc3_field_ccd", "INC 3 CCD", "blue", False, 1, 1, "import:flags.json")]
    audits = store.list_audit(HP)
    assert len(audits) == n + 1
    assert audits[0]["action"] == "highlight_rules_migrated"
    d = audits[0]["detail"]
    assert d["kind"] == "rfi"
    assert [r["id"] for r in d["before"]] == [old["id"]]
    assert [r["id"] for r in d["after"]] == ["impacting_field", "inc3_field_ccd"]
    # invalid input writes nothing
    for bad, err in (([{**given[0], "color": "pink"}], ValueError),
                     ([given[0], {**given[1], "name": " impacting WORK in field"}],
                      DuplicateName),
                     ([given[0], {**given[1], "id": "impacting_field"}], ValueError),
                     ([{**given[0], "id": f"r{i}", "name": f"R{i}"} for i in range(31)],
                      RuleLimit)):
        with pytest.raises(err):
            store.replace_highlight_rules(HP, "rfi", bad, by="import:flags.json")
        assert store.list_highlight_rules(HP, "rfi") == rules
    assert len(store.list_audit(HP)) == n + 1


def test_replace_rules_expect_empty_refuses_when_rules_exist(store):
    """The import's precondition: checked and replaced under the same lock, so a rule created
    (e.g. from the app) between the CLI's check and its write is never silently replaced."""
    from backend.errors import RulesChanged

    _hproject(store)
    given = [{"id": "impacting_field", "name": "Impacting", "color": "red",
              "condition": HCOND, "enabled": True}]
    assert store.replace_highlight_rules(HP, "rfi", given, by="i", expect_empty=True) == 1
    current = store.list_highlight_rules(HP, "rfi")
    n = len(store.list_audit(HP))
    with pytest.raises(RulesChanged) as e:
        store.replace_highlight_rules(HP, "rfi", [{**given[0], "name": "Other"}], by="i",
                                      expect_empty=True)
    assert e.value.current == current
    assert store.list_highlight_rules(HP, "rfi") == current
    assert len(store.list_audit(HP)) == n


def test_rules_project_isolation(store):
    from backend.errors import RulesChanged

    _hproject(store)
    _hproject(store, "hl-2")
    a = _rule(store, "Same name")
    b = _rule(store, "Same name", pid="hl-2")  # names are per project
    assert store.list_highlight_rules(HP, "rfi") == [a]
    assert store.list_highlight_rules("hl-2", "rfi") == [b]
    with pytest.raises(KeyError):  # another project's rule id
        store.update_highlight_rule("hl-2", "rfi", a["id"], expected_version=1, by="b",
                                    name="X")
    with pytest.raises(KeyError):
        store.delete_highlight_rule("hl-2", "rfi", a["id"], expected_version=1, by="b")
    with pytest.raises(RulesChanged):
        store.reorder_highlight_rules("hl-2", "rfi", [a["id"]], by="b")
    assert store.list_highlight_rules(HP, "rfi") == [a]
    assert store.project_row_counts(HP)["highlight_rules"] == 1


def test_rules_bad_item_kind(store):
    _hproject(store)
    r = _rule(store, "A")
    calls = (
        lambda: store.list_highlight_rules(HP, "issue"),
        lambda: store.create_highlight_rule(HP, "issue", name="B", color="red",
                                            condition=HCOND, by="b"),
        lambda: store.update_highlight_rule(HP, "issue", r["id"], expected_version=1, by="b",
                                            name="X"),
        lambda: store.delete_highlight_rule(HP, "issue", r["id"], expected_version=1, by="b"),
        lambda: store.reorder_highlight_rules(HP, "issue", [r["id"]], by="b"),
        lambda: store.replace_highlight_rules(HP, "issue", [], by="b"),
    )
    for call in calls:
        with pytest.raises(ValueError):
            call()
    assert store.list_highlight_rules(HP, "rfi") == [r]


def test_new_project_source_rules_existing_rules(store, clock, rfi_factory):
    from backend.store import HIGHLIGHT_SOURCES

    assert HIGHLIGHT_SOURCES == ("legacy", "rules")
    p = _hproject(store)
    assert store.get_project(p)["highlight_source"] == "rules"
    assert store.list_projects()[0]["highlight_source"] == "rules"
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert store.get_project(LEGACY)["highlight_source"] == "rules"


def test_set_highlight_source_audit_once(store, clock):
    """A row still on the retired `legacy` source moves to `rules` (audited once)."""
    _hproject(store)
    force_highlight_source(store, HP, "legacy")
    clock.advance(minutes=1)
    got = store.set_highlight_source(HP, "rules", by="admin@nyase.com")
    assert got["highlight_source"] == "rules" == store.get_project(HP)["highlight_source"]
    assert (got["updated_at"], got["updated_by"]) == (clock(), "admin@nyase.com")
    (audit, *_) = store.list_audit(HP)
    assert (audit["action"], audit["by"], audit["detail"]) == (
        "highlight_source_set", "admin@nyase.com", {"from": "legacy", "to": "rules"})
    n = len(store.list_audit(HP))
    store.set_highlight_source(HP, "rules", by="admin@nyase.com")  # unchanged: no audit
    assert len(store.list_audit(HP)) == n
    with pytest.raises(KeyError):
        store.set_highlight_source("nope-1", "rules", by="admin@nyase.com")


def test_set_highlight_source_refuses_legacy(store, clock):
    """`legacy` (and anything else) is refused: nothing written, no audit."""
    _hproject(store)
    n = len(store.list_audit(HP))
    for source in ("legacy", "auto"):
        with pytest.raises(ValueError):
            store.set_highlight_source(HP, source, by="admin@nyase.com")
    assert store.get_project(HP)["highlight_source"] == "rules"
    assert len(store.list_audit(HP)) == n


def test_unregister_existing_deletes_rules(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    _rule(store, "A", pid=LEGACY)
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.project_row_counts(LEGACY)["highlight_rules"] == 0
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    assert store.list_highlight_rules(LEGACY, "rfi") == []
    _rule(store, "A", pid=LEGACY)


def test_platform_change_keeps_highlight_rules(store):
    _hproject(store)
    store.set_platform_project(HP, HUB, PLAT_A, "Project A", "US", "admin@nyase.com")
    r = _rule(store, "A")
    store.set_platform_project(HP, HUB, PLAT_B, "Project B", "US", "admin@nyase.com")
    assert store.list_highlight_rules(HP, "rfi") == [r]


def test_noop_rule_update_and_same_order_reorder_write_nothing(store):
    """Saving a rule unchanged, or dropping it where it was: no version bump, no audit (a
    stale version is still 409)."""
    from backend.errors import StaleRule

    _hproject(store)
    a, b = _rule(store, "A"), _rule(store, "B")
    n = len(store.list_audit(HP))
    same = store.update_highlight_rule(HP, "rfi", a["id"], expected_version=1, by="x",
                                       name="  A ", color="red",
                                       condition=json.loads(json.dumps(HCOND)), enabled=True)
    assert same["version"] == 1 and same["updated_by"] == a["updated_by"]
    assert store.list_highlight_rules(HP, "rfi")[0] == a
    rules = store.reorder_highlight_rules(HP, "rfi", [a["id"], b["id"]], by="x")
    assert [r["id"] for r in rules] == [a["id"], b["id"]]
    assert store.list_highlight_rules(HP, "rfi") == [a, b]
    assert len(store.list_audit(HP)) == n
    with pytest.raises(StaleRule):
        store.update_highlight_rule(HP, "rfi", a["id"], expected_version=7, by="x", name="A")
    # a real change still bumps and audits
    renamed = store.update_highlight_rule(HP, "rfi", a["id"], expected_version=1, by="x",
                                          name="a")
    assert renamed["version"] == 2 and len(store.list_audit(HP)) == n + 1


def test_rule_update_compares_condition_type_strictly(store):
    """1 == True in Python: a condition edit from 1 to true is still a change."""
    _hproject(store)
    one = {"v": 1, "kind": "rfi", "root": {"field": "x", "op": "eq", "value": 1}}
    rule = store.create_highlight_rule(HP, "rfi", name="A", color="red", condition=one,
                                       by="x")
    got = store.update_highlight_rule(HP, "rfi", rule["id"], expected_version=1, by="x",
                                      condition={**one, "root": {**one["root"], "value": True}})
    assert got["version"] == 2 and got["condition"]["root"]["value"] is True
    # key order alone is not a change
    same = store.update_highlight_rule(HP, "rfi", rule["id"], expected_version=2, by="x",
                                       condition=dict(reversed(list(got["condition"].items()))))
    assert same["version"] == 2


def test_check_rfi_number():
    from backend.store import RFI_NUMBER_MAX, check_rfi_number
    assert check_rfi_number(" 02027 ") == "02027"
    assert check_rfi_number("#2027.1") == "2027.1" and check_rfi_number("# A-12") == "A-12"
    for bad in (None, "", "  ", "#", ".1", "20%", "2027;", "x" * (RFI_NUMBER_MAX + 1)):
        with pytest.raises(ValueError):
            check_rfi_number(bad)


# ====================================================================== involvement on upsert


def _d(store, rid):
    return store.get_rfi_derived(P, [rid])[rid]


def _widened(data):
    ids = [x.get("id") for x in (data.get("assignedTo") or []) + (data.get("coReviewers") or [])
           if isinstance(x, dict)]
    return ME in ids


def test_upsert_marks_current_involvement_and_group(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    mine, theirs = rfi_factory(status="open"), rfi_factory(assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [mine, theirs])
    d = _d(store, mine["id"])
    assert (d["viewGroup"], d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"],
            d["nyaSeenAccount"]) == (1, t0, t0, "current", ME)
    got = store.get_rfi(P, mine["id"])
    assert (got.view_group, got.nya_first_seen_at, got.nya_seen_source) == (1, t0, "current")
    d = _d(store, theirs["id"])
    assert d["viewGroup"] == 2 and d["nyaFirstSeenAt"] is None and d["nyaSeenSource"] is None
    assert d["detailStale"] is False


def test_upsert_mark_is_sticky_and_advances_last_seen(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**r, "assignedTo": [{"id": OTHER}]}])
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["viewGroup"]) == (t0, t0, 2)
    t2 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**r, "assignedTo": [{"id": ME}]}])
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["viewGroup"]) == (t0, t2, 1)
    assert d["nyaSeenSource"] == "current"


def test_upsert_involved_predicate_counts_coreviewer(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_detail_rows(P, [r], involved=_widened)
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["nyaFirstSeenAt"]) == (1, t0)
    other = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_detail_rows(P, [other])  # no predicate: assignee only
    assert _d(store, other["id"])["viewGroup"] == 2
    assert _d(store, other["id"])["nyaFirstSeenAt"] is None


def test_view_group_answered_with_nya_is_group_2(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="answered")
    store.upsert_search_rows(P, [r])
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["nyaFirstSeenAt"]) == (2, t0)  # marked, but not group 1


def test_upsert_reopened_terminal_regroups_and_flags_detail(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed")
    store.upsert_detail_rows(P, [r])
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["detailStale"]) == (3, False)
    store.upsert_search_rows(P, [{"id": r["id"], "status": "open"}])
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["detailStale"]) == (1, True)
    store.upsert_search_rows(P, [{"id": r["id"], "title": "edited"}])  # still open: kept
    assert _d(store, r["id"])["detailStale"] is True
    store.upsert_detail_rows(P, [{**r, "status": "open", "title": "edited"}])
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["detailStale"]) == (1, False)


def test_upsert_open_to_closed_flags_detail_stale(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r, s = rfi_factory(status="open"), rfi_factory(status="answered")
    store.upsert_detail_rows(P, [r, s])
    store.upsert_search_rows(P, [{**r, "status": "closed"}, {**s, "status": "openRev1"}])
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["detailStale"]) == (3, True)
    assert (_d(store, s["id"])["viewGroup"], _d(store, s["id"])["detailStale"]) == (1, False)
    # a detail read that also flips the status leaves it cleared
    store.upsert_detail_rows(P, [{**r, "status": "open"}])
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["detailStale"]) == (1, False)


def test_became_candidate_at_tracks_group_1_entry(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    every = lambda d: True  # noqa: E731
    closed, mine = rfi_factory(status="closed"), rfi_factory(status="open")
    theirs = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [closed, mine, theirs], scope=every)
    assert store.get_rfi(P, closed["id"]).became_candidate_at is None
    got = store.get_rfi(P, mine["id"])
    assert got.became_candidate_at == t0 == got.first_seen_at  # not "new"
    assert store.get_rfi(P, theirs["id"]).became_candidate_at is None
    t1 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**theirs, "assignedTo": [{"id": ME}]}], scope=every)
    assert store.get_rfi(P, theirs["id"]).became_candidate_at == t1
    clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**mine, "title": "edited"}], scope=every)  # stays group 1
    assert store.get_rfi(P, mine["id"]).became_candidate_at == t0
    # scope is not what drives it
    nothing = lambda d: False  # noqa: E731
    store.upsert_search_rows(P, [{**mine, "title": "edited again"}], scope=nothing)
    assert store.get_rfi(P, mine["id"]).became_candidate_at == t0
    assert mine["id"] not in store.scope_ids(P)
    # deleted -> back in group 1 is an entry
    store.mark_deleted(P, {mine["id"]})
    t3 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**mine, "title": "edited again"}], scope=every)
    assert store.get_rfi(P, mine["id"]).became_candidate_at == t3
    # leaving group 1 and coming back is an entry
    store.upsert_search_rows(P, [{"id": closed["id"], "status": "answered"}], scope=every)
    assert store.get_rfi(P, closed["id"]).became_candidate_at is None
    t4 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{"id": closed["id"], "status": "open"}], scope=every)
    assert store.get_rfi(P, closed["id"]).became_candidate_at == t4


def test_identical_detail_clears_detail_stale(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed")
    store.upsert_detail_rows(P, [r])
    store.upsert_search_rows(P, [{"id": r["id"], "status": "open"}])
    assert _d(store, r["id"])["detailStale"] is True
    opened = store.get_rfi(P, r["id"]).data
    assert store.upsert_detail_rows(P, [opened]) == 0  # payload identical: no rfis write
    assert _d(store, r["id"])["detailStale"] is False


def test_legacy_coreviewer_then_assignee_gets_candidate_at(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    clock()
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_search_rows(P, [r], involved=_widened)
    assert store.get_rfi(P, r["id"]).became_candidate_at is None
    assert _d(store, r["id"])["viewGroup"] == 1
    t1 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**r, "assignedTo": [{"id": ME}]}], involved=_widened)
    assert store.get_rfi(P, r["id"]).became_candidate_at == t1


# ---------------------------------------------------------- history half, refresh_involvement

def test_set_received_v2_marks_history_first_sighting(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    clock()
    r = rfi_factory(status="closed", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [r])
    assert _d(store, r["id"])["nyaFirstSeenAt"] is None
    mar3 = fx.BASE_TIME - timedelta(days=30)
    store.set_received_v2(P, {r["id"]: (mar3, "h1")})
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"], d["nyaSeenAccount"],
            d["receivedAtV2"]) == (mar3, mar3, "history", ME, mar3)
    t1 = clock.advance(minutes=1)
    store.upsert_search_rows(P, [{**r, "assignedTo": [{"id": ME}]}])  # later current mark
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"]) == (mar3, t1, "history")


def test_set_received_v2_earlier_history_replaces_later_current(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    earlier = t0 - timedelta(days=10)
    store.set_received_v2(P, {r["id"]: (earlier, "h1")})
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"]) == (earlier, t0, "history")
    # a later history date never replaces the first sighting
    s = rfi_factory(status="open")
    store.upsert_search_rows(P, [s])
    later = t0 + timedelta(days=1)
    store.set_received_v2(P, {s["id"]: (later, "h1")})
    d = _d(store, s["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"]) == (t0, later, "current")


def test_set_received_v2_none_never_clears_mark(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    store.set_received_v2(P, {r["id"]: (None, "h2")})
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"], d["nyaSeenAccount"],
            d["receivedAtV2"], d["receivedDefHash"]) == (t0, t0, "current", ME, None, "h2")
    u = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [u])
    store.set_received_v2(P, {u["id"]: (None, "h2")})
    assert _d(store, u["id"])["nyaFirstSeenAt"] is None


def test_set_received_v2_earlier_history_replaces_account(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    assert _d(store, r["id"])["nyaSeenAccount"] == ME
    store.replace_connection(P, "at2", "rt2", 3600, OTHER, "NYA 2")
    store.set_received_v2(P, {r["id"]: (t0 + timedelta(days=1), "h1")})  # later: account kept
    assert _d(store, r["id"])["nyaSeenAccount"] == ME
    earlier = t0 - timedelta(days=2)
    store.set_received_v2(P, {r["id"]: (earlier, "h1")})
    d = _d(store, r["id"])
    assert (d["nyaFirstSeenAt"], d["nyaSeenSource"], d["nyaSeenAccount"]) == (
        earlier, "history", OTHER)


def test_refresh_involvement_marks_regroups_sets_hash(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    clock()
    co = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    mine = rfi_factory(status="open")
    gone = rfi_factory(status="closed", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_search_rows(P, [co, mine, gone])
    store.mark_deleted(P, {gone["id"]})
    assert _d(store, co["id"])["viewGroup"] == 2
    assert store.get_project(P)["involvement_hash"] is None
    t1 = clock.advance(minutes=1)
    got = store.refresh_involvement(P, _widened, "inv-1")
    assert got == {"marked": 2, "regrouped": 1}  # co + gone marked; co 2 -> 1
    d = _d(store, co["id"])
    assert (d["viewGroup"], d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"],
            d["nyaSeenAccount"]) == (1, t1, t1, "current", ME)
    assert _d(store, gone["id"])["nyaFirstSeenAt"] == t1  # deleted rows too
    assert store.get_project(P)["involvement_hash"] == "inv-1"
    assert store.refresh_involvement(P, _widened, "inv-1") == {"marked": 0, "regrouped": 0}
    with pytest.raises(KeyError):
        store.refresh_involvement("nope-1", _widened, "h")


def _resp(user, at):
    return {"id": f"resp-{user}-{at.timestamp()}", "createdBy": user,
            "createdAt": at.isoformat().replace("+00:00", "Z")}


def test_coreviewer_answered_leaves_with_nya_now(store, clock, rfi_factory):
    """#53: co-reviewer (not assignee) RFI NYA answered, still open -> group 2; an assignee
    one stays in group 1; a response by someone else changes nothing."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    co = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}],
                     responses=[_resp(ME, t0)])
    asg = rfi_factory(status="open", coReviewers=[{"id": ME}], responses=[_resp(ME, t0)])
    other = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}],
                        responses=[_resp(OTHER, t0)])
    store.upsert_detail_rows(P, [co, asg, other], involved=_widened)
    # "Received by NYA" unknown (history not read): the round start is unknown, NYA keeps it
    assert [_d(store, r["id"])["viewGroup"] for r in (co, asg, other)] == [1, 1, 1]
    store.set_received_v2(P, {r["id"]: (t0, "h1") for r in (co, asg, other)})
    clock.advance(minutes=1)
    store.upsert_detail_rows(P, [{**r, "title": "seen again"} for r in (co, asg, other)],
                             involved=_widened)
    assert [_d(store, r["id"])["viewGroup"] for r in (co, asg, other)] == [2, 1, 1]
    assert _d(store, co["id"])["nyaFirstSeenAt"] == t0  # still marked: listed under group 2


def test_coreviewer_answer_before_received_does_not_count(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_detail_rows(P, [r], involved=_widened)
    store.set_received_v2(P, {r["id"]: (t0 + timedelta(hours=2), "h1")})
    store.upsert_detail_rows(P, [{**r, "responses": [_resp(ME, t0 + timedelta(hours=1))]}],
                             involved=_widened)
    assert _d(store, r["id"])["viewGroup"] == 1
    store.upsert_detail_rows(P, [{**r, "responses": [_resp(ME, t0 + timedelta(hours=2))]}],
                             involved=_widened)
    assert _d(store, r["id"])["viewGroup"] == 2


def _all(data):
    return True


def test_reopen_starts_a_new_round(store, clock, rfi_factory):
    """#53: a status change into open stamps `open_round_at` at the previous write; NYA's
    earlier answer no longer counts until NYA answers again."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    first = _resp(ME, t0)
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_detail_rows(P, [r], involved=_widened, scope=_all)
    store.set_received_v2(P, {r["id"]: (t0, "h1")})
    r = {**r, "responses": [first]}
    store.upsert_detail_rows(P, [r], involved=_widened, scope=_all)
    assert _d(store, r["id"])["viewGroup"] == 2
    t1 = clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": "answered"}], involved=_widened, scope=_all)
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (2, None)
    t2 = clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": "openRev1"}], involved=_widened, scope=_all)
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["openRoundAt"]) == (1, t1)  # stamped at the "answered" write
    assert store.get_rfi(P, r["id"]).became_candidate_at == t2  # an entry into group 1
    clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": "openRev1", "title": "edited"}],
                             involved=_widened, scope=_all)
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (1, t1)
    again = _resp(ME, clock.advance(hours=1))
    store.upsert_detail_rows(P, [{**r, "status": "openRev1", "title": "edited",
                                  "responses": [first, again]}], involved=_widened, scope=_all)
    # the round only the sync saw counts as not answered until the log confirms it
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (1, t1)
    from backend.rfi_rounds import RfiRound
    store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(2, t2, "log", t2, t2)]})
    assert store.regroup_after_rounds(P, [r["id"]], involved=_widened) == 1
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (2, t2)


def test_refresh_involvement_regroups_answered_coreviewer_and_fills_round(store, clock,
                                                                          rfi_factory):
    """#53 rollout: the rule pass (stale involvement hash) moves answered co-reviewer RFIs to
    group 2 and takes the round start of an RFI reopened before the stamp from its log."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    old = _resp(ME, t0)
    plain = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}],
                        responses=[old])
    reopened = rfi_factory(status="openRev1", assignedTo=[{"id": OTHER}],
                           coReviewers=[{"id": ME}], responses=[old])
    store.upsert_detail_rows(P, [plain, reopened], involved=lambda d: True)
    store.set_received_v2(P, {plain["id"]: (t0, "h1"), reopened["id"]: (t0, "h1")})
    reopen_at = t0 + timedelta(days=1)
    store.set_activity_log(P, {reopened["id"]: ("sig", None, [
        {"id": "a1", "published": "2026-01-01T00:00:00Z", "model": "rfi",
         "differences": [{"propertyName": "status", "oldValue": "draft", "newValue": "open"}]},
        {"id": "a2", "published": reopen_at.isoformat().replace("+00:00", "Z"), "model": "rfi",
         "differences": [{"propertyName": "status", "oldValue": "answered",
                          "newValue": "openRev1"}]},
        {"id": "a3", "published": (reopen_at + timedelta(hours=1)).isoformat().replace(
            "+00:00", "Z"), "model": "rfi",  # the next workflow step: same round
         "differences": [{"propertyName": "status", "oldValue": "openRev1",
                          "newValue": "openRev2"}]}])})
    clock.advance(days=2)
    store.refresh_involvement(P, _widened, "inv-new")
    assert _d(store, plain["id"])["viewGroup"] == 2
    d = _d(store, reopened["id"])
    assert (d["viewGroup"], d["openRoundAt"]) == (1, reopen_at)
    assert _d(store, plain["id"])["openRoundAt"] is None


def test_refresh_involvement_narrower_rule_keeps_marks(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    clock.advance(minutes=1)
    got = store.refresh_involvement(P, lambda d: False, "inv-none")
    assert got == {"marked": 0, "regrouped": 1}
    d = _d(store, r["id"])
    assert (d["viewGroup"], d["nyaFirstSeenAt"], d["nyaLastSeenAt"], d["nyaSeenSource"]) == (
        2, t0, t0, "current")


def test_refresh_involvement_never_touches_became_candidate_at(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    clock()
    every = lambda d: True  # noqa: E731
    co = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    closed = rfi_factory(status="closed")
    store.upsert_search_rows(P, [co, closed], scope=every)
    store.upsert_search_rows(P, [{"id": closed["id"], "status": "open"}], scope=every)
    before = {i: (store.get_rfi(P, i).became_candidate_at, _d(store, i)["detailStale"])
              for i in (co["id"], closed["id"])}
    scope_before = store.scope_ids(P)
    clock.advance(minutes=1)
    store.refresh_involvement(P, _widened, "inv-1")
    assert _d(store, co["id"])["viewGroup"] == 1
    after = {i: (store.get_rfi(P, i).became_candidate_at, _d(store, i)["detailStale"])
             for i in (co["id"], closed["id"])}
    assert after == before
    assert store.get_rfi(P, co["id"]).became_candidate_at is None  # no "new" badge
    assert store.scope_ids(P) == scope_before


# ====================================================================== group reads, health, detail queue


def _x_scope(data):
    return str(data.get("title") or "").startswith("X")


def _ids(rows):
    return [r.data["id"] for r in rows]


def _group_fixture(store, rfi_factory):
    """a: open NYA (1); b: open other (2, unmarked); c: answered NYA (2); d: closed NYA (3);
    e: open NYA out of scope; f: closed NYA deleted. All but e in scope."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a = rfi_factory(status="open", title="X a")
    b = rfi_factory(status="open", title="X b", assignedTo=[{"id": OTHER}])
    c = rfi_factory(status="answered", title="X c")
    d = rfi_factory(status="closed", title="X d")
    e = rfi_factory(status="open", title="Y e")
    f = rfi_factory(status="closed", title="X f")
    store.upsert_search_rows(P, [a, b, c, d, e, f], scope=_x_scope)
    store.mark_deleted(P, {f["id"]})
    return a, b, c, d, e, f


def test_view_rows_filters_scope_mark_group(store, rfi_factory):
    a, b, c, d, e, f = _group_fixture(store, rfi_factory)
    assert _ids(store.view_rows(P, 1)) == [a["id"]]
    assert _ids(store.view_rows(P, 2)) == [c["id"]]
    assert _ids(store.view_rows(P, 3)) == [d["id"]]
    assert _ids(store.view_rows(P, None)) == sorted([a["id"], c["id"], d["id"]])
    got = store.view_rows(P, 1)[0]
    assert isinstance(got, StoredRfi) and got.view_group == 1
    assert store.view_rows("other-1", None) == []


def test_view_group_counts_match_view_rows(store, rfi_factory):
    assert store.view_group_counts(P) == {1: 0, 2: 0, 3: 0}
    _group_fixture(store, rfi_factory)
    counts = store.view_group_counts(P)
    assert counts == {1: 1, 2: 1, 3: 1}
    for g in (1, 2, 3):
        assert len(store.view_rows(P, g)) == counts[g]


def test_view_health_counts_unread_and_old_format(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    none, cur, old, stale, empty, gone = (rfi_factory(status="open") for _ in range(6))
    store.upsert_detail_rows(P, [none, cur, old, stale, empty, gone])
    entry = {"model": "rfi", "action": "x", "published": "2026-01-01T00:00:00Z"}
    store.set_activity_log(P, {
        cur["id"]: ("s1", None, [entry]),
        old["id"]: ("s1", None, [{"action": "x"}]),  # stored before `model` was kept
        stale["id"]: ("s1", None, [entry]),
        empty["id"]: ("s1", None, []),
    })
    store.mark_history_stale(P, {stale["id"]})  # entries stored: not "unread"
    store.mark_deleted(P, {gone["id"]})
    comments_only = rfi_factory(status="open")
    store.upsert_detail_rows(P, [comments_only])
    store.set_rfi_comments(P, {comments_only["id"]: ("c1", [{"body": "hi"}])})
    h = store.view_health(P)
    assert h["history_unread"] == 3  # none + old + comments_only (comments do not count)
    assert h["history_inaccessible"] == 0
    assert set(h) == {"history_unread", "history_inaccessible", "gone_from_acc",
                      "detail_waiting", "ungrouped"}


def test_view_health_unread_follows_log_rewrites(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a, b = rfi_factory(status="open"), rfi_factory(status="open")
    store.upsert_detail_rows(P, [a, b])
    entry = {"model": "rfi", "action": "x", "published": "2026-01-01T00:00:00Z"}
    store.set_activity_log(P, {a["id"]: ("s1", None, [{"action": "x"}]),
                               b["id"]: ("s1", None, [entry])})
    assert store.view_health(P)["history_unread"] == 1
    store.set_activity_log(P, {a["id"]: ("s2", None, [entry])})  # re-read: current
    store.mark_history_stale(P, {b["id"]})
    assert store.view_health(P)["history_unread"] == 0
    if hasattr(store, "_pool"):  # a write by code that does not know the counter column
        with store._pool.connection() as conn:
            conn.execute("UPDATE rfi_derived SET activity_entries = '[{\"action\": \"x\"}]'"
                         " WHERE project_id = %s AND rfi_id = %s", (P, b["id"]))
            conn.execute("UPDATE rfi_derived SET activity_entries = '{}'::jsonb"
                         " WHERE project_id = %s AND rfi_id = %s", (P, a["id"]))
        assert store.view_health(P)["history_unread"] == 2


def test_history_inaccessible_leaves_unread_and_clears_on_read(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a, b, c, gone = (rfi_factory(status="open") for _ in range(4))
    store.upsert_detail_rows(P, [a, b, c, gone])
    entry = {"model": "rfi", "action": "x", "published": "2026-01-01T00:00:00Z"}
    store.set_activity_log(P, {c["id"]: ("s1", None, [entry])})
    store.mark_deleted(P, {gone["id"]})
    assert store.history_unread_ids(P) == sorted([a["id"], b["id"]])
    store.set_history_inaccessible(P, {a["id"], gone["id"]})
    store.set_history_inaccessible(P, set())
    h = store.view_health(P)
    assert (h["history_unread"], h["history_inaccessible"]) == (1, 1)
    assert store.history_unread_ids(P) == [b["id"]]
    assert store.history_unread_ids(P, inaccessible=True) == [a["id"]]  # for a retry
    store.set_history_inaccessible(P, {a["id"]})  # idempotent
    assert store.view_health(P)["history_inaccessible"] == 1
    store.set_activity_log(P, {a["id"]: ("s1", None, [entry])})  # a read succeeded: cleared
    h = store.view_health(P)
    assert (h["history_unread"], h["history_inaccessible"]) == (1, 0)
    assert store.history_unread_ids(P) == [b["id"]]
    assert store.history_unread_ids(P, inaccessible=True) == []


@pytest.mark.parametrize("ignored_status", ["void", "draft"])
def test_void_and_private_rows_are_ignored(store, rfi_factory, ignored_status):
    """Revision 2: void RFIs and RFIs ACC refuses as not visible stay stored (void keeps its
    terminal group) but are listed, counted and read nowhere."""
    a, b, c, d, e, f = _group_fixture(store, rfi_factory)
    void = rfi_factory(status=ignored_status, title="X void")
    private = rfi_factory(status="open", title="X private")
    void_gone = rfi_factory(status=ignored_status, title="X void gone")
    store.upsert_search_rows(P, [void, private, void_gone], scope=_x_scope)
    store.mark_deleted(P, {void_gone["id"]})
    store.set_history_inaccessible(P, {private["id"]})
    assert store.get_rfi(P, void["id"]).view_group == (3 if ignored_status == "void" else 2)
    assert store.get_rfi(P, void["id"]).ignored and store.get_rfi(P, private["id"]).ignored
    assert store.get_rfi(P, private["id"]).history_inaccessible_at is not None
    assert not store.get_rfi(P, a["id"]).ignored
    assert store.get_rfi(P, a["id"]).history_inaccessible_at is None
    assert _ids(store.view_rows(P, None)) == sorted([a["id"], c["id"], d["id"]])
    assert _ids(store.view_rows(P, 3)) == [d["id"]]
    assert _ids(store.view_rows(P, 1)) == [a["id"]]
    assert store.view_group_counts(P) == {1: 1, 2: 1, 3: 1}
    h = store.view_health(P)
    assert h["history_unread"] == 5  # a b c d e: no log stored; void/private not counted
    assert h["history_inaccessible"] == 1
    assert h["gone_from_acc"] == 1  # f (the deleted void row is ignored)
    assert h["detail_waiting"] == 1  # d (the void row in group 3 is ignored)
    assert h["ungrouped"] == 0
    assert void["id"] not in store.history_unread_ids(P)
    assert store.history_unread_ids(P, inaccessible=True) == [private["id"]]
    store.set_history_inaccessible(P, {void["id"]})
    assert store.history_unread_ids(P, inaccessible=True) == [private["id"]]  # void: never
    marks = {m["id"]: m for m in store.rfi_marks(P)}
    assert all(marks[i]["ignored"] for i in (void["id"], private["id"], void_gone["id"]))
    assert not any(marks[x["id"]]["ignored"] for x in (a, b, c, d, e, f))


def test_pg_view_health_never_reads_activity_logs(pg_store):
    from backend import pg_store as pg_store_mod

    with pg_store._pool.connection() as conn:
        plan = "\n".join(r[0] for r in conn.execute(
            "EXPLAIN (VERBOSE) " + pg_store_mod._VIEW_HEALTH_SQL, ("ucsf-1",)).fetchall())
    assert "history_unread" in plan and "activity_entries" not in plan


def test_view_health_counts_gone_marked_rows(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    mine = rfi_factory(status="open", title="X mine")
    theirs = rfi_factory(status="open", title="X theirs", assignedTo=[{"id": OTHER}])
    closed_search = rfi_factory(status="closed", title="X cs")
    closed_detail = rfi_factory(status="closed", title="X cd")
    closed_other = rfi_factory(status="closed", title="X co", assignedTo=[{"id": OTHER}])
    reclosed = rfi_factory(status="open", title="X rc")
    store.upsert_search_rows(P, [mine, theirs, closed_search, closed_other], scope=_x_scope)
    store.upsert_detail_rows(P, [closed_detail, reclosed], scope=_x_scope)
    store.upsert_search_rows(P, [{"id": reclosed["id"], "status": "closed"}], scope=_x_scope)
    assert _d(store, reclosed["id"])["detailStale"] is True
    store.mark_deleted(P, {mine["id"], theirs["id"]})
    h = store.view_health(P)
    assert h["gone_from_acc"] == 1  # marked + deleted; unmarked deleted not counted
    # closed_search (marked, group 3, no detail) + reclosed (detail read, then closed: stale)
    assert h["detail_waiting"] == 2
    assert mine["id"] not in _ids(store.view_rows(P, None))


def test_rfi_marks_every_row_with_mark_scope_and_group(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    mine = rfi_factory(status="open", title="X mine", customIdentifier="0042")
    theirs = rfi_factory(status="open", title="X theirs", assignedTo=[{"id": OTHER}])
    out = rfi_factory(status="open", title="Y out")  # marked, out of scope
    gone = rfi_factory(status="closed", title="X gone")
    blank = rfi_factory(status="open", title="X blank", customIdentifier=None)
    store.upsert_search_rows(P, [mine, theirs, out, gone, blank], scope=_x_scope)
    store.mark_deleted(P, {gone["id"]})
    got = {m["id"]: m for m in store.rfi_marks(P)}
    assert set(got) == {r["id"] for r in (mine, theirs, out, gone, blank)}
    assert got[mine["id"]] == {"id": mine["id"], "number": "0042", "deleted": False,
                               "marked": True, "inScope": True, "viewGroup": 1,
                               "ignored": False}
    assert got[theirs["id"]]["marked"] is False and got[theirs["id"]]["viewGroup"] == 2
    assert got[out["id"]]["marked"] is True and got[out["id"]]["inScope"] is False
    assert got[gone["id"]]["deleted"] is True and got[gone["id"]]["marked"] is True
    assert got[blank["id"]]["number"] == ""
    assert store.rfi_marks("other-project") == []


def test_detail_due_oldest_first_and_limit(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t = fx.BASE_TIME
    c1 = rfi_factory(status="closed", updatedAt=fx.iso(t + timedelta(days=3)))
    c2 = rfi_factory(status="closed", updatedAt=fx.iso(t + timedelta(days=1)))
    c3 = rfi_factory(status="closed", updatedAt=fx.iso(t + timedelta(days=2)))
    s = rfi_factory(status="closed", updatedAt=fx.iso(t + timedelta(days=9)),
                    assignedTo=[{"id": OTHER}])  # unmarked, will go stale
    unmarked = rfi_factory(status="closed", assignedTo=[{"id": OTHER}])
    read = rfi_factory(status="closed")
    gone = rfi_factory(status="closed", updatedAt=fx.iso(t))
    store.upsert_search_rows(P, [c1, c2, c3, unmarked, gone])
    store.upsert_detail_rows(P, [s, read])
    store.upsert_search_rows(P, [{"id": s["id"], "status": "open"}])  # detail_stale
    store.mark_deleted(P, {gone["id"]})
    assert store.detail_due(P, 10) == [s["id"], c2["id"], c3["id"], c1["id"]]
    assert store.detail_due(P, 2) == [s["id"], c2["id"]]
    assert store.detail_due(P, 0) == []


def test_nonterminal_without_detail_skips_closed(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    op = rfi_factory(status="open", title="X op")
    ans = rfi_factory(status="answered", title="X ans")
    odd = rfi_factory(status="weirdNew", title="X odd")
    other = rfi_factory(status="open", title="X other", assignedTo=[{"id": OTHER}])  # unmarked
    closed = rfi_factory(status="closed", title="X cl")
    void = rfi_factory(status="void", title="X vo")
    read = rfi_factory(status="open", title="X rd")
    out = rfi_factory(status="open", title="Y out")
    gone = rfi_factory(status="open", title="X gone")
    store.upsert_search_rows(P, [op, ans, odd, other, closed, void, out, gone], scope=_x_scope)
    store.upsert_detail_rows(P, [read], scope=_x_scope)
    store.mark_deleted(P, {gone["id"]})
    assert store.get_rfi(P, other["id"]).nya_first_seen_at is None
    assert store.nonterminal_without_detail(P) == sorted([op["id"], ans["id"], odd["id"]])


def test_detail_due_includes_reopened_stale_rows(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed")
    store.upsert_detail_rows(P, [r])
    assert store.detail_due(P, 10) == []
    store.upsert_search_rows(P, [{"id": r["id"], "status": "open"}])
    assert store.get_rfi(P, r["id"]).has_detail is True
    assert store.detail_due(P, 10) == [r["id"]]
    assert store.detail_due(P, 10) == [r["id"]]  # a read never clears it
    store.upsert_detail_rows(P, [{**r, "status": "open"}])
    assert store.detail_due(P, 10) == []


# ---------------------------------------------------------- review follow-ups


def _ungroup(store, pid, rid):
    """A row written by pre-12 code after the migration: marked, no view_group."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("UPDATE rfi_derived SET view_group = NULL"
                         " WHERE project_id = %s AND rfi_id = %s", (pid, rid))
    else:
        store._derived[pid][rid]["view_group"] = None


def test_view_health_counts_marked_rows_without_group(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a, b = rfi_factory(status="open", title="X a"), rfi_factory(status="open", title="X b")
    theirs = rfi_factory(status="open", title="X t", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [a, b, theirs], scope=_x_scope)
    assert store.view_health(P)["ungrouped"] == 0
    _ungroup(store, P, a["id"])
    _ungroup(store, P, theirs["id"])  # unmarked rows count too
    assert store.view_health(P)["ungrouped"] == 2
    assert _ids(store.view_rows(P, None)) == [b["id"]]  # the drop the counter shows
    store.upsert_search_rows(P, [{**a, "title": "X a2"}], scope=_x_scope)  # rewritten: fixed
    assert store.view_health(P)["ungrouped"] == 1
    store.upsert_search_rows(P, [theirs], scope=_x_scope)  # same data: still rewritten
    assert store.view_health(P)["ungrouped"] == 0


def _drop_derived(store, pid, rid):
    """A row inserted by pre-12 code after the migration: no derived row at all."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("DELETE FROM rfi_derived WHERE project_id = %s AND rfi_id = %s",
                         (pid, rid))
    else:
        store._derived[pid].pop(rid)


def test_unchanged_row_without_group_is_regrouped_and_marked(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a = rfi_factory(status="open", title="X a")
    store.upsert_search_rows(P, [a], scope=_x_scope)
    _drop_derived(store, P, a["id"])
    assert store.view_rows(P, None) == []
    assert store.view_health(P)["ungrouped"] == 1
    store.upsert_search_rows(P, [a], scope=_x_scope)  # identical search row
    assert _ids(store.view_rows(P, 1)) == [a["id"]]
    assert store.view_health(P)["ungrouped"] == 0
    assert store.upsert_search_rows(P, [a], scope=_x_scope) == 0  # grouped: no rewrite


def _set_raw_activity(store, pid, rid, value):
    if hasattr(store, "_pool"):
        from psycopg.types.json import Jsonb
        with store._pool.connection() as conn:
            conn.execute("UPDATE rfi_derived SET activity_entries = %s"
                         " WHERE project_id = %s AND rfi_id = %s", (Jsonb(value), pid, rid))
    else:
        store._derived[pid][rid]["acts"] = value


def test_history_signatures_non_array_log_counts_as_unread(store):
    store.set_activity_log(P, {"bad": ("sig-b", None, [{"id": "1", "model": "rfi"}]),
                               "ok": ("sig-o", None, [{"id": "1", "model": "rfi"}])})
    _set_raw_activity(store, P, "bad", {"not": "a list"})
    assert store.get_history_signatures(P, ["bad", "ok"]) == {"ok": ("sig-o", None)}


def test_set_activity_log_resets_received_hash(store, clock, rfi_factory):
    """A re-read log whose received date is not saved is re-derived later (and marks)."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [r])
    entry = {"model": "rfi", "action": "x", "published": "2026-01-01T00:00:00Z"}
    store.set_activity_log(P, {r["id"]: ("s1", None, [entry])})
    store.set_received_v2(P, {r["id"]: (None, "h")})  # derived under h: nothing received
    assert store.received_backlog(P, "h", 10) == {}
    store.set_activity_log(P, {r["id"]: ("s2", None, [entry, {**entry, "action": "y"}])})
    assert _d(store, r["id"])["receivedDefHash"] is None
    assert list(store.received_backlog(P, "h", 10)) == [r["id"]]  # re-derived next pass
    received = clock() - timedelta(days=3)
    store.set_received_v2(P, {r["id"]: (received, "h")})
    d = _d(store, r["id"])
    assert (d["receivedAtV2"], d["nyaFirstSeenAt"], d["nyaSeenSource"]) == (
        received, received, "history")
    assert store.received_backlog(P, "h", 10) == {}


def test_upsert_reconnect_keeps_old_account_and_marks_new_with_new(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open")
    store.upsert_search_rows(P, [r])
    assert _d(store, r["id"])["nyaSeenAccount"] == ME
    store.replace_connection(P, "at2", "rt2", 3600, OTHER, "NYA 2")
    clock.advance(minutes=1)
    s = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [{**r, "assignedTo": [{"id": OTHER}], "title": "edited"}, s])
    d = _d(store, r["id"])
    assert (d["nyaSeenAccount"], d["viewGroup"]) == (ME, 1)  # involved again: account kept
    d = _d(store, s["id"])
    assert (d["nyaSeenAccount"], d["nyaSeenSource"], d["viewGroup"]) == (OTHER, "current", 1)


def test_closed_rfi_marked_by_history_only_is_listed(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="closed", title="X r", assignedTo=[{"id": OTHER}])
    store.upsert_search_rows(P, [r], scope=_x_scope)
    assert store.view_rows(P, 3) == [] and store.view_group_counts(P)[3] == 0
    received = clock() - timedelta(days=60)
    store.set_received_v2(P, {r["id"]: (received, "h1")})
    assert _ids(store.view_rows(P, 3)) == [r["id"]]
    assert _ids(store.view_rows(P, None)) == [r["id"]]
    assert store.view_group_counts(P) == {1: 0, 2: 0, 3: 1}
    got = store.view_rows(P, 3)[0]
    assert (got.view_group, got.nya_first_seen_at, got.nya_seen_source) == (3, received,
                                                                            "history")


def test_stored_rfi_involvement_fields_on_every_read(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open", customIdentifier="04711")
    store.upsert_search_rows(P, [r])
    want = (1, t0, "current")

    def inv(row):
        return (row.view_group, row.nya_first_seen_at, row.nya_seen_source)

    assert inv(store.get_rfi(P, r["id"])) == want
    assert inv(store.get_rfis(P, [r["id"]])[r["id"]]) == want
    assert [inv(x) for _, x in store.find_rfis_by_number(P, "04711")] == [want]
    assert [inv(x) for x in store.scope_rows(P)] == [want]
    assert [inv(x) for x in store.open_candidates(P, ME)] == [want]
    found = store.find_rfis_by_number(P, "04711")[0][1]
    assert found.data == store.get_rfi(P, r["id"]).data
    assert found.first_seen_at == t0 and found.has_detail is False


def test_involvement_reads_are_per_project(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.create_project("iso-1", "Iso", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    store.replace_connection("iso-1", "at", "rt", 3600, ME, "NYA")
    t0 = clock()
    r = rfi_factory(status="open", title="X r")
    store.upsert_detail_rows(P, [r], scope=_x_scope)
    store.upsert_search_rows("iso-1", [{**r, "status": "closed"}], scope=_x_scope)
    assert store.view_group_counts(P) == {1: 1, 2: 0, 3: 0}
    assert store.view_group_counts("iso-1") == {1: 0, 2: 0, 3: 1}
    assert store.detail_due(P, 10) == []
    assert store.detail_due("iso-1", 10) == [r["id"]]
    assert store.view_health(P) == {"history_unread": 1, "history_inaccessible": 0,
                                    "gone_from_acc": 0, "detail_waiting": 0, "ungrouped": 0}
    assert store.view_health("iso-1")["detail_waiting"] == 1
    iso_before = store.get_rfi_derived("iso-1", [r["id"]])
    clock.advance(minutes=1)
    assert store.refresh_involvement(P, lambda d: False, "inv-x") == {"marked": 0,
                                                                     "regrouped": 1}
    assert store.get_rfi_derived("iso-1", [r["id"]]) == iso_before
    assert store.get_project("iso-1")["involvement_hash"] is None
    rows = store.view_rows(P, None)  # one row, with P's own derived columns
    assert [(x.view_group, x.nya_first_seen_at) for x in rows] == [(2, t0)]
    assert [x.view_group for x in store.view_rows("iso-1", None)] == [3]


@pytest.mark.parametrize("status", ["void", "draft"])
def test_ignored_status_returns_to_views_with_original_mark(store, clock, rfi_factory, status):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    original = store.get_rfi(P, r["id"]).nya_first_seen_at
    clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": status}])
    assert store.view_rows(P, None) == []
    assert store.view_group_counts(P) == {1: 0, 2: 0, 3: 0}
    clock.advance(hours=1)
    store.upsert_detail_rows(P, [r])
    assert _ids(store.view_rows(P, 1)) == [r["id"]]
    assert store.get_rfi(P, r["id"]).nya_first_seen_at == original


def test_inaccessible_readable_history_is_still_a_retry_candidate(store, rfi_factory):
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    store.set_activity_log(P, {r["id"]: ("s", None, [])})
    store.set_history_inaccessible(P, [r["id"]])
    assert store.history_unread_ids(P) == []
    assert store.history_unread_ids(P, inaccessible=True) == [r["id"]]


def test_history_retry_order_rotates_across_readable_and_private(store, clock, rfi_factory):
    a, b, c = [rfi_factory(id=i, status="open") for i in ("a", "b", "c")]
    store.upsert_detail_rows(P, [a, b, c])
    store.set_history_inaccessible(P, ["b"])
    assert store.history_unread_ids(P, inaccessible=None) == ["a", "b", "c"]
    store.set_history_attempted(P, ["a", "b"])
    assert store.history_unread_ids(P, inaccessible=None) == ["c", "a", "b"]
    clock.advance(minutes=1)
    store.set_history_attempted(P, ["a"])
    assert store.history_unread_ids(P, inaccessible=None) == ["c", "b", "a"]


def test_history_attempted_reads_last_attempt_times(store, clock, rfi_factory):
    a, b, c = [rfi_factory(id=i, status="open") for i in ("a", "b", "c")]
    store.upsert_detail_rows(P, [a, b, c])
    assert store.history_attempted(P, ["a", "b", "c"]) == {}
    store.set_history_attempted(P, ["a", "b"])
    first = clock()
    clock.advance(minutes=1)
    store.set_history_attempted(P, ["a"])
    store.set_activity_log(P, {"b": ("s", None, [])})  # a read keeps the attempt time
    assert store.history_attempted(P, ["a", "b", "c", "zz"]) == {"a": clock(), "b": first}
    assert store.history_attempted(P, []) == {}


def test_refresh_does_not_claim_sync_observation(store, clock, rfi_factory):
    store.create_project(P, "Project", "acc", "admin")
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r], involved=lambda _: False)
    clock.advance(hours=1)
    store.refresh_involvement(P, lambda _: True, "broad")
    got = store.get_rfi(P, r["id"])
    assert got.nya_first_seen_at == clock()
    assert got.nya_observed_at is None
    clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "title": "changed"}], involved=lambda _: True)
    assert store.get_rfi(P, r["id"]).nya_observed_at == clock()


def test_pg_store_old_writer_clears_private_mark_only_when_writing_nonnull_log(pg_store, rfi_factory):
    r = rfi_factory(status="open")
    pg_store.upsert_detail_rows(P, [r])
    pg_store.set_activity_log(P, {r["id"]: ("s", None, [])})
    pg_store.set_history_inaccessible(P, [r["id"]])
    with pg_store._pool.connection() as conn:
        conn.execute("UPDATE rfi_derived SET activity_signature = 'old'"
                     " WHERE project_id = %s AND rfi_id = %s", (P, r["id"]))
    assert pg_store.get_rfi(P, r["id"]).ignored
    with pg_store._pool.connection() as conn:
        conn.execute("UPDATE rfi_derived SET activity_entries = NULL"
                     " WHERE project_id = %s AND rfi_id = %s", (P, r["id"]))
    assert pg_store.get_rfi(P, r["id"]).ignored
    with pg_store._pool.connection() as conn:
        conn.execute("UPDATE rfi_derived SET activity_entries = '[]'::jsonb"
                     " WHERE project_id = %s AND rfi_id = %s", (P, r["id"]))
    assert not pg_store.get_rfi(P, r["id"]).ignored
    # INSERT, including a writer supplying both columns, also obeys the trigger.
    other = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    pg_store.upsert_detail_rows(P, [other])
    with pg_store._pool.connection() as conn:
        conn.execute("DELETE FROM rfi_derived WHERE project_id = %s AND rfi_id = %s", (P, other["id"]))
        conn.execute("INSERT INTO rfi_derived (project_id, rfi_id, row_updated_at,"
                     " activity_entries, history_inaccessible_at)"
                     " VALUES (%s, %s, now(), '[]'::jsonb, now())", (P, other["id"]))
    assert not pg_store.get_rfi(P, other["id"]).ignored


def test_incremental_stale_respects_sync_hours():
    from datetime import datetime, timedelta, timezone

    from backend.store import incremental_stale
    utc = timezone.utc
    # PST (UTC-8): 20:00 PT = 04:00 UTC next day; 06:00 PT = 14:00 UTC
    last = datetime(2026, 12, 4, 3, 50, tzinfo=utc)  # 19:50 PT, last scheduled run
    assert not incremental_stale(datetime(2026, 12, 4, 4, 15, tzinfo=utc), last)  # 20:15 PT
    assert not incremental_stale(datetime(2026, 12, 4, 11, 0, tzinfo=utc), last)  # 03:00 PT
    assert not incremental_stale(datetime(2026, 12, 4, 14, 20, tzinfo=utc), last)  # 06:20 grace
    assert incremental_stale(datetime(2026, 12, 4, 14, 31, tzinfo=utc), last)  # 06:31, no run
    # in hours: plain 30 min
    now = datetime(2026, 12, 4, 20, 0, tzinfo=utc)  # 12:00 PT
    assert not incremental_stale(now, now - timedelta(minutes=29))
    assert incremental_stale(now, now - timedelta(minutes=31))
    # the scheduler stopped well before the window closed: stale at night too
    assert incremental_stale(datetime(2026, 12, 4, 11, 0, tzinfo=utc),
                             datetime(2026, 12, 4, 2, 0, tzinfo=utc))  # last 18:00 PT
    assert incremental_stale(now, None)
    assert incremental_stale(now, now - timedelta(minutes=31), hours=None)


# ====================================================================== NYA internal columns

IC_BY = "oid-pm|pm@nya.com"
IC_NAME = "Pat PM"


def _ic_setup(store):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    for n in (2, 3):
        store.create_view(P, "rfi", _shared(f"INC {n}", id=f"inc-{n}", owner_key="a@nya.com"),
                          IC_BY)
    return {v["id"]: v for v in store.list_views(P, "rfi", None)}


def _ic_col(store, name, type_="text", scope="view", view="inc-3", options=None,
            add_to=None):
    from backend import internal_columns as ic

    body = {"name": name, "type": type_, "scope": scope,
            "viewId": view if scope == "view" else None}
    if options is not None:
        body["options"] = options
    store.now.advance(seconds=1)  # creation order = list order
    col, updated = store.create_internal_column(P, ic.check_new_column(body), by=IC_BY,
                                                by_name=IC_NAME, add_to_view=add_to)
    return (col, updated) if add_to is not None else col


def _ic_set(store, col, rfi, value, expected=None, by=IC_BY, by_name=IC_NAME):
    return store.set_internal_value(P, column_id=col["id"], rfi_id=rfi, value=value,
                                    expected_version=expected, by=by, by_name=by_name,
                                    audit={"column": col["id"], "columnName": col["name"],
                                           "view": "inc-3", "viewName": "INC 3",
                                           "rfi": rfi, "rfiNumber": "001"})


def _ic_audits(store, action):
    return [a for a in store.list_audit(P, 500) if a["action"] == action]


def _ic_archive(store, col_id, archived, version):
    return store.set_internal_column_archived(P, col_id, archived, expected_version=version,
                                              by=IC_BY, by_name=IC_NAME)


def test_internal_column_create_list_archive_restore(store, clock):
    _ic_setup(store)
    col = _ic_col(store, "Hot")
    assert col["key"] == "nya:hot" and col["version"] == 1 and col["viewId"] == "inc-3"
    assert col["createdByName"] == IC_NAME and col["orphaned"] is False
    proj = _ic_col(store, "Engr", scope="project")
    assert proj["viewId"] is None and proj["viewCreatedAt"] is None
    assert [c["id"] for c in store.list_internal_columns(P)] == ["hot", "engr"]
    arch = _ic_archive(store, "hot", True, 1)
    assert arch["archivedAt"] is not None and arch["version"] == 2
    assert arch["archivedByName"] == IC_NAME
    assert [c["id"] for c in store.list_internal_columns(P)] == ["engr"]
    assert [c["id"] for c in store.list_internal_columns(P, include_archived=True)] == [
        "hot", "engr"]
    back = _ic_archive(store, "hot", False, 2)
    assert back["archivedAt"] is None and back["version"] == 3
    assert [a["detail"]["column"] for a in _ic_audits(store, "internal_column_created")] == [
        "engr", "hot"]
    assert len(_ic_audits(store, "internal_column_archived")) == 1
    assert len(_ic_audits(store, "internal_column_restored")) == 1


def test_internal_column_create_adds_to_view_in_one_tx(store, clock):
    from backend.errors import StaleView

    views = _ic_setup(store)
    v3 = views["inc-3"]
    with pytest.raises(StaleView):
        _ic_col(store, "Hot", add_to=("inc-3", v3["version"] + 5, None))
    assert store.list_internal_columns(P, include_archived=True) == []
    col, view = _ic_col(store, "Hot", add_to=("inc-3", v3["version"],
                                              [{"key": "title", "enabled": True}]))
    assert view["version"] == v3["version"] + 1
    assert [c["key"] for c in view["columns"]] == ["title", "nya:hot"]
    entry = view["columns"][1]
    assert entry["label"] == "Hot" and entry["type"] == "nya-text" and entry["enabled"] is True
    assert store.get_view_def(P, "inc-3")["columns"] == view["columns"]
    # a project-scope column listed on another view in the same write
    _, v2 = _ic_col(store, "Engr", scope="project",
                    add_to=("inc-2", views["inc-2"]["version"], None))
    assert v2["columns"][-1]["key"] == "nya:engr"


def test_internal_column_view_scope_needs_shared_existing_view(store, clock):
    _ic_setup(store)
    store.create_view(P, "rfi", _private("Mine", "a@nya.com", id="mine"), "a@nya.com")
    with pytest.raises(ValueError, match="view_not_shared"):
        _ic_col(store, "Hot", view="mine")
    with pytest.raises(ValueError, match="view_missing"):
        _ic_col(store, "Hot", view="nope")
    assert store.list_internal_columns(P, include_archived=True) == []


def test_internal_column_name_conflict(store, clock):
    from backend.errors import DuplicateName

    _ic_setup(store)
    _ic_col(store, "Notes", view="inc-2")
    _ic_col(store, "notes", view="inc-3")  # another view: fine
    with pytest.raises(DuplicateName):
        _ic_col(store, "NOTES", scope="project")
    with pytest.raises(DuplicateName):
        _ic_col(store, " notes ", view="inc-3")
    _ic_archive(store, "notes", True, 1)
    _ic_col(store, "Notes", view="inc-2")  # the archived one no longer clashes
    with pytest.raises(DuplicateName):
        _ic_archive(store, "notes", False, 2)


def test_internal_column_ids_never_reused_after_archive(store, clock):
    _ic_setup(store)
    _ic_col(store, "Hot")
    _ic_archive(store, "hot", True, 1)
    assert _ic_col(store, "Hot")["id"] == "hot-2"


def test_internal_column_update_stale_version(store, clock):
    from backend.errors import StaleInternalColumn

    _ic_setup(store)
    col = _ic_col(store, "Status", type_="choice", options=[{"label": "Open"}])
    upd = store.update_internal_column(P, "status", expected_version=1, by=IC_BY,
                                       by_name=IC_NAME, name="NYA status",
                                       options=[*col["options"], {"label": "Closed"}])
    assert upd["name"] == "NYA status" and upd["version"] == 2
    assert [o["id"] for o in upd["options"]] == ["o1", "o2"]
    with pytest.raises(StaleInternalColumn) as e:
        store.update_internal_column(P, "status", expected_version=1, by=IC_BY, by_name=None,
                                     name="X")
    assert e.value.current["version"] == 2
    with pytest.raises(KeyError):
        store.update_internal_column(P, "nope", expected_version=1, by=IC_BY, by_name=None,
                                     name="X")
    audit = _ic_audits(store, "internal_column_updated")[0]["detail"]
    assert audit["before"]["name"] == "Status" and audit["after"]["name"] == "NYA status"


def test_internal_column_text_to_notes(store, clock):
    """Text -> Notes is the only type change: versioned, audited (type before / after), no
    value rewritten; the column then takes Notes-length values. Any other change is refused."""
    from backend import internal_columns as ic
    from backend.errors import StaleInternalColumn

    _ic_setup(store)
    draft = _ic_col(store, "Draft")
    _ic_set(store, draft, "r1", "short reply")
    vc = store.get_view_def(P, "inc-3")["created_at"]
    before = store.get_internal_values(P, [draft["id"]], "inc-3", vc)[draft["id"]]
    assert before.type == "text"
    with pytest.raises(ic.InvalidValue) as e:
        _ic_set(store, draft, "r2", "x" * 600)  # over Text's 500
    assert e.value.code == "too_long"

    upd = store.update_internal_column(P, draft["id"], expected_version=1, by=IC_BY,
                                       by_name=IC_NAME, type_="notes")
    assert upd["type"] == "notes" and upd["version"] == 2 and upd["name"] == "Draft"
    after = store.get_internal_values(P, [draft["id"]], "inc-3", vc)[draft["id"]]
    assert after.type == "notes" and after.cells == before.cells  # nothing rewritten
    assert _ic_set(store, {**draft, **upd}, "r2", "x" * 600)["version"] == 1
    audit = _ic_audits(store, "internal_column_updated")[0]["detail"]  # newest first
    assert audit["before"]["type"] == "text" and audit["after"]["type"] == "notes"

    # the same type is no change; every other change is refused, nothing written
    same = store.update_internal_column(P, draft["id"], expected_version=2, by=IC_BY,
                                        type_="notes", name="Draft reply")
    assert same["type"] == "notes" and same["version"] == 3
    assert "type" not in _ic_audits(store, "internal_column_updated")[0]["detail"]["before"]
    status = _ic_col(store, "Status", type_="choice", options=[{"label": "Open"}])
    for col_id, version, to in ((draft["id"], 3, "text"), (status["id"], 1, "notes"),
                                (draft["id"], 3, "person"), (status["id"], 1, "bogus")):
        with pytest.raises(ic.InvalidColumn) as e:
            store.update_internal_column(P, col_id, expected_version=version, by=IC_BY,
                                         type_=to)
        assert e.value.code == "type_change_not_allowed"
    stored = {c["id"]: c for c in store.list_internal_columns(P)}
    assert stored[draft["id"]]["version"] == 3 and stored[draft["id"]]["type"] == "notes"
    assert stored[status["id"]]["type"] == "choice"
    with pytest.raises(StaleInternalColumn):
        store.update_internal_column(P, draft["id"], expected_version=1, by=IC_BY,
                                     type_="notes")


def test_internal_column_limit_200(store, clock, monkeypatch):
    from backend import internal_columns as ic

    assert ic.MAX_COLUMNS == 200
    _ic_setup(store)
    monkeypatch.setattr(ic, "MAX_COLUMNS", 2)
    _ic_col(store, "A")
    _ic_col(store, "B")
    with pytest.raises(ValueError, match="too_many_columns"):
        _ic_col(store, "C")
    _ic_archive(store, "a", True, 1)
    _ic_col(store, "C")
    with pytest.raises(ValueError, match="too_many_columns"):
        _ic_archive(store, "a", False, 2)


def test_internal_value_cas_conflict_returns_current(store, clock):
    from backend.errors import InternalValueConflict

    _ic_setup(store)
    col = _ic_col(store, "Hot")
    first = _ic_set(store, col, "r1", "A")
    assert first["value"] == "A" and first["version"] == 1
    assert first["updatedByName"] == IC_NAME
    with pytest.raises(InternalValueConflict) as e:
        _ic_set(store, col, "r1", "B", expected=None, by="oid-2|b@nya.com", by_name="Bo")
    assert e.value.current["value"] == "A" and e.value.current["version"] == 1
    assert e.value.current["updatedByName"] == IC_NAME
    assert _ic_set(store, col, "r1", "B", expected=1)["version"] == 2
    with pytest.raises(InternalValueConflict):
        _ic_set(store, col, "r1", "C", expected=1)


def test_internal_value_retry_same_value_is_ok(store, clock):
    _ic_setup(store)
    col = _ic_col(store, "Hot")
    _ic_set(store, col, "r1", "A")
    _ic_set(store, col, "r1", "B", expected=1)
    n = len(_ic_audits(store, "internal_value_set"))
    again = _ic_set(store, col, "r1", "B", expected=1)  # stale expected, equal value
    assert again["version"] == 2 and again["value"] == "B"
    assert len(_ic_audits(store, "internal_value_set")) == n
    # the first-write case: two writers, both expected None, the same value
    a = _ic_set(store, col, "r2", "X")
    b = _ic_set(store, col, "r2", "X", by="oid-2|b@nya.com", by_name="Bo")
    assert a["version"] == b["version"] == 1
    assert len(_ic_audits(store, "internal_value_set")) == n + 1


def test_internal_value_revalidated_under_lock(store, clock):
    from backend.internal_columns import InvalidValue

    _ic_setup(store)
    col = _ic_col(store, "Status", type_="choice", options=[{"label": "A"}, {"label": "B"}])
    _ic_set(store, col, "r1", "o2")
    store.update_internal_column(P, "status", expected_version=1, by=IC_BY, by_name=None,
                                 options=[col["options"][0], {**col["options"][1],
                                                              "retired": True}])
    with pytest.raises(InvalidValue) as e:  # the caller validated against `col` (stale)
        _ic_set(store, col, "r2", "o2")
    assert e.value.code == "retired_option"
    assert store.get_internal_cell(P, ["status"], "r2") == {}
    kept = _ic_set(store, col, "r1", "o2", expected=1)  # already stored: no-op success
    assert kept["version"] == 1


def test_restore_refused_when_view_id_recreated(store, clock):
    _ic_setup(store)
    _ic_col(store, "Hot")
    _ic_archive(store, "hot", True, 1)
    v = store.get_view_def(P, "inc-3")
    store.delete_view(P, "inc-3", v["version"], IC_BY)
    clock.advance(seconds=5)
    store.create_view(P, "rfi", _shared("INC 3", id="inc-3", owner_key="a@nya.com"), IC_BY)
    with pytest.raises(ValueError, match="view_missing"):
        _ic_archive(store, "hot", False, 2)
    # the new inc-3 does not own the old column: made private and deleted freely
    new = store.get_view_def(P, "inc-3")
    assert store.views_owning_internal_columns(P, ["inc-3"]) == {}
    new = store.update_view(P, "inc-3", {"visibility": "private"}, new["version"], IC_BY)
    store.delete_view(P, "inc-3", new["version"], IC_BY)


def test_views_owning_internal_columns(store, clock):
    _ic_setup(store)
    _ic_col(store, "Hot")
    _ic_col(store, "Notes")
    _ic_col(store, "Gone", view="inc-2")
    _ic_col(store, "Engr", scope="project")
    _ic_archive(store, "gone", True, 1)
    assert store.views_owning_internal_columns(P, ["inc-2", "inc-3", "x"]) == {
        "inc-3": ["Hot", "Notes"]}


def test_get_view_decision_single_row(store, clock):
    _ic_setup(store)
    assert store.get_view_decision(P, "inc-3", "r1") is None
    store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "s", ok("s"), "o|u")
    store.decide_view_atomic(P, "inc-3", "r2", "rejected", None, "s", ok("s"), "o|u")
    d = store.get_view_decision(P, "inc-3", "r1")
    assert d.decision == "accepted" and d.rfi_id == "r1" and d.version == 1
    assert store.get_view_decision(P, "inc-2", "r1") is None


def test_internal_stamp_moves_on_value_and_column_writes(store, clock):
    from backend.internal_columns import InvalidValue

    _ic_setup(store)
    seen = {store.internal_stamp(P)}

    def moved(label):
        s = store.internal_stamp(P)
        assert s not in seen, label
        seen.add(s)

    col = _ic_col(store, "Hot")
    moved("create")
    store.update_internal_column(P, "hot", expected_version=1, by=IC_BY, by_name=None,
                                 name="Hot RFIs")
    moved("rename")
    _ic_set(store, col, "r1", "A")
    moved("set")
    same = store.internal_stamp(P)
    _ic_set(store, col, "r1", "A")  # same-value retry
    with pytest.raises(InvalidValue):
        _ic_set(store, col, "r1", "x" * 600, expected=1)
    store.get_internal_values(P, ["hot"], "inc-3", store.get_view_def(P, "inc-3")["created_at"])
    assert store.internal_stamp(P) == same
    _ic_set(store, col, "r1", None, expected=1)
    moved("clear")
    _ic_archive(store, "hot", True, 2)
    moved("archive")


def _max_updated(store):
    with store._pool.connection() as conn:
        return conn.execute("SELECT max(updated_at) FROM internal_values WHERE project_id = %s",
                            (P,)).fetchone()[0]


@pytest.mark.db
def test_internal_stamp_independent_of_commit_order(pg_store, clock):
    """A write stamped earlier that commits later still changes the stamp. With the old
    `max(updated_at)` stamp both reads below are equal (A's older time never raises the max),
    so open tabs would miss A's write for good."""
    store = pg_store
    _ic_setup(store)
    col = _ic_col(store, "Hot")
    _ic_set(store, col, "r1", "A")
    early = clock() - timedelta(hours=1)
    with store._pool.connection() as conn_a:
        conn_a.execute("UPDATE internal_values SET value = '\"held\"', version = version + 1,"
                       " updated_at = %s WHERE project_id = %s AND column_id = 'hot'"
                       " AND item_id = 'r1'", (early, P))
        clock.advance(minutes=1)
        _ic_set(store, col, "r2", "B")  # B commits first
        s1 = store.internal_stamp(P)
        max1 = _max_updated(store)
        conn_a.commit()  # A commits after B
    assert store.internal_stamp(P) != s1
    assert _max_updated(store) == max1  # the old stamp would not have moved


def test_get_internal_cell_includes_tombstones(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    notes = _ic_col(store, "Notes", type_="notes")
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, hot, "r1", None, expected=1)
    _ic_set(store, notes, "r1", "long\ntext")
    cell = store.get_internal_cell(P, ["hot", "notes", "other"], "r1")
    assert cell["hot"]["value"] is None and cell["hot"]["version"] == 2
    assert cell["notes"]["value"] == "long\ntext" and cell["notes"]["version"] == 1
    assert cell["notes"]["updatedByName"] == IC_NAME and cell["notes"]["updatedAt"] is not None
    assert set(cell) == {"hot", "notes"}


def test_get_internal_value_times(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    t1 = clock()
    _ic_set(store, hot, "r1", "A")
    clock.advance(minutes=5)
    _ic_set(store, hot, "r2", "B")
    _ic_set(store, hot, "r3", "C")
    _ic_set(store, hot, "r3", None, expected=1)
    assert store.get_internal_value_times(P, ["hot"], ["r1", "r3"]) == {("hot", "r1"): t1}


@pytest.mark.db
def test_migration_18_objects_exist(pg_store):
    with pg_store._pool.connection() as conn:
        row = conn.execute("SELECT to_regclass('internal_columns'), to_regclass('internal_values'),"
                           " to_regclass('internal_columns_view'),"
                           " to_regclass('internal_values_changed')").fetchone()
    assert row[0] is not None and row[1] is not None and row[2] is not None
    assert row[3] is None


@pytest.mark.db
def test_migration_18_item_kind_default(pg_store, clock):
    import psycopg

    _ic_setup(pg_store)
    _ic_col(pg_store, "Hot")
    with pg_store._pool.connection() as conn:
        assert conn.execute("SELECT item_kind FROM internal_columns WHERE id = 'hot'"
                            ).fetchone()[0] == "rfi"
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg_store._pool.connection() as conn:
            conn.execute("UPDATE internal_columns SET item_kind = 'bogus' WHERE id = 'hot'")
    with pg_store._pool.connection() as conn:  # migration 22 widened the check
        conn.execute("UPDATE internal_columns SET item_kind = 'submittal' WHERE id = 'hot'")


def test_internal_value_clear_keeps_tombstone_version(store, clock):
    from backend import internal_columns as ic

    from backend.errors import InternalValueConflict

    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    _ic_set(store, hot, "r1", "A")
    cleared = _ic_set(store, hot, "r1", "", expected=1)
    assert cleared["value"] is None and cleared["version"] == 2
    vc = store.get_view_def(P, "inc-3")["created_at"]
    assert store.get_internal_values(P, ["hot"], "inc-3", vc) == {
        "hot": ic.ColumnValues("text", {"r1": ("null", 2)}, frozenset())}
    with pytest.raises(InternalValueConflict) as e:
        _ic_set(store, hot, "r1", "B", expected=None)
    assert e.value.current["version"] == 2
    assert _ic_set(store, hot, "r1", "B", expected=2)["version"] == 3


def test_internal_value_refused_on_archived_column(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    _ic_archive(store, "hot", True, 1)
    with pytest.raises(ValueError, match="archived"):
        _ic_set(store, hot, "r1", "A")
    with pytest.raises(KeyError):
        _ic_set(store, {**hot, "id": "nope"}, "r1", "A")
    assert store.count_internal_values(P) == {}


def test_internal_value_audited_same_transaction(store, clock):
    from backend.internal_columns import InvalidValue

    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, hot, "r1", "B", expected=1)
    with pytest.raises(InvalidValue):
        _ic_set(store, hot, "r1", "x" * 501, expected=2)
    rows = _ic_audits(store, "internal_value_set")
    assert len(rows) == 2
    d = rows[0]["detail"]  # newest first
    assert (d["before"], d["after"], d["version"]) == ("A", "B", 2)
    assert d["columnName"] == "Hot" and d["viewName"] == "INC 3" and d["rfiNumber"] == "001"
    assert rows[0]["by"] == IC_BY


def test_internal_values_project_scope_shared_view_scope_separate(store, clock):
    from backend import internal_columns as ic

    views = _ic_setup(store)
    engr = _ic_col(store, "Engr", scope="project")
    n2 = _ic_col(store, "Notes", view="inc-2")
    n3 = _ic_col(store, "Notes", view="inc-3")
    _ic_set(store, engr, "r1", "CB")
    _ic_set(store, n2, "r1", "two")
    _ic_set(store, n3, "r1", "three")
    keys = ["engr", n2["id"], n3["id"]]
    got2 = store.get_internal_values(P, keys, "inc-2", views["inc-2"]["created_at"])
    got3 = store.get_internal_values(P, keys, "inc-3", views["inc-3"]["created_at"])
    def cv(text):
        return ic.ColumnValues("text", {"r1": (text, 1)}, frozenset())
    assert got2 == {"engr": cv('"CB"'), n2["id"]: cv('"two"')}
    assert got3 == {"engr": cv('"CB"'), n3["id"]: cv('"three"')}
    assert store.get_internal_values(P, keys, "inc-3", views["inc-3"]["created_at"],
                                     ["r9"]) == {}
    assert store.get_internal_values(P, keys, "inc-3", views["inc-3"]["created_at"],
                                     ["r1", "r9"]) == got3


def test_internal_values_notes_preview(store, clock):
    from backend import internal_columns as ic

    views = _ic_setup(store)
    vc = views["inc-3"]["created_at"]
    notes = _ic_col(store, "Notes", type_="notes")
    hot = _ic_col(store, "Hot")
    long_text = 'a "q" \\ é\n' * 30 + "z"  # JSON escapes, a non-ASCII letter
    _ic_set(store, notes, "r1", long_text)
    _ic_set(store, notes, "r2", "short")
    _ic_set(store, notes, "r3", "x")
    _ic_set(store, notes, "r3", None, expected=1)
    _ic_set(store, hot, "r1", "t" * 300)
    keys = [notes["id"], "hot"]
    for ids in (None, ["r1", "r2", "r3"]):
        got = store.get_internal_values(P, keys, "inc-3", vc, ids, preview=12)
        assert got[notes["id"]] == ic.ColumnValues("notes", {
            "r1": (json.dumps(long_text[:12], ensure_ascii=False), 1), "r2": ('"short"', 1),
            "r3": ("null", 2)}, frozenset({"r1"}))
        assert json.loads(got[notes["id"]].cells["r1"][0]) == long_text[:12]
        assert got["hot"] == ic.ColumnValues("text", {"r1": (json.dumps("t" * 300), 1)},
                                             frozenset())
        whole = store.get_internal_values(P, keys, "inc-3", vc, ids)
        assert json.loads(whole[notes["id"]].cells["r1"][0]) == long_text
        assert whole[notes["id"]].truncated == frozenset()


def test_internal_writes_do_not_move_view_generation(store, clock):
    from backend.store import split_generation

    _ic_setup(store)
    g = store.view_generation(P)
    hot = _ic_col(store, "Hot")
    store.update_internal_column(P, "hot", expected_version=1, by=IC_BY, by_name=None,
                                 name="Hot 2")
    _ic_set(store, hot, "r1", "A")
    _ic_archive(store, "hot", True, 2)
    _ic_archive(store, "hot", False, 3)
    store.list_internal_columns(P), store.internal_stamp(P), store.count_internal_values(P)
    assert store.view_generation(P) == g
    v = store.get_view_def(P, "inc-2")
    _ic_col(store, "Engr", scope="project", add_to=("inc-2", v["version"], None))
    g2 = store.view_generation(P)
    assert g2 != g
    if not isinstance(store, InMemoryStore):  # the fake moves both parts on any view write
        assert split_generation(g2)[0] == split_generation(g)[0]


def test_count_internal_values(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    notes = _ic_col(store, "Notes")
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, hot, "r2", "B")
    _ic_set(store, notes, "r1", "N")
    _ic_set(store, notes, "r1", None, expected=1)
    assert store.count_internal_values(P) == {"hot": 2}


def test_internal_column_values(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, hot, "r2", "B")
    _ic_set(store, hot, "r2", None, expected=1)
    vals = store.internal_column_values(P, "hot")
    assert [(v["rfiId"], v["value"], v["updatedByName"]) for v in vals] == [("r1", "A", IC_NAME)]


def test_delete_view_refused_while_owning_columns(store, clock):
    from backend.errors import ViewHasInternalColumns

    _ic_setup(store)
    _ic_col(store, "Hot")
    _ic_col(store, "Engr", scope="project")
    v = store.get_view_def(P, "inc-3")
    with pytest.raises(ViewHasInternalColumns) as e:
        store.delete_view(P, "inc-3", v["version"], IC_BY)
    assert e.value.names == ["Hot"]
    assert store.get_view_def(P, "inc-3") is not None
    _ic_archive(store, "hot", True, 1)
    store.delete_view(P, "inc-3", v["version"], IC_BY)  # archived only -> allowed
    assert store.get_view_def(P, "inc-3") is None


def test_view_made_private_refused_while_owning_columns(store, clock):
    from backend.errors import ViewHasInternalColumns

    _ic_setup(store)
    _ic_col(store, "Hot")
    v = store.get_view_def(P, "inc-3")
    with pytest.raises(ViewHasInternalColumns):
        store.update_view(P, "inc-3", {"visibility": "private"}, v["version"], IC_BY)
    with pytest.raises(ViewHasInternalColumns):
        store.update_views(P, [("inc-3", {"visibility": "private"}, v["version"])], IC_BY)
    assert store.get_view_def(P, "inc-3")["visibility"] == "shared"


def test_view_columns_refuse_unknown_and_foreign_internal_keys(store, clock):
    _ic_setup(store)
    _ic_col(store, "Notes", view="inc-2")
    _ic_col(store, "Engr", scope="project")
    v3 = store.get_view_def(P, "inc-3")
    for key, err in (("nya:nope", "unknown_internal_column"),
                     ("nya:notes", "foreign_internal_column")):
        cols = [{"key": "title", "enabled": True}, {"key": key, "enabled": True}]
        with pytest.raises(ValueError, match=err):
            store.update_view(P, "inc-3", {"columns": cols}, v3["version"], IC_BY)
        with pytest.raises(ValueError, match=err):
            store.update_views(P, [("inc-3", {"columns": cols}, v3["version"])], IC_BY)
        with pytest.raises(ValueError, match=err):
            store.create_view(P, "rfi", _shared("New", columns=cols), IC_BY)
    ok_cols = [{"key": "nya:engr", "enabled": True}]
    assert store.update_view(P, "inc-3", {"columns": ok_cols}, v3["version"], IC_BY)[
        "columns"][0]["key"] == "nya:engr"


def test_create_view_strip_foreign_reports_dropped(store, clock):
    _ic_setup(store)
    _ic_col(store, "Notes", view="inc-2")
    _ic_col(store, "Engr", scope="project")
    cols = [{"key": "title", "enabled": True}, {"key": "nya:notes", "enabled": True},
            {"key": "nya:engr", "enabled": True}]
    row = store.create_view(P, "rfi", _shared("Copy", columns=cols), IC_BY, strip_foreign=True)
    assert row.pop("_dropped_internal") == ["Notes"]
    assert [c["key"] for c in row["columns"]] == ["title", "nya:engr"]
    assert [c["key"] for c in store.get_view_def(P, row["id"])["columns"]] == [
        "title", "nya:engr"]


def test_create_view_copy_internal_replaces_foreign_keys(store, clock):
    _ic_setup(store)
    _ic_col(store, "Status", type_="choice", view="inc-2",
            options=[{"label": "A"}, {"label": "B"}])
    _ic_col(store, "Engr", scope="project")
    cols = [{"key": "nya:status", "enabled": True}, {"key": "title", "enabled": True},
            {"key": "nya:engr", "enabled": True}]
    row = store.create_view(P, "rfi", _shared("Copy", columns=cols), IC_BY,
                            strip_foreign=True, copy_internal=True)
    assert row.pop("_dropped_internal") == []
    assert row.pop("_copied_internal") == ["Status"]
    assert [c["key"] for c in row["columns"]] == ["nya:status-2", "title", "nya:engr"]
    cols_by_id = {c["id"]: c for c in store.list_internal_columns(P)}
    copy_col, src = cols_by_id["status-2"], cols_by_id["status"]
    assert copy_col["viewId"] == row["id"] and copy_col["options"] == src["options"]
    assert copy_col["viewCreatedAt"] == row["created_at"]
    assert store.get_view_def(P, "inc-2")["columns"] == []
    origin = _ic_audits(store, "internal_column_created")[0]["detail"]["origin"]
    assert origin == {"copiedFrom": {"column": "status", "view": "inc-2"}}


def test_data_tables_list_internal_tables():
    from backend import db
    from backend.store import PROJECT_DATA_TABLES

    for t in ("internal_columns", "internal_values"):
        assert t in db.DATA_TABLES and t in PROJECT_DATA_TABLES


def _ic_legacy_column(store, scope_view: bool):
    from backend import internal_columns as ic

    store.create_view(LEGACY, "rfi", _shared("INC 3", id="inc-3"), "admin@nya.com")
    body = ({"name": "Hot", "type": "text", "scope": "view", "viewId": "inc-3"} if scope_view
            else {"name": "Hot", "type": "text", "scope": "project"})
    store.create_internal_column(LEGACY, ic.check_new_column(body), by=IC_BY, by_name=None)


def test_unregister_existing_keeps_internal_rows(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    _ic_legacy_column(store, scope_view=False)
    store.set_internal_value(LEGACY, column_id="hot", rfi_id="r1", value="A",
                             expected_version=None, by=IC_BY, by_name=None, audit={})
    store.set_internal_column_archived(LEGACY, "hot", True, expected_version=1, by=IC_BY,
                                       by_name=None)
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is None
    assert store.count_internal_values(LEGACY) == {"hot": 1}
    assert [c["id"] for c in store.list_internal_columns(LEGACY, include_archived=True)] == [
        "hot"]


def test_unregister_existing_refused_with_live_internal_columns(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    _ic_legacy_column(store, scope_view=True)
    with pytest.raises(ValueError, match="NYA columns"):
        store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is not None
    assert store.get_view_def(LEGACY, "inc-3") is not None


def test_list_internal_columns_marks_orphaned_view_columns(store, clock):
    _ic_setup(store)
    _ic_col(store, "Hot")
    _ic_col(store, "Engr", scope="project")
    if isinstance(store, InMemoryStore):
        with store._lock:
            del store._views[P]["inc-3"]
    else:
        with store._pool.connection() as conn:
            conn.execute("DELETE FROM views WHERE project_id = %s AND id = 'inc-3'", (P,))
    cols = {c["id"]: c for c in store.list_internal_columns(P, include_archived=True)}
    assert cols["hot"]["orphaned"] is True and cols["engr"]["orphaned"] is False


def test_add_internal_columns_one_tx(store, clock, monkeypatch):
    from backend import internal_columns as ic
    from backend.errors import StaleView

    views = _ic_setup(store)
    src = _ic_col(store, "Status", type_="choice", view="inc-2", options=[{"label": "A"}])
    _ic_col(store, "Hot", view="inc-3")
    v3 = views["inc-3"]
    defs = [{"name": "Status", "type": "choice", "options": src["options"],
             "origin": {"copiedFrom": {"column": "status", "view": "inc-2"}}},
            {"name": "hot", "type": "text", "options": [], "origin": {"preset": "inc3-log"}},
            {"name": "Addl Notes", "type": "notes", "options": [],
             "origin": {"preset": "inc3-log"}}]

    def add(definitions, version=v3["version"], draft=None):
        return store.add_internal_columns(P, definitions, view_id="inc-3",
                                          expected_version=version, draft_columns=draft,
                                          by=IC_BY, by_name=IC_NAME)

    with pytest.raises(StaleView):
        add(defs, version=v3["version"] + 1)
    with pytest.raises(ValueError):
        add([*defs, {"name": "", "type": "text", "options": [], "origin": {}}])
    monkeypatch.setattr(ic, "MAX_COLUMNS", 3)
    with pytest.raises(ValueError, match="too_many_columns"):
        add(defs)
    assert len(store.list_internal_columns(P)) == 2
    monkeypatch.setattr(ic, "MAX_COLUMNS", 200)
    created, skipped, view = add(defs, draft=[{"key": "title", "enabled": True}])
    assert skipped == ["hot"]
    assert [c["name"] for c in created] == ["Status", "Addl Notes"]
    assert created[0]["id"] == "status-2" and created[0]["options"] == src["options"]
    assert [c["key"] for c in view["columns"]] == ["title", "nya:status-2", "nya:addl-notes"]
    assert view["version"] == v3["version"] + 1
    origins = [a["detail"]["origin"] for a in _ic_audits(store, "internal_column_created")[:2]]
    assert {"preset": "inc3-log"} in origins
    assert store.count_internal_values(P) == {}


# ====================================================================== sync runs (migration 19)

def _run(store, pid=P, kind="incremental", trigger="scheduled", status="ok", changed=1,
         **kw):
    rid = store.begin_sync_run(pid, kind, trigger, "2.0.0-test")
    if status != "running":
        store.finish_sync_run(rid, status, changed, kw.get("counts", {"changed": changed}),
                              kw.get("warnings", []), kw.get("error"),
                              kw.get("durations", {"total": 10}))
    return rid


def test_sync_run_begin_finish_roundtrip(store, clock):
    t0 = clock()
    rid = store.begin_sync_run(P, "full", "manual", "2.0.0+abc")
    assert isinstance(rid, int)
    (row,) = store.list_sync_runs([P], None, 50, None)
    assert (row["id"], row["status"], row["kind"], row["trigger"]) == (rid, "running", "full",
                                                                       "manual")
    assert row["started_at"] == t0 and row["finished_at"] is None and row["changed"] is None
    clock.advance(seconds=30)
    store.finish_sync_run(rid, "warning", 4, {"changed": 4, "upserted": 9}, ["w1", "w2"], None,
                          {"total": 30000, "search": 100})
    store.set_sync_run_acc(rid, 12, {"GET /rfis": 10, "POST /search": 2})
    got = store.get_sync_run(rid)
    assert got["status"] == "warning" and got["changed"] == 4 and got["finished_at"] == clock()
    assert got["counts"] == {"changed": 4, "upserted": 9} and got["warnings"] == ["w1", "w2"]
    assert got["durations_ms"] == {"total": 30000, "search": 100}
    assert got["acc_calls"] == 12 and got["acc"] == {"GET /rfis": 10, "POST /search": 2}
    assert got["app_version"] == "2.0.0+abc" and got["warning_count"] == 2
    assert got["stopped"] is False
    assert store.get_sync_run(rid + 1000) is None


def test_begin_sync_run_marks_previous_running_interrupted_same_project_only(store, clock):
    store.create_project("other-1", "Other", "acc", "admin@nya.com")
    a = _run(store, status="running")
    b = _run(store, kind="full", status="running")
    other = _run(store, pid="other-1", status="running")
    clock.advance(minutes=1)
    c = _run(store, status="running")
    rows = {r["id"]: r for r in store.list_sync_runs(None, None, 50, None)}
    assert rows[a]["status"] == rows[b]["status"] == "interrupted"
    # `a` already by `b`'s start (any kind of the project), `b` by `c`'s
    assert rows[a]["finished_at"] == clock() - timedelta(minutes=1)
    assert rows[b]["finished_at"] == clock()
    assert rows[other]["status"] == "running" and rows[c]["status"] == "running"


def test_sync_run_warnings_and_error_truncated(store, clock):
    from backend.store import SYNC_RUN_ERROR_LEN, SYNC_RUN_WARNING_LEN
    rid = _run(store, status="error", warnings=[f"{i}" + "w" * 400 for i in range(30)],
               error="e" * 2000)
    got = store.get_sync_run(rid)
    assert len(got["warnings"]) == 20 and got["warning_count"] == 20
    assert all(len(w) == SYNC_RUN_WARNING_LEN for w in got["warnings"])
    assert got["warnings"][0].startswith("0w")
    assert got["error"] == "e" * SYNC_RUN_ERROR_LEN


def test_list_sync_runs_newest_first_keyset_and_filters(store, clock):
    store.create_project("other-1", "Other", "acc", "admin@nya.com")
    ids = []
    for i in range(5):
        clock.advance(minutes=1)
        ids.append(_run(store, kind="full" if i % 2 else "incremental"))
    other = _run(store, pid="other-1")
    page1 = store.list_sync_runs([P], None, 2, None)
    assert [r["id"] for r in page1] == [ids[4], ids[3]]
    page2 = store.list_sync_runs([P], None, 2, page1[-1]["id"])
    assert [r["id"] for r in page2] == [ids[2], ids[1]]
    assert [r["id"] for r in store.list_sync_runs([P], "full", 50, None)] == [ids[3], ids[1]]
    assert [r["id"] for r in store.list_sync_runs(None, None, 50, None)][0] == other
    assert [r["id"] for r in store.list_sync_runs(["other-1"], None, 50, None)] == [other]
    assert store.list_sync_runs([], None, 50, None) == []
    assert len(store.list_sync_runs(None, None, 0, None)) == 1  # clamped to 1..200
    assert len(store.list_sync_runs(None, None, 10_000, None)) == 6


def test_list_sync_runs_returns_display_columns_only(store, clock):
    from backend.store import SYNC_RUN_LIST_KEYS
    _run(store, warnings=["x"])
    (row,) = store.list_sync_runs([P], None, 50, None)
    assert tuple(row) == SYNC_RUN_LIST_KEYS
    assert row["warning_count"] == 1
    for k in ("counts", "warnings", "durations_ms", "acc"):
        assert k not in row


def test_get_sync_run_has_detail_fields(store, clock):
    from backend.store import SYNC_RUN_DETAIL_KEYS, SYNC_RUN_LIST_KEYS
    rid = _run(store)
    assert set(store.get_sync_run(rid)) == set(SYNC_RUN_LIST_KEYS) | set(SYNC_RUN_DETAIL_KEYS)


def test_sync_run_summary_daily_counts_errors_changed_and_p95_pacific_days(store, clock):
    from datetime import datetime, timezone
    # 2026-11-26 07:30 UTC = 2026-11-25 23:30 PT: counts on the Pacific day 11-25
    clock.set(datetime(2026, 11, 26, 7, 30, tzinfo=timezone.utc))
    since = clock() - timedelta(days=1)
    rid = store.begin_sync_run(P, "full", "scheduled", None)
    clock.advance(seconds=60)
    store.finish_sync_run(rid, "ok", 7, {}, [], None, {})
    rid = store.begin_sync_run(P, "full", "scheduled", None)
    clock.advance(seconds=120)
    store.finish_sync_run(rid, "error", None, {}, [], "boom", {})
    for secs in (1, 2, 3):
        rid = store.begin_sync_run(P, "incremental", "scheduled", None)
        clock.advance(seconds=secs)
        store.finish_sync_run(rid, "ok", 5, {}, [], None, {})
    clock.set(datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc))  # 01:00 PT, 11-26
    store.begin_sync_run(P, "incremental", "on_open", None)  # still running: no duration
    rows = store.sync_run_summary([P], since)
    by = {(str(r["day"]), r["kind"]): r for r in rows}
    full = by[("2026-11-25", "full")]
    assert (full["runs"], full["errors"], full["changed"], full["p95_ms"]) == (2, 1, 7, 120000.0)
    inc = by[("2026-11-25", "incremental")]
    assert (inc["runs"], inc["errors"], inc["changed"], inc["p95_ms"]) == (3, 0, None, 3000.0)
    late = by[("2026-11-26", "incremental")]
    assert (late["runs"], late["p95_ms"]) == (1, None)
    assert set(by) == {("2026-11-25", "full"), ("2026-11-25", "incremental"),
                       ("2026-11-26", "incremental")}
    assert store.sync_run_summary(["nobody"], since) == []
    assert store.sync_run_summary([P], clock() + timedelta(days=1)) == []


def test_begin_sync_run_records_platform_project_id(store, clock):
    pid = _picked(store, "pick-1", "plat-a")
    rid = store.begin_sync_run(pid, "incremental", "manual", None)
    assert store.get_sync_run(rid)["platform_project_id"] == "plat-a"
    rid = store.begin_sync_run("nopick-1", "incremental", "manual", None)  # no project row
    assert store.get_sync_run(rid)["platform_project_id"] is None


def test_list_sync_runs_long_running_with_fresh_heartbeat_not_stopped(store, clock):
    store.start_sync(P, "full")
    rid = store.begin_sync_run(P, "full", "scheduled", None)
    clock.advance(minutes=30)
    store.heartbeat(P, "full")
    clock.advance(seconds=10)
    (row,) = store.list_sync_runs([P], None, 50, None)
    assert row["id"] == rid and row["status"] == "running" and row["stopped"] is False


def test_list_sync_runs_stopped_when_heartbeat_old_or_state_not_running_or_superseded(
        store, clock):
    store.start_sync(P, "full")
    rid = store.begin_sync_run(P, "full", "scheduled", None)
    clock.advance(seconds=121)
    assert store.get_sync_run(rid)["stopped"] is True  # heartbeat too old
    store.heartbeat(P, "full")
    assert store.get_sync_run(rid)["stopped"] is False
    store.finish_sync(P, "full", "ok", {}, [], None, clock())
    assert store.get_sync_run(rid)["stopped"] is True  # state no longer running
    # no sync_state row at all
    rid2 = store.begin_sync_run(P, "incremental", "scheduled", None)
    assert store.list_sync_runs([P], "incremental", 50, None)[0]["stopped"] is True
    # superseded by a newer run of the kind (a row left running that the sweep missed): the
    # older running row reads as stopped
    store.start_sync(P, "incremental")
    newer = store.begin_sync_run(P, "incremental", "scheduled", None)
    store.finish_sync_run(rid2, "running", None, {}, [], None, {})  # re-mark it running
    rows = {r["id"]: r for r in store.list_sync_runs([P], "incremental", 50, None)}
    assert rows[rid2]["stopped"] is True and rows[newer]["stopped"] is False
    # finished rows are never stopped
    assert all(not r["stopped"] for r in store.list_sync_runs([P], "full", 50, None)
               if r["status"] != "running")


def test_sync_runs_not_in_project_data_tables():
    from backend import db
    from backend.store import PROJECT_DATA_TABLES
    assert "sync_runs" not in PROJECT_DATA_TABLES
    assert "sync_runs" in db.DATA_TABLES


def test_unregister_existing_keeps_sync_runs(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    rid = _run(store, pid=LEGACY, kind="full")
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_sync_run(rid) is not None
    assert [r["id"] for r in store.list_sync_runs([LEGACY], None, 50, None)] == [rid]


def test_prune_sync_runs_keeps_full_400_days_incremental_90(store, clock):
    store.create_project("other-1", "Other", "acc", "admin@nya.com")
    old_inc = _run(store)
    old_full = _run(store, kind="full")
    other = _run(store, pid="other-1")
    clock.advance(days=91)
    kept_inc = _run(store)
    assert store.prune_sync_runs(P, clock()) == 1
    ids = {r["id"] for r in store.list_sync_runs(None, None, 200, None)}
    assert ids == {old_full, other, kept_inc}
    clock.advance(days=310)
    assert store.prune_sync_runs(P, clock()) == 2
    assert {r["id"] for r in store.list_sync_runs(None, None, 200, None)} == {other}
    assert old_inc not in ids


def test_sync_run_writes_do_not_move_view_generation(store, clock):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    store.upsert_detail_rows(P, [fx.make_rfi()])
    g = store.view_generation(P)
    rid = store.begin_sync_run(P, "full", "scheduled", "v")
    store.finish_sync_run(rid, "ok", 3, {"changed": 3}, ["w"], None, {"total": 1})
    store.set_sync_run_acc(rid, 5, {"GET /x": 5})
    store.list_sync_runs([P], None, 50, None), store.get_sync_run(rid)
    store.sync_run_summary([P], clock() - timedelta(days=1))
    clock.advance(days=500)
    assert store.prune_sync_runs(P, clock()) == 1
    assert store.view_generation(P) == g


def test_sync_runs_do_not_pin_platform_project(store, clock):
    pid = _picked(store, "pin-1", "plat-a")
    _run(store, pid=pid, kind="full")
    store.set_platform_project(pid, "b.hub", "plat-b", "Plat B", "US", "admin@nya.com")
    assert store.get_project(pid)["connector_settings"]["project_id"] == "plat-b"


def test_migrations_list_includes_sync_runs():
    from backend import db
    from tests.test_migrations_lint import problems
    assert db.MIGRATIONS[18] == (19, db._MIGRATION_SYNC_RUNS)
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    assert problems(db._MIGRATION_SYNC_RUNS) == []
    from backend.pg_store import _VIEW_GENERATION_SQL
    assert "sync_runs" not in _VIEW_GENERATION_SQL


@pytest.mark.db
def test_sync_runs_indexes_exist(pg_store):
    with pg_store._tx() as conn:
        rows = dict(conn.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'sync_runs'"
        ).fetchall())
    assert {"sync_runs_project_id", "sync_runs_project_kind_id",
            "sync_runs_project_kind_started", "sync_runs_running"} <= set(rows)
    assert "WHERE (status = 'running'::text)" in rows["sync_runs_running"]


@pytest.mark.db
def test_truncate_all_clears_sync_runs(pg_store, clock):
    from backend import db
    _run(pg_store)
    db.truncate_all(pg_store._pool)
    assert pg_store.list_sync_runs(None, None, 50, None) == []


# ====================================================================== audit search (migration 20)

def _aq(**kw):
    from backend.store import AuditQuery
    return AuditQuery(**kw)


def _audit_rows(store, clock):
    """Five rows over three minutes: two projects, a firm-wide row, two people; rows 2 and 3
    share one `at`. Returns their ids in insertion order (oldest first)."""
    store.add_audit("aud-a", "Ann.Lee@Firm.com", "decision_set", {"rfi": "r1"})
    clock.advance(minutes=1)
    store.add_audit("aud-b", "bob@firm.com", "view_created", {"view": "v1"})
    store.add_audit("aud-a", "bob@firm.com", "decision_set", {"rfi": "r2"})  # same at
    clock.advance(minutes=1)
    store.add_audit(None, "system", "project_created", {})
    clock.advance(minutes=1)
    store.add_audit("aud-a", "Ann.Lee@Firm.com", "member_added", {"email": "x@firm.com"})
    rows = store.search_audit(_aq(), 100)
    return [r["id"] for r in reversed(rows)]


def test_search_audit_all_projects_newest_first(store, clock):
    ids = _audit_rows(store, clock)
    assert ids == sorted(ids)
    rows = store.search_audit(_aq(), 100)
    assert [r["id"] for r in rows] == [ids[4], ids[3], ids[2], ids[1], ids[0]]
    assert set(rows[0]) == {"id", "at", "by", "projectId", "action", "detail"}
    assert rows[0]["projectId"] == "aud-a" and rows[0]["detail"] == {"email": "x@firm.com"}
    assert rows[1]["projectId"] is None and rows[1]["by"] == "system"
    assert rows[0]["at"] == clock()
    assert [r["id"] for r in store.search_audit(_aq(), 2)] == [ids[4], ids[3]]
    assert len(store.search_audit(_aq(), 0)) == 1  # clamped to 1..1000


def test_search_audit_filters_project_action_by_dates(store, clock):
    t0 = clock()
    ids = _audit_rows(store, clock)
    got = lambda **kw: [r["id"] for r in store.search_audit(_aq(**kw), 100)]  # noqa: E731
    assert got(project_id="aud-a") == [ids[4], ids[2], ids[0]]
    assert got(project_id="aud-a", actions=("decision_set",)) == [ids[2], ids[0]]
    assert got(actions=("view_created", "project_created")) == [ids[3], ids[1]]
    assert got(by="bob@firm.com") == [ids[2], ids[1]]
    assert got(project_id="aud-a", by="bob@firm.com", actions=("decision_set",)) == [ids[2]]
    one = timedelta(minutes=1)
    assert got(since=t0 + one) == [ids[4], ids[3], ids[2], ids[1]]  # inclusive
    assert got(until=t0 + one) == [ids[0]]  # exclusive
    assert got(since=t0 + one, until=t0 + 2 * one) == [ids[2], ids[1]]
    assert got(project_id="nope") == []


def test_search_audit_by_is_exact_match(store, clock):
    _audit_rows(store, clock)
    assert len(store.search_audit(_aq(by="Ann.Lee@Firm.com"), 100)) == 2
    assert store.search_audit(_aq(by="ann.lee@firm.com"), 100) == []
    assert store.search_audit(_aq(by="Ann.Lee"), 100) == []


def test_search_audit_person_filter(store, clock):
    """One NYA-list person's firm-wide rows (people-directory Task 8b "Recent changes")."""
    _audit_rows(store, clock)
    store.add_audit(None, "admin@firm.com", "firm_person_kept", {"person": "f1"})
    store.add_audit(None, "admin@firm.com", "firm_person_kept", {"person": "f2"})
    store.add_audit(None, "system", "firm_directory_refreshed", {"counts": {}})
    rows = store.search_audit(_aq(firm_only=True, person="f1"), 100)
    assert [(r["action"], r["detail"]) for r in rows] == [
        ("firm_person_kept", {"person": "f1"})]
    assert store.search_audit(_aq(firm_only=True, person="nope"), 100) == []
    assert store.count_audit(_aq(firm_only=True, person="f2"), 100)[0] == 1


def test_search_audit_firm_only_rows(store, clock):
    ids = _audit_rows(store, clock)
    assert [r["id"] for r in store.search_audit(_aq(firm_only=True), 100)] == [ids[3]]
    # firm_only wins over a project filter
    assert [r["id"] for r in store.search_audit(_aq(firm_only=True, project_id="aud-a"),
                                                100)] == [ids[3]]


def test_search_audit_keyset_cursor_no_gaps_no_dupes(store, clock):
    ids = _audit_rows(store, clock)
    for base in ({}, {"project_id": "aud-a"}):
        everything = [r["id"] for r in store.search_audit(_aq(**base), 100)]
        seen, before = [], None
        while True:
            page = store.search_audit(_aq(before=before, **base), 1)
            if not page:
                break
            seen += [r["id"] for r in page]
            before = (page[-1]["at"], page[-1]["id"])
        assert seen == everything
    # equal at: the id breaks the tie (newer id first), the cursor splits them
    both = store.search_audit(_aq(), 100)[2:4]
    assert [r["id"] for r in both] == [ids[2], ids[1]] and both[0]["at"] == both[1]["at"]
    after = store.search_audit(_aq(before=(both[0]["at"], both[0]["id"])), 100)
    assert [r["id"] for r in after] == [ids[1], ids[0]]


def test_search_audit_max_id_bound(store, clock):
    ids = _audit_rows(store, clock)
    assert [r["id"] for r in store.search_audit(_aq(max_id=ids[2]), 100)] == [
        ids[2], ids[1], ids[0]]
    assert store.count_audit(_aq(max_id=ids[2]), 100) == (3, False, ids[2])


def test_count_audit_matches_search_and_caps(store, clock):
    ids = _audit_rows(store, clock)
    n, over, top = store.count_audit(_aq(), 3)
    assert (n, over) == (3, True) and top in ids
    assert store.count_audit(_aq(), 5) == (5, False, ids[4])
    assert store.count_audit(_aq(), 20000) == (5, False, ids[4])
    q = _aq(project_id="aud-a", actions=("decision_set",))
    assert store.count_audit(q, 100) == (len(store.search_audit(q, 100)), False, ids[2])
    assert store.count_audit(_aq(project_id="nope"), 100) == (0, False, None)


def test_audit_detail_bytes_sums_matching_rows_only(store, clock):
    _audit_rows(store, clock)
    store.add_audit("aud-c", "x@firm.com", "internal_value_set",
                    {"rfi": "r9", "before": "a" * 10000, "after": {"k": [1, 2, 3], "n": None}})
    rows = store.search_audit(_aq(), 100)
    by_json = lambda rs: sum(len(json.dumps(r["detail"]).encode()) for r in rs)  # noqa: E731
    total = store.audit_detail_bytes(_aq())
    assert total > 10000
    assert abs(total - by_json(rows)) <= 0.1 * by_json(rows)
    small = store.audit_detail_bytes(_aq(project_id="aud-a"))
    assert 0 < small < total
    a_rows = [r for r in rows if r["projectId"] == "aud-a"]
    assert abs(small - by_json(a_rows)) <= 0.1 * by_json(a_rows) + 2
    capped = store.audit_detail_bytes(_aq(max_id=rows[1]["id"]))  # all but the big row
    assert capped == total - store.audit_detail_bytes(_aq(project_id="aud-c"))
    assert store.audit_detail_bytes(_aq(project_id="nope")) == 0


@pytest.mark.db
def test_audit_detail_bytes_is_decoded_size_not_compressed(pg_store):
    with pg_store._pool.connection() as conn:
        conn.execute("INSERT INTO audit_log (at, by_user, project_id, action, detail)"
                     " VALUES (now(), 'x', 'big', 'internal_value_set',"
                     " jsonb_build_object('note', repeat('a', 10000)))")
        conn.commit()
        (packed,) = conn.execute("SELECT pg_column_size(detail) FROM audit_log"
                                 " WHERE project_id = 'big'").fetchone()
    assert packed < 1000
    assert pg_store.audit_detail_bytes(_aq(project_id="big")) >= 10000
    # rows written by the store carry their decoded size; older rows (NULL) are measured on read
    pg_store.add_audit("big", "x", "internal_value_set", {"note": "b" * 10000})
    with pg_store._pool.connection() as conn:
        rows = conn.execute("SELECT detail_bytes, octet_length(detail::text) FROM audit_log"
                            " WHERE project_id = 'big' ORDER BY id").fetchall()
    assert rows[0][0] is None and rows[1][0] == rows[1][1] >= 10000
    assert pg_store.audit_detail_bytes(_aq(project_id="big")) == rows[0][1] + rows[1][1]


def test_audit_export_refs_narrow(store, clock):
    _audit_rows(store, clock)
    store.add_audit("aud-a", "x@firm.com", "internal_value_set",
                    {"rfi": "r9", "column": "c1", "before": "a" * 10000, "after": "b"})
    keys = ("rfi", "view", "column")
    refs = store.audit_export_refs(_aq(), 100, keys)
    full = store.search_audit(_aq(), 100)
    assert [r["id"] for r in refs] == [r["id"] for r in full]
    assert [r["at"] for r in refs] == [r["at"] for r in full]
    assert set(refs[0]) == {"id", "at", "projectId", "action", "refs"}
    assert refs[0]["refs"] == {"rfi": "r9", "column": "c1"}
    by_id = {r["id"]: r for r in refs}
    for f in full:
        assert by_id[f["id"]]["refs"] == {k: v for k, v in f["detail"].items() if k in keys}
        assert by_id[f["id"]]["projectId"] == f["projectId"]
    page = store.audit_export_refs(_aq(project_id="aud-a"), 2, keys)
    assert [r["id"] for r in page] == [r["id"] for r in store.search_audit(
        _aq(project_id="aud-a"), 2)]
    for bad in (["rfi", "x'); DROP TABLE audit_log; --"], ["rfi-id"], ["rfi1"], [""]):
        with pytest.raises(ValueError):
            store.audit_export_refs(_aq(), 10, bad)


def test_audit_export_refs_accepts_portal_ref_keys(store, clock):
    """The admin portal's name pass keys (camelCase `rfiId` included) are accepted."""
    from backend.admin_portal import AUDIT_REF_KEYS
    store.add_audit("aud-a", "x@firm.com", "attachments_downloaded",
                    {"rfiId": "r7", "files": 2, "names": ["a.pdf"]})
    refs = store.audit_export_refs(_aq(project_id="aud-a"), 10, AUDIT_REF_KEYS)
    assert refs[0]["refs"] == {"rfiId": "r7"}


def test_audit_by_values_distinct_sorted(store, clock):
    assert store.audit_by_values() == []
    _audit_rows(store, clock)
    assert store.audit_by_values() == sorted({"Ann.Lee@Firm.com", "bob@firm.com", "system"})


def test_audit_actions_seen_distinct_sorted(store, clock):
    assert store.audit_actions_seen() == []
    _audit_rows(store, clock)
    assert store.audit_actions_seen() == ["decision_set", "member_added", "project_created",
                                          "view_created"]


def test_rfi_numbers_missing_ids_absent(store, rfi_factory):
    a, b = rfi_factory(), rfi_factory()
    store.upsert_search_rows("num-1", [a, b])
    store.upsert_search_rows("num-2", [a])
    got = store.rfi_numbers("num-1", [a["id"], b["id"], "gone"])
    assert got == {a["id"]: a["customIdentifier"], b["id"]: b["customIdentifier"]}
    assert store.rfi_numbers("num-3", [a["id"]]) == {}
    assert store.rfi_numbers("num-1", []) == {}


def test_view_names_returns_visibility(store):
    pid = _vproject(store, "names-1")
    s = store.create_view(pid, "rfi", _shared("INC 3"), "pm@nyase.com")
    p = store.create_view(pid, "rfi", _private("Mine", "pm@nyase.com"), "pm@nyase.com")
    got = store.view_names(pid, [s["id"], p["id"], "deleted-view"])
    assert got == {s["id"]: ("INC 3", "shared"), p["id"]: ("Mine", "private")}
    assert got[p["id"]][1] != "shared"
    assert store.view_names("other-project", [s["id"]]) == {}


AUDIT_SEARCH_INDEXES = ("audit_log_at", "audit_log_project_at_id", "audit_log_by_at",
                        "audit_log_action_at")


def _audit_indexes(conn) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'audit_log'"
        " AND indexname = ANY(%s)", (list(AUDIT_SEARCH_INDEXES),)).fetchall()}


@pytest.mark.db
def test_audit_search_indexes_exist(pg_store):
    with pg_store._pool.connection() as conn:
        assert _audit_indexes(conn) == set(AUDIT_SEARCH_INDEXES)


def test_migration_20_audit_search_shape():
    from backend import db
    from tests.test_migrations_lint import problems

    sql = db._MIGRATION_AUDIT_SEARCH
    assert dict(db.MIGRATIONS)[20] == sql
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    assert problems(sql) == []
    for name in AUDIT_SEARCH_INDEXES:
        assert f"CREATE INDEX {name} ON audit_log" in sql
    assert "ALTER TABLE audit_log ADD COLUMN detail_bytes integer;" in sql
    from backend.pg_store import _VIEW_GENERATION_SQL
    assert "audit_log" not in _VIEW_GENERATION_SQL


def test_migration_20_sets_lock_timeout():
    from backend import db

    assert db._MIGRATION_AUDIT_SEARCH.lstrip().startswith("SET LOCAL lock_timeout = '5s';")


@pytest.mark.db
@pytest.mark.timeout(300)  # scratch CREATE/DROP DATABASE checkpoint (slow on Windows after writes)
def test_migration_20_lock_timeout_fails_fast_and_retries():
    import psycopg

    from backend import db
    from tests.scratch_db import make_scratch_db

    with make_scratch_db(19, "m20") as pool:
        with pool.connection() as holder:
            holder.execute("INSERT INTO audit_log (at, by_user, project_id, action, detail)"
                           " VALUES (now(), 'x', 'p', 'held', '{}')")  # open transaction
            started = time.monotonic()
            with pytest.raises(psycopg.errors.LockNotAvailable):
                db.migrate(pool)
            assert time.monotonic() - started < 10
            holder.rollback()
            assert _audit_indexes(holder) == set()
            assert holder.execute(
                "SELECT max(version) FROM schema_migrations").fetchone()[0] == 19
            holder.rollback()
        assert db.migrate(pool) == [20, 22, 23, 24, 25, 26, 27, 28, 30, 32]
        with pool.connection() as conn:
            assert _audit_indexes(conn) == set(AUDIT_SEARCH_INDEXES)


# ====================================================================== dashboard reads

def _received_seeded(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    a, b = rfi_factory(), rfi_factory()
    store.upsert_detail_rows(P, [a, b])
    t = parse_ts("2026-10-01T10:00:00Z")
    store.set_activity_results(P, {a["id"]: ("sig", t)})
    store.set_received_v2(P, {a["id"]: (t + timedelta(hours=1), "h1")})
    return a["id"], b["id"]


def test_rfi_received_matches_get_rfi_derived(store, rfi_factory):
    a, b = _received_seeded(store, rfi_factory)
    keys = ("receivedAt", "receivedAtV2", "receivedDefHash")
    full = store.get_rfi_derived(P, [a, b])
    got = store.rfi_received(P, [a, b, "no-such-rfi"])
    assert set(got) == set(full) and a in got
    for rid in got:
        assert got[rid] == {k: full[rid][k] for k in keys}
    assert got[a]["receivedDefHash"] == "h1"
    assert got[a]["receivedAt"] is not None and got[a]["receivedAtV2"] is not None


def test_rfi_received_empty_ids(store, rfi_factory):
    _received_seeded(store, rfi_factory)
    assert store.rfi_received(P, []) == {}


def test_rfi_received_other_project_not_returned(store, rfi_factory):
    a, _ = _received_seeded(store, rfi_factory)
    assert store.rfi_received("other-project", [a]) == {}


def test_nya_seen_accounts_after_reconnect(store, clock, rfi_factory):
    assert store.nya_seen_accounts(P) == frozenset()
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    first = rfi_factory(assignedTo=[{"id": ME}])
    store.upsert_detail_rows(P, [first])
    clock.advance(minutes=1)
    store.replace_connection(P, "at2", "rt2", 3600, OTHER, "Other")
    second = rfi_factory(assignedTo=[{"id": OTHER}])
    store.upsert_detail_rows(P, [second])
    derived = store.get_rfi_derived(P, [first["id"], second["id"]])
    assert derived[first["id"]]["nyaSeenAccount"] == ME
    assert derived[second["id"]]["nyaSeenAccount"] == OTHER
    assert store.nya_seen_accounts(P) == frozenset({ME, OTHER})
    store.replace_connection("other-project", "at", "rt", 3600, "someone", "X")
    store.upsert_detail_rows("other-project", [rfi_factory(assignedTo=[{"id": "someone"}])])
    assert store.nya_seen_accounts(P) == frozenset({ME, OTHER})


def test_conditions_since_latest_switch_to_conditions(store, clock):
    a, b = "cs-a", "cs-b"
    store.create_project(a, "A", "acc", "t@nya.com")
    store.create_project(b, "B", "acc", "t@nya.com")
    assert store.conditions_since(a) is None

    def switch(pid, before, after):
        clock.advance(minutes=1)
        store.add_audit(pid, "t@nya.com", "conditions_mode_set",
                        {"before": before, "after": after})
        return clock()

    switch(a, "legacy", "shadow")
    first = switch(a, "shadow", "conditions")
    assert store.conditions_since(a) == first
    switch(a, "conditions", "legacy")
    second = switch(a, "legacy", "conditions")
    switch(a, "conditions", "conditions")  # a re-set is no switch
    clock.advance(minutes=1)
    store.add_audit(a, "t@nya.com", "settings_put", {"before": "x", "after": "conditions"})
    last_b = switch(b, "legacy", "conditions")  # another project's switch
    assert store.conditions_since(a) == second
    assert store.conditions_since(b) == last_b


def test_insert_stamp_equals_first_seen_at(store, clock, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    mine = rfi_factory(status="open", assignedTo=[{"id": ME}])
    other = rfi_factory(status="open", assignedTo=[{"id": OTHER}])
    store.upsert_detail_rows(P, [mine, other])
    got = store.get_rfi(P, mine["id"])
    assert got.view_group == 1 and got.became_candidate_at == got.first_seen_at
    assert store.get_rfi(P, other["id"]).became_candidate_at is None
    clock.advance(minutes=10)
    store.upsert_detail_rows(P, [{**other, "assignedTo": [{"id": ME}]}])
    moved = store.get_rfi(P, other["id"])
    assert moved.view_group == 1
    assert moved.became_candidate_at > moved.first_seen_at + timedelta(seconds=1)


def test_dashboard_reads_leave_view_generation(store, rfi_factory):
    a, b = _received_seeded(store, rfi_factory)
    before = store.view_generation(P)
    store.rfi_received(P, [a, b])
    store.nya_seen_accounts(P)
    store.conditions_since(P)
    assert store.view_generation(P) == before


# ====================================================================== submittals (migration 22)

SUB_BY = "pm@nya.com"


def _sub(sid, *, number=None, title="Doors", state="in_review", revision=0, updated=None,
         parties=(), took_part=False, group=2, in_scope=True, seen_by=(), raw=None,
         revisions=(), **extra):
    """A SubmittalUpsert in the stored shapes (Task 5's record_json / parties_json);
    `revisions`: its revision rows (`RevisionDerivation`s, migration 26; none by default)."""
    from datetime import datetime, timezone

    from backend.store import SubmittalUpsert

    updated = updated or datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
    data = {"id": sid, "number": number, "numberSort": number, "title": title,
            "state": state, "revision": revision, "specSection": "081113",
            "package": None, "updatedAt": updated.isoformat(), **extra,
            "source": {"name": "acc", "raw": dict(raw or {"id": sid})}}
    return SubmittalUpsert(
        id=sid, data=data, number=number, number_sort=number, title=title, state=state,
        revision=revision, spec_section="081113", package=None, due_date=None,
        required_on_site_date=None, source_updated_at=updated, parties=list(parties),
        in_scope=in_scope, took_part=took_part, view_group=group, seen_by=list(seen_by),
        revisions=tuple(revisions))


BALL_NYA = {"role": "ball", "kind": "user", "id": ME, "name": "NYA", "revision": 0,
            "open": True}


def _sub_store(store):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    return store


def _xmin(store, table, sid):
    with store._pool.connection() as conn:
        row = conn.execute(f"SELECT xmin::text FROM {table} WHERE project_id = %s AND id = %s",
                           (P, sid)).fetchone()
    return row[0] if row else None


@pytest.mark.db
def test_migration_22_objects_exist(pg_store):
    import psycopg

    with pg_store._pool.connection() as conn:
        for t in ("submittals", "submittal_derived", "submittal_crawl", "submittal_lookups",
                  "submittal_sync_state", "item_kind_state"):
            assert conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is not None, t
        cols = {r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'submittal_derived'").fetchall()}
        assert not {c for c in cols if c.startswith("detail_")}
        assert not cols & {"files_sig", "files_read_at", "files_error", "nya_last_seen_at"}
        assert conn.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = 'sync_runs' AND column_name = 'item_kind'"
        ).fetchone()[0].startswith("'rfi'")
    pg_store.create_project(P, "Proj", "acc", "a@nyase.com")
    with pg_store._pool.connection() as conn:
        conn.execute("INSERT INTO views (project_id, id, item_kind, name, visibility, filter,"
                     " created_at, created_by, updated_at, updated_by)"
                     " VALUES (%s, 'sub-all', 'submittal', 'All submittals', 'shared', '{}',"
                     " now(), 'x', now(), 'x')", (P,))
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg_store._pool.connection() as conn:
            conn.execute("UPDATE views SET item_kind = 'bogus' WHERE id = 'sub-all'")


def test_migration_22_shape():
    from backend import db
    from tests.test_migrations_lint import problems

    sql = dict(db.MIGRATIONS)[22]
    assert sql is db._MIGRATION_SUBMITTALS
    assert sql.startswith("SET LOCAL lock_timeout")
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    assert problems(sql) == []
    assert "REFERENCES" not in sql  # no foreign keys on the new tables
    for t in ("submittals", "submittal_derived", "submittal_crawl", "submittal_lookups",
              "submittal_sync_state", "item_kind_state"):
        assert t in db.DATA_TABLES
    from backend.pg_store import _VIEW_GENERATION_SQL
    assert "submittal_crawl" not in _VIEW_GENERATION_SQL


def test_migration_28_shape():
    from backend import db
    from tests.test_migrations_lint import problems

    sql = dict(db.MIGRATIONS)[28]
    assert sql is db._MIGRATION_PROJECT_DELETED
    assert sql.startswith("SET LOCAL lock_timeout")
    assert problems(sql) == []
    assert "deleted_at" in sql and "deleted_by" in sql


def test_migration_23_shape():
    from backend import db
    from tests.test_migrations_lint import problems

    sql = dict(db.MIGRATIONS)[23]
    assert sql is db._MIGRATION_SUBMITTAL_FILES_ATTEMPTS
    assert sql.startswith("SET LOCAL lock_timeout")
    assert problems(sql) == []
    assert "submittal_crawl" in sql and "files_attempted_at" in sql


def test_upsert_submittals_counts_and_guard(store, clock):
    _sub_store(store)
    rows = [_sub("s1", number="00280"), _sub("s2", number="00281")]
    assert store.upsert_submittals(P, rows, now=clock()) == {
        "inserted": 2, "updated": 0, "unchanged": 0}
    clock.advance(minutes=5)
    assert store.upsert_submittals(P, rows, now=clock()) == {
        "inserted": 0, "updated": 0, "unchanged": 2}
    clock.advance(minutes=5)
    changed = [_sub("s1", number="00280", title="Doors and frames"), rows[1]]
    assert store.upsert_submittals(P, changed, now=clock()) == {
        "inserted": 0, "updated": 1, "unchanged": 1}
    got = store.get_submittal(P, "s1")
    assert (got.number, got.title, got.state, got.revision) == ("00280", "Doors and frames",
                                                                 "in_review", 0)
    assert got.first_seen_at < clock() and not got.has_detail and got.in_scope
    assert got.view_group == 2 and got.nya_first_seen_at is None and not got.ignored


def test_upsert_unchanged_keeps_submittal_generation(store, clock):
    _sub_store(store)
    rows = [_sub("s1", number="00280")]
    store.upsert_submittals(P, rows, now=clock())
    g = store.view_generation(P, "submittal")
    store.upsert_submittals(P, rows, now=clock())
    assert store.view_generation(P, "submittal") == g


def test_raw_only_change_is_unchanged(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1", raw={"id": "s1", "auditDate": "a",
                                                "permittedActions": ["x"]})], now=clock())
    out = store.upsert_submittals(P, [_sub("s1", raw={"id": "s1", "auditDate": "b",
                                                      "permittedActions": ["y"]})], now=clock())
    assert out["unchanged"] == 1
    raw = store.get_submittal(P, "s1").data["source"]["raw"]
    assert "permittedActions" not in raw and raw["auditDate"] == "a"


def test_raw_only_change_keeps_submittal_generation(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1", raw={"auditDate": "a"})], now=clock())
    g = store.view_generation(P, "submittal")
    store.upsert_submittals(P, [_sub("s1", raw={"auditDate": "b"})], now=clock())
    assert store.view_generation(P, "submittal") == g


def test_unregister_with_submittal_rows(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.upsert_submittals(LEGACY, [_sub("s1", number="1")], now=clock())
    store.set_submittal_detail(LEGACY, "s1", revisions=[], parties=[], received_at=None,
                               responded_at=None, took_part=False, view_group=2, sig="x",
                               now=clock())
    store.set_submittal_lookups(LEGACY, {"responses": {"a": "Approved"}}, now=clock())
    store.start_sync(LEGACY, "full", item_kind="submittal")
    store.set_kind_state(LEGACY, "submittal", involvement_hash="h")
    store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is None
    assert store.get_submittal(LEGACY, "s1") is not None  # rows outlive an unregister


def test_detail_sig_sql_matches_python(store, clock):
    from datetime import datetime, timezone

    from backend import submittal_rules as sr

    _sub_store(store)
    t = datetime(2026, 11, 20, 9, 30, 15, 250000, tzinfo=timezone.utc)
    rows = [_sub("a", revision=2, updated=t), _sub("b", revision=0, updated=t.replace(
        microsecond=0)), _sub("c", revision=None, updated=t)]
    store.upsert_submittals(P, rows, now=clock())
    store.upsert_submittals(P, [dataclasses.replace(_sub("d"), revision=None,
                                                    source_updated_at=None)], now=clock())
    sigs = store.submittal_current_sigs(P)
    for sid in "abcd":
        s = store.get_submittal(P, sid)
        assert sigs[sid] == sr.detail_sig(s.revision, s.source_updated_at, s.state), sid


def test_nya_mark_is_sticky(store, clock):
    _sub_store(store)
    t1 = clock()
    store.upsert_submittals(P, [_sub("s1", parties=[BALL_NYA], took_part=True, group=1)],
                            now=t1)
    clock.advance(hours=1)
    store.upsert_submittals(P, [_sub("s1", took_part=False, group=2)], now=clock())
    got = store.get_submittal(P, "s1")
    assert got.nya_first_seen_at == t1 and got.view_group == 2
    d = store.get_submittal_derived(P, "s1")
    assert d["nya_seen_source"] == "list" and d["nya_seen_account"] == ME
    assert d["nya_observed_at"] == t1 and d["nya_last_seen_at"] == t1


def test_detail_sets_mark_and_group(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    changed = store.set_submittal_detail(
        P, "s1", revisions=[{"number": 0, "steps": []}], parties=[BALL_NYA],
        received_at=clock(), responded_at=None, took_part=True, view_group=1, sig="0|x|y",
        now=clock())
    assert changed is True
    got = store.get_submittal(P, "s1")
    assert got.view_group == 1 and got.has_detail and got.nya_first_seen_at == clock()
    d = store.get_submittal_derived(P, "s1")
    assert d["nya_seen_source"] == "detail" and d["received_at"] == clock()
    assert d["revisions"] == [{"number": 0, "steps": []}] and d["detail_sig"] == "0|x|y"
    assert d["detail_read_at"] == clock() == d["detail_attempted_at"]
    clock.advance(minutes=1)
    assert store.set_submittal_detail(
        P, "s1", revisions=[{"number": 0, "steps": []}], parties=[BALL_NYA],
        received_at=got.nya_first_seen_at, responded_at=None, took_part=True, view_group=1,
        sig="0|x|y", now=clock()) is False
    assert store.get_submittal_derived(P, "s1")["detail_read_at"] == clock()


def test_detail_error_inaccessible_ignored(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1", number="1")], now=clock())
    store.set_submittal_detail_error(P, "s1", "forbidden", inaccessible=True, now=clock())
    got = store.get_submittal(P, "s1")
    assert got.ignored and got.inaccessible_at == clock() and got.view_group is None
    x = _xmin(store, "submittal_derived", "s1") if hasattr(store, "_pool") else None
    clock.advance(minutes=1)
    store.set_submittal_detail_error(P, "s1", "forbidden", inaccessible=True, now=clock())
    assert store.get_submittal(P, "s1").inaccessible_at == got.inaccessible_at
    if x is not None:
        assert _xmin(store, "submittal_derived", "s1") == x
    assert store.get_submittal_derived(P, "s1")["detail_attempted_at"] == clock()
    assert store.find_submittals_by_number(P, "1") == []


def test_detail_attempt_stamped_on_error(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1"), _sub("s2")], now=clock())
    assert store.submittal_detail_unattempted(P, limit=10) == ["s1", "s2"]
    store.set_submittal_detail_error(P, "s1", "failed: 500", inaccessible=False, now=clock())
    assert store.submittal_detail_unattempted(P, limit=10) == ["s2"]
    assert "s1" in store.submittal_detail_due(P, limit=10, open_slice=0, now=clock())
    d = store.get_submittal_derived(P, "s1")
    assert d["detail_attempted_at"] == clock() and d["detail_error"] == "failed: 500"
    assert not store.get_submittal(P, "s1").ignored


def test_detail_attempt_stamp_keeps_submittal_generation(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    g = store.view_generation(P, "submittal")
    store.set_submittal_detail_error(P, "s1", "failed: 500", inaccessible=False, now=clock())
    assert store.view_generation(P, "submittal") == g


def test_crawl_stamps_keep_submittal_generation(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    detail = dict(revisions=[{"number": 0}], parties=[], received_at=None, responded_at=None,
                  took_part=False, view_group=2, sig="s")
    store.set_submittal_detail(P, "s1", **detail, now=clock())
    store.set_submittal_files(P, "s1", [{"name": "a.pdf"}], "f", now=clock())
    g, v = store.view_generation(P, "submittal"), store.item_versions(P, "submittal")
    clock.advance(minutes=1)
    store.set_submittal_detail(P, "s1", **detail, now=clock())
    store.set_submittal_detail_error(P, "s1", "failed", inaccessible=False, now=clock())
    store.set_submittal_files(P, "s1", [{"name": "a.pdf"}], "f", now=clock())
    assert store.view_generation(P, "submittal") == g
    assert store.item_versions(P, "submittal") == v
    assert store.get_submittal_derived(P, "s1")["files_read_at"] == clock()


def test_crawl_stamps_keep_view_input_rows(store, clock):
    """The half of `test_crawl_stamps_keep_submittal_generation` that runs before Task 3:
    bookkeeping writes leave the view-input rows (submittals, submittal_derived) alone."""
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    detail = dict(revisions=[{"number": 0}], parties=[], received_at=None, responded_at=None,
                  took_part=False, view_group=2, sig="s")
    store.set_submittal_detail(P, "s1", **detail, now=clock())
    assert store.set_submittal_files(P, "s1", [{"name": "a.pdf"}], "f", now=clock()) is True
    pg = hasattr(store, "_pool")
    before = pg and (_xmin(store, "submittals", "s1"), _xmin(store, "submittal_derived", "s1"))
    clock.advance(minutes=1)
    assert store.set_submittal_detail(P, "s1", **detail, now=clock()) is False
    store.set_submittal_detail_error(P, "s1", "failed", inaccessible=False, now=clock())
    assert store.set_submittal_files(P, "s1", [{"name": "a.pdf"}], "f", now=clock()) is False
    assert store.set_submittal_files(P, "s1", [], "g", error="failed", now=clock()) is False
    if pg:
        assert (_xmin(store, "submittals", "s1"),
                _xmin(store, "submittal_derived", "s1")) == before
    d = store.get_submittal_derived(P, "s1")
    assert d["files"] == [{"name": "a.pdf"}] and d["files_sig"] == "f"
    assert d["files_error"] == "failed" and d["detail_read_at"] == clock()


def test_detail_due_order(store, clock):
    from datetime import datetime, timezone

    from backend import submittal_rules as sr

    _sub_store(store)
    t = datetime(2026, 11, 20, tzinfo=timezone.utc)
    rows = [_sub(f"s{i}", updated=t) for i in range(1, 7)]
    rows.append(_sub("void1", state="void", group=None))
    rows.append(_sub("closed1", state="closed", group=3, updated=t))
    store.upsert_submittals(P, rows, now=clock())

    def read(sid, state="in_review"):
        store.set_submittal_detail(P, sid, revisions=[], parties=[], received_at=None,
                                   responded_at=None, took_part=False, view_group=2,
                                   sig=sr.detail_sig(0, t, state), now=clock())
        clock.advance(minutes=1)

    for sid in ("s4", "s3", "s5", "s6"):
        read(sid)
    read("closed1", "closed")
    store.upsert_submittals(P, [_sub("s5", updated=t + timedelta(hours=1))], now=clock())
    # never read (s1, s2), then changed (s5); then the open slice by oldest read (s4, s3)
    assert store.submittal_detail_due(P, limit=10, open_slice=2, now=clock()) == [
        "s1", "s2", "s5", "s4", "s3"]
    assert store.submittal_detail_due(P, limit=2, open_slice=0, now=clock()) == ["s1", "s2"]
    assert store.submittal_files_due(P, limit=10) == [
        "closed1", "s1", "s2", "s3", "s4", "s5", "s6"]
    store.set_submittal_files(P, "s3", [], sr.files_sig(0, t), now=clock())
    store.set_submittal_files(P, "s4", [], sr.files_sig(0, t, t), now=clock())
    store.set_submittal_files(P, "s6", [], "old", now=clock())
    assert "s3" not in store.submittal_files_due(P, limit=10)
    assert "s4" not in store.submittal_files_due(P, limit=10)  # extended sig, same base
    assert "s6" in store.submittal_files_due(P, limit=10)


def test_find_submittals_by_number(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [
        _sub("a", number="002801"), _sub("b", number="00280"),
        _sub("c", number="00280", state="void", group=None),
        _sub("d", number=None, title="Unnumbered 00280"),
        _sub("e", number="0999", title="Steel 00280 shop drawings"),
    ], now=clock())
    assert [s.id for s in store.find_submittals_by_number(P, "00280")] == ["b", "a", "e"]
    assert [s.id for s in store.find_submittals_by_number(P, "00280", limit=1)] == ["b"]
    assert store.find_submittals_by_number(P, "") == []
    assert store.submittal_numbers(P, ["a", "d", "zz"]) == {"a": "002801", "d": None}
    heads = store.submittal_heads(P, ["a", "d", "zz"])
    assert set(heads) == {"a", "d"} and heads["a"][0] == "002801"
    assert heads["d"] == (None, "Unnumbered 00280")
    assert store.submittal_heads(P, []) == {}


def test_mark_deleted_and_back(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1"), _sub("s2")], now=clock())
    assert store.mark_submittals_deleted(P, {"s1"}, now=clock()) == 1
    assert store.mark_submittals_deleted(P, {"s1"}, now=clock()) == 0
    assert store.get_submittal(P, "s1").deleted_at == clock()
    assert store.submittal_live_ids(P) == {"s2"}
    out = store.upsert_submittals(P, [_sub("s1")], now=clock())
    assert out["updated"] == 1 and store.get_submittal(P, "s1").deleted_at is None
    assert store.submittal_live_ids(P) == {"s1", "s2"}


def _force_icol_kind(store, col_id, kind):
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("UPDATE internal_columns SET item_kind = %s WHERE id = %s",
                         (kind, col_id))
    else:
        store._internal_cols[P][col_id]["itemKind"] = kind


def test_internal_columns_listable_per_kind(store, clock):
    _ic_setup(store)
    col = _ic_col(store, "Sub notes", scope="project")
    _force_icol_kind(store, col["id"], "submittal")
    _ic_set(store, col, "s1", "hi")
    vc = store.get_view_def(P, "inc-3")["created_at"]
    assert store.get_internal_values(P, [col["id"]], "inc-3", vc) == {}
    got = store.get_internal_values(P, [col["id"]], "inc-3", vc, kind="submittal")
    assert set(got[col["id"]].cells) == {"s1"}
    got = store.get_internal_values(P, [col["id"]], "inc-3", vc, ["s1"], kind="submittal")
    assert set(got[col["id"]].cells) == {"s1"}


def test_list_internal_columns_by_kind(store, clock):
    """Submittals plan Task 10: `list_internal_columns(kind=)` keeps one kind's columns
    (None = every kind, today's callers); a submittal column may share an RFI column's name."""
    from backend import internal_columns as ic

    _ic_setup(store)
    rfi_col = _ic_col(store, "Addl Notes", scope="project")
    clock.advance(seconds=1)
    sub_col, _ = store.create_internal_column(
        P, ic.check_new_column({"name": "Addl Notes", "type": "notes", "scope": "project",
                                "itemKind": "submittal"}), by=IC_BY, by_name=IC_NAME)
    assert sub_col["itemKind"] == "submittal" and sub_col["id"] != rfi_col["id"]
    assert [c["id"] for c in store.list_internal_columns(P)] == [rfi_col["id"],
                                                                 sub_col["id"]]
    assert [c["id"] for c in store.list_internal_columns(P, kind="rfi")] == [rfi_col["id"]]
    assert [c["id"] for c in store.list_internal_columns(P, kind="submittal")] == [
        sub_col["id"]]
    store.set_internal_column_archived(P, sub_col["id"], True, expected_version=1, by=IC_BY,
                                       by_name=None)
    assert store.list_internal_columns(P, kind="submittal") == []
    assert [c["id"] for c in store.list_internal_columns(
        P, kind="submittal", include_archived=True)] == [sub_col["id"]]
    with pytest.raises(ValueError):
        store.list_internal_columns(P, kind="bogus")


def test_sync_runs_item_kind_default(store, clock):
    rid = _run(store)
    (row,) = store.list_sync_runs([P], None, 50, None, item_kind=None)
    assert row["id"] == rid and row["item_kind"] == "rfi"
    assert "item_kind" not in store.list_sync_runs([P], None, 50, None)[0]
    assert store.get_sync_run(rid, item_kind=None)["item_kind"] == "rfi"


def test_begin_run_interrupts_same_kind_only(store, clock):
    rfi = store.begin_sync_run(P, "incremental", "scheduled", "v")
    sub = store.begin_sync_run(P, "incremental", "scheduled", "v", item_kind="submittal")
    assert store.get_sync_run(rfi)["status"] == "running"
    assert store.get_sync_run(sub) is None  # an RFI read never sees a submittal run
    assert store.get_sync_run(sub, item_kind="submittal")["status"] == "running"
    store.begin_sync_run(P, "incremental", "scheduled", "v")
    assert store.get_sync_run(rfi)["status"] == "interrupted"
    assert store.get_sync_run(sub, item_kind="submittal")["status"] == "running"


def test_sync_runs_stopped_per_kind(store, clock):
    store.start_sync(P, "incremental")
    rfi = store.begin_sync_run(P, "incremental", "scheduled", "v")
    clock.advance(seconds=5)
    store.start_sync(P, "incremental", item_kind="submittal")
    sub = store.begin_sync_run(P, "incremental", "scheduled", "v", item_kind="submittal")
    rows = {r["id"]: r for r in store.list_sync_runs([P], None, 50, None, item_kind=None)}
    assert not rows[rfi]["stopped"] and not rows[sub]["stopped"]
    assert (rows[rfi]["item_kind"], rows[sub]["item_kind"]) == ("rfi", "submittal")
    assert [r["id"] for r in store.list_sync_runs([P], None, 50, None)] == [rfi]
    assert [r["id"] for r in store.list_sync_runs(
        [P], None, 50, None, item_kind="submittal")] == [sub]
    store.finish_sync_run(sub, "ok", 1, {}, [], None, {})
    store.finish_sync_run(rfi, "ok", 1, {}, [], None, {})
    summary = store.sync_run_summary([P], clock() - timedelta(days=1), item_kind=None)
    assert sorted(r["item_kind"] for r in summary) == ["rfi", "submittal"]
    (only,) = store.sync_run_summary([P], clock() - timedelta(days=1))
    assert only["item_kind"] == "rfi" and only["runs"] == 1
    clock.advance(days=100)
    assert store.prune_sync_runs(P, clock()) == 1
    assert store.prune_sync_runs(P, clock(), item_kind="submittal") == 1


def test_submittal_sync_state_separate(store, clock):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.start_sync(P, "incremental")
    store.finish_sync(P, "incremental", "ok", {"n": 1}, [], None, clock())
    rfi_state = store.get_sync_state(P, "incremental")
    rfi_health = store.sync_health(P)
    clock.advance(seconds=1)
    store.start_sync(P, "incremental", item_kind="submittal")
    store.heartbeat(P, "incremental", item_kind="submittal")
    assert store.get_sync_state(P, "incremental") == rfi_state
    assert store.sync_health(P) == rfi_health
    sub = store.sync_health(P, item_kind="submittal")
    assert sub["running"] is True and sub["detailCompleteAt"] is None
    store.finish_sync(P, "incremental", "error", {}, [], "submittals_unavailable", None,
                      item_kind="submittal")
    assert store.get_sync_state(P, "incremental") == rfi_state
    health = store.sync_health(P)
    assert not health["running"] and health["lastError"] is None
    assert "detailCompleteAt" not in health
    sub = store.sync_health(P, item_kind="submittal")
    assert sub["lastError"] == "submittals_unavailable" and not sub["running"]
    st = store.get_sync_state(P, "incremental", item_kind="submittal")
    assert st["status"] == "error" and st["last_success_at"] is None
    t = clock()
    store.set_submittal_detail_state(P, detail_complete_at=t, uncapped_detail_on=t.date())
    full = store.get_sync_state(P, "full", item_kind="submittal")
    assert full["detail_complete_at"] == t and full["uncapped_detail_on"] == t.date()
    assert store.sync_health(P, item_kind="submittal")["detailCompleteAt"] == t.isoformat()
    assert store.get_sync_state(P, "full") is None
    # the reverse: an RFI run leaves the submittal state alone
    sub_state = store.get_sync_state(P, "incremental", item_kind="submittal")
    store.start_sync(P, "incremental")
    store.finish_sync(P, "incremental", "error", {}, [], "boom", None)
    assert store.get_sync_state(P, "incremental", item_kind="submittal") == sub_state
    with pytest.raises(ValueError):
        store.get_sync_state(P, "incremental", item_kind="bogus")


def test_set_item_kinds_audited(store, clock):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    before = store.get_project(P)["updated_at"]
    clock.advance(minutes=1)
    row = store.set_item_kinds(P, ["submittal", "rfi"], SUB_BY)
    assert row["item_kinds"] == ["rfi", "submittal"] == store.get_project(P)["item_kinds"]
    assert store.get_project(P)["updated_at"] > before
    assert store.get_project(P)["updated_by"] == SUB_BY
    (audit,) = [a for a in store.list_audit(P) if a["action"] == "item_kinds_set"]
    assert audit["detail"] == {"before": ["rfi"], "after": ["rfi", "submittal"]}
    with pytest.raises(ValueError):
        store.set_item_kinds(P, ["bogus"], SUB_BY)
    with pytest.raises(ValueError):
        store.update_project(P, {"item_kinds": ["rfi", "submittal"]}, SUB_BY)
    with pytest.raises(KeyError):
        store.set_item_kinds("nobody", ["rfi"], SUB_BY)


def test_set_item_kinds_rfi_off(store, clock):
    """RFIs are no longer forced on: a list without `rfi` means RFIs off (setup flow)."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    clock.advance(minutes=1)
    row = store.set_item_kinds(P, ["submittal"], SUB_BY)
    assert row["item_kinds"] == ["submittal"] == store.get_project(P)["item_kinds"]
    (audit,) = [a for a in store.list_audit(P) if a["action"] == "item_kinds_set"]
    assert audit["detail"] == {"before": ["rfi"], "after": ["submittal"]}
    # and back on: ALL_KINDS order, one more audit row
    assert store.set_item_kinds(P, ["submittal", "rfi"], SUB_BY)["item_kinds"] == \
        ["rfi", "submittal"]
    details = [a["detail"] for a in store.list_audit(P) if a["action"] == "item_kinds_set"]
    assert len(details) == 2
    assert {"before": ["submittal"], "after": ["rfi", "submittal"]} in details


def test_set_item_kinds_empty_refused(store, clock):
    """At least one kind stays on: an empty list -> ValueError `no_kind_on`, nothing written."""
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.set_item_kinds(P, ["rfi", "submittal"], SUB_BY)
    before = store.get_project(P)
    clock.advance(minutes=1)
    for empty in ([], (), set()):
        with pytest.raises(ValueError, match="^no_kind_on$"):
            store.set_item_kinds(P, empty, SUB_BY)
    assert store.get_project(P) == before
    assert len([a for a in store.list_audit(P) if a["action"] == "item_kinds_set"]) == 1


def test_set_item_kinds_compare_and_set(store, clock):
    """`expect` = the kinds the caller read: stored kinds that differ under the row lock ->
    KindsChanged, nothing written; equal -> written as usual."""
    from backend.store import KindsChanged
    store.create_project(P, "Proj", "acc", "a@nyase.com")  # stored ["rfi"]
    before = store.get_project(P)
    clock.advance(minutes=1)
    with pytest.raises(KindsChanged):
        store.set_item_kinds(P, ["rfi", "submittal"], SUB_BY, expect=["submittal"])
    assert store.get_project(P) == before
    assert [a for a in store.list_audit(P) if a["action"] == "item_kinds_set"] == []
    row = store.set_item_kinds(P, ["rfi", "submittal"], SUB_BY, expect=["rfi"])
    assert row["item_kinds"] == ["rfi", "submittal"]
    with pytest.raises(KindsChanged):  # a second writer read the old ["rfi"]
        store.set_item_kinds(P, ["submittal"], SUB_BY, expect=("rfi",))
    assert store.get_project(P)["item_kinds"] == ["rfi", "submittal"]


def test_create_project_with_kinds(store):
    """`create_project(..., item_kinds=)` stores the checked list; default today's ["rfi"]."""
    p = store.create_project("ucsf-1", "UCSF", "acc", "a@nyase.com",
                             item_kinds=["submittal", "rfi"])
    assert p["item_kinds"] == ["rfi", "submittal"] == store.get_project("ucsf-1")["item_kinds"]
    assert store.create_project("abc-2", "Alpha", "acc", "a@nyase.com")["item_kinds"] == ["rfi"]
    assert store.create_project("sub-3", "Subs", "acc", "a@nyase.com",
                                item_kinds=["submittal"])["item_kinds"] == ["submittal"]
    for bad, match in ((["bogus"], "unknown item kinds"), ([], "^no_kind_on$"),
                       ("rfi", "must be a list")):
        with pytest.raises(ValueError, match=match):
            store.create_project("bad-4", "Bad", "acc", "a@nyase.com", item_kinds=bad)
    assert store.get_project("bad-4") is None


def test_row_counts_include_submittals(store, clock):
    """`project_row_counts` covers the submittal tables too (they pin the platform project)."""
    from backend.store import PROJECT_DATA_TABLES, SUBMITTAL_DATA_TABLES

    _sub_store(store)
    counts = store.project_row_counts(P)
    assert tuple(counts) == PROJECT_DATA_TABLES + SUBMITTAL_DATA_TABLES
    assert not any(counts[t] for t in SUBMITTAL_DATA_TABLES)
    store.upsert_submittals(P, [_sub("s1"), _sub("s2")], now=clock())
    store.set_submittal_lookups(P, {"responses": {"a": "Approved"}}, now=clock())
    counts = store.project_row_counts(P)
    assert counts["submittals"] == 2 and counts["submittal_lookups"] == 1
    assert counts["rfis"] == 0


def test_upsert_writes_mark_and_group_change(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    clock.advance(minutes=1)
    out = store.upsert_submittals(P, [_sub("s1", parties=[BALL_NYA], took_part=True, group=1,
                                           seen_by=["account:user:" + ME])], now=clock())
    assert out == {"inserted": 0, "updated": 1, "unchanged": 0}
    got = store.get_submittal(P, "s1")
    assert got.view_group == 1 and got.nya_first_seen_at == clock()
    assert store.get_submittal_derived(P, "s1")["nya_seen_by"] == ["account:user:" + ME]
    out = store.upsert_submittals(P, [_sub("s1", parties=[BALL_NYA], took_part=True, group=1,
                                           seen_by=["account:user:" + ME])], now=clock())
    assert out["unchanged"] == 1


def test_apply_derivations_sticky_and_unmark(store, clock):
    from backend.store import SubmittalDerivation

    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1", parties=[BALL_NYA], took_part=True, group=1),
                                _sub("s2")], now=clock())
    rows = dict((s.id, d) for s, d in store.submittal_rederive_rows(P))
    assert set(rows) == {"s1", "s2"} and rows["s1"]["parties"] == [BALL_NYA]
    clock.advance(minutes=1)
    keep = SubmittalDerivation("s1", took_part=False, seen_by=[], view_group=2, in_scope=True,
                               received_at=None, responded_at=None)
    assert store.apply_submittal_derivations(P, [keep], now=clock()) == {
        "marked": 0, "unmarked": 0, "regrouped": 1, "rescoped": 0, "unchanged": 0,
        "revisionsMarked": 0, "revisionsUnmarked": 0}
    assert store.get_submittal(P, "s1").nya_first_seen_at is not None
    x = _xmin(store, "submittal_derived", "s1") if hasattr(store, "_pool") else None
    assert store.apply_submittal_derivations(P, [keep], now=clock())["unchanged"] == 1
    if x is not None:
        assert _xmin(store, "submittal_derived", "s1") == x
    gone = dataclasses.replace(keep, unmark=True)
    assert store.apply_submittal_derivations(P, [gone], now=clock())["unmarked"] == 1
    assert store.get_submittal(P, "s1").nya_first_seen_at is None
    mark = SubmittalDerivation("s2", took_part=True, seen_by=["setup:company:c1"],
                               view_group=1, in_scope=False, received_at=clock(),
                               responded_at=None)
    assert store.apply_submittal_derivations(P, [mark], now=clock()) == {
        "marked": 1, "unmarked": 0, "regrouped": 1, "rescoped": 1, "unchanged": 0,
        "revisionsMarked": 0, "revisionsUnmarked": 0}
    got, d = store.get_submittal(P, "s2"), store.get_submittal_derived(P, "s2")
    assert got.nya_first_seen_at == clock() and not got.in_scope
    assert d["nya_seen_by"] == ["setup:company:c1"] and d["received_at"] == clock()


def test_settings_submittal_keys(store, clock):
    from backend.errors import StaleSettings

    store.create_project(P, "Proj", "acc", "a@nyase.com")
    rfi_scope = store.get_settings_doc(P, "scope")
    cond = {"v": 1, "kind": "submittal", "root": {"all": []}}
    assert store.get_settings_doc(P, "scope:submittal") == {"version": 0, "value": None}
    assert store.put_settings_doc(P, "scope:submittal", cond, 0, SUB_BY) == 1
    assert store.get_settings_doc(P, "scope:submittal") == {"version": 1, "value": cond}
    assert store.get_kind_state(P, "submittal")["scope_version"] == 1
    assert store.get_settings_doc(P, "scope") == rfi_scope
    p = store.get_project(P)
    assert p["scope_version"] == rfi_scope["version"] and p["scope"] == rfi_scope["value"]
    with pytest.raises(StaleSettings):
        store.put_settings_doc(P, "scope:submittal", cond, 0, SUB_BY)
    with pytest.raises(ValueError):
        store.put_settings_doc(P, "scope:submittal", None, 1, SUB_BY)
    # an RFI scope save keeps the submittal scope
    store.put_settings_doc(P, "scope", rfi_scope["value"], rfi_scope["version"], SUB_BY)
    assert store.get_settings_doc(P, "scope:submittal") == {"version": 1, "value": cond}
    assert store.put_settings_doc(P, "tag_sets:submittal", {"sets": []}, 0, SUB_BY) == 1
    assert store.put_settings_doc(P, "nya_parties:submittal", [["company", "c1"]], 0,
                                  SUB_BY) == 1
    assert store.get_settings_doc(P, "nya_parties:submittal")["value"] == [["company", "c1"]]
    actions = [a["action"] for a in store.list_audit(P)]
    assert {"submittal_scope_updated", "tag_sets_updated", "nya_parties_updated"} <= set(actions)


def test_kind_state_account_parties_guarded(store, clock):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    assert store.get_kind_state(P, "submittal")["account_parties"] is None
    parties = [("user", ME), ("company", "c1")]
    assert store.set_kind_state(P, "submittal", account_parties=parties,
                                company_role_known=False) is True
    st = store.get_kind_state(P, "submittal")
    assert st["account_parties"] == [{"kind": "company", "id": "c1"}, {"kind": "user", "id": ME}]
    assert st["company_role_known"] is False
    assert store.set_kind_state(P, "submittal", account_parties=list(reversed(parties)),
                                company_role_known=False) is False
    assert store.set_kind_state(P, "submittal", involvement_hash="h1") is True
    assert store.set_kind_state(P, "submittal", account_parties=parties[:1]) is True
    with pytest.raises(ValueError):
        store.set_kind_state(P, "submittal", bogus=1)
    with pytest.raises(ValueError):
        store.set_kind_state(P, "rfi", involvement_hash="h")


def test_kind_state_account_parties_keeps_generation(store, clock):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.set_kind_state(P, "submittal", account_parties=[("user", ME)])
    g = store.view_generation(P, "submittal")
    store.set_kind_state(P, "submittal", account_parties=[("user", ME)])
    assert store.view_generation(P, "submittal") == g
    store.set_kind_state(P, "submittal", account_parties=[("user", OTHER)])
    assert store.view_generation(P, "submittal") != g


def test_submittal_lookups_and_scope(store, clock):
    _sub_store(store)
    assert store.get_submittal_lookups(P) == {}
    assert store.set_submittal_lookups(P, {"responses": {"a": "Approved"}}, now=clock())
    assert not store.set_submittal_lookups(P, {"responses": {"a": "Approved"}}, now=clock())
    assert store.get_submittal_lookups(P) == {"responses": {"a": "Approved"}}
    with pytest.raises(ValueError):
        store.set_submittal_lookups(P, {"parties": {}}, now=clock())
    store.upsert_submittals(P, [_sub("s1"), _sub("s2"), _sub("s3")], now=clock())
    assert store.set_submittal_scope(P, {"s1", "s3"}, scope_hash="h") == 1
    assert store.set_submittal_scope(P, {"s1", "s3"}, scope_hash="h") == 0
    assert [store.get_submittal(P, s).in_scope for s in ("s1", "s2", "s3")] == [
        True, False, True]
    assert store.get_kind_state(P, "submittal")["scope_hash"] == "h"


def test_submittal_writes_keep_rfi_generation_task2(store, clock):
    """Submittal rows and bookkeeping never move the RFI generation (the settings and
    decision halves of Review Focus 1 are Task 3's)."""
    _sub_store(store)
    g = store.view_generation(P)
    store.upsert_submittals(P, [_sub("s1", parties=[BALL_NYA], took_part=True, group=1)],
                            now=clock())
    store.set_submittal_detail(P, "s1", revisions=[], parties=[], received_at=None,
                               responded_at=None, took_part=True, view_group=1, sig="s",
                               now=clock())
    store.set_submittal_files(P, "s1", [], "f", now=clock())
    store.set_submittal_detail_error(P, "s1", "x", inaccessible=True, now=clock())
    store.mark_submittals_deleted(P, {"s1"}, now=clock())
    store.set_submittal_lookups(P, {"types": {"t": "Shop drawing"}}, now=clock())
    store.set_kind_state(P, "submittal", involvement_hash="h")
    store.set_submittal_scope(P, set(), scope_hash="h")
    store.begin_sync_run(P, "full", "manual", "v", item_kind="submittal")
    store.start_sync(P, "full", item_kind="submittal")
    store.set_submittal_detail_state(P, detail_complete_at=clock())
    assert store.view_generation(P) == g


# ---------------------------------------------------------------- kind-addressed reads (Task 3)

SUB_FLT = {"v": 1, "kind": "submittal", "root": {"all": []}}
SUB_VIEW = "sub-inc-3"


def _sub_view(store, vid=SUB_VIEW, name="Submittals INC 3"):
    return store.create_view(P, "submittal", {"name": name, "id": vid, "visibility": "shared",
                                              "owner_key": None, "filter": SUB_FLT}, SUB_BY)


def _sub_eval(sig_base="base"):
    """The evaluate of the view service (Task 9 shape): eligible only for a SubmittalRow;
    the signature ends in the revision suffix."""
    from backend import submittal_rules as sr
    from backend.store import SubmittalRow

    def ev(row):
        if not isinstance(row, SubmittalRow):
            return None, False
        return sig_base + sr.signature_suffix(row.revision_no), True
    return ev


def _sub_full(store, sid, clock, *, revision=1, took_part=True, group=1, files=None,
              number=None, state="in_review"):
    """A detail-read item with its current revision row (marked when NYA took part)."""
    mark = clock() if took_part else None
    store.upsert_submittals(P, [_sub(sid, number=number or sid, revision=revision,
                                     parties=[BALL_NYA] if took_part else [],
                                     took_part=took_part, group=group, state=state,
                                     revisions=[_rv(revision, mark=mark, group=group)])],
                            now=clock())
    store.set_submittal_detail(
        P, sid, revisions=[{"number": revision, "steps": []}],
        parties=[BALL_NYA] if took_part else [], received_at=clock(), responded_at=None,
        took_part=took_part, view_group=group, sig=f"sig-{sid}", now=clock(),
        revision_rows=(_rv(revision, mark=mark, group=group, rec=clock()),))
    if files is not None:
        store.set_submittal_files(P, sid, files, f"f-{sid}", now=clock())


def test_rfi_item_reads_delegate(store, rfi_factory):
    _group_fixture(store, rfi_factory)
    for g in (1, 2, 3, None):
        assert store.item_view_rows(P, "rfi", g) == store.view_rows(P, g)
    assert store.item_group_counts(P, "rfi") == store.view_group_counts(P)
    assert store.item_versions(P, "rfi") == store.rfi_versions(P)
    assert store.item_scope_ids(P, "rfi") == store.scope_ids(P)
    assert store.item_health(P, "rfi") == store.view_health(P)
    ids = sorted(store.rfi_versions(P))[:2]
    assert store.item_rows_versioned(P, "rfi", ids) == store.rfi_rows_versioned(P, ids)
    with pytest.raises(ValueError):
        store.item_versions(P, "bogus")


def test_submittal_writes_keep_rfi_generation(store, clock):
    """Review Focus 1 and 8: every submittal write leaves the RFI generation unchanged and
    moves the submittal one."""
    _sub_store(store)
    g0 = store.view_generation(P)
    seen = [store.view_generation(P, "submittal")]

    def moved(label):
        assert store.view_generation(P) == g0, label
        s = store.view_generation(P, "submittal")
        assert s not in seen, label
        seen.append(s)

    store.upsert_submittals(P, [_sub("s1", number="1", parties=[BALL_NYA], took_part=True,
                                     group=1, revisions=[_rv(0, mark=clock(), group=1)])],
                            now=clock())
    moved("upsert")
    view = _sub_view(store)
    moved("create view")
    store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 0), "accepted", None, "base|rev:0",
                             _sub_eval(), SUB_BY, kind="submittal")
    moved("decide")
    store.update_view(P, SUB_VIEW, {"name": "Submittals INC 3 (MEP)"}, view["version"], SUB_BY)
    moved("edit view")
    store.set_submittal_lookups(P, {"responses": {"a": "Approved"}}, now=clock())
    moved("lookups")
    store.put_settings_doc(P, "scope:submittal", SUB_FLT, 0, SUB_BY)
    moved("scope")
    store.put_settings_doc(P, "tag_sets:submittal", {"sets": []}, 0, SUB_BY)
    moved("tag sets")
    store.put_settings_doc(P, "nya_parties:submittal", [["company", "c1"]], 0, SUB_BY)
    moved("nya parties")
    store.set_config(P, "anything:submittal", {"x": 1})
    moved("config")
    store.create_highlight_rule(P, "submittal", name="Late", color="red",
                                condition={"v": 1, "kind": "submittal", "root": {"all": []}},
                                by=SUB_BY)
    moved("highlight rule")


def test_internal_stamp_per_kind(store, clock, monkeypatch):
    from backend import internal_columns as ic

    monkeypatch.setattr(ic, "ROUTE_ITEM_KINDS", ("rfi", "submittal"))
    _ic_setup(store)
    rfi_col = _ic_col(store, "Hot")
    gens = (store.view_generation(P), store.view_generation(P, "submittal"))
    rfi_stamp, sub_stamp = store.internal_stamp(P), store.internal_stamp(P, "submittal")
    col, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "Sub notes", "type": "text", "scope": "project", "itemKind": "submittal"}),
        by=IC_BY, by_name=IC_NAME)
    assert store.internal_stamp(P) == rfi_stamp
    assert store.internal_stamp(P, "submittal") != sub_stamp
    sub_stamp = store.internal_stamp(P, "submittal")
    store.set_internal_value(P, column_id=col["id"], rfi_id="s1", value="x",
                             expected_version=None, by=IC_BY, by_name=IC_NAME,
                             audit={"column": col["id"]})
    assert store.internal_stamp(P) == rfi_stamp
    assert store.internal_stamp(P, "submittal") != sub_stamp
    sub_stamp = store.internal_stamp(P, "submittal")
    assert (store.view_generation(P), store.view_generation(P, "submittal")) == gens
    _ic_set(store, rfi_col, "r1", "A")
    assert store.internal_stamp(P) != rfi_stamp
    assert store.internal_stamp(P, "submittal") == sub_stamp


def test_decide_submittal_view_accept(store, clock):
    _sub_store(store)
    _sub_full(store, "s1", clock, revision=2)
    _sub_view(store)
    key = row_key("s1", 2)
    d = store.decide_view_atomic(P, SUB_VIEW, key, "accepted", None, "base|rev:2",
                                 _sub_eval(), SUB_BY, kind="submittal")
    assert (d.decision, d.version, d.view_id, d.rfi_id) == ("accepted", 1, SUB_VIEW, key)
    assert d.signature.endswith("|rev:2")
    assert store.get_view_decisions(P, SUB_VIEW) == {key: d}
    seen = []

    def spy(row):
        seen.append(row)
        return _sub_eval()(row)

    with pytest.raises(Conflict):  # no RFI row with that id
        store.decide_view_atomic(P, SUB_VIEW, key, "rejected", 1, "base|rev:2", spy, SUB_BY,
                                 kind="rfi")
    assert seen == [None]
    with pytest.raises(ValueError):
        store.decide_view_atomic(P, SUB_VIEW, key, "rejected", 1, "base|rev:2", spy, SUB_BY,
                                 kind="bogus")
    row = store.get_submittal_row(P, "s1")
    assert row.revisions == [{"number": 2, "steps": []}] and row.parties == [BALL_NYA]
    # the audit row names the kind (Task 10: "Accepted Submittal <number>")
    [audit] = [e for e in store.list_audit(P, limit=50) if e["action"] == "decision_set"]
    assert audit["detail"] == {"view": SUB_VIEW, "rfi": key, "from": None, "to": "accepted",
                               "itemKind": "submittal"}


def test_decide_submittal_stale_revision_conflict(store, clock):
    """Rewritten for per-revision rows: a decision read on rev 1 sent to the rev 2 row (its
    own revision suffix) conflicts; the rev 1 row keeps its own signature."""
    _sub_store(store)
    _sub_full(store, "s1", clock, revision=1)
    _sub_view(store)
    expected = "base|rev:1"  # the signature the client read
    store.upsert_submittals(P, [_sub("s1", number="s1", revision=2, parties=[BALL_NYA],
                                     took_part=True, group=1,
                                     revisions=[_rv(1, cur=False, mark=clock(), group=3),
                                                _rv(2, mark=clock(), group=1)])], now=clock())
    with pytest.raises(Conflict):
        store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 2), "accepted", None, expected,
                                 _sub_eval(), SUB_BY, kind="submittal")
    assert store.get_view_decisions(P, SUB_VIEW) == {}
    d = store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 1), "accepted", None, expected,
                                 _sub_eval(), SUB_BY, kind="submittal")
    assert d.rfi_id == row_key("s1", 1)


def test_detail_unread_counts_unmarked(store, clock):
    _sub_store(store)
    store.upsert_submittals(P, [_sub("a"), _sub("b"), _sub("c"),
                                _sub("v", state="void", group=None)], now=clock())
    h = store.item_health(P, "submittal")
    assert h == {"detail_unread": 3, "detail_failing": 0, "files_failing": 0, "gone": 0,
                 "inaccessible": 0, "revision_rows_missing": 3}  # written without revision rows
    store.set_submittal_detail(P, "a", revisions=[], parties=[], received_at=None,
                               responded_at=None, took_part=False, view_group=2,
                               sig=store.submittal_current_sigs(P)["a"], now=clock())
    assert store.item_health(P, "submittal")["detail_unread"] == 2
    store.set_submittal_detail(P, "b", revisions=[], parties=[], received_at=None,
                               responded_at=None, took_part=False, view_group=2,
                               sig="outdated", now=clock())
    assert store.item_health(P, "submittal")["detail_unread"] == 2  # read, but not current


def test_submittal_health_failing_gone_inaccessible(store, clock):
    _sub_store(store)
    for sid in ("m1", "m2", "m3", "m4"):
        _sub_full(store, sid, clock)
    store.upsert_submittals(P, [_sub("u1")], now=clock())
    store.set_submittal_detail_error(P, "m1", "failed: 500", inaccessible=False, now=clock())
    store.set_submittal_detail_error(P, "u1", "failed: 500", inaccessible=False, now=clock())
    store.set_submittal_files(P, "m2", [], "x", error="failed", now=clock())
    store.mark_submittals_deleted(P, {"m3"}, now=clock())
    store.set_submittal_detail_error(P, "m4", "forbidden", inaccessible=True, now=clock())
    h = store.item_health(P, "submittal")
    assert (h["detail_failing"], h["files_failing"], h["gone"], h["inaccessible"]) == (
        1, 1, 1, 1)


def test_rfi_writes_keep_submittal_rows_part(store, clock, rfi_factory):
    from backend.store import split_generation

    _sub_store(store)
    store.upsert_submittals(P, [_sub("s1")], now=clock())
    rows0 = split_generation(store.view_generation(P, "submittal"))[0]
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r])
    store.upsert_search_rows(P, [rfi_factory(status="open")])
    store.mark_deleted(P, {r["id"]})
    assert split_generation(store.view_generation(P, "submittal"))[0] == rows0


def test_shared_people_moves_both(store, clock):
    _sub_store(store)
    g = (store.view_generation(P), store.view_generation(P, "submittal"))
    assert store.merge_people(P, {"u9": "Pat Doe"}, "export") >= 1
    assert store.view_generation(P) != g[0]
    assert store.view_generation(P, "submittal") != g[1]


def test_rfi_config_writes_keep_submittal_context(store, clock):
    from backend.store import split_generation

    _sub_store(store)
    ctx = split_generation(store.view_generation(P, "submittal"))[1]
    rfi = store.view_generation(P)
    store.set_config(P, "rfi_types", {"t1": "Design"})
    store.set_config(P, "catalog:history_names", {"f": "Name"})
    store.set_config(P, "increments", {"x": 1})
    assert store.view_generation(P) != rfi
    assert split_generation(store.view_generation(P, "submittal"))[1] == ctx
    store.create_view(P, "rfi", _shared("INC 3", id="inc-3"), SUB_BY)
    assert split_generation(store.view_generation(P, "submittal"))[1] == ctx


def test_orphan_decision_stays_rfi(store, clock):
    from backend.store import split_generation

    _sub_store(store)
    _sub_full(store, "s1", clock)
    _sub_view(store)
    rows = (split_generation(store.view_generation(P))[0],
            split_generation(store.view_generation(P, "submittal"))[0])
    # a decision of a view that does not exist (deleted): RFI rows part, as today
    store.decide_view_atomic(P, "gone-view", "r1", "accepted", None, "sig", ok(), SUB_BY)
    assert split_generation(store.view_generation(P))[0] != rows[0]
    assert split_generation(store.view_generation(P, "submittal"))[0] == rows[1]


def test_submittal_group_counts_exclude_ignored_and_unmarked(store, clock):
    _sub_store(store)
    _sub_full(store, "w1", clock, group=1)
    _sub_full(store, "w2", clock, group=1)
    _sub_full(store, "o1", clock, group=2)
    _sub_full(store, "c1", clock, group=3, state="closed")
    _sub_full(store, "x1", clock, group=2)
    _sub_full(store, "d1", clock, group=1)
    _sub_full(store, "out", clock, group=1)
    store.upsert_submittals(P, [_sub("um", group=1)], now=clock())  # never marked
    store.upsert_submittals(P, [_sub("v1", state="void", group=None, parties=[BALL_NYA],
                                     took_part=True)], now=clock())
    store.set_submittal_detail_error(P, "x1", "forbidden", inaccessible=True, now=clock())
    store.mark_submittals_deleted(P, {"d1"}, now=clock())
    keep = store.submittal_live_ids(P) - {"out"}
    store.set_submittal_scope(P, keep, scope_hash="h")
    assert store.item_group_counts(P, "submittal") == {1: 2, 2: 1, 3: 1}
    for g in (1, 2, 3):
        rows = store.item_view_rows(P, "submittal", g)
        assert len(rows) == store.item_group_counts(P, "submittal")[g]
    assert [r.item.id for r in store.item_view_rows(P, "submittal", None)] == [
        "c1", "o1", "w1", "w2"]
    assert store.item_scope_ids(P, "submittal") == keep


def test_item_rows_versioned_submittal_one_read(store, clock, monkeypatch):
    from backend.store import SubmittalRow

    _sub_store(store)
    ids = [f"s{i:02d}" for i in range(50)]
    store.upsert_submittals(P, [_sub(i, number=i, parties=[BALL_NYA], took_part=True,
                                     group=1, raw={"id": i, "big": "x" * 50},
                                     revisions=[_rv(0, mark=clock(), group=1)])
                                for i in ids], now=clock())
    for i in ids:
        store.set_submittal_detail(P, i, revisions=[{"number": 0, "steps": [1]}],
                                   parties=[BALL_NYA], received_at=clock(),
                                   responded_at=clock(), took_part=True, view_group=1,
                                   sig="s", now=clock(),
                                   revision_rows=(_rv(0, mark=clock(), group=1, rec=clock(),
                                                      resp=clock()),))
        store.set_submittal_files(P, i, [{"name": f"{i}.pdf"}, {"name": "b.pdf"}], "f",
                                  now=clock())
    pg = hasattr(store, "_pool")
    executed = []
    if pg:
        import psycopg

        real = psycopg.Connection.execute

        def counting(self, query, *a, **kw):
            executed.append(str(query))
            return real(self, query, *a, **kw)

        monkeypatch.setattr(psycopg.Connection, "execute", counting)
    keys = [row_key(i, 0) for i in ids]
    got = store.item_rows_versioned(P, "submittal", keys)
    if pg:
        monkeypatch.undo()
        # one item read and one flat revision-row read, never one per item
        assert len([q for q in executed if "submittal" in q]) == 2
    assert sorted(got) == keys
    assert store.item_rows_versioned(P, "submittal", ids) == {}  # bare ids match nothing
    versions = store.item_versions(P, "submittal")
    for i, k in zip(ids, keys):
        version, row, in_scope = got[k]
        assert isinstance(row, SubmittalRow) and in_scope is True
        assert row.row_key == k and row.revision_no == 0 and row.is_current
        assert row.item.id == i and row.parties == [BALL_NYA]
        assert row.revisions == [{"number": 0, "steps": [1]}]
        assert row.received_at == clock() == row.responded_at
        assert row.files_count == 2 and row.file_names == (f"{i}.pdf", "b.pdf")
        assert "raw" not in row.item.data.get("source", {})
        assert version == versions[k]
    assert store.item_rows_versioned(P, "submittal", []) == {}
    assert sorted(store.item_rows_versioned(P, "submittal", None)) == keys


def test_get_submittal_row_matches_bulk(store, clock):
    _sub_store(store)
    for sid in ("a", "b", "c"):
        _sub_full(store, sid, clock, files=[{"name": f"{sid}.pdf"}])
    store.set_submittal_detail(P, "b", revisions=[{"number": 1}], parties=[BALL_NYA],
                               received_at=clock(), responded_at=clock(), took_part=True,
                               view_group=1, sig="x", now=clock())
    for sid in ("a", "b", "c"):
        key = row_key(sid, 1)
        one = store.get_submittal_row(P, key)
        assert one == store.item_rows_versioned(P, "submittal", [key])[key][1]
        assert store.get_submittal_row(P, sid) == one  # a bare id: the current row
        assert "raw" not in one.item.data.get("source", {})
    assert store.get_submittal_row(P, "missing") is None
    assert store.get_submittal_row(P, row_key("a", 7)) is None
    assert store.get_submittal_row("other-project", "a") is None
    with pytest.raises(ValueError):
        store.get_submittal_row(P, "a~x")
    store.upsert_submittals(P, [_sub("norev")], now=clock())  # no revision row: item-level
    bare = store.get_submittal_row(P, "norev")
    assert bare.item.id == "norev" and bare.row_key == "" and bare.revision_no is None
    # the detail route still reads the raw payload
    assert "raw" in store.get_submittal(P, "a").data["source"]


def test_submittal_version_moves_on_derived_change(store, clock):
    from backend.store import SubmittalDerivation

    _sub_store(store)
    _sub_full(store, "s1", clock, group=1)
    _sub_full(store, "s2", clock, group=1)
    k1, k2 = row_key("s1", 1), row_key("s2", 1)
    v0 = store.item_versions(P, "submittal")
    store.apply_submittal_derivations(P, [SubmittalDerivation(
        "s1", took_part=True, seen_by=[], view_group=2, in_scope=True,
        received_at=clock(), responded_at=None)], now=clock())
    v1 = store.item_versions(P, "submittal")
    assert v1[k1] != v0[k1] and v1[k2] == v0[k2]
    clock.advance(days=1)
    store.set_submittal_detail_error(P, "s1", "failed", inaccessible=False, now=clock())
    assert store.item_versions(P, "submittal")[k1] == v1[k1]  # a crawl stamp: no change
    store.mark_submittals_deleted(P, {"s2"}, now=clock())
    assert set(store.item_versions(P, "submittal")) == {k1}


def test_hide_submittal_builtin_field(store):
    """Submittals plan, Task 8 (the one store change): a submittal built-in can be hidden,
    never renamed; its options are not editable; the RFI catalog is untouched."""
    _cat_project(store)
    rfi_before = store.get_catalog(CP, "rfi")
    v = store.update_catalog_field(CP, "submittal", "specTitle", hidden=True,
                                   expected_version=0, by="pm")
    assert v == 1
    sub = store.get_catalog(CP, "submittal")
    (row,) = [f for f in sub["fields"] if f["field_key"] == "specTitle"]
    assert row["hidden"] is True and row["origin"] == "builtin"
    assert store.get_catalog(CP, "rfi") == rfi_before
    with pytest.raises(ValueError):
        store.update_catalog_field(CP, "submittal", "title", name="Name", expected_version=v,
                                   by="pm")
    with pytest.raises(KeyError):  # a key no kind knows
        store.update_catalog_field(CP, "submittal", "no-such-key", hidden=True,
                                   expected_version=v, by="pm")
    with pytest.raises(KeyError):  # built-in options come from the lookups
        store.update_catalog_option(CP, "submittal", "state", "open", name="X",
                                    expected_version=v, by="pm")
    # an RFI-only built-in is not a submittal built-in (and the reverse)
    with pytest.raises(KeyError):
        store.update_catalog_field(CP, "submittal", "question", hidden=True,
                                   expected_version=v, by="pm")
    assert store.get_catalog(CP, "rfi") == rfi_before
    assert store.get_catalog(CP, "submittal")["version"] == v



# ====================================================================== cell locks + live (24)

LK_A, LK_B = "oid-a|ann@nya.com", "oid-b|bo@nya.com"
S_A, S_A2, S_B = "sessionA-0000000001", "sessionA-0000000002", "sessionB-0000000001"


def _lk_setup(store):
    _ic_setup(store)
    return _ic_col(store, "Hot")


def _lk(store, item="r1", col="hot", *, key=LK_A, name="Ann", session=S_A, lease=None,
        ttl=20, max_hold=900, max_per=4, view="inc-3"):
    from backend import cell_locks as cl

    return store.acquire_cell_lock(P, column_id=col, item_id=item,
                                   lease_id=lease or cl.new_lease(), holder_key=key,
                                   holder_name=name, session_id=session, view_id=view,
                                   ttl_s=ttl, max_hold_s=max_hold, max_per_user=max_per)


def _lk_take(store, item="r1", col="hot", *, key=LK_B, name="Bo", session=S_B, max_per=4):
    from backend import cell_locks as cl

    return store.take_over_cell_lock(
        P, column_id=col, item_id=item, by_key=key, by_name=name, session_id=session,
        view_id="inc-3", lease_id=cl.new_lease(), ttl_s=20, max_per_user=max_per,
        audit={"column": col, "columnName": "Hot", "view": "inc-3", "viewName": "INC 3",
               "rfi": item, "rfiNumber": "001"})


def _lk_save(store, col, item, value, expected=None, *, key=LK_A, name="Ann", lease=None,
             session=None, ignore=False):
    return store.set_internal_value(
        P, column_id=col["id"], rfi_id=item, value=value, expected_version=expected, by=key,
        by_name=name, audit={"column": col["id"], "rfi": item}, lease_id=lease,
        session_id=session, ignore_locks=ignore)


def _lock_rows(store) -> list[tuple]:
    """Every stored lock row (expired ones too): (column, item, holder name)."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            return sorted(conn.execute("SELECT column_id, item_id, holder_name FROM cell_locks"
                                       " WHERE project_id = %s", (P,)).fetchall())
    return sorted((r["column_id"], r["item_id"], r["holder_name"])
                  for (p, _, _), r in store._cell_locks.items() if p == P)


class _Live:
    """The live events a store sends at commit, decoded (`cell_locks.decode`): a LISTEN
    connection on Postgres, `add_live_listener` in memory."""

    def __init__(self, store):
        self._got: list[str] = []
        self._conn = None
        if hasattr(store, "_pool"):
            import psycopg

            pool = store._pool
            kw = pool.kwargs() if callable(pool.kwargs) else dict(pool.kwargs)
            self._conn = psycopg.connect(pool.conninfo, autocommit=True, **kw)
            self._conn.execute("LISTEN cadocmgr_live")
        else:
            store.add_live_listener(self._got.append)

    def take(self) -> list[dict]:
        from backend import cell_locks as cl

        if self._conn is not None:
            self._got.extend(n.payload for n in self._conn.notifies(timeout=0.3))
        out, self._got[:] = [cl.decode(t) for t in self._got], []
        return [e for e in out if e is not None and e["p"] == P]

    def close(self):
        if self._conn is not None:
            self._conn.close()


@pytest.fixture
def live(store):
    got = _Live(store)
    yield got
    got.close()


def _kinds(events) -> list[tuple]:
    return [(e["k"], e.get("i") or e.get("w") or e.get("o"), e.get("r")) for e in events]


def test_cell_lock_acquire_free(store, clock, live):
    from backend import cell_locks as cl

    _lk_setup(store)
    live.take()
    lease = cl.new_lease()
    row = _lk(store, lease=lease)
    assert (row["column_id"], row["item_id"], row["lease_id"]) == ("hot", "r1", lease)
    assert (row["holder_key"], row["holder_name"], row["session_id"]) == (LK_A, "Ann", S_A)
    assert row["view_id"] == "inc-3"
    assert 0 < row["ttl_ms"] <= 20_000 and 0 < row["max_hold_ms"] <= 900_000
    locks = store.list_cell_locks(P, ["hot"])
    assert [(r["item_id"], r["lease_id"]) for r in locks] == [("r1", lease)]
    assert 0 < locks[0]["ttl_ms"] <= 20_000
    assert store.list_cell_locks(P, ["other"]) == []
    events = live.take()
    assert [e["k"] for e in events] == ["lock"]
    assert events[0] == {"k": "lock", "p": P, "c": "hot", "i": "r1", "l": cl.lock_id(lease),
                         "s": S_A, "h": cl.holder_hash(LK_A), "t": events[0]["t"], "n": "Ann"}


def test_cell_lock_refused_while_live(store, clock):
    from backend.errors import CellLocked

    _lk_setup(store)
    mine = _lk(store)
    with pytest.raises(CellLocked) as e:
        _lk(store, key=LK_B, name="Bo", session=S_B)
    assert e.value.current["holder_name"] == "Ann" and e.value.current["ttl_ms"] > 0
    assert e.value.current["lease_id"] == mine["lease_id"]
    assert [r["lease_id"] for r in store.list_cell_locks(P, ["hot"])] == [mine["lease_id"]]
    # the same person in another tab is refused too (one holder per cell)
    with pytest.raises(CellLocked):
        _lk(store, session=S_A2)


def test_cell_lock_same_session_reacquire_keeps_lease(store, clock):
    _lk_setup(store)
    first = _lk(store)
    again = _lk(store)  # a new lease offered: the held one stays
    assert again["lease_id"] == first["lease_id"]
    assert again["acquired_at"] == first["acquired_at"]
    assert again["ttl_ms"] > 0


def test_cell_lock_expired_is_taken(store, clock):
    _lk_setup(store)
    _lk(store, ttl=0)  # expires at once
    assert store.list_cell_locks(P, ["hot"]) == []
    taken = _lk(store, key=LK_B, name="Bo", session=S_B)
    assert taken["holder_key"] == LK_B
    assert [r["holder_name"] for r in store.list_cell_locks(P, ["hot"])] == ["Bo"]


def test_cell_lock_one_per_session(store, clock, live):
    _lk_setup(store)
    first = _lk(store, "r1")
    live.take()
    _lk(store, "r2")
    assert [r["item_id"] for r in store.list_cell_locks(P, ["hot"])] == ["r2"]
    events = live.take()
    assert _kinds(events) == [("unlock", "r1", "released"), ("lock", "r2", None)]
    from backend import cell_locks as cl

    assert events[0]["l"] == cl.lock_id(first["lease_id"])
    # another holder's lock in the same session id is not released
    _lk(store, "r3", key=LK_B, name="Bo")
    assert sorted(r["item_id"] for r in store.list_cell_locks(P, ["hot"])) == ["r2", "r3"]


def test_cell_lock_renew_extends(store, clock, live):
    _lk_setup(store)
    row = _lk(store)
    live.take()
    ttl = store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                                holder_key=LK_A, ttl_s=20, max_hold_s=900)
    assert isinstance(ttl, int) and 0 < ttl <= 20_000
    assert _kinds(live.take()) == [("lock", "r1", None)]
    assert store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id="nope",
                                 holder_key=LK_A, ttl_s=20, max_hold_s=900) is None
    assert live.take() == []


def test_cell_lock_renew_refused_after_max_hold(store, clock):
    _lk_setup(store)
    row = _lk(store)
    assert store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                                 holder_key=LK_A, ttl_s=20, max_hold_s=0) is None
    assert store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                                 holder_key=LK_A, ttl_s=20, max_hold_s=900) is not None


def test_same_session_reacquire_after_max_hold_gets_new_lease(store, clock):
    # reopened after a 410 max_hold, before the old release landed: a fresh lease, never a
    # 423 naming the caller
    _lk_setup(store)
    row = _lk(store)
    again = _lk(store, max_hold=0)
    assert again["holder_key"] == LK_A and again["lease_id"] != row["lease_id"]
    assert store.release_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                                   holder_key=LK_A) is False  # the late old release: no-op
    assert [r["lease_id"] for r in store.list_cell_locks(P, ["hot"])] == [again["lease_id"]]


def test_same_session_reacquire_past_max_hold_other_session_refused(store, clock):
    from backend.errors import CellLocked

    _lk_setup(store)
    row = _lk(store)
    with pytest.raises(CellLocked) as e:
        _lk(store, session=S_A2, max_hold=0)
    assert e.value.current["lease_id"] == row["lease_id"]


def test_cell_lock_renew_lost_after_takeover(store, clock):
    _lk_setup(store)
    row = _lk(store)
    _lk_take(store)
    assert store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                                 holder_key=LK_A, ttl_s=20, max_hold_s=900) is None


def test_cell_lock_release_idempotent(store, clock, live):
    _lk_setup(store)
    row = _lk(store)
    live.take()
    kw = {"column_id": "hot", "item_id": "r1", "lease_id": row["lease_id"], "holder_key": LK_A}
    assert store.release_cell_lock(P, **kw) is True
    assert store.release_cell_lock(P, **kw) is False
    assert store.release_cell_lock(P, **{**kw, "lease_id": "unknown"}) is False
    assert _kinds(live.take()) == [("unlock", "r1", "released")]
    assert store.list_cell_locks(P, ["hot"]) == []


def test_cell_lock_take_over_audited(store, clock, live):
    from backend import cell_locks as cl

    _lk_setup(store)
    old = _lk(store)
    live.take()
    prev, new = _lk_take(store)
    assert prev["holder_name"] == "Ann" and prev["lease_id"] == old["lease_id"]
    assert new["holder_key"] == LK_B and new["session_id"] == S_B and new["ttl_ms"] > 0
    assert [r["holder_name"] for r in store.list_cell_locks(P, ["hot"])] == ["Bo"]
    events = live.take()
    assert _kinds(events) == [("unlock", "r1", "taken_over"), ("lock", "r1", None)]
    assert events[0]["b"] == "Bo" and "y" not in events[0]
    assert events[0]["l"] == cl.lock_id(old["lease_id"])
    assert events[0]["h"] == cl.holder_hash(LK_A)
    audit = _ic_audits(store, "cell_lock_taken_over")
    assert len(audit) == 1 and audit[0]["by"] == LK_B
    assert audit[0]["detail"] == {"column": "hot", "columnName": "Hot", "view": "inc-3",
                                  "viewName": "INC 3", "rfi": "r1", "rfiNumber": "001",
                                  "from": "Ann", "to": "Bo"}
    assert _lk_take(store, "r9") == (None, None)  # nothing to take over


def test_cell_lock_take_over_releases_takers_other_lock(store, clock, live):
    _lk_setup(store)
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B)
    _lk(store, "r1")
    live.take()
    _lk_take(store, "r1")
    assert [(r["item_id"], r["holder_name"]) for r in store.list_cell_locks(P, ["hot"])] == [
        ("r1", "Bo")]
    assert _kinds(live.take()) == [("unlock", "r2", "released"),
                                   ("unlock", "r1", "taken_over"), ("lock", "r1", None)]


def test_take_over_too_many_locks(store, clock):
    from backend.errors import TooManyLocks

    _lk_setup(store)
    _lk(store, "r1")
    _lk(store, "r2", key=LK_B, name="Bo", session="sessionB-0000000009")
    with pytest.raises(TooManyLocks):
        _lk_take(store, "r1", max_per=1)
    assert [r["holder_name"] for r in store.list_cell_locks(P, ["hot"]) if
            r["item_id"] == "r1"] == ["Ann"]


def test_take_over_judges_the_holder_on_the_locked_row(store, clock):
    # the route saw the caller's own lock ("Edit here"); a teammate took the cell meanwhile:
    # without the right to take others' locks the store refuses on the row it locks
    from backend.errors import Forbidden

    _lk_setup(store)
    _lk(store, key=LK_B, name="Bo", session=S_B)
    with pytest.raises(Forbidden):
        store.take_over_cell_lock(
            P, column_id="hot", item_id="r1", by_key=LK_A, by_name="Ann", session_id=S_A2,
            view_id="inc-3", lease_id="lease-x", ttl_s=20, max_per_user=4, audit={},
            may_take_others=False)
    assert [r["holder_name"] for r in store.list_cell_locks(P, ["hot"])] == ["Bo"]
    assert _ic_audits(store, "cell_lock_taken_over") == []
    _lk(store, "r2")  # one's own lock: no right needed
    prev, new = store.take_over_cell_lock(
        P, column_id="hot", item_id="r2", by_key=LK_A, by_name="Ann", session_id=S_A2,
        view_id="inc-3", lease_id="lease-y", ttl_s=20, max_per_user=4, audit={},
        may_take_others=False)
    assert prev["session_id"] == S_A and new["session_id"] == S_A2


def test_edit_here_not_audited(store, clock, live):
    _lk_setup(store)
    _lk(store)
    live.take()
    prev, new = _lk_take(store, key=LK_A, name="Ann", session=S_A2)
    assert prev["session_id"] == S_A and new["session_id"] == S_A2
    assert _ic_audits(store, "cell_lock_taken_over") == []
    events = live.take()
    assert events[0]["r"] == "taken_over" and events[0]["y"] == 1


def test_release_session_locks_spares_renewed(store, clock, live):
    _lk_setup(store)
    _lk(store, "r1")
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B)
    live.take()
    assert store.release_session_locks(S_A, holder_key=LK_A, grace_s=3600) == []
    assert len(store.list_cell_locks(P, ["hot"])) == 2
    clock.advance(seconds=2)
    time.sleep(0.01)
    gone = store.release_session_locks(S_A, holder_key=LK_A, grace_s=0)
    assert [(r["item_id"], r["holder_name"]) for r in gone] == [("r1", "Ann")]
    assert [r["item_id"] for r in store.list_cell_locks(P, ["hot"])] == ["r2"]
    assert _kinds(live.take()) == [("unlock", "r1", "session_closed")]
    assert store.release_session_locks(S_B, holder_key=LK_A, grace_s=0) == []  # not Ann's


def test_renew_release_save_refused_with_lease_of_other_user(store, clock):
    from backend.errors import CellLocked

    col = _lk_setup(store)
    row = _lk(store)
    lease = row["lease_id"]
    assert store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=lease,
                                 holder_key=LK_B, ttl_s=20, max_hold_s=900) is None
    assert store.release_cell_lock(P, column_id="hot", item_id="r1", lease_id=lease,
                                   holder_key=LK_B) is False
    with pytest.raises(CellLocked):
        _lk_save(store, col, "r1", "x", key=LK_B, name="Bo", lease=lease, session=S_A)
    assert store.get_internal_cell(P, ["hot"], "r1") == {}
    assert len(store.list_cell_locks(P, ["hot"])) == 1


def test_acquire_too_many_locks(store, clock):
    from backend.errors import TooManyLocks

    _lk_setup(store)
    for n in range(1, 5):
        _lk(store, f"r{n}", session=f"sessionA-000000000{n}")
    with pytest.raises(TooManyLocks):
        _lk(store, "r5", session="sessionA-0000000005")
    _lk(store, "r4", session="sessionA-0000000004")  # re-acquiring a held one still works
    assert len(store.list_cell_locks(P, ["hot"])) == 4


def test_lock_cap_counts_every_project_of_the_holder(store, clock):
    from backend import cell_locks as cl
    from backend.errors import TooManyLocks

    _lk_setup(store)
    for n in range(1, 4):
        store.acquire_cell_lock("p-other", column_id="c", item_id=f"o{n}",
                                lease_id=cl.new_lease(), holder_key=LK_A, holder_name="Ann",
                                session_id=f"sessionO-000000000{n}", view_id=None, ttl_s=20,
                                max_hold_s=900, max_per_user=4)
    _lk(store, "r1", session="sessionA-0000000001")
    with pytest.raises(TooManyLocks):
        _lk(store, "r2", session="sessionA-0000000002")
    _lk(store, "r3", key=LK_B, name="Bo", session=S_B)
    with pytest.raises(TooManyLocks):
        _lk_take(store, "r3", key=LK_A, name="Ann", session="sessionA-0000000003")


def test_expired_locks_purged_on_acquire(store, clock):
    _lk_setup(store)
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B, ttl=-60)  # expired, but recently
    _lk(store, "r1", ttl=-700)  # expired 11+ minutes ago
    assert _lock_rows(store) == [("hot", "r1", "Ann"), ("hot", "r2", "Bo")]
    _lk(store, "r3", session=S_A2)
    assert _lock_rows(store) == [("hot", "r2", "Bo"), ("hot", "r3", "Ann")]


def test_acquire_race_released_between_retries_once(memory_store, clock, monkeypatch):
    from backend.errors import CellLocked

    store = memory_store
    _lk_setup(store)
    _lk(store, key=LK_B, name="Bo", session=S_B)
    real = store._live_lock_row
    calls = []

    def released_meanwhile(key):  # the holder released between the upsert and the read
        calls.append(key)
        store._cell_locks.pop(key, None)
        return None

    monkeypatch.setattr(store, "_live_lock_row", released_meanwhile)
    assert _lk(store)["holder_key"] == LK_A  # the retry took it
    assert len(calls) == 1
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B)
    monkeypatch.setattr(store, "_live_lock_row", lambda key: None)  # never readable
    with pytest.raises(CellLocked) as e:
        _lk(store, "r2")
    assert e.value.current is None
    monkeypatch.setattr(store, "_live_lock_row", real)


# --------------------------------------------------------------- value writes and locks

def test_set_value_refused_by_other_lock(store, clock, live):
    from backend.errors import CellLocked

    col = _lk_setup(store)
    _lk(store)
    stamp, n = store.internal_stamp(P), len(_ic_audits(store, "internal_value_set"))
    live.take()
    with pytest.raises(CellLocked) as e:
        _lk_save(store, col, "r1", "x", key=LK_B, name="Bo", session=S_B)
    assert e.value.current["holder_name"] == "Ann"
    assert store.get_internal_cell(P, ["hot"], "r1") == {}
    assert store.internal_stamp(P) == stamp
    assert len(_ic_audits(store, "internal_value_set")) == n
    assert live.take() == []


def test_set_value_with_lease_releases(store, clock, live):
    col = _lk_setup(store)
    row = _lk(store)
    live.take()
    out = _lk_save(store, col, "r1", "x", lease=row["lease_id"], session=S_A2)
    assert out["version"] == 1
    assert store.list_cell_locks(P, ["hot"]) == []
    events = live.take()
    assert _kinds(events) == [("cell", "r1", None), ("unlock", "r1", "saved")]


def test_live_notify_order_cell_then_unlock(store, clock, live):
    col = _lk_setup(store)
    _ic_set(store, col, "r1", "a")
    row = _lk(store)
    live.take()
    _lk_save(store, col, "r1", "b", 1, lease=row["lease_id"])
    events = live.take()
    assert [e["k"] for e in events] == ["cell", "unlock"]
    assert events[0]["v"] == events[1]["v"] == 2


def test_unlock_saved_carries_version(store, clock, live):
    col = _lk_setup(store)
    row = _lk(store)
    _lk_save(store, col, "r1", "x", lease=row["lease_id"])
    row = _lk(store)
    live.take()
    # the no-op path (the value is already stored) releases too, with the current version
    out = _lk_save(store, col, "r1", "x", None, lease=row["lease_id"])
    assert out["version"] == 1
    events = live.take()
    assert _kinds(events) == [("unlock", "r1", "saved")] and events[0]["v"] == 1
    assert store.list_cell_locks(P, ["hot"]) == []


def test_set_value_without_lock_still_cas(store, clock):
    from backend.errors import InternalValueConflict

    col = _lk_setup(store)
    assert _lk_save(store, col, "r1", "a")["version"] == 1
    with pytest.raises(InternalValueConflict):
        _lk_save(store, col, "r1", "b", None, key=LK_B, name="Bo")
    # an expired lock of someone else does not block
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B, ttl=0)
    assert _lk_save(store, col, "r2", "a")["version"] == 1


def test_set_value_same_session_without_lease_ok(store, clock, live):
    col = _lk_setup(store)
    _lk(store)
    live.take()
    assert _lk_save(store, col, "r1", "x", session=S_A)["version"] == 1
    assert store.list_cell_locks(P, ["hot"]) == []
    assert _kinds(live.take()) == [("cell", "r1", None), ("unlock", "r1", "saved")]


def test_set_value_ignore_locks(store, clock, live):
    col = _lk_setup(store)
    _lk(store)
    live.take()
    assert _lk_save(store, col, "r1", "x", key=LK_B, name="Bo", ignore=True)["version"] == 1
    assert len(store.list_cell_locks(P, ["hot"])) == 1  # the holder keeps the lock
    assert _kinds(live.take()) == [("cell", "r1", None)]


def test_live_notify_not_on_failed_write(store, clock, live):
    from backend.errors import CellLocked, InternalValueConflict

    col = _lk_setup(store)
    _ic_set(store, col, "r1", "a")
    live.take()
    with pytest.raises(InternalValueConflict):
        _ic_set(store, col, "r1", "b", expected=None)
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B)
    live.take()
    with pytest.raises(CellLocked):
        _lk_save(store, col, "r2", "x")
    _ic_archive(store, "hot", True, 1)
    live.take()
    with pytest.raises(ValueError, match="archived"):
        _ic_set(store, col, "r3", "x")
    assert live.take() == []


# --------------------------------------------------------------- column and view notifies

def test_live_notify_columns_on_every_column_write(store, clock, live):
    _ic_setup(store)
    live.take()
    col = _ic_col(store, "Hot")
    assert _kinds(live.take()) == [("columns", "inc-3", None)]
    _ic_col(store, "Engr", scope="project")
    assert [(e["k"], e["o"], e.get("w")) for e in live.take()] == [
        ("columns", "project", None)]
    store.update_internal_column(P, col["id"], expected_version=1, by=IC_BY, name="Hotter")
    assert [(e["k"], e["o"], e.get("w")) for e in live.take()] == [
        ("columns", "view", "inc-3")]
    _ic_archive(store, col["id"], True, 2)
    _ic_archive(store, col["id"], False, 3)
    assert [e["k"] for e in live.take()] == ["columns", "columns"]
    _ic_archive(store, col["id"], False, 4)  # already live: nothing written
    assert live.take() == []
    v2 = store.get_view_def(P, "inc-2")
    store.add_internal_columns(P, [{"name": "Added", "type": "text", "options": [],
                                    "origin": {"preset": "inc3-log"}}],
                               view_id="inc-2", expected_version=v2["version"],
                               draft_columns=None, by=IC_BY, by_name=IC_NAME)
    got = [(e["k"], e.get("o"), e.get("w")) for e in live.take()]
    assert ("columns", "view", "inc-2") in got and ("view", None, "inc-2") in got
    cols = [{"key": f"nya:{col['id']}", "enabled": True}, {"key": "title", "enabled": True}]
    new = store.create_view(P, "rfi", _shared("Copy", columns=cols), IC_BY,
                            strip_foreign=True, copy_internal=True)
    assert new["_copied_internal"] == ["Hotter"]
    got = [(e["k"], e.get("o"), e.get("w")) for e in live.take()]
    assert ("columns", "view", new["id"]) in got and ("view", None, new["id"]) in got


def test_live_notify_columns_carries_scope_and_view(store, clock, live):
    _ic_setup(store)
    live.take()
    _, updated = _ic_col(store, "Engr", scope="project",
                         add_to=("inc-2", store.get_view_def(P, "inc-2")["version"], None))
    events = live.take()
    assert {(e["k"], e.get("o"), e.get("w")) for e in events} == {
        ("columns", "project", None), ("view", None, "inc-2")}
    assert updated["id"] == "inc-2"


def test_live_notify_view_on_view_write(store, clock, live):
    from backend.errors import StaleView

    views = _ic_setup(store)
    live.take()
    store.create_view(P, "rfi", _shared("INC 4", id="inc-4"), IC_BY)
    assert _kinds(live.take()) == [("view", "inc-4", None)]
    store.create_views_atomic(P, "rfi", [_shared("INC 5", id="inc-5"),
                                         _shared("INC 6", id="inc-6")], IC_BY,
                              require_no_shared=False)
    assert _kinds(live.take()) == [("view", "inc-5", None), ("view", "inc-6", None)]
    v3 = store.update_view(P, "inc-3", {"name": "INC 3 b"}, views["inc-3"]["version"], IC_BY)
    assert _kinds(live.take()) == [("view", "inc-3", None)]
    with pytest.raises(StaleView):
        store.update_view(P, "inc-3", {"name": "x"}, views["inc-3"]["version"], IC_BY)
    assert live.take() == []
    v2 = store.get_view_def(P, "inc-2")
    out = store.update_views(P, [("inc-2", {"name": "Two"}, v2["version"]),
                                 ("inc-3", {"name": "Three"}, v3["version"])], IC_BY)
    assert _kinds(live.take()) == [("view", "inc-2", None), ("view", "inc-3", None)]
    priv = store.update_view(P, "inc-2", {"visibility": "private"}, out[0]["version"], IC_BY)
    assert _kinds(live.take()) == [("view", "inc-2", None)]
    shared = [v["id"] for v in store.list_views(P, "rfi", None) if v["visibility"] == "shared"]
    store.reorder_views(P, "rfi", list(reversed(shared)), IC_BY)
    assert live.take() == []  # an order changes no stream's access, view or columns
    store.delete_view(P, "inc-2", priv["version"], IC_BY)
    assert _kinds(live.take()) == [("view", "inc-2", None)]
    with pytest.raises(StaleView):
        store.delete_view(P, "inc-3", 1, IC_BY)
    assert live.take() == []


def test_notify_payload_has_no_upn_or_lease_store(store, clock, live):
    col = _lk_setup(store)
    live.take()
    row = _lk(store)
    _lk_take(store, key=LK_A, name="Ann", session=S_A2)
    row2 = _lk_take(store)[1]
    _lk_save(store, col, "r1", "x", key=LK_B, name="Bo", lease=row2["lease_id"])
    texts = [repr(e) for e in live.take()]
    assert len(texts) >= 6
    for secret in (LK_A, LK_B, "ann@nya.com", "bo@nya.com", "oid-a", row["lease_id"],
                   row2["lease_id"]):
        assert not any(secret in t for t in texts), secret


def test_lock_ops_do_not_move_generation_or_stamp(store, clock):
    _lk_setup(store)
    before = (store.view_generation(P), store.internal_stamp(P),
              store.internal_columns_stamp(P, "rfi"))
    row = _lk(store)
    store.renew_cell_lock(P, column_id="hot", item_id="r1", lease_id=row["lease_id"],
                          holder_key=LK_A, ttl_s=20, max_hold_s=900)
    _lk_take(store)
    _lk(store, "r2")
    store.release_session_locks(S_A, holder_key=LK_A, grace_s=0)
    _lk(store, "r3")
    store.release_cell_lock(P, column_id="hot", item_id="r3",
                            lease_id=store.list_cell_locks(P, ["hot"])[-1]["lease_id"],
                            holder_key=LK_A)
    store.list_cell_locks(P, ["hot"])
    assert (store.view_generation(P), store.internal_stamp(P),
            store.internal_columns_stamp(P, "rfi")) == before


# --------------------------------------------------------------- live reads

def test_internal_cells_bulk_preview(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    notes = _ic_col(store, "Notes", type_="notes")
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, notes, "r1", "x" * 30)
    _ic_set(store, notes, "r2", "short")
    _ic_set(store, hot, "r2", "B")
    _ic_set(store, hot, "r2", None, expected=1)  # a tombstone is a change too
    got = store.internal_cells(P, [("hot", "r1"), ("notes", "r1"), ("notes", "r2"),
                                   ("hot", "r2"), ("hot", "r9")], preview=10)
    assert set(got) == {("hot", "r1"), ("notes", "r1"), ("notes", "r2"), ("hot", "r2")}
    assert got[("notes", "r1")]["value"] == "x" * 10 and got[("notes", "r1")]["trunc"]
    assert got[("notes", "r2")]["value"] == "short" and not got[("notes", "r2")]["trunc"]
    assert got[("hot", "r2")]["value"] is None and got[("hot", "r2")]["version"] == 2
    cell = got[("hot", "r1")]
    assert (cell["columnId"], cell["itemId"], cell["value"], cell["version"]) == (
        "hot", "r1", "A", 1)
    assert cell["updatedByName"] == IC_NAME and cell["updatedAt"] is not None
    whole = store.internal_cells(P, [("notes", "r1")], preview=None)
    assert whole[("notes", "r1")]["value"] == "x" * 30
    assert store.internal_cells(P, [], preview=10) == {}


def test_internal_changes_since_lookback_and_limit(store, clock):
    _ic_setup(store)
    hot = _ic_col(store, "Hot")
    other = _ic_col(store, "Other")
    _ic_set(store, hot, "r1", "A")
    clock.advance(seconds=10)
    t1 = clock()
    _ic_set(store, hot, "r2", "B")
    clock.advance(seconds=10)
    _ic_set(store, hot, "r3", "C")
    _ic_set(store, other, "r1", "X")
    got = store.internal_changes_since(P, ["hot"], t1, 10, None)
    assert [(c["itemId"], c["value"]) for c in got] == [("r2", "B"), ("r3", "C")]
    assert [c["itemId"] for c in store.internal_changes_since(
        P, ["hot", "other"], t1 - timedelta(seconds=30), 10, None)] == ["r1", "r2", "r3",
                                                                        "r1"]
    assert store.internal_changes_since(P, ["hot"], t1, 1, None) is None
    assert len(store.internal_changes_since(P, ["hot"], t1, 2, None)) == 2
    assert store.internal_changes_since(P, ["hot"], clock() + timedelta(seconds=1), 5,
                                        None) == []


def test_internal_cells_and_changes_skip_ignored_items(store, clock, rfi_factory):
    _ic_setup(store)
    hot = _ic_col(store, "Hot", scope="project")
    void = rfi_factory(status="void", title="X void")
    live_rfi = rfi_factory(status="open", title="X open")
    private = rfi_factory(status="open", title="X private")
    store.upsert_search_rows(P, [void, live_rfi, private])
    store.set_history_inaccessible(P, {private["id"]})
    t0 = clock()
    for r in (void, live_rfi, private):
        _ic_set(store, hot, r["id"], "v")
    _ic_set(store, hot, "not-stored", "v")  # an item the store doesn't have: kept
    pairs = [("hot", r["id"]) for r in (void, live_rfi, private)] + [("hot", "not-stored")]
    assert set(store.internal_cells(P, pairs, preview=None)) == {
        ("hot", live_rfi["id"]), ("hot", "not-stored")}
    assert {c["itemId"] for c in store.internal_changes_since(P, ["hot"], t0, 50, None)} == {
        live_rfi["id"], "not-stored"}


def test_internal_columns_stamp_and_changed_since(store, clock, monkeypatch):
    from backend import internal_columns as ic

    monkeypatch.setattr(ic, "ROUTE_ITEM_KINDS", ("rfi", "submittal"))
    _ic_setup(store)
    col = _ic_col(store, "Status", type_="choice", options=[{"label": "A"}])
    clock.advance(seconds=5)

    def changed(write):
        stamp, t = store.internal_columns_stamp(P, "rfi"), clock()
        clock.advance(seconds=1)
        write()
        assert store.internal_columns_stamp(P, "rfi") != stamp
        assert store.internal_columns_changed_since(P, "rfi", t)
        clock.advance(seconds=5)

    changed(lambda: store.update_internal_column(P, col["id"], expected_version=1, by=IC_BY,
                                                 name="Status 2"))
    changed(lambda: store.update_internal_column(
        P, col["id"], expected_version=2, by=IC_BY,
        options=[*col["options"], {"label": "B"}]))
    changed(lambda: _ic_archive(store, col["id"], True, 3))
    changed(lambda: _ic_archive(store, col["id"], False, 4))
    stamp, t = store.internal_columns_stamp(P, "rfi"), clock()
    clock.advance(seconds=1)
    _ic_set(store, store.list_internal_columns(P)[0], "r1", "o1")  # a value: neither
    sub_stamp = store.internal_columns_stamp(P, "submittal")
    store.create_internal_column(P, ic.check_new_column(
        {"name": "Sub notes", "type": "text", "scope": "project", "itemKind": "submittal"}),
        by=IC_BY, by_name=IC_NAME)  # the other kind: neither
    assert store.internal_columns_stamp(P, "rfi") == stamp
    assert not store.internal_columns_changed_since(P, "rfi", t)
    assert store.internal_columns_stamp(P, "submittal") != sub_stamp
    assert store.internal_columns_changed_since(P, "submittal", t)


def test_pg_notify_delivered_after_commit_only(pg_store, clock):
    store = pg_store
    got = _Live(store)
    try:
        payload = '{"k":"view","p":"%s","w":"inc-1"}' % P
        with store._pool.connection() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_notify('cadocmgr_live', %s)", (payload,))
                assert got.take() == []  # not before commit
            assert [e["k"] for e in got.take()] == ["view"]
            tx = conn.transaction()
            with pytest.raises(RuntimeError):
                with tx:
                    conn.execute("SELECT pg_notify('cadocmgr_live', %s)", (payload,))
                    raise RuntimeError("rolled back")
        assert got.take() == []  # never on rollback
    finally:
        got.close()


def test_listen_connection_refuses_pgbouncer_port():
    from types import SimpleNamespace

    from backend import db

    s = SimpleNamespace(pg_host="localhost", pg_port=6432, pg_db="d", pg_user="u",
                        pg_password="pw")
    with pytest.raises(RuntimeError, match="PgBouncer"):
        db.listen_connection(s)


@pytest.mark.parametrize("host", ["localhost", "db.example"])
def test_listen_connection_auth_both_host_kinds(monkeypatch, host):
    from types import SimpleNamespace

    import psycopg

    from backend import db

    seen = {}

    def fake_connect(conninfo, **kw):
        seen["conninfo"], seen["kw"] = conninfo, kw
        return "conn"

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    monkeypatch.setattr(db, "_access_token", lambda: "entra-token")
    local = host == "localhost"
    s = SimpleNamespace(pg_host=host, pg_port=5432, pg_db="d", pg_user="u",
                        pg_password="pw" if local else None)
    assert db.listen_connection(s) == "conn"
    assert seen["kw"] == {"autocommit": True,
                          "password": "pw" if local else "entra-token"}
    assert "application_name=ca-document-manager-live" in seen["conninfo"]
    assert "statement_timeout" not in seen["conninfo"]
    # the pools keep their name
    assert "application_name=ca-document-manager " in db.make_pool(s).conninfo + " "


def test_cell_locks_table_not_a_view_input():
    from backend import db
    from backend.pg_store import _INTERNAL_STAMP_SQL, _SUB_GENERATION_SQL, _VIEW_GENERATION_SQL
    from backend.store import PROJECT_DATA_TABLES

    assert "cell_locks" in db.DATA_TABLES and "cell_locks" not in PROJECT_DATA_TABLES
    for sql in (_VIEW_GENERATION_SQL, _SUB_GENERATION_SQL, _INTERNAL_STAMP_SQL):
        assert "cell_locks" not in sql
    assert dict(db.MIGRATIONS)[24] == db._MIGRATION_CELL_LOCKS
    assert "internal_values (project_id, updated_at)" in db._MIGRATION_CELL_LOCKS


def test_cell_lock_health_counts_live_locks_only(store, clock):
    _lk_setup(store)
    first = store.cell_lock_health()
    assert first["locksActive"] == 0
    _lk(store, "r1")
    _lk(store, "r2", key=LK_B, name="Bo", session=S_B)
    _lk(store, "r3", key=LK_B, name="Bo", session="sessionB-0000000002", ttl=0)  # expired
    health = store.cell_lock_health()
    assert health["locksActive"] == 2
    usage = health["notifyQueueUsage"]
    if hasattr(store, "_pool"):
        assert isinstance(usage, float) and 0.0 <= usage <= 1.0
    else:
        assert usage is None


# ====================================================================== NYA firm list (migration 25)
# docs/superpowers/plans/2026-12-05-people-directory.md, Task 2 (+ revisions 2 and 3).

FP_BY = "admin@nyase.com"


def _oid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def _eu(n, *, upn=None, mail=None, given="Ada", surname=None, display=None, enabled=True,
        created=None, job="Engineer"):
    from backend.entra_people import EntraUser

    surname = f"Example{n}" if surname is None else surname
    upn = upn or f"user{n}@nyase.com"
    return EntraUser(oid=_oid(n), upn=upn, mail=upn if mail is None else mail,
                     display_name=display or f"{given} {surname}".strip(), given_name=given,
                     surname=surname, job_title=job, department="Structural",
                     account_enabled=enabled, user_type="Member", created_at=created)


def _plan(store, users, *, complete=True, source="entra"):
    from backend.entra_people import plan_refresh

    return plan_refresh(store.firm_refresh_rows(), users, complete=complete,
                        source="graph" if source == "entra" else "csv")


def _fp_refresh(store, users, *, complete=True, source="entra", holder="h-1", plan=None):
    assert store.claim_firm_refresh(holder, trigger="admin")
    plan = plan or _plan(store, users, complete=complete, source=source)
    out = store.apply_firm_refresh(plan, holder=holder, source=source, by="system")
    assert out["status"] == "applied", out
    assert store.finish_firm_refresh(holder, status="ok", counts=out["counts"])
    return out


def _firm_audit(store):
    from backend.store import AuditQuery

    return list(reversed(store.search_audit(AuditQuery(firm_only=True), 500)))


def _by_upn(store, upn):
    hit = [p for p in store.list_firm_people() if p["upn"] == upn or p["email"] == upn]
    assert len(hit) == 1, hit
    return hit[0]


def _put_member(store, pid, key, *, oid=None, name=None, initials=None, at=None, role="staff"):
    """A member row as written before migration 25 (raw: no firm link, no directory row)."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("INSERT INTO project_members (project_id, user_key, entra_oid,"
                         " display_name, initials, role, added_at, added_by)"
                         " VALUES (%s, %s, %s, %s, %s, %s, %s, 'seed')",
                         (pid, key, oid, name, initials, role, at))
    else:
        store._members[(pid, key)] = {"user_key": key, "entra_oid": oid, "display_name": name,
                                      "initials": initials, "role": role, "added_at": at,
                                      "added_by": "seed"}


def _put_outside(store, pid, did, name, initials, *, at):
    """An outside person directory row holding `initials` in project `pid` (raw)."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("INSERT INTO directory_people (project_id, id, kind, name, initials,"
                         " created_at, created_by, updated_at, updated_by)"
                         " VALUES (%s, %s, 'outside_person', %s, %s, %s, 'pm', %s, 'pm')",
                         (pid, did, name, initials, at, at))
            conn.execute("INSERT INTO directory_initials (project_id, initials, person_id,"
                         " reserved_at, reserved_by) VALUES (%s, %s, %s, %s, 'pm')",
                         (pid, initials, did, at))
    else:
        store._directory[(pid, did)] = {
            "project_id": pid, "id": did, "kind": "outside_person", "firm_person_id": None,
            "name": name, "company": None, "email": None, "initials": initials,
            "conflict_initials": None, "inactive_at": None, "inactive_by": None, "version": 1,
            "created_at": at, "created_by": "pm", "updated_at": at, "updated_by": "pm"}
        store._dir_initials[(pid, initials)] = {"person_id": did, "reserved_at": at,
                                                "reserved_by": "pm"}


def _migrate_25(store):
    """Run migration 25's data steps (Postgres: the exact migration statements)."""
    if hasattr(store, "_pool"):
        from backend import db

        with store._pool.connection() as conn:
            conn.execute(db._BACKFILL_FIRM_PEOPLE)
            conn.execute(db._BACKFILL_DIRECTORY)
            conn.execute(db._CHECK_PEOPLE_BACKFILL)
    else:
        store._migrate_25()


def _ppl(store):
    """(firm {id: row subset}, member links {(pid, key): firm id}, staff rows {(pid, firm id):
    {id, override, conflict}}, project reservations {(pid, initials): directory id}, firm
    reservations {initials: firm id}, member initials {(pid, key): initials})."""
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            firm = {r[0]: {"oid": r[1], "upn": r[2], "initials": r[3], "review": r[4],
                           "source": r[5], "name": r[6], "oid_source": r[7]}
                    for r in conn.execute(
                        "SELECT id, entra_oid, upn, initials, review_state, source,"
                        " display_name, oid_source FROM firm_people")}
            members = conn.execute("SELECT project_id, user_key, firm_person_id, initials"
                                   " FROM project_members").fetchall()
            staff = {(r[0], r[1]): {"id": r[2], "override": r[3], "conflict": r[4]}
                     for r in conn.execute(
                         "SELECT project_id, firm_person_id, id, initials, conflict_initials"
                         " FROM directory_people WHERE kind = 'staff'")}
            res = {(r[0], r[1]): r[2] for r in conn.execute(
                "SELECT project_id, initials, person_id FROM directory_initials")}
            fres = {r[0]: r[1] for r in conn.execute(
                "SELECT initials, firm_person_id FROM firm_initials")}
    else:
        firm = {i: {"oid": r["entra_oid"], "upn": r["upn"], "initials": r["initials"],
                    "review": r["review_state"], "source": r["source"],
                    "name": r["display_name"], "oid_source": r["oid_source"]}
                for i, r in store._firm.items()}
        members = [(pid, k, m.get("firm_person_id"), m["initials"])
                   for (pid, k), m in store._members.items()]
        staff = {(pid, d["firm_person_id"]): {"id": d["id"], "override": d["initials"],
                                              "conflict": d["conflict_initials"]}
                 for (pid, _), d in store._directory.items() if d["kind"] == "staff"}
        res = {k: v["person_id"] for k, v in store._dir_initials.items()}
        fres = {k: v["firm_person_id"] for k, v in store._firm_initials.items()}
    links = {(p, k): f for p, k, f, _ in members}
    minis = {(p, k): i for p, k, _, i in members}
    return firm, links, staff, res, fres, minis


def test_migration_25_is_additive():
    import re

    from backend import db, local_db
    from backend.pg_store import _INTERNAL_STAMP_SQL, _SUB_GENERATION_SQL, _VIEW_GENERATION_SQL
    from backend.store import PROJECT_DATA_TABLES
    from tests.test_migrations_lint import problems

    sql = db._MIGRATION_PEOPLE_DIRECTORY
    assert dict(db.MIGRATIONS)[25] is sql
    assert [v for v, _ in db.MIGRATIONS] == [*range(1, 21), 22, 23, 24, 25, 26, 27, 28, 30, 32]
    assert problems(sql) == []
    for word in ("DROP", "RENAME", "TRUNCATE", "DELETE FROM", "ALTER TYPE", "ALTER COLUMN"):
        assert re.search(rf"\b{word}\b", sql, re.I) is None, word
    for part in (db._PEOPLE_DIRECTORY_DDL, db._BACKFILL_FIRM_PEOPLE, db._BACKFILL_DIRECTORY,
                 db._CHECK_PEOPLE_BACKFILL):
        assert part in sql
    assert sql.index(db._BACKFILL_FIRM_PEOPLE) < sql.index(db._BACKFILL_DIRECTORY) < sql.index(
        db._CHECK_PEOPLE_BACKFILL)
    assert "RAISE EXCEPTION" not in sql and "RAISE NOTICE" in sql  # reports, never fails
    assert "ADD COLUMN firm_person_id text REFERENCES firm_people (id)" in sql
    tables = ("firm_people", "firm_initials", "firm_directory_sync", "directory_people",
              "directory_initials")
    # 26 appended submittal_revisions, 30 rfi_rounds, 32 internal_autofill_dismissed
    assert db.DATA_TABLES[-8:-3] == tables
    assert "directory_people" in PROJECT_DATA_TABLES
    assert "directory_initials" in PROJECT_DATA_TABLES
    assert "firm_people" not in PROJECT_DATA_TABLES  # firm tables have no project_id
    assert {"firm_people", "directory_people"} <= set(local_db.COUNT_TABLES)
    for t in tables:
        for gen in (_VIEW_GENERATION_SQL, _SUB_GENERATION_SQL, _INTERNAL_STAMP_SQL):
            assert t not in gen, t


def test_migration_25_sets_lock_timeout():
    from backend import db

    assert dict(db.MIGRATIONS)[25].startswith("SET LOCAL lock_timeout = '5s';")


def test_migration_list_has_gap_at_21():
    from backend import db

    assert 21 not in dict(db.MIGRATIONS)


@pytest.mark.db
def test_migration_25_objects_exist(pg_store):
    with pg_store._pool.connection() as conn:
        for t in ("firm_people", "firm_initials", "firm_directory_sync", "directory_people",
                  "directory_initials", "firm_people_oid", "directory_people_staff",
                  "firm_initials_holder", "directory_initials_holder", "project_members_firm"):
            assert conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is not None, t
        assert conn.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = 'project_members'"
            " AND column_name = 'firm_person_id'").fetchone()
        cols = {r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'firm_people'")}
        assert {"oid_source", "link_candidate_oid", "link_blocked"} <= cols
        assert conn.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = 'directory_people'"
            " AND column_name = 'conflict_initials'").fetchone()
        assert conn.execute("SELECT 1 FROM schema_migrations WHERE version = 25").fetchone()
        assert conn.execute("SELECT 1 FROM schema_migrations WHERE version = 21").fetchone() is None


@pytest.mark.db
def test_firm_backfill_id_matches_sql_md5(pg_store):
    from backend import db

    oid, key = "ABCDEF01-0000-4000-8000-000000000001", "Ann@NYASE.com"
    with pg_store._pool.connection() as conn:
        by_oid, by_key = conn.execute(
            "SELECT substr(md5('firm/oid/' || lower(%s)), 1, 12),"
            " substr(md5('firm/key/' || lower(%s)), 1, 12)", (oid, key)).fetchone()
    assert db.firm_backfill_id(oid=oid) == by_oid
    assert db.firm_backfill_id(key=key) == by_key
    assert "md5('firm/oid/' || lower(m.entra_oid))" in db._BACKFILL_FIRM_PEOPLE
    assert "md5('firm/key/' || lower(m.user_key))" in db._BACKFILL_FIRM_PEOPLE


@pytest.mark.db
def test_member_person_id_matches_sql_md5(pg_store):
    from backend import db

    with pg_store._pool.connection() as conn:
        got = conn.execute("SELECT substr(md5(%s || '/' || %s), 1, 12)",
                           ("proj-a", "Ann@nyase.com")).fetchone()[0]
    assert db.member_person_id("proj-a", "Ann@nyase.com") == got
    assert "md5(m.project_id || '/' || m.user_key)" in db._BACKFILL_DIRECTORY


def _backfill_world(store, clock):
    """The backfill scenarios (R2.2, R3.2) in projects pa / pb / pc."""
    t0 = clock()
    h = timedelta(hours=1)
    for pid, name in (("pa", "Project A"), ("pb", "Project B"), ("pc", "Project C")):
        store.create_project(pid, name, "acc", FP_BY)
    E, R, C, D1, D2, P, Q, F = (_oid(n) for n in (1, 2, 3, 4, 5, 6, 7, 8))
    # Eleanor signed in to A (ES, first) and B (ESI); oid casing differs between rows
    _put_member(store, "pa", "eleanor@nyase.com", oid=E.upper(), name="Eleanor Siow",
                initials="ES", at=t0)
    _put_member(store, "pb", "eleanor@nyase.com", oid=E, name="Eleanor Siow", initials="ESI",
                at=t0 + h)
    # Bob: invited only
    _put_member(store, "pa", "bob@nyase.com", name="Bob Stone", initials="BS", at=t0 + h)
    # Eric: a different person also "ES", later, in B
    _put_member(store, "pb", "eric@nyase.com", oid=R, name="Eric Sand", initials="ES",
                at=t0 + 2 * h)
    # Carl: signed in to A, invited only to B with the same email, no initials in B
    _put_member(store, "pa", "carl@nyase.com", oid=C, name="Carl Kent", initials="CK", at=t0)
    _put_member(store, "pb", "carl@nyase.com", name="Carl Kent", at=t0 + h)
    # Dave: one email, two oids (account re-created), plus an invited-only row in C
    _put_member(store, "pa", "dave@nyase.com", oid=D1, name="Dave Old", at=t0)
    _put_member(store, "pb", "dave@nyase.com", oid=D2, name="Dave New", at=t0 + 3 * h)
    _put_member(store, "pc", "dave@nyase.com", at=t0 + 4 * h)
    # Fiona: 6-letter initials (project-only); Zed: 10 characters (never reserved)
    _put_member(store, "pa", "fiona@nyase.com", oid=F, name="Fiona Hale", initials="FIONAX",
                at=t0)
    _put_member(store, "pc", "zed@nyase.com", name="Zed Long", initials="ABCDEFGHIJ", at=t0)
    # Paul: PQ in A first; invited only to B without initials, where Quinn shows PQ
    _put_member(store, "pa", "paul@nyase.com", oid=P, name="Paul Quist", initials="PQ", at=t0)
    _put_member(store, "pb", "paul@nyase.com", name="Paul Quist", at=t0 + 2 * h)
    _put_member(store, "pb", "quinn@nyase.com", oid=Q, name="Quinn Park", initials="PQ",
                at=t0 + h)
    return {"E": E, "R": R, "C": C, "D1": D1, "D2": D2, "P": P, "Q": Q, "F": F}


def test_migration_25_backfill_people(store, clock):
    from backend import db

    o = _backfill_world(store, clock)
    _migrate_25(store)
    firm, links, staff, res, fres, minis = _ppl(store)
    fid = {k: db.firm_backfill_id(oid=v) for k, v in o.items()}
    fid["bob"] = db.firm_backfill_id(key="bob@nyase.com")
    fid["zed"] = db.firm_backfill_id(key="zed@nyase.com")
    # one firm person per oid and per never-signed-in email; nothing else
    assert set(firm) == set(fid.values())
    assert all(f["review"] == "kept" and f["source"] == "member" for f in firm.values())
    assert firm[fid["E"]]["oid"] == o["E"] and firm[fid["E"]]["oid_source"] == "member"
    assert firm[fid["bob"]]["oid"] is None and firm[fid["bob"]]["oid_source"] is None
    assert firm[fid["E"]]["upn"] == "eleanor@nyase.com"
    # every member linked: by oid; invited-only rows by email (signed-in, newest first)
    assert links == {
        ("pa", "eleanor@nyase.com"): fid["E"], ("pb", "eleanor@nyase.com"): fid["E"],
        ("pa", "bob@nyase.com"): fid["bob"], ("pb", "eric@nyase.com"): fid["R"],
        ("pa", "carl@nyase.com"): fid["C"], ("pb", "carl@nyase.com"): fid["C"],
        ("pa", "dave@nyase.com"): fid["D1"], ("pb", "dave@nyase.com"): fid["D2"],
        ("pc", "dave@nyase.com"): fid["D2"], ("pa", "fiona@nyase.com"): fid["F"],
        ("pc", "zed@nyase.com"): fid["zed"], ("pa", "paul@nyase.com"): fid["P"],
        ("pb", "paul@nyase.com"): fid["P"], ("pb", "quinn@nyase.com"): fid["Q"]}
    # a staff row per membership, with the deterministic id
    assert len(staff) == len(links)
    for (pid, key), f in links.items():
        assert staff[(pid, f)]["id"] == db.member_person_id(pid, key)
    # firm initials: first come (earliest membership); later holders keep a project override
    assert {k: v for k, v in fres.items()} == {"ES": fid["E"], "BS": fid["bob"],
                                               "CK": fid["C"], "PQ": fid["P"]}
    assert firm[fid["E"]]["initials"] == "ES" and firm[fid["R"]]["initials"] is None
    assert firm[fid["F"]]["initials"] is None and firm[fid["zed"]]["initials"] is None

    def row(pid, k):
        return staff[(pid, fid[k])]

    assert row("pa", "E")["override"] is None and res[("pa", "ES")] == row("pa", "E")["id"]
    assert row("pb", "E")["override"] == "ESI" and res[("pb", "ESI")] == row("pb", "E")["id"]
    assert row("pb", "R")["override"] == "ES" and res[("pb", "ES")] == row("pb", "R")["id"]
    assert row("pa", "F")["override"] == "FIONAX"
    # invited only in B without initials, CK free there: firm initials reserved for the row
    assert row("pb", "C")["override"] is None and res[("pb", "CK")] == row("pb", "C")["id"]
    # Paul's PQ is Quinn's in B: Paul shows nothing there and is flagged; never two PQ in B
    assert res[("pb", "PQ")] == row("pb", "Q")["id"] and row("pb", "Q")["override"] == "PQ"
    assert row("pb", "P")["override"] is None and row("pb", "P")["conflict"] == "PQ"
    # 10 characters: neither override nor reservation; flagged
    assert row("pc", "zed")["override"] is None and row("pc", "zed")["conflict"] == "ABCDEFGHIJ"
    assert not any(k[1] == "ABCDEFGHIJ" for k in res)
    # every member's own stored initials (<= 8) is reserved in its project by its own row,
    # unless someone else holds it (then flagged)
    for (pid, key), ini in minis.items():
        if ini and len(ini) <= 8:
            holder = res.get((pid, ini.upper()))
            mine = staff[(pid, links[(pid, key)])]
            assert holder == mine["id"] or mine["conflict"] == ini.upper(), (pid, key)
    assert store.people_backfill_gaps() == {"unlinked": 0, "noDirectoryRow": 0,
                                            "initialsNotReserved": 2}
    # a rerun adds nothing
    before = _ppl(store)
    _migrate_25(store)
    assert _ppl(store) == before
    # the backfilled list reads back (kept, active, their projects)
    e = store.firm_person(fid["E"])
    assert (e["name"], e["initials"], e["reviewState"], e["firmStatus"]) == (
        "Eleanor Siow", "ES", "kept", "active")
    assert [p["name"] for p in e["projects"]] == ["Project A", "Project B"]
    assert {p["projectStatus"] for p in e["projects"]} == {"active"}
    assert e["linked"] is True and "entra_oid" not in e and o["E"] not in str(e)


@pytest.mark.db
def test_migration_25_reports_gaps_without_failing(pg_store, clock):
    """A foreign reservation of a member's initials (old code during the deploy) never fails
    the migration: the member's row is flagged and counted; an unlinked member is counted."""
    from backend import db

    pg_store.create_project("pa", "Project A", "acc", FP_BY)
    _put_outside(pg_store, "pa", "a1b2c3d4e5f6", "Ann Brown", "AB", at=clock())
    _put_member(pg_store, "pa", "max@nyase.com", oid=_oid(9), name="Max Bell", initials="AB",
                at=clock())
    with pg_store._pool.connection() as conn:
        notices = []
        conn.add_notice_handler(lambda d: notices.append(d.message_primary))
        with conn.transaction():
            conn.execute(db._BACKFILL_FIRM_PEOPLE)
            conn.execute(db._BACKFILL_DIRECTORY)
            conn.execute(db._CHECK_PEOPLE_BACKFILL)
    assert notices == ["migration 25: 0 members not linked, 0 without directory row,"
                       " 1 initials not reserved"]
    firm, links, staff, res, fres, _ = _ppl(pg_store)
    max_id = links[("pa", "max@nyase.com")]
    assert staff[("pa", max_id)] == {"id": db.member_person_id("pa", "max@nyase.com"),
                                     "override": None, "conflict": "AB"}
    assert res[("pa", "AB")] == "a1b2c3d4e5f6"
    # Max's firm initials AB are NYA-wide (no one at the firm holds AB): kept as firm initials
    assert fres == {"AB": max_id}
    _put_member(pg_store, "pa", "late@nyase.com", name="Late Comer", at=clock())  # old code
    assert pg_store.people_backfill_gaps() == {"unlinked": 1, "noDirectoryRow": 0,
                                               "initialsNotReserved": 1}


@pytest.mark.db
def test_initials_fk_refuses_unreserved_value(pg_store, clock):
    import psycopg

    _fp_refresh(pg_store, [_eu(1)])
    pid = pg_store.list_firm_people()[0]["id"]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with pg_store._pool.connection() as conn:
            conn.execute("UPDATE firm_people SET initials = 'ZZ' WHERE id = %s", (pid,))
    pg_store.create_project("pa", "Project A", "acc", FP_BY)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with pg_store._pool.connection() as conn:
            conn.execute("INSERT INTO directory_people (project_id, id, kind, firm_person_id,"
                         " initials, created_at, created_by, updated_at, updated_by)"
                         " VALUES ('pa', 'aaaaaaaaaaaa', 'staff', %s, 'QQ', now(), 'x', now(),"
                         " 'x')", (pid,))


# ------------------------------------------------------------------ refresh

def test_apply_refresh_adds_new_people_unreviewed_without_initials(store, clock):
    out = _fp_refresh(store, [_eu(1), _eu(2, enabled=False), _eu(3, given="", surname="",
                                                                   display="Conference Room 3")])
    assert out["counts"]["adds"] == 3
    people = {p["upn"]: p for p in store.list_firm_people()}
    a = people["user1@nyase.com"]
    assert (a["reviewState"], a["firmStatus"], a["initials"], a["source"], a["entraState"]) == (
        "new", "active", "", "entra", "enabled")
    assert a["linked"] and a["jobTitle"] == "Engineer" and a["projects"] == []
    assert a["entraSeenAt"] == clock().isoformat()
    assert people["user2@nyase.com"]["entraState"] == "disabled"
    assert people["user2@nyase.com"]["suggestion"] == {"code": "disabled"}
    assert people["user3@nyase.com"]["suggestion"] == {"code": "no_person_name"}
    assert a["suggestion"] is None
    assert store.firm_initials_taken() == set()
    actions = [a["action"] for a in _firm_audit(store)]
    assert actions == ["firm_person_imported"] * 3 + ["firm_directory_refreshed"]


def test_apply_refresh_links_member_by_upn_and_keeps_review_state(store, clock):
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "user1@nyase.com", name="Ada Example1", initials="AE", at=clock())
    _migrate_25(store)
    before = _by_upn(store, "user1@nyase.com")
    assert not before["linked"] and before["entraState"] == "unknown"
    out = _fp_refresh(store, [_eu(1)])
    assert out["counts"]["links"] == 1 and out["counts"]["adds"] == 0
    after = _by_upn(store, "user1@nyase.com")
    assert after["id"] == before["id"] and after["linked"]
    assert (after["reviewState"], after["source"], after["initials"], after["entraState"]) == (
        "kept", "member", "AE", "enabled")
    assert after["version"] == before["version"]  # the refresh never bumps it
    firm, *_ = _ppl(store)
    assert firm[after["id"]]["oid_source"] == "graph"


def test_apply_refresh_never_changes_status_or_review(store, clock):
    _fp_refresh(store, [_eu(1)])
    p = _by_upn(store, "user1@nyase.com")
    p = store.set_firm_review([{"id": p["id"], "state": "kept", "version": p["version"]}],
                              by=FP_BY)[0]
    p = store.set_firm_status(p["id"], "left", expected_version=p["version"], by=FP_BY)
    clock.advance(days=1)
    out = _fp_refresh(store, [_eu(1, enabled=False)])
    assert out["counts"]["disabled"] == 1
    after = store.firm_person(p["id"])
    assert (after["firmStatus"], after["reviewState"], after["entraState"]) == (
        "left", "kept", "disabled")
    assert after["version"] == p["version"]


def test_apply_refresh_updates_entra_fields_only_when_changed(store, clock):
    _fp_refresh(store, [_eu(1), _eu(2)])
    p = _by_upn(store, "user1@nyase.com")
    p = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                              name_override="Ada (NYA)")
    n_audit = len(_firm_audit(store))
    out = _fp_refresh(store, [_eu(1), _eu(2)])  # same list again
    assert set(out["counts"].values()) == {0}
    audit = _firm_audit(store)
    assert [a["action"] for a in audit[n_audit:]] == ["firm_directory_refreshed"]
    out = _fp_refresh(store, [_eu(1, job="Principal"), _eu(2)])
    assert out["counts"]["updates"] == 1
    got = store.firm_person(p["id"])
    assert (got["jobTitle"], got["name"], got["version"]) == ("Principal", "Ada (NYA)",
                                                              p["version"])
    upd = [a for a in _firm_audit(store) if a["action"] == "firm_person_entra_updated"]
    assert upd[-1]["detail"] == {"person": p["id"], "fields": ["job_title"]}


def test_refresh_twice_writes_once(store, clock):
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "user5@nyase.com", name="Ada Example5", at=clock())
    _migrate_25(store)
    users = [_eu(1), _eu(2, enabled=False), _eu(5)]
    plan = _plan(store, users)
    first = _fp_refresh(store, users, plan=plan)
    assert first["counts"]["adds"] == 2 and first["counts"]["links"] == 1
    n_people, n_audit = len(store.list_firm_people()), len(_firm_audit(store))
    second = _fp_refresh(store, users, plan=plan, holder="h-2")  # the same (stale) plan again
    assert set(second["counts"].values()) == {0}
    assert len(store.list_firm_people()) == n_people
    assert [a["action"] for a in _firm_audit(store)[n_audit:]] == ["firm_directory_refreshed"]


def test_refresh_missing_and_back(store, clock):
    users = [_eu(n) for n in range(1, 8)]
    _fp_refresh(store, users)
    out = _fp_refresh(store, users[1:])  # user 1 gone from a complete list
    assert out["counts"]["missing"] == 1
    assert _by_upn(store, "user1@nyase.com")["entraState"] == "missing"
    out = _fp_refresh(store, users[1:], complete=False)  # partial: nothing marked
    assert out["counts"]["missing"] == 0
    out = _fp_refresh(store, users)
    assert out["counts"]["back"] == 1
    assert _by_upn(store, "user1@nyase.com")["entraState"] == "enabled"
    actions = [a["action"] for a in _firm_audit(store)]
    assert actions.count("firm_person_missing_in_entra") == 1
    assert actions.count("firm_person_back_in_entra") == 1


def test_apply_refresh_blocks_left_row_on_upn_reuse(store, clock):
    """R3.1(a): a new Entra account reusing a departed, never-signed-in person's email is added
    as a new person and the old row is blocked from email matches."""
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "user1@nyase.com", name="Old Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "user1@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    out = _fp_refresh(store, [_eu(1)])
    assert out["counts"]["adds"] == 1 and out["counts"]["blocks"] == 1
    assert "upn_reused" in out["warnings"]
    rows = {r.id: r for r in store.firm_refresh_rows()}
    assert rows[old["id"]].link_blocked and rows[old["id"]].oid is None
    assert store.find_firm_person(emails=["user1@nyase.com"])["id"] != old["id"]
    refused = [a for a in _firm_audit(store) if a["action"] == "firm_person_link_refused"]
    assert [a["detail"] for a in refused] == [{"person": old["id"]}]
    again = _fp_refresh(store, [_eu(1)])  # idempotent
    assert again["counts"]["blocks"] == 0 and again["counts"]["adds"] == 0


def test_resolve_firm_link_same_and_new(store, clock):
    store.create_project("pa", "Project A", "acc", FP_BY)
    for n in (1, 2):
        _put_member(store, "pa", f"user{n}@nyase.com", name=f"Ada Example{n}", at=clock())
    _migrate_25(store)
    late = clock() + timedelta(days=30)  # Entra accounts created long after the rows
    out = _fp_refresh(store, [_eu(1, created=late), _eu(2, created=late)])
    assert out["counts"]["linkCandidates"] == 2 and out["counts"]["links"] == 0
    assert "upn_reused_candidate" in out["warnings"]
    a, b = _by_upn(store, "user1@nyase.com"), _by_upn(store, "user2@nyase.com")
    assert a["linkCheck"] and not a["linked"]
    a = store.resolve_firm_link(a["id"], "same", expected_version=a["version"], by=FP_BY)
    assert a["linked"] and not a["linkCheck"]
    b = store.resolve_firm_link(b["id"], "new", expected_version=b["version"], by=FP_BY)
    assert not b["linked"] and not b["linkCheck"]
    from backend.store import PersonConflict, StalePerson

    with pytest.raises(PersonConflict, match="no_link_candidate"):
        store.resolve_firm_link(b["id"], "same", expected_version=b["version"], by=FP_BY)
    with pytest.raises(StalePerson):
        store.resolve_firm_link(a["id"], "new", expected_version=a["version"] - 1, by=FP_BY)
    out = _fp_refresh(store, [_eu(1, created=late), _eu(2, created=late)])
    assert out["counts"]["adds"] == 1  # user 2 arrives as a new person to review
    assert len([p for p in store.list_firm_people() if p["upn"] == "user2@nyase.com"]) == 2
    actions = [x["action"] for x in _firm_audit(store)]
    assert "firm_person_linked" in actions and "firm_person_link_refused" in actions


def test_two_fenced_appliers_one_applies(store, clock):
    users = [_eu(1)]
    assert store.claim_firm_refresh("h-1", trigger="schedule")
    assert not store.claim_firm_refresh("h-2", trigger="admin")
    plan = _plan(store, users)
    assert store.apply_firm_refresh(plan, holder="h-2", source="entra", by="system") == {
        "status": "lease_lost"}
    assert store.apply_firm_refresh(plan, holder="h-1", source="entra",
                                    by="system")["counts"]["adds"] == 1
    assert len(store.list_firm_people()) == 1


def test_apply_refused_after_lease_lost(store, clock):
    assert store.claim_firm_refresh("h-1", lease_seconds=0, trigger="admin")
    clock.advance(seconds=1)
    time.sleep(0.01)
    plan = _plan(store, [_eu(1)])
    assert store.renew_firm_refresh("h-1") is False
    assert store.apply_firm_refresh(plan, holder="h-1", source="entra", by="system") == {
        "status": "lease_lost"}
    assert store.list_firm_people() == [] and _firm_audit(store) == []
    store.record_firm_refresh_outcome("warning", "lease_lost")
    state = store.firm_refresh_state()
    assert (state["lastStatus"], state["lastError"], state["running"]) == (
        "warning", "lease_lost", False)
    assert state["lastSuccessAt"] is None


def test_claim_firm_refresh_lease(store, clock):
    assert store.claim_firm_refresh("h-1", trigger="admin")
    assert not store.claim_firm_refresh("h-2", trigger="schedule")
    state = store.firm_refresh_state()
    assert state["running"] and state["lastTrigger"] == "admin"
    assert store.renew_firm_refresh("h-1") and not store.renew_firm_refresh("h-2")
    assert store.finish_firm_refresh("h-2", status="ok", counts={}) is False  # not the holder
    assert store.firm_refresh_state()["running"]
    assert store.finish_firm_refresh("h-1", status="ok", counts={"adds": 2})
    state = store.firm_refresh_state()
    assert (state["running"], state["lastStatus"], state["lastCounts"]) == (
        False, "ok", {"adds": 2})
    assert state["lastSuccessAt"] is not None and state["lastError"] is None
    ok_at = state["lastSuccessAt"]
    assert store.claim_firm_refresh("h-2", lease_seconds=0, trigger="cli")
    clock.advance(seconds=1)
    time.sleep(0.01)
    assert not store.firm_refresh_state()["running"]  # expired
    assert store.claim_firm_refresh("h-3", trigger="admin")  # reclaimable after lease_until
    assert store.finish_firm_refresh("h-3", status="error", counts={}, error="graph_forbidden")
    state = store.firm_refresh_state()
    assert (state["lastStatus"], state["lastError"], state["lastSuccessAt"]) == (
        "error", "graph_forbidden", ok_at)
    with pytest.raises(ValueError):
        store.finish_firm_refresh("h-3", status="bogus", counts={})


def test_claim_after_truncate_works(store):
    """No `firm_directory_sync` row (the test fixture empties every table): never ran, and a
    claim still works (an upsert)."""
    assert store.firm_refresh_state() == {
        "running": False, "lastTrigger": None, "lastStartedAt": None, "lastFinishedAt": None,
        "lastStatus": None, "lastError": None, "lastCounts": {}, "lastSuccessAt": None}
    assert store.claim_firm_refresh("h-1", trigger="admin")
    assert store.firm_refresh_state()["running"]


@pytest.mark.db
def test_claim_firm_refresh_concurrent(pg_store, clock):
    from backend import pg_store as pg_store_mod

    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    results, errors = [None, None], []

    def claim(i, s):
        try:
            barrier.wait(timeout=20)
            results[i] = s.claim_firm_refresh(f"h-{i}", trigger="schedule")
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)

    threads = [threading.Thread(target=claim, args=(i, s))
               for i, s in enumerate((pg_store, second))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors and sorted(results) == [False, True]


@pytest.mark.db
def test_two_appliers_one_set_of_writes(pg_store, clock):
    """C6 / O3: both appliers read and plan, then both write (barrier before the first write);
    the second writes nothing and audits nothing but its summary."""
    store = pg_store
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "user3@nyase.com", name="Ada Example3", at=clock())
    _migrate_25(store)
    users = [_eu(1), _eu(2, enabled=False), _eu(3)]
    plans = [_plan(store, users), _plan(store, users)]
    barrier = threading.Barrier(2)
    results, errors = [None, None], []

    def apply(i):
        try:
            with store._pool.connection() as conn, conn.transaction():
                conn.execute("SET LOCAL lock_timeout = '10s'")
                barrier.wait(timeout=20)  # both planned; nothing written yet
                results[i] = store._apply_plan(conn, plans[i], source="entra", by="system")
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)

    threads = [threading.Thread(target=apply, args=(i,)) for i in (0, 1)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors and all(r is not None for r in results)
    assert sorted(r["adds"] for r in results) == [0, 2]
    assert sorted(r["links"] for r in results) == [0, 1]
    assert len(store.list_firm_people()) == 3
    actions = [a["action"] for a in _firm_audit(store)]
    assert actions.count("firm_person_imported") == 2
    assert actions.count("firm_person_linked") == 1
    assert actions.count("firm_directory_refreshed") == 2


@pytest.mark.db
@pytest.mark.timing
def test_apply_refresh_quiet_500_users_under_300ms(pg_store, clock):
    users = [_eu(n) for n in range(1, 501)]
    _fp_refresh(pg_store, users)
    clock.advance(hours=1)  # same Pacific day: entra_seen_at does not move
    plan = _plan(pg_store, users)
    assert pg_store.claim_firm_refresh("h-q", trigger="schedule")
    started = time.perf_counter()
    out = pg_store.apply_firm_refresh(plan, holder="h-q", source="entra", by="system")
    elapsed = time.perf_counter() - started
    assert set(out["counts"].values()) == {0}
    assert elapsed < 0.3, elapsed


def test_firm_audit_details_hold_no_personal_data(store, clock):
    """R2.7 S4: no name, UPN, email or object id in any firm audit row."""
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "user4@nyase.com", name="Ada Example4", at=clock())
    _migrate_25(store)
    users = [_eu(1), _eu(2), _eu(4)]
    _fp_refresh(store, users)
    _fp_refresh(store, [_eu(1, job="Principal", enabled=False), _eu(2), _eu(4)])
    p = _by_upn(store, "user1@nyase.com")
    p = store.set_firm_review([{"id": p["id"], "state": "kept", "version": p["version"]}],
                              by=FP_BY)[0]
    p = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                              name_override="Ada Renamed", initials="ADA")
    store.set_firm_status(p["id"], "inactive", expected_version=p["version"], by=FP_BY)
    store.add_firm_person_manual(email="new.hire@nyase.com", name="New Hire", by=FP_BY)
    audit = _firm_audit(store)
    assert len(audit) >= 8 and all(a["projectId"] is None for a in audit)
    text = json.dumps([a["detail"] for a in audit])
    for secret in ("Ada", "Example", "Renamed", "nyase.com", "New Hire", "@",
                   *(_oid(n) for n in (1, 2, 4))):
        assert secret not in text, secret
    for a in audit:
        if a["action"] != "firm_directory_refreshed":
            assert set(a["detail"]) <= {"person", "fields", "from", "to", "projects",
                                        "initials"}, a


# ------------------------------------------------------------------ Admin edits

def test_set_firm_review_keep_derives_initials(store, clock):
    _fp_refresh(store, [_eu(1), _eu(2), _eu(3, given="", surname="", display="")])
    a, b, c = (_by_upn(store, f"user{n}@nyase.com") for n in (1, 2, 3))
    out = store.set_firm_review([{"id": x["id"], "state": "kept", "version": x["version"]}
                                 for x in (a, b, c)], by=FP_BY)
    got = {p["upn"]: p for p in out}
    pair = {got[f"user{n}@nyase.com"]["initials"]: got[f"user{n}@nyase.com"]["id"]
            for n in (1, 2)}
    assert set(pair) == {"AE", "AEX"}  # one gets AE, the other AEX (AE taken firm-wide)
    assert got["user3@nyase.com"]["initials"] == ""  # nothing derivable: "Initials needed"
    assert all(p["reviewState"] == "kept" and p["version"] == 2 for p in out)
    assert store.firm_initials_taken() == {"AE", "AEX"}
    kept = [x for x in _firm_audit(store) if x["action"] == "firm_person_kept"]
    assert {(x["detail"]["person"], x["detail"].get("initials")) for x in kept} == {
        (pair["AE"], "AE"), (pair["AEX"], "AEX"), (c["id"], None)}
    a = store.firm_person(pair["AE"])
    # unchanged state: nothing written
    n = len(_firm_audit(store))
    again = store.set_firm_review([{"id": a["id"], "state": "kept", "version": 2}], by=FP_BY)
    assert again[0]["version"] == 2 and len(_firm_audit(store)) == n
    # back to review and out again keep the initials (reserved forever)
    store.set_firm_review([{"id": a["id"], "state": "new", "version": 2}], by=FP_BY)
    assert store.firm_person(a["id"])["initials"] == "AE"
    with pytest.raises(ValueError):
        store.set_firm_review([{"id": a["id"], "state": "gone", "version": 3}], by=FP_BY)
    with pytest.raises(ValueError):
        store.set_firm_review([{"id": a["id"], "state": "kept", "version": 3}] * 2, by=FP_BY)


def test_keep_derives_when_project_initials_do_not_fit(store, clock):
    """S10: keeping prefers the person's project-only initials when they fit firm initials and
    are free (`firm_rules.derive_firm_initials`, tests/test_firm_rules.py); a 6-letter project
    value does not fit, so firm initials are derived and the project keeps its own value."""
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", name="Ada Example", initials="ADX", at=clock())
    _migrate_25(store)
    p = _by_upn(store, "ada@nyase.com")
    assert p["initials"] == "ADX"  # backfilled as firm initials (<= 4)
    # a person whose only project value is 6 letters: derived instead
    _put_member(store, "pa", "bo@nyase.com", name="Bo Lin", initials="BOLINX", at=clock())
    _migrate_25(store)
    q = _by_upn(store, "bo@nyase.com")
    assert q["initials"] == ""
    store.set_firm_review([{"id": q["id"], "state": "new", "version": q["version"]}], by=FP_BY)
    q = store.firm_person(q["id"])
    q = store.set_firm_review([{"id": q["id"], "state": "kept", "version": q["version"]}],
                              by=FP_BY)[0]
    assert q["initials"] == "BL"
    _, _, staff, res, _, minis = _ppl(store)
    assert minis[("pa", "bo@nyase.com")] == "BOLINX"  # the override row keeps its own value
    assert staff[("pa", q["id"])]["override"] == "BOLINX"
    assert ("pa", "BL") not in res


def test_set_firm_review_stale_all_or_nothing(store, clock):
    from backend.store import StalePerson

    _fp_refresh(store, [_eu(1), _eu(2)])
    a, b = (_by_upn(store, f"user{n}@nyase.com") for n in (1, 2))
    with pytest.raises(StalePerson) as e:
        store.set_firm_review([{"id": a["id"], "state": "kept", "version": a["version"]},
                               {"id": b["id"], "state": "kept", "version": b["version"] + 5}],
                              by=FP_BY)
    assert [p["id"] for p in e.value.current] == [b["id"]]
    assert all(p["reviewState"] == "new" for p in store.list_firm_people())
    assert store.firm_initials_taken() == set()
    with pytest.raises(KeyError):
        store.set_firm_review([{"id": "0123456789ab", "state": "kept", "version": 1}],
                              by=FP_BY)


def test_leave_out_person_on_projects_refused(store, clock):
    from backend.store import PersonConflict

    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", name="Ada Example", at=clock())
    _migrate_25(store)
    p = _by_upn(store, "ada@nyase.com")
    with pytest.raises(PersonConflict) as e:
        store.set_firm_review([{"id": p["id"], "state": "excluded", "version": p["version"]}],
                              by=FP_BY)
    assert e.value.code == "person_on_projects" and e.value.person["id"] == p["id"]
    assert store.firm_person(p["id"])["reviewState"] == "kept"
    _fp_refresh(store, [_eu(7)])
    q = _by_upn(store, "user7@nyase.com")
    out = store.set_firm_review([{"id": q["id"], "state": "excluded", "version": q["version"]}],
                                by=FP_BY)
    assert out[0]["reviewState"] == "excluded"
    assert _firm_audit(store)[-1]["action"] == "firm_person_left_out"


def test_leave_out_person_only_on_deleted_projects(store, clock):
    """A deleted project doesn't count as "on projects" (its rows stay as they are)."""
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", name="Ada Example", at=clock())
    _migrate_25(store)
    p = _by_upn(store, "ada@nyase.com")
    store.delete_project("pa", FP_BY)
    out = store.set_firm_review([{"id": p["id"], "state": "excluded", "version": p["version"]}],
                                by=FP_BY)
    assert out[0]["reviewState"] == "excluded"
    # firm initials: a deleted project's rows are not checked nor written
    store.set_firm_review([{"id": p["id"], "state": "kept", "version": out[0]["version"]}],
                          by=FP_BY)
    p = store.firm_person(p["id"])
    got = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                                initials="ADZ")
    assert got["initials"] == "ADZ"


def test_set_firm_status_audited_noop_when_same(store, clock):
    from backend.store import StalePerson

    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", name="Ada Example", at=clock())
    _migrate_25(store)
    p = _by_upn(store, "ada@nyase.com")
    n = len(_firm_audit(store))
    same = store.set_firm_status(p["id"], "active", expected_version=p["version"], by=FP_BY)
    assert same["version"] == p["version"] and len(_firm_audit(store)) == n
    out = store.set_firm_status(p["id"], "left", expected_version=p["version"], by=FP_BY)
    assert (out["firmStatus"], out["statusBy"], out["version"]) == ("left", FP_BY,
                                                                     p["version"] + 1)
    assert out["statusAt"] == clock().isoformat()
    assert out["projects"][0]["projectStatus"] == "former"
    assert _firm_audit(store)[-1]["detail"] == {"person": p["id"], "from": "active",
                                                "to": "left", "projects": 1}
    with pytest.raises(StalePerson):
        store.set_firm_status(p["id"], "active", expected_version=p["version"], by=FP_BY)
    with pytest.raises(ValueError):
        store.set_firm_status(p["id"], "gone", expected_version=None, by=FP_BY)
    with pytest.raises(KeyError):
        store.set_firm_status("0123456789ab", "left", expected_version=None, by=FP_BY)


def test_set_firm_person_initials_reserved_firm_and_projects(store, clock):
    from backend.store import InitialsTaken

    store.create_project("pa", "Project A", "acc", FP_BY)
    store.create_project("pb", "Project B", "acc", FP_BY)
    _put_member(store, "pa", "eleanor@nyase.com", oid=_oid(1), name="Eleanor Siow",
                initials="ES", at=clock())
    _put_member(store, "pb", "eleanor@nyase.com", oid=_oid(1), name="Eleanor Siow",
                at=clock() + timedelta(hours=1))
    _put_member(store, "pb", "ann@nyase.com", name="Ann Bell", initials="AB", at=clock())
    _migrate_25(store)
    e = _by_upn(store, "eleanor@nyase.com")
    assert e["initials"] == "ES"
    e = store.set_firm_person(e["id"], expected_version=e["version"], by=FP_BY, initials="esi")
    assert (e["initials"], sorted(e["initialsHistory"])) == ("ESI", ["ES", "ESI"])
    _, links, staff, res, fres, minis = _ppl(store)
    assert fres["ES"] == fres["ESI"] == e["id"]
    for pid in ("pa", "pb"):
        mine = staff[(pid, e["id"])]["id"]
        assert res[(pid, "ESI")] == mine and minis[(pid, "eleanor@nyase.com")] == "ESI"
    assert res[("pa", "ES")] == staff[("pa", e["id"])]["id"]  # old value stays hers
    # another firm person typing ES -> taken (old values are reserved forever)
    ann = _by_upn(store, "ann@nyase.com")
    with pytest.raises(InitialsTaken) as ex:
        store.set_firm_person(ann["id"], expected_version=ann["version"], by=FP_BY,
                              initials="ES")
    assert str(ex.value) == "initials_taken" and ex.value.holder == "Eleanor Siow (ESI)"
    assert ex.value.project is None
    # she can take her own old value back
    e = store.set_firm_person(e["id"], expected_version=e["version"], by=FP_BY, initials="ES")
    assert e["initials"] == "ES"
    audit = [a for a in _firm_audit(store) if a["action"] == "firm_person_initials_set"]
    assert [a["detail"] for a in audit] == [
        {"person": e["id"], "from": "ES", "to": "ESI"},
        {"person": e["id"], "from": "ESI", "to": "ES"}]
    with pytest.raises(ValueError):
        store.set_firm_person(e["id"], expected_version=e["version"], by=FP_BY, initials="E5")


def test_firm_initials_refused_when_held_in_a_project(store, clock):
    from backend.store import InitialsTaken

    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "eleanor@nyase.com", name="Eleanor Siow", initials="ES",
                at=clock())
    _migrate_25(store)
    _put_outside(store, "pa", "a1b2c3d4e5f6", "Ann Brown", "AB", at=clock())
    e = _by_upn(store, "eleanor@nyase.com")
    with pytest.raises(InitialsTaken) as ex:
        store.set_firm_person(e["id"], expected_version=e["version"], by=FP_BY, initials="AB")
    assert (ex.value.holder, ex.value.project) == ("Ann Brown (AB)", "Project A")
    assert store.firm_person(e["id"])["initials"] == "ES"


def test_firm_initials_allowed_when_held_in_unrelated_project(store, clock):
    store.create_project("pa", "Project A", "acc", FP_BY)
    store.create_project("pb", "Project B", "acc", FP_BY)
    _put_member(store, "pb", "eleanor@nyase.com", name="Eleanor Siow", initials="ES",
                at=clock())
    _migrate_25(store)
    _put_outside(store, "pa", "a1b2c3d4e5f6", "Ann Brown", "AB", at=clock())
    e = _by_upn(store, "eleanor@nyase.com")
    e = store.set_firm_person(e["id"], expected_version=e["version"], by=FP_BY, initials="AB")
    assert e["initials"] == "AB"


def test_set_firm_person_name_override(store, clock):
    from backend.store import StalePerson

    _fp_refresh(store, [_eu(1)])
    p = _by_upn(store, "user1@nyase.com")
    p = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                              name_override="  Ada E.  ")
    assert (p["name"], p["nameOverride"], p["displayName"]) == ("Ada E.", "Ada E.",
                                                                "Ada Example1")
    p = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                              name_override="")
    assert (p["name"], p["nameOverride"]) == ("Ada Example1", "")
    v = p["version"]
    same = store.set_firm_person(p["id"], expected_version=v, by=FP_BY, name_override="")
    assert same["version"] == v  # nothing changed: nothing written
    with pytest.raises(ValueError):
        store.set_firm_person(p["id"], expected_version=v, by=FP_BY, name_override="x" * 201)
    with pytest.raises(StalePerson):
        store.set_firm_person(p["id"], expected_version=v - 1, by=FP_BY, name_override="Z")


def test_add_firm_person_manual_duplicate_email(store, clock):
    from backend.store import PersonConflict

    p = store.add_firm_person_manual(email="  New.Hire@NYASE.com ", name="New Hire", by=FP_BY)
    assert (p["email"], p["source"], p["reviewState"], p["initials"], p["linked"]) == (
        "new.hire@nyase.com", "manual", "kept", "NH", False)
    with pytest.raises(PersonConflict) as e:
        store.add_firm_person_manual(email="new.hire@nyase.com", name="Again", by=FP_BY)
    assert e.value.code == "person_exists" and e.value.person["id"] == p["id"]
    q = store.add_firm_person_manual(email="nora@nyase.com", name="Nora Hale", initials="nrh",
                                     by=FP_BY)
    assert q["initials"] == "NRH"
    r = store.add_firm_person_manual(email="ned@nyase.com", name="Ned Hill", by=FP_BY)
    assert r["initials"] == "NHI"  # NH taken firm-wide
    from backend.store import InitialsTaken
    with pytest.raises(InitialsTaken):
        store.add_firm_person_manual(email="nat@nyase.com", name="Nat", initials="NH",
                                     by=FP_BY)
    with pytest.raises(ValueError):
        store.add_firm_person_manual(email="not-an-email", name="X", by=FP_BY)
    with pytest.raises(ValueError):
        store.add_firm_person_manual(email="x@nyase.com", name="  ", by=FP_BY)
    assert [a["action"] for a in _firm_audit(store)] == ["firm_person_added"] * 3


def test_add_firm_person_manual_finds_signed_in_person(store, clock):
    from backend.store import PersonConflict

    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", oid=_oid(1), name="Ada Example", at=clock())
    _migrate_25(store)
    with pytest.raises(PersonConflict, match="person_exists"):
        store.add_firm_person_manual(email="ada@nyase.com", name="Ada", by=FP_BY)


@pytest.mark.db
def test_concurrent_manual_adds_one_row(pg_store, clock):
    from backend import pg_store as pg_store_mod
    from backend.store import PersonConflict

    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    results, errors = [], []

    def add(s):
        try:
            barrier.wait(timeout=20)
            results.append(s.add_firm_person_manual(email="dup@nyase.com", name="Dup Person",
                                                    by=FP_BY))
        except PersonConflict as e:
            errors.append(e.code)
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    threads = [threading.Thread(target=add, args=(s,)) for s in (pg_store, second)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert len(results) == 1 and errors == ["person_exists"]
    assert len(pg_store.list_firm_people()) == 1


def test_review_after_refresh_still_succeeds(store, clock):
    _fp_refresh(store, [_eu(1)])
    p = _by_upn(store, "user1@nyase.com")
    _fp_refresh(store, [_eu(1, job="Principal", enabled=False)])  # the daily refresh
    out = store.set_firm_review([{"id": p["id"], "state": "kept", "version": p["version"]}],
                                by=FP_BY)
    assert out[0]["reviewState"] == "kept"


@pytest.mark.db
def test_refresh_apply_and_bulk_review_no_deadlock(pg_store, clock):
    """R3.5: a refresh over 200 rows and a bulk review over 50 of them at once both finish;
    the review's versions are not moved by the refresh."""
    import psycopg

    from backend import pg_store as pg_store_mod

    store = pg_store
    users = [_eu(n) for n in range(1, 201)]
    _fp_refresh(store, users)
    people = store.list_firm_people()[:50]
    changed = [_eu(n, job="Lead") for n in range(1, 201)] + [_eu(n) for n in range(201, 231)]
    plan = _plan(store, changed)
    assert store.claim_firm_refresh("h-r", trigger="schedule")
    second = pg_store_mod.PostgresStore(store._pool, now=clock, box=store._box)
    barrier = threading.Barrier(2)
    errors, results = [], {}

    def refresh():
        try:
            barrier.wait(timeout=20)
            results["refresh"] = store.apply_firm_refresh(plan, holder="h-r", source="entra",
                                                          by="system")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def review():
        try:
            barrier.wait(timeout=20)
            results["review"] = second.set_firm_review(
                [{"id": p["id"], "state": "kept", "version": p["version"]} for p in people],
                by=FP_BY)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=refresh), threading.Thread(target=review)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors, errors
    assert not any(isinstance(e, psycopg.errors.DeadlockDetected) for e in errors)
    assert results["refresh"]["counts"]["updates"] == 200
    assert results["refresh"]["counts"]["adds"] == 30
    assert {p["version"] for p in results["review"]} == {2}
    assert {store.firm_person(p["id"])["version"] for p in people} == {2}


# ------------------------------------------------------------------ lookups

def test_find_firm_person_oid_first_email_only_without_oid(store, clock):
    """UPN re-use: row A has oid 1 and UPN x; a token with oid 2 and email x finds nobody."""
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])
    a = _by_upn(store, "x@nyase.com")
    assert store.find_firm_person(oid=_oid(2), emails=["x@nyase.com"]) is None
    assert store.find_firm_person(oid=_oid(1).upper(), emails=[])["id"] == a["id"]
    assert store.find_firm_person(oid="", emails=[]) is None
    # an oid-less row is found by email at sign-in, unless left, excluded or blocked
    store.add_firm_person_manual(email="y@nyase.com", name="Yan Moss", by=FP_BY)
    y = _by_upn(store, "y@nyase.com")
    assert store.find_firm_person(oid=_oid(3), emails=["Y@nyase.com"])["id"] == y["id"]
    store.set_firm_status(y["id"], "left", expected_version=y["version"], by=FP_BY)
    assert store.find_firm_person(oid=_oid(3), emails=["y@nyase.com"]) is None
    assert store.find_firm_person(emails=["y@nyase.com"])["id"] == y["id"]  # invites: all rows


def test_find_firm_person_email_only_matches_row_with_oid(store, clock):
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])
    a = _by_upn(store, "x@nyase.com")
    assert store.find_firm_person(emails=["X@nyase.com"])["id"] == a["id"]


def test_find_firm_person_prefers_current_and_skips_blocked(store, clock, caplog):
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "x@nyase.com", name="Old Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])  # adds the new person, blocks the old row
    new = [p for p in store.list_firm_people() if p["id"] != old["id"]][0]
    assert store.find_firm_person(emails=["x@nyase.com"])["id"] == new["id"]
    # two current rows sharing an email: ambiguous, nobody (counts only in the log)
    _fp_refresh(store, [_eu(1, upn="x@nyase.com"),
                        _eu(2, upn="z2@nyase.com", mail="z@nyase.com"),
                        _eu(3, upn="z3@nyase.com", mail="z@nyase.com")])
    caplog.clear()
    assert store.find_firm_person(emails=["z@nyase.com"]) is None
    assert "ambiguous_firm_match" in caplog.text and "nyase" not in caplog.text


def test_list_firm_people_projects(store, clock):
    _backfill_world(store, clock)
    _migrate_25(store)
    people = store.list_firm_people()
    assert [p["name"] for p in people] == sorted((p["name"] for p in people), key=str.casefold)
    paul = next(p for p in people if p["name"] == "Paul Quist")
    assert paul["projects"] == [
        {"projectId": "pa", "name": "Project A", "role": "staff", "projectStatus": "active"},
        {"projectId": "pb", "name": "Project B", "role": "staff", "projectStatus": "active"}]
    unnamed = next(p for p in people if p["upn"] == "dave@nyase.com" and p["name"] == "Dave New")
    assert [x["projectId"] for x in unnamed["projects"]] == ["pb", "pc"]


def test_list_firm_people_projects_leave_out_deleted(store, clock):
    _backfill_world(store, clock)
    _migrate_25(store)
    store.delete_project("pa", FP_BY)
    paul = next(p for p in store.list_firm_people() if p["name"] == "Paul Quist")
    assert [x["projectId"] for x in paul["projects"]] == ["pb"]
    assert [x["projectId"] for x in store.firm_person(paul["id"])["projects"]] == ["pb"]


@pytest.mark.db
def test_list_firm_people_projects_two_queries(pg_store, clock, monkeypatch):
    import psycopg

    _backfill_world(pg_store, clock)
    _migrate_25(pg_store)
    executed = []
    real = psycopg.Connection.execute

    def counting(self, query, *a, **kw):
        executed.append(str(query))
        return real(self, query, *a, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", counting)
    people = pg_store.list_firm_people()
    monkeypatch.undo()
    assert len(people) == 10
    assert len([q for q in executed if "firm_people" in q or "directory_people" in q]) == 2


def test_firm_writes_do_not_move_view_generation(store, clock):
    store.create_project(P, "Proj", "acc", FP_BY)
    store.create_project("pa", "Project A", "acc", FP_BY)
    _put_member(store, "pa", "ada@nyase.com", name="Ada Example", at=clock())
    _migrate_25(store)
    before = store.view_generation(P)
    _fp_refresh(store, [_eu(1), _eu(2)])
    p = _by_upn(store, "user1@nyase.com")
    p = store.set_firm_review([{"id": p["id"], "state": "kept", "version": p["version"]}],
                              by=FP_BY)[0]
    p = store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                              name_override="Ada", initials="AXE")
    store.set_firm_status(p["id"], "inactive", expected_version=p["version"], by=FP_BY)
    store.add_firm_person_manual(email="m@nyase.com", name="Man Ual", by=FP_BY)
    store.list_firm_people()
    store.find_firm_person(emails=["m@nyase.com"])
    store.firm_refresh_state()
    store.people_backfill_gaps()
    store.record_firm_refresh_outcome("ok")
    assert store.view_generation(P) == before


# ====================================================================== project directory (Task 3)
# docs/superpowers/plans/2026-12-05-people-directory.md, Task 3 (+ R2.3, R2.5-R2.7, R2.9, R3.1-R3.4)

PJ = "pj-1"


def _proj(store, pid=PJ, name="Project J"):
    store.create_project(pid, name, "acc", FP_BY)
    return pid


def _kept(store, email, name, *, initials=None):
    """A reviewed NYA person (an Admin's manual add: kept, firm initials derived)."""
    return store.add_firm_person_manual(email=email, name=name, initials=initials, by=FP_BY)


def _keep(store, person):
    return store.set_firm_review([{"id": person["id"], "state": "kept",
                                   "version": person["version"]}], by=FP_BY)[0]


def _named(store, pid=PJ) -> dict:
    return {p["name"]: p for p in store.list_directory(pid)}


def _sql_rows(store, sql, params=()):
    with store._pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def _member_oid(store, pid, key):
    if hasattr(store, "_pool"):
        return _sql_rows(store, "SELECT entra_oid FROM project_members WHERE project_id = %s"
                    " AND user_key = %s", (pid, key))[0][0]
    return store._members[(pid, key)]["entra_oid"]


def _set_firm_raw(store, fid, **cols):
    if hasattr(store, "_pool"):
        sets = ", ".join(f"{c} = %({c})s" for c in cols)
        with store._pool.connection() as conn:
            conn.execute(f"UPDATE firm_people SET {sets} WHERE id = %(id)s", {**cols, "id": fid})
    else:
        store._firm[fid].update(cols)


def _drop_member_raw(store, pid, key):
    if hasattr(store, "_pool"):
        with store._pool.connection() as conn:
            conn.execute("DELETE FROM project_members WHERE project_id = %s AND user_key = %s",
                         (pid, key))
    else:
        del store._members[(pid, key)]


# ------------------------------------------------------------------ assignment

def test_assign_firm_person_creates_member_directory_row_and_reservation(store, clock):
    pid = _proj(store)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    assert p["initials"] == "AB"
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    assert (e["kind"], e["name"], e["initials"], e["role"], e["status"], e["signIn"]) == (
        "staff", "Ann Bee", "AB", "staff", "active", "invited")
    assert (e["firmPersonId"], e["initialsOverride"], e["email"]) == (
        p["id"], False, "ann.bee@nyase.com")
    (m,) = store.list_members(pid)
    assert (m["email"], m["initials"], m["personId"], m["status"]) == (
        "ann.bee@nyase.com", "AB", e["id"], "Invited")
    _firm, links, _staff, res, _fres, minis = _ppl(store)
    assert res[(pid, "AB")] == e["id"] and links[(pid, "ann.bee@nyase.com")] == p["id"]
    assert minis[(pid, "ann.bee@nyase.com")] == "AB"  # mirrored for old readers
    entry = store.list_audit(pid)[0]
    assert (entry["action"], entry["detail"]) == (
        "member_added", {"person": e["id"], "role": "staff", "initials": "AB"})
    # again: a role change only
    e2 = store.assign_firm_person(pid, p["id"], "pm", by=FP_BY)
    assert (e2["id"], e2["role"]) == (e["id"], "pm")
    entry = store.list_audit(pid)[0]
    assert (entry["action"], entry["detail"]) == (
        "role_changed", {"person": e["id"], "from": "staff", "to": "pm"})
    assert len(store.list_directory(pid)) == 1
    with pytest.raises(KeyError):
        store.assign_firm_person(pid, "0" * 12, "staff", by=FP_BY)
    with pytest.raises(KeyError):
        store.assign_firm_person("nope-1", p["id"], "staff", by=FP_BY)
    with pytest.raises(ValueError):
        store.assign_firm_person(pid, p["id"], "admin", by=FP_BY)


def test_assign_new_person_stays_new_with_project_initials(store, clock):
    """S10: a PM's assignment does not review; a new person gets project-only initials."""
    pid = _proj(store)
    _fp_refresh(store, [_eu(1, given="Eleanor", surname="Siow")])
    p = _by_upn(store, "user1@nyase.com")
    assert (p["reviewState"], p["initials"]) == ("new", "")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    assert (e["initials"], e["initialsOverride"], e["reviewState"]) == ("ES", True, "new")
    assert (store.firm_person(p["id"])["reviewState"],
            store.firm_person(p["id"])["initials"]) == ("new", "")
    firm_acts = [(a["action"], a["detail"]) for a in _firm_audit(store)]
    assert ("firm_person_assigned_unreviewed", {"person": p["id"], "project": pid}) in firm_acts
    assert [a["action"] for a in store.list_audit(pid)[:2]] == [
        "person_initials_override", "member_added"]


def test_keep_prefers_project_initials(store, clock):
    pid = _proj(store)
    store.add_directory_person(pid, "outside_person", name="Eric Snow", initials="ES", by=FP_BY)
    _fp_refresh(store, [_eu(1, given="Eleanor", surname="Siow")])
    p = _by_upn(store, "user1@nyase.com")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    assert e["initials"] == "ESI"  # ES is Eric Snow's here
    p = _keep(store, store.firm_person(p["id"]))
    assert p["initials"] == "ESI"  # the value the project already shows, not ES
    e = store.directory_person(pid, e["id"])
    assert (e["initials"], e["initialsOverride"]) == ("ESI", False)


def test_assign_left_out_or_firm_inactive_or_former_refused(store, clock):
    from backend.store import PersonConflict

    pid = _proj(store)
    _fp_refresh(store, [_eu(1), _eu(2), _eu(3)])
    a, b, c = (_by_upn(store, f"user{n}@nyase.com") for n in (1, 2, 3))
    store.set_firm_review([{"id": a["id"], "state": "excluded", "version": a["version"]}],
                          by=FP_BY)
    store.set_firm_status(b["id"], "inactive", expected_version=b["version"], by=FP_BY)
    store.set_firm_status(c["id"], "left", expected_version=c["version"], by=FP_BY)
    n = len(store.list_audit(pid))
    for person, code in ((a, "person_left_out"), (b, "person_firm_inactive"),
                         (c, "person_former")):
        with pytest.raises(PersonConflict) as e:
            store.assign_firm_person(pid, person["id"], "staff", by=FP_BY)
        assert e.value.code == code and e.value.person["id"] == person["id"]
    assert store.list_directory(pid) == [] and store.list_members(pid) == []
    assert len(store.list_audit(pid)) == n


def test_assign_initials_taken_needs_override(store, clock):
    from backend.store import InitialsTaken

    pid = _proj(store)
    p = _kept(store, "ab@nyase.com", "Ann Brook")  # AB NYA-wide
    store.add_directory_person(pid, "outside_person", name="Ann Brown", initials="AB", by=FP_BY)
    n = len(store.list_audit(pid))
    with pytest.raises(InitialsTaken) as e:
        store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    assert (str(e.value), e.value.holder, e.value.project) == (
        "initials_taken", "Ann Brown (AB)", "Project J")
    assert [x["name"] for x in store.list_directory(pid)] == ["Ann Brown"]  # nothing written
    assert len(store.list_audit(pid)) == n and store.list_members(pid) == []
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY, initials="abx")
    assert (e["initials"], e["initialsOverride"]) == ("ABX", True)
    assert store.firm_person(p["id"])["initials"] == "AB"
    _firm, _links, _staff, res, fres, _minis = _ppl(store)
    assert res[(pid, "ABX")] == e["id"] and "ABX" not in fres
    assert [a["action"] for a in store.list_audit(pid)[:2]] == [
        "person_initials_override", "member_added"]
    assert store.list_audit(pid)[0]["detail"] == {"person": e["id"], "kind": "staff",
                                                  "initials": "ABX"}
    # a typed override must be free here and not another NYA person's initials
    q = _kept(store, "cd@nyase.com", "Cy Dee")
    _kept(store, "zq@nyase.com", "Zed Quill")  # ZQ NYA-wide, not on this project
    with pytest.raises(InitialsTaken):
        store.assign_firm_person(pid, q["id"], "staff", by=FP_BY, initials="ABX")
    with pytest.raises(InitialsTaken) as e:
        store.assign_firm_person(pid, q["id"], "staff", by=FP_BY, initials="ZQ")
    assert (e.value.holder, e.value.project) == ("Zed Quill (ZQ)", None)


def test_assign_inactive_needs_reactivate(store, clock):
    from backend.store import PersonConflict

    pid = _proj(store)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    store.set_directory_active(pid, e["id"], False, expected_version=e["version"], by=FP_BY)
    with pytest.raises(PersonConflict) as ex:
        store.assign_firm_person(pid, p["id"], "pm", by=FP_BY)
    assert ex.value.code == "person_inactive" and ex.value.person["id"] == e["id"]
    e = store.assign_firm_person(pid, p["id"], "pm", by=FP_BY, reactivate=True)
    assert (e["status"], e["role"], e["initials"]) == ("active", "pm", "AB")
    assert [a["action"] for a in store.list_audit(pid)[:2]] == [
        "role_changed", "person_reactivated"]


def test_assign_inactive_writes_no_access_and_allows_former(store, clock):
    """people_cli import (Task 6): an inactive assignment in one transaction, also for a
    person who left NYA or is inactive at NYA; left out stays refused; no access ever."""
    from backend.store import PersonConflict

    pid = _proj(store)
    a = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    b = _kept(store, "bo.cy@nyase.com", "Bo Cy")
    c = _kept(store, "cy.dee@nyase.com", "Cy Dee")
    store.set_firm_status(b["id"], "left", expected_version=b["version"], by=FP_BY)
    store.set_firm_review([{"id": c["id"], "state": "excluded",
                            "version": store.firm_person(c["id"])["version"]}], by=FP_BY)
    e = store.assign_firm_person(pid, a["id"], "staff", by=FP_BY, inactive=True,
                                 initials="NR")
    assert (e["status"], e["initials"], e["role"]) == ("inactive", "NR", "staff")
    assert [x["action"] for x in store.list_audit(pid)[:3]] == [
        "person_inactivated", "person_initials_override", "member_added"]
    assert store.member_access(pid, "", ["ann.bee@nyase.com"]) == (None, False)
    f = store.assign_firm_person(pid, b["id"], "pm", by=FP_BY, inactive=True)
    assert (f["status"], f["initials"]) == ("former", "BC")
    assert store.member_access(pid, "", ["bo.cy@nyase.com"])[0] is None
    with pytest.raises(PersonConflict) as ex:
        store.assign_firm_person(pid, c["id"], "staff", by=FP_BY, inactive=True)
    assert ex.value.code == "person_left_out"
    # already listed: unchanged, nothing written
    n = len(store.list_audit(pid))
    again = store.assign_firm_person(pid, a["id"], "pm", by=FP_BY, inactive=True)
    assert (again["id"], again["role"], again["status"]) == (e["id"], "staff", "inactive")
    assert len(store.list_audit(pid)) == n
    with pytest.raises(ValueError):
        store.assign_firm_person(pid, a["id"], "staff", by=FP_BY, inactive=True,
                                 reactivate=True)


def test_upsert_member_email_not_in_firm_list_refused(store, clock):
    from backend.store import PersonConflict

    pid = _proj(store)
    with pytest.raises(PersonConflict) as e:
        store.upsert_member(pid, "new@nyase.com", "staff", FP_BY)
    assert e.value.code == "not_in_firm_list"
    assert store.list_members(pid) == [] and store.list_firm_people() == []
    # someone on the list (linked to Entra) is assigned through the old route
    _fp_refresh(store, [_eu(1)])
    m = store.upsert_member(pid, "USER1@nyase.com", "pm", FP_BY)
    assert (m["email"], m["role"], m["signIn"]) == ("user1@nyase.com", "pm", "invited")


def test_upsert_member_email_not_in_firm_list_admin_creates_manual_firm_person(store, clock):
    pid = _proj(store)
    m = store.upsert_member(pid, "new@nyase.com", "staff", FP_BY, name="New Person",
                            create_firm_person=True)
    p = _by_upn(store, "new@nyase.com")
    assert (p["source"], p["reviewState"], p["initials"], p["name"]) == (
        "manual", "kept", "NP", "New Person")
    assert (m["initials"], m["name"]) == ("NP", "New Person") and m["personId"]
    assert [a["action"] for a in _firm_audit(store)] == ["firm_person_added"]


def test_set_member_initials_sets_project_override_only(store, clock):
    from backend.store import InitialsTaken

    pa, pb = _proj(store, "pa", "Project A"), _proj(store, "pb", "Project B")
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    store.assign_firm_person(pa, p["id"], "staff", by=FP_BY)
    store.assign_firm_person(pb, p["id"], "staff", by=FP_BY)
    m = store.set_member_initials(pa, "ann.bee@nyase.com", "anb", FP_BY)
    assert m["initials"] == "ANB"
    assert store.firm_person(p["id"])["initials"] == "AB"
    assert _named(store, pb)["Ann Bee"]["initials"] == "AB"
    _kept(store, "cy.dee@nyase.com", "Cy Dee")  # CD NYA-wide, not on project A
    with pytest.raises(InitialsTaken) as e:
        store.set_member_initials(pa, "ann.bee@nyase.com", "cd", FP_BY)
    assert (e.value.holder, e.value.project) == ("Cy Dee (CD)", None)
    # the firm initials clear the override; ANB stays reserved for her
    store.set_member_initials(pa, "ann.bee@nyase.com", "ab", FP_BY)
    e = _named(store, pa)["Ann Bee"]
    assert (e["initials"], e["initialsOverride"], e["initialsHistory"]) == ("AB", False, ["ANB"])


# ------------------------------------------------------------------ the heal

def test_list_directory_heals_member_without_row(store, clock):
    """Old code's invites written after migration 25 (no firm link, no staff row): linked to the
    person signed in with that object id, else a new firm person (kept, source member)."""
    pid = _proj(store)
    _fp_refresh(store, [_eu(1)])
    known = _by_upn(store, "user1@nyase.com")
    _put_member(store, pid, "x1@nyase.com", oid=_oid(1).upper(), name="Ada Example1",
                at=clock())
    _put_member(store, pid, "new.person@nyase.com", name="New Person", at=clock())
    assert store.people_backfill_gaps()["unlinked"] == 2
    people = _named(store, pid)
    assert set(people) == {"Ada Example1", "New Person"}
    assert all(p["kind"] == "staff" and not p["memberRowMissing"] for p in people.values())
    firm, links, *_ = _ppl(store)
    assert links[(pid, "x1@nyase.com")] == known["id"]
    newp = firm[links[(pid, "new.person@nyase.com")]]
    assert (newp["source"], newp["review"], newp["upn"]) == (
        "member", "kept", "new.person@nyase.com")
    assert store.people_backfill_gaps() == {"unlinked": 0, "noDirectoryRow": 0,
                                            "initialsNotReserved": 0}
    assert len(store.list_firm_people()) == 2


def test_heal_links_old_invite_to_signed_in_person(store, clock):
    pid = _proj(store)
    _fp_refresh(store, [_eu(1)])
    _put_member(store, pid, "user1@nyase.com", at=clock())  # invited by old code, no oid
    (p,) = store.list_directory(pid)
    assert p["name"] == "Ada Example1"
    assert len(store.list_firm_people()) == 1  # no second firm person


def test_heal_reports_initials_clash(store, clock):
    """R3.3: old code gave a member initials an outside person holds: both listed, both
    flagged, the member shows no initials (never an unreserved value), nothing dropped."""
    pid = _proj(store)
    _put_outside(store, pid, "a" * 12, "Eric Snow", "ES", at=clock())
    _put_member(store, pid, "es@nyase.com", name="Eleanor Siow", initials="ES", at=clock())
    people = _named(store, pid)
    assert set(people) == {"Eric Snow", "Eleanor Siow"}
    assert (people["Eleanor Siow"]["initials"], people["Eleanor Siow"]["initialsConflict"]) == (
        "", True)
    assert (people["Eric Snow"]["initials"], people["Eric Snow"]["initialsConflict"]) == (
        "ES", True)
    assert _named(store, pid) == people  # a second read succeeds and changes nothing
    assert store.people_backfill_gaps()["initialsNotReserved"] == 1
    # a PM picks project-only initials: the flag clears
    e = store.set_directory_initials(pid, people["Eleanor Siow"]["id"], "ESW",
                                     expected_version=people["Eleanor Siow"]["version"], by=FP_BY)
    assert (e["initials"], e["initialsConflict"]) == ("ESW", False)
    assert not _named(store, pid)["Eric Snow"]["initialsConflict"]


@pytest.mark.db
def test_heal_initials_clash_commits_and_flags(pg_store, clock):
    """R3.3 under the deferred initials foreign keys: the heal commits, the member's override
    stays NULL and the wanted value is in `conflict_initials`."""
    store = pg_store
    pid = _proj(store)
    _put_outside(store, pid, "b" * 12, "Ann Brown", "AB", at=clock())
    _put_member(store, pid, "m@nyase.com", name="Mo Bee", initials="AB", at=clock())
    for _ in range(2):
        people = _named(store, pid)
        assert people["Mo Bee"]["initialsConflict"] and people["Ann Brown"]["initialsConflict"]
    _firm, links, staff, *_ = _ppl(store)
    row = staff[(pid, links[(pid, "m@nyase.com")])]
    assert (row["override"], row["conflict"]) == (None, "AB")


def test_list_directory_keeps_member_without_member_row(store, clock):
    pid = _proj(store)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    _drop_member_raw(store, pid, "ann.bee@nyase.com")  # old code's hard delete
    (e,) = store.list_directory(pid)
    assert (e["memberRowMissing"], e["status"], e["name"], e["initials"]) == (
        True, "inactive", "Ann Bee", "AB")


def test_effective_initials_reserved_after_heal(store, clock):
    """R3.2: P invited-only in B without initials, firm initials ES from A, ES held in B by Ed:
    after the migration P shows nothing (flagged); after the first heal, a derived
    project-only override. Never two ES in B."""
    t0 = clock()
    for pid, name in (("pa", "Project A"), ("pb", "Project B")):
        _proj(store, pid, name)
    _put_member(store, "pa", "es@nyase.com", oid=_oid(1), name="Eleanor Siow", initials="ES",
                at=t0)
    _put_member(store, "pb", "es@nyase.com", name="Eleanor Siow", at=t0)
    _put_member(store, "pb", "ed@nyase.com", name="Ed Smith", initials="ES",
                at=t0 + timedelta(minutes=1))
    _migrate_25(store)
    _firm, links, staff, *_ = _ppl(store)
    p_row = staff[("pb", links[("pb", "es@nyase.com")])]
    assert (p_row["override"], p_row["conflict"]) == (None, "ES")
    people = _named(store, "pb")
    assert people["Ed Smith"]["initials"] == "ES"
    assert (people["Eleanor Siow"]["initials"], people["Eleanor Siow"]["initialsOverride"],
            people["Eleanor Siow"]["initialsConflict"]) == ("ESI", True, False)
    assert _named(store, "pa")["Eleanor Siow"]["initials"] == "ES"
    assert store.people_backfill_gaps()["initialsNotReserved"] == 0


def test_outside_person_cannot_take_staff_effective_initials(store, clock):
    from backend.store import InitialsTaken

    pid = _proj(store)
    p = _kept(store, "es@nyase.com", "Eleanor Siow")
    store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    e = store.add_directory_person(pid, "outside_person", name="Ed Smith", by=FP_BY)
    assert e["initials"] not in ("", "ES")
    with pytest.raises(InitialsTaken) as ex:
        store.add_directory_person(pid, "outside_person", name="Ed Stone", initials="es",
                                   by=FP_BY)
    assert (ex.value.holder, ex.value.project) == ("Eleanor Siow (ES)", "Project J")


# ------------------------------------------------------------------ outside people, companies

def test_add_outside_person_and_company_default_initials(store, clock):
    from backend.people_directory import PersonInputError

    pid = _proj(store)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", company="Acme",
                                   email="SP@acme.com", by=FP_BY)
    assert (a["kind"], a["name"], a["initials"], a["company"], a["email"], a["status"]) == (
        "outside_person", "Side Plate", "SP", "Acme", "sp@acme.com", "active")
    assert (a["role"], a["signIn"], a["firmPersonId"], a["firmStatus"]) == (
        None, None, None, None)
    c = store.add_directory_person(pid, "company", name="SCHUFF", by=FP_BY)
    assert c["initials"] == "SCHUFF"
    c2 = store.add_directory_person(pid, "company", name="Side Pieces", by=FP_BY)
    assert c2["initials"] not in ("", "SP")
    assert store.list_audit(pid)[0]["detail"] == {"person": c2["id"], "kind": "company",
                                                  "initials": c2["initials"]}
    for kind, kw, code in (("staff", {}, "kind_not_allowed"),
                           ("outside_person", {"name": " "}, "name_required"),
                           ("company", {"email": "x@y.com"}, "field_not_allowed")):
        with pytest.raises(PersonInputError) as e:
            store.add_directory_person(pid, kind, **{"name": "Zed", **kw}, by=FP_BY)
        assert e.value.code == code
    with pytest.raises(KeyError):
        store.add_directory_person("nope-1", "company", name="HDR", by=FP_BY)


def test_initials_reserved_across_kinds_and_time(store, clock):
    from backend.store import InitialsTaken

    pid = _proj(store)
    es = _kept(store, "es@nyase.com", "Eleanor Siow")
    store.assign_firm_person(pid, es["id"], "staff", by=FP_BY)
    snow = store.add_directory_person(pid, "outside_person", name="Eric Snow", by=FP_BY)
    assert snow["initials"] == "ESN"
    es = store.set_firm_person(es["id"], expected_version=es["version"], by=FP_BY,
                               initials="ESI")
    # ES stays hers: nobody else takes it here
    with pytest.raises(InitialsTaken):
        store.add_directory_person(pid, "outside_person", name="Ed Sun", initials="ES",
                                   by=FP_BY)
    with pytest.raises(InitialsTaken):
        store.set_directory_initials(pid, snow["id"], "ES", expected_version=snow["version"],
                                     by=FP_BY)
    assert _named(store, pid)["Eleanor Siow"]["initials"] == "ESI"
    # she can take it back
    store.set_firm_person(es["id"], expected_version=es["version"], by=FP_BY, initials="ES")
    assert {n: p["initials"] for n, p in _named(store, pid).items()} == {
        "Eleanor Siow": "ES", "Eric Snow": "ESN"}


@pytest.mark.db
def test_concurrent_adds_get_distinct_initials(pg_store, clock):
    from backend import pg_store as pg_store_mod

    pid = _proj(pg_store)
    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    out, errors = [], []

    def add(s, name):
        try:
            barrier.wait(timeout=20)
            out.append(s.add_directory_person(pid, "outside_person", name=name, by=FP_BY))
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    threads = [threading.Thread(target=add, args=a)
               for a in ((pg_store, "Eleanor Siow"), (second, "Eric Song"))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors and len(out) == 2
    assert len({p["initials"] for p in out}) == 2


def test_add_duplicate_name_needs_confirm(store, clock):
    from backend.store import PersonConflict

    pid = _proj(store)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", company="Acme",
                                   by=FP_BY)
    with pytest.raises(PersonConflict) as e:
        store.add_directory_person(pid, "outside_person", name=" side  PLATE ", company="ACME",
                                   by=FP_BY)
    assert e.value.code == "person_exists" and e.value.person["id"] == a["id"]
    b = store.add_directory_person(pid, "outside_person", name="Side Plate", company="Acme",
                                   by=FP_BY, confirm_duplicate=True)
    assert b["id"] != a["id"] and b["initials"] != "SP"
    store.add_directory_person(pid, "outside_person", name="Side Plate", company="Beta",
                               by=FP_BY)  # another company: not a duplicate
    assert len(store.list_directory(pid)) == 3


def test_update_person_stale_version(store, clock):
    from backend.people_directory import PersonInputError
    from backend.store import StalePerson

    pid = _proj(store)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", company="Acme",
                                   by=FP_BY)
    a2 = store.update_directory_person(pid, a["id"], expected_version=a["version"], by=FP_BY,
                                       company="Beta")
    assert (a2["company"], a2["version"]) == ("Beta", a["version"] + 1)
    assert store.list_audit(pid)[0]["detail"] == {"person": a["id"], "kind": "outside_person",
                                                  "fields": ["company"]}
    n = len(store.list_audit(pid))
    with pytest.raises(StalePerson) as e:
        store.update_directory_person(pid, a["id"], expected_version=a["version"], by=FP_BY,
                                      name="Other")
    assert e.value.current["company"] == "Beta" and len(store.list_audit(pid)) == n
    same = store.update_directory_person(pid, a["id"], expected_version=None, by=FP_BY,
                                         company="Beta")
    assert same["version"] == a2["version"] and len(store.list_audit(pid)) == n
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    s = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    with pytest.raises(PersonInputError) as e:
        store.update_directory_person(pid, s["id"], expected_version=None, by=FP_BY, name="X")
    assert e.value.code == "staff_fields_on_firm_list"
    with pytest.raises(KeyError):
        store.update_directory_person(pid, "f" * 12, expected_version=None, by=FP_BY, name="X")


def test_set_directory_active_round_trip_audited(store, clock):
    from backend.store import StalePerson

    pid = _proj(store)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", by=FP_BY)
    x = store.set_directory_active(pid, a["id"], False, expected_version=a["version"],
                                   by="pm@nyase.com")
    assert (x["status"], x["inactiveBy"], x["version"]) == (
        "inactive", "pm@nyase.com", a["version"] + 1)
    entry = store.list_audit(pid)[0]
    assert (entry["action"], entry["detail"]) == (
        "person_inactivated", {"person": a["id"], "kind": "outside_person", "initials": "SP"})
    n = len(store.list_audit(pid))
    store.set_directory_active(pid, a["id"], False, expected_version=None, by=FP_BY)  # no-op
    assert len(store.list_audit(pid)) == n
    with pytest.raises(StalePerson):
        store.set_directory_active(pid, a["id"], True, expected_version=a["version"], by=FP_BY)
    y = store.set_directory_active(pid, a["id"], True, expected_version=x["version"], by=FP_BY)
    assert (y["status"], y["inactiveAt"], y["inactiveBy"]) == ("active", None, "")
    assert store.list_audit(pid)[0]["action"] == "person_reactivated"


def test_inactive_person_keeps_initials_reserved(store, clock):
    from backend.store import InitialsTaken

    pid = _proj(store)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", by=FP_BY)
    store.set_directory_active(pid, a["id"], False, expected_version=None, by=FP_BY)
    b = store.add_directory_person(pid, "outside_person", name="Sam Pike", by=FP_BY)
    assert b["initials"] not in ("SP", "")
    with pytest.raises(InitialsTaken) as e:
        store.add_directory_person(pid, "outside_person", name="Sue Park", initials="SP",
                                   by=FP_BY)
    assert e.value.holder == "Side Plate (SP)"


def test_directory_writes_do_not_move_view_generation(store, clock):
    pid = _proj(store)
    before = store.view_generation(pid)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    a = store.add_directory_person(pid, "outside_person", name="Side Plate", by=FP_BY)
    a = store.update_directory_person(pid, a["id"], expected_version=None, by=FP_BY,
                                      company="Acme")
    store.set_directory_initials(pid, a["id"], "SPX", expected_version=None, by=FP_BY)
    store.set_directory_active(pid, e["id"], False, expected_version=None, by=FP_BY)
    store.assign_firm_person(pid, p["id"], "pm", by=FP_BY, reactivate=True)
    store.set_member_initials(pid, "ann.bee@nyase.com", "ANB", FP_BY)
    store.fill_member_name(pid, "ann.bee@nyase.com", "Ann Bee", FP_BY)
    store.member_access(pid, _oid(7), {"ann.bee@nyase.com"}, "Ann Bee")
    store.remove_member(pid, "ann.bee@nyase.com", FP_BY)
    store.list_directory(pid)
    store.directory_labels(pid, [e["id"], a["id"]])
    store.directory_person(pid, a["id"])
    store.people_stamp(pid)
    store.list_members(pid)
    store.memberships(_oid(7), {"ann.bee@nyase.com"})
    store.firm_left(_oid(7), {"ann.bee@nyase.com"})
    assert store.view_generation(pid) == before


def test_directory_labels(store, clock):
    pid = _proj(store)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    c = store.add_directory_person(pid, "company", name="HDR", by=FP_BY)
    store.set_directory_active(pid, c["id"], False, expected_version=None, by=FP_BY)
    assert store.directory_labels(pid, [e["id"], c["id"], "f" * 12, ""]) == {
        e["id"]: {"label": "Ann Bee (AB)", "initials": "AB", "status": "active"},
        c["id"]: {"label": "HDR", "initials": "HDR", "status": "inactive"}}
    assert store.directory_labels(pid, []) == {}
    store.set_firm_status(p["id"], "left", expected_version=p["version"], by=FP_BY)
    assert store.directory_labels(pid, [e["id"]])[e["id"]]["status"] == "former"


@pytest.mark.db
def test_directory_labels_one_query(pg_store, clock, monkeypatch):
    import psycopg

    pid = _proj(pg_store)
    ids = [pg_store.add_directory_person(pid, "outside_person", name=f"Person {c}", by=FP_BY)["id"]
           for c in "ABCDE"]
    executed = []
    real = psycopg.Connection.execute

    def counting(self, query, *a, **kw):
        executed.append(str(query))
        return real(self, query, *a, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", counting)
    labels = pg_store.directory_labels(pid, ids)
    monkeypatch.undo()
    assert len(labels) == 5
    assert len([q for q in executed if "directory_people" in q]) == 1


def test_unregister_existing_refuses_with_directory_people(store, clock, rfi_factory):
    _legacy(store, clock, rfi_factory)
    store.register_existing(LEGACY, "Hospital", "admin@nya.com", {})
    store.add_directory_person(LEGACY, "company", name="HDR", by="admin@nya.com")
    with pytest.raises(ValueError, match="has people"):
        store.unregister_existing(LEGACY, "admin@nya.com")
    assert store.get_project(LEGACY) is not None


# ------------------------------------------------------------------ access

def test_inactive_member_has_no_role(store, clock):
    pid = _proj(store)
    store.upsert_member(pid, "a@nyase.com", "pm", FP_BY, create_firm_person=True)
    assert store.member_access(pid, _oid(1), {"a@nyase.com"}) == ("pm", False)
    store.remove_member(pid, "a@nyase.com", FP_BY)
    assert store.member_access(pid, _oid(1), {"a@nyase.com"}) == (None, False)
    assert store.member_role(pid, _oid(1), {"a@nyase.com"}) is None
    assert store.memberships(_oid(1), {"a@nyase.com"}) == {}


def test_firm_inactive_member_has_no_role_on_any_project(store, clock):
    pa, pb = _proj(store, "pa", "Project A"), _proj(store, "pb", "Project B")
    p = _kept(store, "a@nyase.com", "Ann Bee")
    store.assign_firm_person(pa, p["id"], "pm", by=FP_BY)
    store.assign_firm_person(pb, p["id"], "staff", by=FP_BY)
    assert store.memberships(_oid(1), {"a@nyase.com"}) == {"pa": "pm", "pb": "staff"}
    store.set_firm_status(p["id"], "inactive", expected_version=p["version"], by=FP_BY)
    for pid in (pa, pb):
        assert store.member_access(pid, _oid(1), {"a@nyase.com"}) == (None, False)
    assert store.memberships(_oid(1), {"a@nyase.com"}) == {}
    assert store.firm_left(_oid(1), {"a@nyase.com"}) is False


def test_left_member_has_no_role_anywhere(store, clock):
    pa, pb = _proj(store, "pa", "Project A"), _proj(store, "pb", "Project B")
    p = _kept(store, "a@nyase.com", "Ann Bee")
    store.assign_firm_person(pa, p["id"], "pm", by=FP_BY)
    assert store.member_access(pa, _oid(1), {"a@nyase.com"}) == ("pm", False)  # links oid 1
    p = store.firm_person(p["id"])
    store.set_firm_status(p["id"], "left", expected_version=p["version"], by=FP_BY)
    assert store.member_access(pa, _oid(1), {"a@nyase.com"}) == (None, True)
    assert store.member_access(pb, _oid(1), {"a@nyase.com"}) == (None, True)
    assert store.memberships(_oid(1), {"a@nyase.com"}) == {}
    assert store.firm_left(_oid(1), set()) is True


def test_member_access_nonmember_left_returns_none_true(store, clock):
    """An env Admin / Principal who left: no member row anywhere, still `left` (S2)."""
    pid = _proj(store)
    _fp_refresh(store, [_eu(1)])
    p = _by_upn(store, "user1@nyase.com")
    store.set_firm_status(p["id"], "left", expected_version=p["version"], by=FP_BY)
    assert store.member_access(pid, _oid(1), {"user1@nyase.com"}) == (None, True)
    assert store.member_access(pid, _oid(9), {"nobody@nyase.com"}) == (None, False)
    assert store.member_access("nope-1", _oid(1), set()) == (None, True)


def test_member_access_left_matches_email_only_without_oid(store, clock):
    """UPN re-use: a left row with oid 1 and UPN x; a new hire (oid 2) signing in as x is not
    left. A left row without an oid is matched by email."""
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    assert store.firm_left(_oid(2), {"x@nyase.com"}) is False
    assert store.firm_left(_oid(1), set()) is True
    y = _kept(store, "y@nyase.com", "Yan Moss")
    store.set_firm_status(y["id"], "left", expected_version=y["version"], by=FP_BY)
    assert store.firm_left(_oid(3), {"Y@nyase.com"}) is True
    assert store.firm_left("", {"y@nyase.com"}) is True


def test_member_access_oid_case_insensitive(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "a@nyase.com", oid=_oid(5).upper(), name="Ann Bee", initials="AB",
                at=clock())
    _migrate_25(store)
    assert store.member_access(pid, _oid(5).upper(), set()) == ("staff", False)
    assert store.member_access(pid, _oid(5), set()) == ("staff", False)
    assert store.memberships(_oid(5).upper(), set()) == {pid: "staff"}


@pytest.mark.db
def test_member_access_single_query(pg_store, clock, monkeypatch):
    import psycopg

    pid = _proj(pg_store)
    p = _kept(pg_store, "a@nyase.com", "Ann Bee")
    pg_store.assign_firm_person(pid, p["id"], "pm", by=FP_BY)
    assert pg_store.member_access(pid, _oid(1), {"a@nyase.com"}, "Ann Bee") == ("pm", False)
    executed = []
    real = psycopg.Connection.execute

    def counting(self, query, *a, **kw):
        executed.append(str(query))
        return real(self, query, *a, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", counting)
    assert pg_store.member_access(pid, _oid(1), {"a@nyase.com"}, "Ann Bee") == ("pm", False)
    monkeypatch.undo()
    assert len([q for q in executed if "project_members" in q or "firm_people" in q]) == 1


def test_memberships_skip_inactive_and_firm_inactive(store, clock):
    pa, pb, pc = (_proj(store, f"p{c}", f"Project {c}") for c in "abc")
    p = _kept(store, "a@nyase.com", "Ann Bee")
    q = _kept(store, "q@nyase.com", "Quin Roe")
    e = store.assign_firm_person(pa, p["id"], "pm", by=FP_BY)
    store.assign_firm_person(pb, p["id"], "staff", by=FP_BY)
    store.assign_firm_person(pc, q["id"], "staff", by=FP_BY)
    store.set_directory_active(pa, e["id"], False, expected_version=None, by=FP_BY)
    assert store.memberships(_oid(1), {"a@nyase.com"}) == {"pb": "staff"}
    store.set_firm_status(q["id"], "inactive", expected_version=q["version"], by=FP_BY)
    assert store.memberships(_oid(2), {"q@nyase.com"}) == {}


def test_member_access_and_firm_left_do_not_move_view_generation(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "a@nyase.com", at=clock())  # old-code invite: the fill heals it
    before = store.view_generation(pid)
    assert store.member_access(pid, _oid(1), {"a@nyase.com"}, "Ann Bee") == ("staff", False)
    store.firm_left(_oid(1), {"a@nyase.com"})
    store.memberships(_oid(1), {"a@nyase.com"})
    assert store.view_generation(pid) == before


def test_sign_in_derives_firm_initials_for_member_without_directory_row(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "es@nyase.com", at=clock())  # no link, no row, no name
    assert store.member_access(pid, _oid(1), {"es@nyase.com"}, "Eleanor Siow") == (
        "staff", False)
    (e,) = store.list_directory(pid)
    assert (e["name"], e["initials"], e["signIn"], e["initialsOverride"]) == (
        "Eleanor Siow", "ES", "signed_in", False)
    p = store.firm_person(e["firmPersonId"])
    assert (p["initials"], p["linked"]) == ("ES", True)
    assert _member_oid(store, pid, "es@nyase.com") == _oid(1)


def test_sign_in_name_fill_audits_initials(store, clock):
    pid = _proj(store)
    store.upsert_member(pid, "es@nyase.com", "staff", FP_BY, create_firm_person=True)
    store.member_access(pid, _oid(1), {"es@nyase.com"}, "Eleanor Siow")
    entry = store.list_audit(pid)[0]
    assert (entry["action"], entry["by"], entry["detail"]) == (
        "member_name_filled", "es@nyase.com",
        {"email": "es@nyase.com", "nameSet": True, "initials": "ES"})
    n = len(store.list_audit(pid))
    store.member_access(pid, _oid(1), {"es@nyase.com"}, "Someone Else")  # never again
    assert len(store.list_audit(pid)) == n


def test_sign_in_derived_initials_skip_reserved(store, clock):
    """An outside person holds ES in the project: member Eleanor Siow gets ESI NYA-wide."""
    pid = _proj(store)
    store.add_directory_person(pid, "outside_person", name="Ed Sun", initials="ES", by=FP_BY)
    store.upsert_member(pid, "es@nyase.com", "staff", FP_BY, create_firm_person=True)
    store.member_access(pid, _oid(1), {"es@nyase.com"}, "Eleanor Siow")
    e = _named(store, pid)["Eleanor Siow"]
    assert (e["initials"], e["initialsOverride"]) == ("ESI", False)
    assert store.firm_person(e["firmPersonId"])["initials"] == "ESI"


# ------------------------------------------------------------------ identity (R3.1, R3.4, S9)

def test_new_hire_with_reused_upn_of_left_unsigned_person_not_locked_out_after_refresh(
        store, clock):
    from backend.store import PersonConflict

    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", name="Old Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    assert store.member_access(pid, _oid(1), {"x@nyase.com"}) == (None, True)  # 403 for now
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])  # adds the new hire, blocks the old row
    new = next(p for p in store.list_firm_people() if p["id"] != old["id"])
    assert new["reviewState"] == "new"
    (m_old,) = store.list_members(pid)
    assert m_old["addressable"] is False and not m_old["email"].startswith("former:")
    with pytest.raises(PersonConflict) as e:  # the old route cannot address the retired row
        store.set_member_initials(pid, "x@nyase.com", "OH", FP_BY)
    assert e.value.code == "member_not_addressable"
    assert store.member_access(pid, _oid(1), {"x@nyase.com"}) == (None, False)
    new = _keep(store, new)
    store.assign_firm_person(pid, new["id"], "staff", by=FP_BY)
    assert store.member_access(pid, _oid(1), {"x@nyase.com"}) == ("staff", False)
    members = store.list_members(pid)
    assert len(members) == 2 and len(store.list_directory(pid)) == 2
    assert all(not m["email"].startswith(("former:", "oid:", "fp:")) for m in members)


def test_sign_in_never_binds_oid_to_other_firm_persons_member_row(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", name="Former Holder", at=clock())
    _migrate_25(store)  # the former holder: no object id, not left
    _fp_refresh(store, [_eu(1, upn="y@nyase.com")], complete=False)  # the new hire's own row
    assert store.member_access(pid, _oid(1), {"x@nyase.com", "y@nyase.com"}) == (None, False)
    assert _member_oid(store, pid, "x@nyase.com") is None
    assert store.memberships(_oid(1), {"x@nyase.com"}) == {}


def test_new_hire_not_refused_by_former_invite_row(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", name="Former Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    _fp_refresh(store, [_eu(2, upn="z@nyase.com")], complete=False)
    assert store.member_access(pid, _oid(2), {"x@nyase.com", "z@nyase.com"}) == (None, False)
    assert store.firm_left(_oid(2), {"x@nyase.com"}) is False


def test_email_match_skips_link_blocked_rows(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", name="Old Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])  # blocks the old row
    # a third account signing in with that email: neither left nor a member through it
    assert store.firm_left(_oid(9), {"x@nyase.com"}) is False
    assert store.member_access(pid, _oid(9), {"x@nyase.com"}) == (None, False)
    assert store.find_firm_person(oid=_oid(9), emails=["x@nyase.com"]) is None


def test_member_access_matches_firm_person_id_of_token_oid(store, clock):
    pid = _proj(store)
    _fp_refresh(store, [_eu(1)])
    p = _keep(store, _by_upn(store, "user1@nyase.com"))
    store.assign_firm_person(pid, p["id"], "pm", by=FP_BY)
    assert store.member_access(pid, _oid(1), set()) == ("pm", False)  # no email in the token
    assert store.memberships(_oid(1), set()) == {pid: "pm"}
    assert _member_oid(store, pid, "user1@nyase.com") == _oid(1)  # filled at first sign-in


def test_fp_key_member_signs_in_by_email(store, clock):
    """R3.4: the member key is not the sign-in email; the firm row's email is."""
    pid = _proj(store)
    p = _kept(store, "alias@nyase.com", "Ann Bee")
    store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    _set_firm_raw(store, p["id"], upn="real@nyase.com", email="real@nyase.com")
    assert store.member_access(pid, _oid(4), {"real@nyase.com"}) == ("staff", False)
    assert store.memberships(_oid(4), {"real@nyase.com"}) == {pid: "staff"}


def test_assign_reused_upn_on_project_of_former_holder(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", oid=_oid(1), name="Former Holder", at=clock())
    _migrate_25(store)
    _firm, links, *_ = _ppl(store)
    old_id = links[(pid, "x@nyase.com")]
    old = store.firm_person(old_id)
    store.set_firm_status(old_id, "left", expected_version=old["version"], by=FP_BY)
    _fp_refresh(store, [_eu(2, upn="x@nyase.com")], complete=False)
    new = _keep(store, next(p for p in store.list_firm_people() if p["id"] != old_id))
    e = store.assign_firm_person(pid, new["id"], "staff", by=FP_BY)
    _firm, links, staff, *_ = _ppl(store)
    old_did = staff[(pid, old_id)]["id"]
    assert links[(pid, "x@nyase.com")] == new["id"]
    assert links[(pid, "former:" + old_did)] == old_id
    assert {p["id"] for p in store.list_directory(pid)} == {e["id"], old_did}
    assert ("member_key_retired", {"person": old_did}) in [
        (a["action"], a["detail"]) for a in store.list_audit(pid)]
    assert all(not m["email"].startswith("former:") for m in store.list_members(pid))
    assert store.member_access(pid, _oid(2), {"x@nyase.com"}) == ("staff", False)
    assert store.member_access(pid, _oid(1), {"x@nyase.com"}) == (None, True)


def test_list_members_never_returns_synthetic_key(store, clock):
    pid = _proj(store)
    _put_member(store, pid, "x@nyase.com", name="Old Holder", at=clock())
    _migrate_25(store)
    old = _by_upn(store, "x@nyase.com")
    store.set_firm_status(old["id"], "left", expected_version=old["version"], by=FP_BY)
    _fp_refresh(store, [_eu(1, upn="x@nyase.com")])
    for m in store.list_members(pid):
        assert "@" in m["email"] or m["email"] == ""
        assert not m["email"].startswith(("former:", "oid:", "fp:"))


def test_no_synthetic_member_key_literals_in_backend():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "backend"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert '"oid:"' not in text and '"fp:"' not in text, path


def test_sign_in_relinks_csv_oid(store, clock):
    """S9: a users-file row whose object id differs from the token's (same UPN, no row holds
    the token's) is re-linked at sign-in; Graph / token / backfill links never are."""
    pid = _proj(store)
    _fp_refresh(store, [_eu(1)], source="csv")
    p = _keep(store, _by_upn(store, "user1@nyase.com"))
    store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    assert store.member_access(pid, _oid(9), {"user1@nyase.com"}) == ("staff", False)
    firm, *_ = _ppl(store)
    assert (firm[p["id"]]["oid"], firm[p["id"]]["oid_source"]) == (_oid(9), "token")
    assert ("firm_person_relinked", {"person": p["id"], "via": "sign_in"}) in [
        (a["action"], a["detail"]) for a in _firm_audit(store)]
    # now token-linked: a different account with that UPN is not re-linked
    assert store.member_access(pid, _oid(8), {"user1@nyase.com"}) == (None, False)
    assert _ppl(store)[0][p["id"]]["oid"] == _oid(9)


def test_people_stamp_moves_on_rename_and_status(store, clock):
    pid = _proj(store)
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    e = store.assign_firm_person(pid, p["id"], "staff", by=FP_BY)
    s0 = store.people_stamp(pid)
    assert store.people_stamp(pid) == s0
    store.member_access(pid, _oid(1), {"ann.bee@nyase.com"})
    p = store.firm_person(p["id"])
    store.list_directory(pid)
    s1 = store.people_stamp(pid)
    store.set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                          name_override="Ann B. Bee")
    s2 = store.people_stamp(pid)
    assert s2 != s1
    store.set_directory_active(pid, e["id"], False, expected_version=None, by=FP_BY)
    s3 = store.people_stamp(pid)
    assert s3 != s2
    assert store.people_stamp(pid) == s3


# ------------------------------------------------------------------ locks (R2.5, R3.5)

def test_lock_initials_only_in_lock_people():
    """R2.5 / R3.5: `_lock_initials` is called only inside `_lock_people`, and every public
    Postgres method that writes people takes `_lock_people` (directly or through the heal)
    before its first such write."""
    import ast
    import inspect
    import textwrap

    from backend import pg_store as pg_store_mod

    src = inspect.getsource(pg_store_mod)
    tree = ast.parse(src)
    callers = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call)                         and getattr(node.func, "attr", "") == "_lock_initials":
                    callers.add(fn.name)
    assert callers == {"_lock_people"}
    writers = ("UPDATE firm_people", "INSERT INTO firm_people", "_insert_firm_person(",
               "_set_firm_initials(", "_ensure_member_rows(", "_assign(", "_fill_name(",
               "_set_staff_override(", "_set_active(", "_sign_in_fill(", "_apply_plan(",
               "INSERT INTO directory_people", "INSERT INTO directory_initials",
               "_reserve(", "_retire_blocked_keys(", "_bump(")
    cls = pg_store_mod.PostgresStore
    # helpers that take `_lock_people` first themselves (checked here) count as the lock
    delegates = ("_sign_in_fill", "_apply_plan", "_heal_if_due")
    for name in delegates:
        body = inspect.getsource(getattr(cls, name)).split(chr(10), 1)[1]  # without the def line
        lock = body.find("_lock_people(")
        hits = [body.find(w) for w in writers if body.find(w) >= 0]
        assert lock >= 0 and (not hits or lock < min(hits)), name
    checked = []
    for name, fn in vars(cls).items():
        if name.startswith("_") or not callable(fn):
            continue
        body = textwrap.dedent(inspect.getsource(fn))
        hits = [body.find(w) for w in writers if body.find(w) >= 0]
        if not hits:
            continue
        locks = [body.find(t + "(") for t in ("_lock_people", *delegates)]
        assert any(i >= 0 for i in locks), name
        assert min(i for i in locks if i >= 0) <= min(hits), name
        checked.append(name)
    assert {"assign_firm_person", "upsert_member", "set_firm_review", "set_firm_status",
            "set_firm_person", "add_firm_person_manual", "resolve_firm_link",
            "add_directory_person", "set_directory_active"} <= set(checked)


@pytest.mark.db
def test_leave_out_and_assign_race_one_refused(pg_store, clock):
    """C4: an Admin leaving a new person out and a PM assigning them at once: exactly one of
    the two is refused, never both committed."""
    from backend import pg_store as pg_store_mod
    from backend.store import PersonConflict

    pid = _proj(pg_store)
    _fp_refresh(pg_store, [_eu(1)])
    p = _by_upn(pg_store, "user1@nyase.com")
    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    codes, errors = [], []

    def run(fn):
        try:
            barrier.wait(timeout=20)
            fn()
            codes.append("ok")
        except PersonConflict as e:
            codes.append(e.code)
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    threads = [
        threading.Thread(target=run, args=(lambda: pg_store.set_firm_review(
            [{"id": p["id"], "state": "excluded", "version": p["version"]}], by=FP_BY),)),
        threading.Thread(target=run, args=(lambda: second.assign_firm_person(
            pid, p["id"], "staff", by="pm@nyase.com"),))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors
    assert sorted(codes) in (["ok", "person_left_out"], ["ok", "person_on_projects"])
    state = pg_store.firm_person(p["id"])
    assert (state["reviewState"] == "excluded") == (state["projects"] == [])


@pytest.mark.db
def test_firm_and_outside_initials_never_collide_concurrently(pg_store, clock):
    """A kept person on the project deriving "AB" at sign-in while a PM adds outside "Ann
    Brown" there: different initials, whichever runs first."""
    from backend import pg_store as pg_store_mod

    store = pg_store
    pid = _proj(store)
    _put_member(store, pid, "ab@nyase.com", at=clock())  # kept on the list, no name yet
    _migrate_25(store)
    second = pg_store_mod.PostgresStore(store._pool, now=clock, box=store._box)
    barrier = threading.Barrier(2)
    errors = []

    def run(fn):
        try:
            barrier.wait(timeout=20)
            fn()
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    threads = [
        threading.Thread(target=run, args=(lambda: store.fill_member_name(
            pid, "ab@nyase.com", "Ann Bell", "cli@nyase.com"),)),
        threading.Thread(target=run, args=(lambda: second.add_directory_person(
            pid, "outside_person", name="Ann Brown", by="pm@nyase.com"),))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not errors
    shown = {p["name"]: p["initials"] for p in store.list_directory(pid)}
    assert set(shown) == {"Ann Bell", "Ann Brown"} and "" not in shown.values()
    assert shown["Ann Bell"] != shown["Ann Brown"]


@pytest.mark.db
def test_lock_order_no_deadlock_initials_and_assignment(pg_store, clock):
    """R2.5: a sign-in fill, a firm initials change and an assignment of the same person run at
    once: all finish, no DeadlockDetected."""
    from backend import pg_store as pg_store_mod

    store = pg_store
    pa, pb, pc = (_proj(store, f"p{c}", f"Project {c}") for c in "abc")
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    store.assign_firm_person(pa, p["id"], "staff", by=FP_BY)
    store.assign_firm_person(pb, p["id"], "staff", by=FP_BY)
    _put_member(store, pa, "nameless@nyase.com", at=clock())
    store.list_directory(pa)
    stores = [pg_store_mod.PostgresStore(store._pool, now=clock, box=store._box)
              for _ in range(3)]
    barrier = threading.Barrier(3)
    errors = []

    def run(fn):
        try:
            barrier.wait(timeout=20)
            fn()
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    jobs = [lambda: stores[0].member_access(pa, _oid(3), {"nameless@nyase.com"}, "Zed Quill"),
            lambda: stores[1].set_firm_person(p["id"], expected_version=p["version"], by=FP_BY,
                                              initials="ANB"),
            lambda: stores[2].assign_firm_person(pc, p["id"], "pm", by=FP_BY)]
    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=20)
    assert not any(th.is_alive() for th in threads)
    assert not errors, errors
    assert {n: x["initials"] for n, x in _named(store, pc).items()} == {"Ann Bee": "ANB"}


@pytest.mark.db
@pytest.mark.timing
def test_member_access_under_3ms_p95(pg_store, clock):
    """One statement per request: 500 members of a project, 2,000 NYA people."""
    store = pg_store
    pid = _proj(store)
    users = [_eu(n) for n in range(1, 2001)]
    _fp_refresh(store, users)
    with store._pool.connection() as conn:
        conn.cursor().executemany(
            "INSERT INTO project_members (project_id, user_key, entra_oid, display_name, role,"
            " added_at, added_by) VALUES (%s, %s, %s, %s, 'staff', %s, 'seed')",
            [(pid, f"user{n}@nyase.com", _oid(n), f"Ada Example{n}", clock())
             for n in range(1, 501)])
    store.list_directory(pid)  # the heal links them once
    samples = []
    for n in range(1, 501, 2):
        started = time.perf_counter()
        role, left = store.member_access(pid, _oid(n), {f"user{n}@nyase.com"}, "Ada")
        samples.append(time.perf_counter() - started)
        assert (role, left) == ("staff", False)
    samples.sort()
    p95 = samples[int(len(samples) * 0.95)]
    assert p95 < 0.003, p95


def test_firm_labels(store, clock):
    """The admin portal's read-time names for audit rows (people-directory Task 8b): the
    current label (override first), unknown ids absent, one call for many ids."""
    a = store.add_firm_person_manual(email="ann@nyase.com", name="Ann Lee", initials="AL",
                                     by="admin@nyase.com")
    b = store.add_firm_person_manual(email="bo@nyase.com", name="Bo Ray", by="admin@nyase.com")
    assert store.firm_labels([]) == {}
    got = store.firm_labels([a["id"], b["id"], "nope", ""])
    assert got[a["id"]] == "Ann Lee (AL)"
    assert got[b["id"]].startswith("Bo Ray")
    assert "nope" not in got and "" not in got
    store.set_firm_person(a["id"], expected_version=a["version"], by="admin@nyase.com",
                          name_override="Former employee 12")
    assert store.firm_labels([a["id"]]) == {a["id"]: "Former employee 12 (AL)"}


def test_firm_candidates(store, clock):
    """The PM picker's read (people-directory Task 4): active at NYA, not left out, without an
    active staff row in the project; an inactive assignment is flagged; never an object id."""
    store.create_project("pk", "Project K", "acc", "admin@nyase.com")
    add = lambda e, n: store.add_firm_person_manual(email=e, name=n, by="admin@nyase.com")
    kept = add("kim@nyase.com", "Kim Kept")
    on = add("oli@nyase.com", "Oli On")
    off = add("ivo@nyase.com", "Ivo Off")
    new = add("ned@nyase.com", "Ned New")
    out = add("olga@nyase.com", "Olga Out")
    inact = add("ina@nyase.com", "Ina Inactive")
    left = add("lea@nyase.com", "Lea Left")
    store.set_firm_review([{"id": new["id"], "state": "new", "version": new["version"]},
                           {"id": out["id"], "state": "excluded", "version": out["version"]}],
                          by="admin@nyase.com")
    for p, status in ((inact, "inactive"), (left, "left")):
        store.set_firm_status(p["id"], status, expected_version=p["version"],
                              by="admin@nyase.com")
    store.assign_firm_person("pk", on["id"], "staff", by="admin@nyase.com")
    d = store.assign_firm_person("pk", off["id"], "staff", by="admin@nyase.com")
    store.set_directory_active("pk", d["id"], False, expected_version=d["version"],
                               by="admin@nyase.com")
    got = store.firm_candidates("pk")
    assert [(c["name"], c["reviewState"], c["onProject"]) for c in got] == [
        ("Ivo Off", "kept", "inactive"), ("Kim Kept", "kept", None), ("Ned New", "new", None)]
    kim = next(c for c in got if c["name"] == "Kim Kept")
    assert kim == {"firmPersonId": kept["id"], "name": "Kim Kept", "initials": kim["initials"],
                   "upn": kim["upn"], "email": "kim@nyase.com", "jobTitle": "",
                   "reviewState": "kept", "onProject": None}
    assert kim["initials"]
    # another project: everyone active and not left out
    store.create_project("pl", "Project L", "acc", "admin@nyase.com")
    assert [c["name"] for c in store.firm_candidates("pl")] == [
        "Ivo Off", "Kim Kept", "Ned New", "Oli On"]


# ---------------------------------------------------------------- Person values (people Task 5)

def _person_setup(store):
    """`_ic_setup` + the project-scope Person column "Engr" + Eleanor Siow (ES, active) and
    Jane Doe (JD, marked inactive on the project)."""
    _ic_setup(store)
    engr = _ic_col(store, "Engr", type_="person", scope="project")
    es = store.add_directory_person(P, "outside_person", name="Eleanor Siow", initials="ES",
                                    by=IC_BY)["id"]
    jane = store.add_directory_person(P, "outside_person", name="Jane Doe", initials="JD",
                                      by=IC_BY)["id"]
    store.set_directory_active(P, jane, False, expected_version=None, by=IC_BY)
    return engr, es, jane


def _team_set(store, col, rfi, value, expected=None, allow=False, by=IC_BY):
    return store.set_internal_value(P, column_id=col["id"], rfi_id=rfi, value=value,
                                    expected_version=expected, by=by, by_name=IC_NAME,
                                    audit={"column": col["id"], "columnName": col["name"],
                                           "view": "inc-3", "viewName": "INC 3",
                                           "rfi": rfi, "rfiNumber": "001"},
                                    allow_inactive=allow)


def test_set_internal_value_person_team_ordered(store, clock):
    engr, es, jane = _person_setup(store)
    assert _team_set(store, engr, "r1", es)["value"] == [es]  # a bare id -> [id]
    two = _team_set(store, engr, "r1", [es, jane], expected=1, allow=True)
    assert (two["value"], two["version"]) == ([es, jane], 2)
    assert _team_set(store, engr, "r1", [jane, es], expected=2)["version"] == 3  # lead moved
    assert _team_set(store, engr, "r1", [jane, es], expected=1)["version"] == 3  # no-op
    got = store.get_internal_values(P, ["engr"], "inc-3", None)["engr"]
    assert got.type == "person" and json.loads(got.cells["r1"][0]) == [jane, es]


def test_internal_stamp_moves_on_person_set_and_clear(store, clock):
    """people-directory Task 9b: the dashboard's per-engineer facts are keyed by
    `internal_stamp` (Person values are no view input): every team write moves it, none
    moves `view_generation`."""
    engr, es, jane = _person_setup(store)
    az = store.add_directory_person(P, "outside_person", name="Ana Zhou", initials="AZ",
                                    by=IC_BY)["id"]
    gen = store.view_generation(P)
    seen = {store.internal_stamp(P)}

    def moved(label):
        s = store.internal_stamp(P)
        assert s not in seen, label
        seen.add(s)
        assert store.view_generation(P) == gen, label

    _team_set(store, engr, "r1", [es])
    moved("set")
    _team_set(store, engr, "r1", [es, az], expected=1)
    moved("team changed")
    _team_set(store, engr, "r1", [az, es], expected=2)
    moved("lead changed")
    _team_set(store, engr, "r1", None, expected=3)
    moved("cleared")


def test_set_internal_value_person_inactive_refused(store, clock):
    from backend.store import PersonNotAssignable, UnknownPerson

    engr, es, jane = _person_setup(store)
    with pytest.raises(PersonNotAssignable) as e:
        _team_set(store, engr, "r1", [es, jane])
    assert (e.value.code, e.value.person) == ("person_inactive", {
        "label": "Jane Doe (JD)", "status": "inactive"})
    with pytest.raises(UnknownPerson):
        _team_set(store, engr, "r1", [es, "ffffffffffff"])
    store.create_project("other-1", "Other", "acc", IC_BY)
    theirs = store.add_directory_person("other-1", "outside_person", name="Olga Other",
                                        initials="OO", by=IC_BY)["id"]
    with pytest.raises(UnknownPerson):
        _team_set(store, engr, "r1", [theirs])
    assert store.count_internal_values(P) == {}
    kept = _kept(store, "fred@nyase.com", "Fred Former")
    store.assign_firm_person(P, kept["id"], "staff", by=IC_BY)
    fred = next(p["id"] for p in store.list_directory(P) if p.get("firmPersonId") == kept["id"])
    assert _team_set(store, engr, "r2", [fred])["version"] == 1  # active at NYA: fine
    store.set_firm_status(kept["id"], "left", expected_version=None, by=IC_BY)
    with pytest.raises(PersonNotAssignable) as e:
        _team_set(store, engr, "r3", [fred])
    assert e.value.code == "person_former"
    assert _team_set(store, engr, "r2", [es, fred], expected=1)["version"] == 2  # kept: fine
    out = _team_set(store, engr, "r3", [fred], allow=True)
    assert out["value"] == [fred]
    rows = _ic_audits(store, "inactive_person_assigned")
    assert [(r["detail"]["person"], r["detail"]["status"], r["detail"]["rfi"])
            for r in rows] == [(fred, "former", "r3")]


def test_set_internal_value_extra_audit_same_tx(store, clock):
    """The `inactive_person_assigned` rows are written with the value in one transaction: a
    refused write leaves neither row, an allowed one both."""
    from backend.errors import InternalValueConflict
    from backend.store import PersonNotAssignable

    engr, es, jane = _person_setup(store)
    with pytest.raises(PersonNotAssignable):
        _team_set(store, engr, "r1", [jane])
    _team_set(store, engr, "r1", [es])
    with pytest.raises(InternalValueConflict):  # stale version: refused before anything
        _team_set(store, engr, "r1", [es, jane], expected=None, allow=True)
    assert len(_ic_audits(store, "internal_value_set")) == 1
    assert _ic_audits(store, "inactive_person_assigned") == []
    _team_set(store, engr, "r1", [es, jane], expected=1, allow=True)
    assert len(_ic_audits(store, "internal_value_set")) == 2
    assert len(_ic_audits(store, "inactive_person_assigned")) == 1
    n = len(store.list_audit(P, 500))
    _team_set(store, engr, "r1", [es, jane], expected=1, allow=True)  # resave: no-op
    _team_set(store, engr, "r1", [jane], expected=2)  # removing an active person: fine
    assert len(store.list_audit(P, 500)) == n + 1
    assert len(_ic_audits(store, "inactive_person_assigned")) == 1


@pytest.mark.db
def test_inactivate_vs_assign_serialise(pg_store, clock):
    """A value write holds the person's directory row FOR SHARE until it commits: a PM marking
    that person inactive waits for it; after the mark commits, a second assignment without
    `allow_inactive` is refused."""
    from backend import pg_store as pg_store_mod
    from backend.store import PersonNotAssignable

    store = pg_store
    engr, es, _ = _person_setup(store)
    writer = pg_store_mod.PostgresStore(store._pool, now=clock, box=store._box)
    holding, release = threading.Event(), threading.Event()
    real_icell = writer._icell

    def paused_icell(conn, *a):
        holding.set()  # the person rows are locked by now
        assert release.wait(timeout=20)
        return real_icell(conn, *a)

    writer._icell = paused_icell
    done, errors = {}, []

    def assign():
        try:
            done["assign"] = _team_set(writer, engr, "r1", [es])
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    def inactivate():
        try:
            done["inactive"] = store.set_directory_active(P, es, False, expected_version=None,
                                                          by="pm@nyase.com")
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(repr(e))

    t1 = threading.Thread(target=assign)
    t1.start()
    assert holding.wait(timeout=20)
    t2 = threading.Thread(target=inactivate)
    t2.start()
    t2.join(timeout=1.0)
    assert t2.is_alive() and "inactive" not in done  # waits on the FOR SHARE row lock
    release.set()
    t1.join(timeout=20)
    t2.join(timeout=20)
    assert not errors and not t1.is_alive() and not t2.is_alive()
    assert done["assign"]["value"] == [es] and done["inactive"]["status"] == "inactive"
    with pytest.raises(PersonNotAssignable) as e:
        _team_set(store, engr, "r2", [es])
    assert e.value.code == "person_inactive"


# ---------------------------------------------------------------- Text -> Person (people Task 5b)

def _cv_setup(store):
    """`_ic_setup` (shared INC 2, INC 3) + INC 4, view-scope Text "Engr" in INC 2 and INC 3
    (listed there; INC 3's hidden) and people ES, AZ, AG."""
    views = _ic_setup(store)
    store.create_view(P, "rfi", _shared("INC 4", id="inc-4", owner_key="a@nya.com"), IC_BY)
    e2 = _ic_col(store, "Engr", view="inc-2")
    e3 = _ic_col(store, "Engr", view="inc-3")
    for vid, key, enabled in (("inc-2", e2["key"], True), ("inc-3", e3["key"], False)):
        v = store.get_view_def(P, vid)
        store.update_view(P, vid, {"columns": [{"key": "title", "enabled": True},
                                               {"key": key, "enabled": enabled},
                                               {"key": "status", "enabled": True}]},
                          v["version"], IC_BY)
    add = lambda n, i: store.add_directory_person(P, "outside_person", name=n, initials=i,
                                                  by=IC_BY)["id"]
    return views, e2, e3, {"ES": add("Eleanor Siow", "ES"), "AZ": add("Ana Zhou", "AZ"),
                           "AG": add("Al Green", "AG")}


def _cv_values(store, cols):
    return [{"columnId": c["id"], "itemId": v["rfiId"], "value": v["value"],
             "version": v["version"]}
            for c in cols for v in store.internal_column_values(P, c["id"])]


def _cv_convert(store, cols, values_hash=None, by=IC_BY):
    from backend import person_convert as pc

    current = {c["id"]: c for c in store.list_internal_columns(P, include_archived=True)}
    return store.convert_internal_columns_to_person(
        P, [c["id"] for c in cols],
        expected_versions={c["id"]: current[c["id"]]["version"] for c in cols},
        expected_values_hash=(values_hash if values_hash is not None
                              else pc.values_hash(_cv_values(store, cols))),
        by=by, by_name=IC_NAME)


def _cv_audits(store, action):
    return [a["detail"] for a in store.list_audit(P, limit=10_000) if a["action"] == action]


def test_convert_merges_same_name_view_columns(store, clock):
    _, e2, e3, ppl = _cv_setup(store)
    _ic_set(store, e2, "r1", "AG, AZ")
    _ic_set(store, e3, "r1", "ag, az")
    _ic_set(store, e2, "r2", "ES")
    out = _cv_convert(store, [e2, e3])
    col = out["column"]
    assert (col["name"], col["type"], col["scope"]) == ("Engr", "person", "project")
    assert col["archivedAt"] is None and col["version"] == 1
    listed = {c["id"]: c for c in store.list_internal_columns(P, include_archived=True)}
    assert listed[e2["id"]]["archivedAt"] is not None
    assert listed[e3["id"]]["archivedAt"] is not None
    assert listed[e2["id"]]["version"] == e2["version"] + 1
    cell = store.get_internal_cell(P, [col["id"]], "r1")[col["id"]]
    assert (cell["value"], cell["version"]) == ([ppl["AG"], ppl["AZ"]], 1)
    assert store.get_internal_cell(P, [col["id"]], "r2")[col["id"]]["value"] == [ppl["ES"]]
    for vid, enabled in (("inc-2", True), ("inc-3", False)):
        cols = store.get_view_def(P, vid)["columns"]
        keys = [c["key"] for c in cols]
        old = e2["key"] if vid == "inc-2" else e3["key"]
        assert keys == ["title", old, col["key"], "status"], vid
        assert cols[2]["enabled"] is enabled and cols[2]["type"] == "nya-person"
    assert "nya:" + col["id"] not in [c["key"] for c in store.get_view_def(P, "inc-4")["columns"]]
    sets = [a for a in _cv_audits(store, "internal_value_set") if a.get("source") == "convert"]
    assert sorted(a["rfi"] for a in sets) == ["r1", "r2"]
    assert all(a["before"] is None and a["column"] == col["id"] for a in sets)
    assert len([a for a in _cv_audits(store, "internal_column_archived")
                if a.get("source") == "convert"]) == 2
    created = [a for a in _cv_audits(store, "internal_column_created")
               if a["column"] == col["id"]][0]
    assert created["convertedFrom"] == [{"name": "Engr", "viewName": "INC 2"},
                                        {"name": "Engr", "viewName": "INC 3"}]
    summary = _cv_audits(store, "internal_column_converted")
    assert len(summary) == 1 and summary[0]["matched"] == 2 and summary[0]["to"] == col["id"]
    assert sorted(out["views"]) == ["inc-2", "inc-3"]
    assert any(a["id"] == "inc-3" for a in _cv_audits(store, "view_updated"))


def test_convert_cross_column_conflict_listed(store, clock):
    _, e2, e3, ppl = _cv_setup(store)
    _ic_set(store, e2, "r1", "ES")
    _ic_set(store, e3, "r1", "AG")
    out = _cv_convert(store, [e2, e3])
    col = out["column"]
    assert store.get_internal_cell(P, [col["id"]], "r1") == {}
    assert [v["value"] for v in store.internal_column_values(P, e2["id"])] == ["ES"]
    assert [v["value"] for v in store.internal_column_values(P, e3["id"])] == ["AG"]
    summary = _cv_audits(store, "internal_column_converted")[0]
    assert summary["conflicting"] == [{"rfiNumber": "", "texts": [
        {"viewName": "INC 2", "text": "ES"}, {"viewName": "INC 3", "text": "AG"}]}]
    assert out["plan"]["items"]["r1"]["result"] == "conflicting"


def test_convert_refused_when_a_same_name_column_is_left_out(store, clock):
    from backend.person_convert import ConversionRefused

    _, e2, e3, _ = _cv_setup(store)
    _ic_col(store, "ENGR", view="inc-4")
    _ic_set(store, e2, "r1", "ES")
    before = store.list_internal_columns(P, include_archived=True)
    with pytest.raises(ConversionRefused) as e:
        _cv_convert(store, [e2, e3])
    assert e.value.code == "same_name_column_left_out"
    assert e.value.detail["columns"] == [{"name": "ENGR", "type": "text", "viewName": "INC 4"}]
    assert store.list_internal_columns(P, include_archived=True) == before
    assert _cv_audits(store, "internal_column_converted") == []


def test_convert_refused_for_other_type_same_name(store, clock):
    from backend.person_convert import ConversionRefused

    _, e2, e3, _ = _cv_setup(store)
    _ic_col(store, "Engr", type_="choice", view="inc-4", options=[{"label": "A"}])
    with pytest.raises(ConversionRefused) as e:
        _cv_convert(store, [e2, e3])
    assert e.value.detail["columns"][0]["type"] == "choice"


def test_convert_single_project_scope_text_column(store, clock):
    _ic_setup(store)
    src = _ic_col(store, "Engr", scope="project")
    es = store.add_directory_person(P, "outside_person", name="Eleanor Siow", initials="ES",
                                    by=IC_BY)["id"]
    _ic_set(store, src, "r1", "ES")
    # a private view listing the project-scope source gets the new key too
    store.create_view(P, "rfi", _private("Mine", "a@nya.com", id="mine",
                                         columns=[{"key": src["key"], "enabled": True}]),
                      "a@nya.com")
    out = _cv_convert(store, [src])
    assert out["column"]["name"] == "Engr" and out["column"]["id"] != src["id"]
    assert store.get_internal_cell(P, [out["column"]["id"]], "r1")[out["column"]["id"]][
        "value"] == [es]
    assert [c["key"] for c in store.get_view_def(P, "mine")["columns"]] == [
        src["key"], out["column"]["key"]]
    assert "mine" in out["views"]


def test_convert_person_column_records_sources(store, clock):
    _, e2, e3, _ = _cv_setup(store)
    out = _cv_convert(store, [e2, e3])
    assert store.internal_columns_converted(P) == {out["column"]["id"]: [
        {"column": e2["id"], "view": "inc-2"}, {"column": e3["id"], "view": "inc-3"}]}
    store.create_project("other-1", "Other", "acc", IC_BY)
    assert store.internal_columns_converted("other-1") == {}


def test_convert_stale_values_hash_writes_nothing(store, clock):
    from backend import person_convert as pc
    from backend.errors import StaleInternalColumn

    _, e2, e3, _ = _cv_setup(store)
    _ic_set(store, e2, "r1", "ES")
    stale = pc.values_hash(_cv_values(store, [e2, e3]))
    _ic_set(store, e3, "r2", "AZ")
    before = store.list_internal_columns(P, include_archived=True)
    audits_before = len(store.list_audit(P, limit=10_000))
    with pytest.raises(pc.StalePreview):
        _cv_convert(store, [e2, e3], values_hash=stale)
    with pytest.raises(StaleInternalColumn):
        store.convert_internal_columns_to_person(
            P, [e2["id"], e3["id"]], expected_versions={e2["id"]: 9, e3["id"]: 1},
            expected_values_hash=stale, by=IC_BY, by_name=IC_NAME)
    with pytest.raises(KeyError):
        store.convert_internal_columns_to_person(
            P, ["nope"], expected_versions={"nope": 1}, expected_values_hash=stale, by=IC_BY,
            by_name=IC_NAME)
    assert store.list_internal_columns(P, include_archived=True) == before
    assert len(store.list_audit(P, limit=10_000)) == audits_before


def test_convert_keeps_unmatched_text_in_archived_column(store, clock):
    _, e2, e3, ppl = _cv_setup(store)
    _ic_set(store, e2, "r1", "JB w/ XQ")
    _ic_set(store, e2, "r2", "ES")
    out = _cv_convert(store, [e2, e3])
    assert store.get_internal_cell(P, [out["column"]["id"]], "r1") == {}
    assert {v["rfiId"]: v["value"] for v in store.internal_column_values(P, e2["id"])} == {
        "r1": "JB w/ XQ", "r2": "ES"}
    summary = _cv_audits(store, "internal_column_converted")[0]
    assert summary["unmatched"] == [{"rfiNumber": "", "text": "JB w/ XQ"}]
    assert out["plan"]["unmatchedTexts"][0]["text"] in ("JB", "XQ")


def test_convert_matches_old_reserved_initials(store, clock):
    _, e2, e3, ppl = _cv_setup(store)
    store.set_directory_initials(P, ppl["ES"], "ESI", expected_version=None, by=IC_BY)
    _ic_set(store, e2, "r1", "ES")
    _ic_set(store, e3, "r1", "ESI")
    out = _cv_convert(store, [e2, e3])
    assert store.get_internal_cell(P, [out["column"]["id"]], "r1")[out["column"]["id"]][
        "value"] == [ppl["ES"]]


def test_convert_inactive_match_audited(store, clock):
    _, e2, e3, ppl = _cv_setup(store)
    store.set_directory_active(P, ppl["AZ"], False, expected_version=None, by=IC_BY)
    _ic_set(store, e2, "r1", "AG, AZ")
    out = _cv_convert(store, [e2, e3])
    assert store.get_internal_cell(P, [out["column"]["id"]], "r1")[out["column"]["id"]][
        "value"] == [ppl["AG"], ppl["AZ"]]
    got = _cv_audits(store, "inactive_person_assigned")
    assert got == [{"column": out["column"]["id"], "columnName": "Engr", "rfi": "r1",
                    "rfiNumber": None, "person": ppl["AZ"], "status": "inactive",
                    "source": "convert"}]
    assert out["plan"]["counts"]["matchedInactive"] == 1


def test_convert_too_many_values_refused(store, clock, monkeypatch):
    from backend import person_convert as pc

    _, e2, e3, _ = _cv_setup(store)
    for i in range(3):
        _ic_set(store, e2, f"r{i}", "ES")
    monkeypatch.setattr(pc, "MAX_VALUES", 2)
    with pytest.raises(pc.TooManyValues):
        _cv_convert(store, [e2, e3])
    assert all(c["archivedAt"] is None
               for c in store.list_internal_columns(P, include_archived=True))


def _cv_race(pg_store, clock, other):
    """A convert of "Engr" (INC 2 + INC 3) and `other(second store, e2, e3)` run at once
    from two connections -> (convert outcome, other outcome); never a deadlock or a 500."""
    from backend import pg_store as pg_store_mod
    from backend import person_convert as pc
    from backend.errors import DuplicateName, StaleInternalColumn

    _, e2, e3, _ = _cv_setup(pg_store)
    _ic_set(pg_store, e2, "r1", "ES")
    second = pg_store_mod.PostgresStore(pg_store._pool, now=clock, box=pg_store._box)
    barrier = threading.Barrier(2)
    outcome: dict = {}
    errors: list = []
    versions = {e2["id"]: e2["version"], e3["id"]: e3["version"]}
    values_hash = pc.values_hash(_cv_values(pg_store, [e2, e3]))

    def run(name, fn):
        try:
            barrier.wait(timeout=20)
            fn()
            outcome[name] = "ok"
        except pc.ConversionRefused as e:
            outcome[name] = e.code
        except (StaleInternalColumn, DuplicateName, pc.StalePreview) as e:
            outcome[name] = type(e).__name__
        except Exception as e:  # noqa: BLE001 - reported below (DeadlockDetected, ...)
            errors.append(repr(e))

    threads = [
        threading.Thread(target=run, args=("convert", lambda: pg_store
                                           .convert_internal_columns_to_person(
                                               P, [e2["id"], e3["id"]],
                                               expected_versions=versions,
                                               expected_values_hash=values_hash, by=IC_BY,
                                               by_name=IC_NAME))),
        threading.Thread(target=run, args=("other", lambda: other(second, e2, e3)))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    assert not errors, errors
    return outcome, e2, e3


@pytest.mark.db
def test_convert_concurrent_same_name_create_never_500(pg_store, clock):
    from backend import internal_columns as ic

    def create(s, e2, e3):
        s.create_internal_column(P, ic.check_new_column(
            {"name": "engr", "type": "text", "scope": "view", "viewId": "inc-4"}),
            by=IC_BY, by_name=IC_NAME)

    outcome, e2, e3 = _cv_race(pg_store, clock, create)
    # either the convert ran first (the create then clashes with the Person "Engr") or the
    # create did (the convert then names the left-out column); never both written
    assert sorted(outcome.values()) in (["DuplicateName", "ok"],
                                        ["ok", "same_name_column_left_out"])
    live = [c["type"] for c in pg_store.list_internal_columns(P) if c["name"].lower() == "engr"]
    # converted: only the Person column; refused: nothing archived, the new Text column too
    assert live == (["person"] if outcome["convert"] == "ok" else ["text"] * 3)


@pytest.mark.db
def test_convert_concurrent_source_rename_no_deadlock(pg_store, clock):
    def rename(s, e2, e3):
        s.update_internal_column(P, e3["id"], expected_version=e3["version"], by=IC_BY,
                                 name="Engineer")

    outcome, e2, e3 = _cv_race(pg_store, clock, rename)
    # the rename first -> the convert's versions are stale; the convert first -> the rename
    # finds the source archived at a newer version
    assert sorted(outcome.values()) == ["StaleInternalColumn", "ok"]


@pytest.mark.db
def test_convert_concurrent_source_archive_no_deadlock(pg_store, clock):
    def archive(s, e2, e3):
        s.set_internal_column_archived(P, e3["id"], True, expected_version=e3["version"],
                                       by=IC_BY)

    outcome, e2, e3 = _cv_race(pg_store, clock, archive)
    # the archive first -> the convert's versions are stale; the convert first -> the
    # archive finds the column already archived at a newer version
    assert sorted(outcome.values()) == ["StaleInternalColumn", "ok"]


@pytest.mark.db
def test_convert_takes_project_lock_before_column_locks(pg_store, clock, monkeypatch):
    """Lock order project row -> source columns (sorted id), as phase 1's column writes."""
    _, e2, e3, _ = _cv_setup(pg_store)
    seen: list[str] = []
    real = pg_store._lock_project

    def spy(conn, project_id):
        seen.append("project")
        return real(conn, project_id)

    monkeypatch.setattr(pg_store, "_lock_project", spy)
    import psycopg

    real_execute = psycopg.Connection.execute

    def execute(self, query, *a, **kw):
        if isinstance(query, str) and query.startswith("SELECT id FROM internal_columns") \
                and "FOR UPDATE" in query:
            seen.append("columns")
        return real_execute(self, query, *a, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", execute)
    _cv_convert(pg_store, [e2, e3])
    assert seen[:2] == ["project", "columns"]


@pytest.mark.db
@pytest.mark.timing
@pytest.mark.timeout(900)
def test_convert_6500_values_under_3s(pg_store, clock):
    """Two "Engr" sources over 6,500 real-size stored RFIs (every RFI in INC 2, 3,250 in
    INC 3, same initials): the convert transaction stays under 3 s."""
    import time as _time

    import orjson

    from backend import person_convert as pc
    from tests.test_views_groups_perf import _rows
    from tests.test_views_groups_perf import N_OPEN_OTHER, N_TOTAL, N_WITH_NYA

    store = pg_store
    _, e2, e3, ppl = _cv_setup(store)
    rows = _rows(N_TOTAL, N_WITH_NYA, N_OPEN_OTHER)
    for i in range(0, len(rows), 500):
        store.upsert_detail_rows(P, rows[i:i + 500])
    ids = sorted(r["id"] for r in rows)[:6500]
    initials = ["ES", "AZ", "AG", "AG, AZ"]
    now = store.now()
    with store._pool.connection() as conn, conn.cursor() as cur:
        with cur.copy("COPY internal_values (project_id, column_id, item_id, value, version,"
                      " updated_at, updated_by, updated_by_name) FROM STDIN") as cp_:
            for i, rid in enumerate(ids):
                cp_.write_row((P, e2["id"], rid, orjson.dumps(initials[i % 4]).decode(), 1,
                               now, IC_BY, IC_NAME))
                if i % 2 == 0:
                    cp_.write_row((P, e3["id"], rid, orjson.dumps(initials[i % 4]).decode(),
                                   1, now, IC_BY, IC_NAME))
        conn.execute("ANALYZE internal_values")
    values = _cv_values(store, [e2, e3])
    assert len(values) == len(ids) + (len(ids) + 1) // 2
    started = _time.perf_counter()
    out = _cv_convert(store, [e2, e3], values_hash=pc.values_hash(values))
    elapsed = _time.perf_counter() - started
    print(f"convert of {len(values)} values over {len(ids)} RFIs: {elapsed * 1000:.0f} ms")
    assert out["plan"]["counts"]["matched"] == len(ids)
    assert store.count_internal_values(P)[out["column"]["id"]] == len(ids)
    assert elapsed < 3.0, elapsed


# ====================================================================== submittal revisions (migration 26)

def _rv(rev, *, cur=True, mark=None, keys=(), group=2, unmark=False, expected=None,
        rec=None, resp=None, took=None):
    from backend.submittal_revisions import RevisionDerivation

    return RevisionDerivation(
        revision=rev, is_current=cur, took_part=bool(mark) if took is None else took,
        nya_first_seen_at=mark, seen_by=list(keys), unmark=unmark,
        expected_seen_by=None if expected is None else list(expected), view_group=group,
        received_at=rec, responded_at=resp)


def _rev_rows(store, sid):
    """Every stored revision row of `sid`: `submittal_revision_marks` + first_seen_at and the
    dates from a raw read (the table-row reads switch only in Task 4)."""
    marks = store.submittal_revision_marks(P, [sid]).get(sid, {})
    if hasattr(store, "_sub_revs"):
        extra = {k[2]: (r["first_seen_at"], r["received_at"], r["responded_at"])
                 for k, r in store._sub_revs.items() if k[0] == P and k[1] == sid}
    else:
        with store._pool.connection() as conn:
            extra = {r[0]: r[1:] for r in conn.execute(
                "SELECT revision, first_seen_at, received_at, responded_at"
                " FROM submittal_revisions WHERE project_id = %s AND id = %s",
                (P, sid)).fetchall()}
    return {n: {**m, "first_seen_at": extra[n][0], "received_at": extra[n][1],
                "responded_at": extra[n][2]} for n, m in marks.items()}


def _with_revs(row, *revs):
    return dataclasses.replace(row, revisions=tuple(revs))


ACCOUNT_KEY = f"account:user:{ME}"


def test_migration_26_listed():
    from backend import db

    assert 26 in [v for v, _ in db.MIGRATIONS]


def test_migration_26_shape():
    from backend import db, store as store_mod
    from backend.pg_store import _SUB_GENERATION_SQL
    from tests.test_migrations_lint import problems

    sql = dict(db.MIGRATIONS)[26]
    assert sql is db._MIGRATION_SUBMITTAL_REVISIONS
    assert sql.startswith("SET LOCAL lock_timeout = '5s';")
    assert "REFERENCES" not in sql
    assert problems(sql) == []
    assert "submittal_revisions" in db.DATA_TABLES
    assert "submittal_revisions" in store_mod.SUBMITTAL_DATA_TABLES
    assert "submittal_revisions" in _SUB_GENERATION_SQL


@pytest.mark.db
def test_migration_26_objects_exist(pg_store):
    with pg_store._pool.connection() as conn:
        assert conn.execute("SELECT to_regclass('submittal_revisions')").fetchone()[0]
        gen = conn.execute(
            "SELECT is_generated FROM information_schema.columns"
            " WHERE table_name = 'submittal_revisions' AND column_name = 'row_key'"
        ).fetchone()[0]
        assert gen == "ALWAYS"


def test_upsert_writes_current_revision_row(store, clock):
    _sub_store(store)
    now = clock()
    row = _sub("s1", number="001", parties=[BALL_NYA], took_part=True, group=1,
               seen_by=[ACCOUNT_KEY])
    store.upsert_submittals(P, [_with_revs(row, _rv(0, mark=now, keys=[ACCOUNT_KEY],
                                                    group=1))], now=now)
    rows = _rev_rows(store, "s1")
    assert list(rows) == [0]
    r0 = rows[0]
    assert r0["is_current"] and r0["view_group"] == 1 and r0["nya_first_seen_at"] == now
    assert r0["first_seen_at"] == now and r0["nya_seen_by"] == [ACCOUNT_KEY]


def test_new_revision_adds_row_keeps_old(store, clock):
    _sub_store(store)
    t0 = clock()
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, mark=t0, keys=[ACCOUNT_KEY],
                                                           group=1))], now=t0)
    t1 = clock.advance(hours=1)
    store.upsert_submittals(P, [_with_revs(
        _sub("s1", revision=1), _rv(0, cur=False, mark=t0, keys=[ACCOUNT_KEY], group=3),
        _rv(1, mark=t1, keys=[ACCOUNT_KEY], group=1))], now=t1)
    rows = _rev_rows(store, "s1")
    assert sorted(rows) == [0, 1]
    assert rows[0]["is_current"] is False and rows[0]["view_group"] == 3
    assert rows[0]["nya_first_seen_at"] == t0 and rows[0]["first_seen_at"] == t0
    assert rows[1]["is_current"] is True and rows[1]["first_seen_at"] == t1


def test_detail_writes_past_revisions(store, clock):
    _sub_store(store)
    t0 = clock()
    store.upsert_submittals(P, [_sub("s1", revision=2)], now=t0)
    t1 = clock.advance(minutes=3)
    store.set_submittal_detail(
        P, "s1", revisions=[{"number": n} for n in (0, 1, 2)], parties=[], received_at=None,
        responded_at=None, took_part=True, view_group=1, sig="x", now=t1,
        revision_rows=(_rv(0, cur=False, mark=t1, keys=[ACCOUNT_KEY], group=3),
                       _rv(1, cur=False, group=3),
                       _rv(2, mark=t1, keys=[ACCOUNT_KEY], group=1)))
    rows = _rev_rows(store, "s1")
    assert sorted(rows) == [0, 1, 2]
    assert rows[0]["nya_first_seen_at"] == t1 and rows[2]["nya_first_seen_at"] == t1
    assert rows[1]["nya_first_seen_at"] is None
    assert {r["first_seen_at"] for r in rows.values()} == {t1}


def test_exactly_one_current_row(store, clock):
    from backend.store import SubmittalDerivation

    _sub_store(store)
    t0 = clock()

    def current():
        return [n for n, r in _rev_rows(store, "s1").items() if r["is_current"]]

    store.upsert_submittals(P, [_with_revs(_sub("s1", revision=1), _rv(0, cur=False, group=3),
                                           _rv(1))], now=t0)
    assert current() == [1]
    store.set_submittal_detail(
        P, "s1", revisions=[{"number": n} for n in (0, 1, 2)], parties=[], received_at=None,
        responded_at=None, took_part=False, view_group=2, sig="x", now=t0,
        revision_rows=(_rv(0, cur=False, group=3), _rv(1, cur=False, group=3), _rv(2)))
    assert current() == [2]
    store.apply_submittal_derivations(P, [SubmittalDerivation(
        id="s1", took_part=False, seen_by=[], view_group=2, in_scope=True, received_at=None,
        responded_at=None, revisions=(_rv(0, cur=False, group=3), _rv(1, cur=False, group=3),
                                      _rv(2)))], now=t0)
    assert current() == [2]


def test_revision_mark_survives_stale_plan(store, clock):
    _sub_store(store)
    t0 = clock()
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, mark=t0, keys=[ACCOUNT_KEY],
                                                           group=1, rec=t0))], now=t0)
    t1 = clock.advance(hours=1)
    # planned from an empty snapshot: no mark, no keys, no undo
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, group=1))], now=t1)
    r0 = _rev_rows(store, "s1")[0]
    assert r0["nya_first_seen_at"] == t0 and r0["nya_seen_by"] == [ACCOUNT_KEY]
    assert r0["received_at"] == t0
    # an undo planned from stale keys: the compare-and-set fails
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(
        0, group=1, unmark=True, expected=["setup:user:S9"]))], now=t1)
    r0 = _rev_rows(store, "s1")[0]
    assert r0["nya_first_seen_at"] == t0 and r0["nya_seen_by"] == [ACCOUNT_KEY]
    # new keys from a stale snapshot: unioned, mark unchanged
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, group=1,
                                                           keys=["setup:user:S1"]))], now=t1)
    r0 = _rev_rows(store, "s1")[0]
    assert r0["nya_first_seen_at"] == t0
    assert r0["nya_seen_by"] == [ACCOUNT_KEY, "setup:user:S1"]
    # only an undo with the stored keys clears the mark and replaces the keys
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(
        0, group=1, unmark=True, expected=[ACCOUNT_KEY, "setup:user:S1"]))], now=t1)
    r0 = _rev_rows(store, "s1")[0]
    assert r0["nya_first_seen_at"] is None and r0["nya_seen_by"] == []


def test_revision_mark_sticky(store, clock):
    from backend.store import SubmittalDerivation

    _sub_store(store)
    t0 = clock()
    s1, s2 = "setup:user:S1", "setup:user:S2"
    store.upsert_submittals(P, [_with_revs(
        _sub("s1", revision=1), _rv(0, cur=False, mark=t0, keys=[s1], group=3),
        _rv(1, mark=t0, keys=[s2], group=1))], now=t0)

    def derive(*revs):
        return SubmittalDerivation(id="s1", took_part=False, seen_by=[], view_group=2,
                                   in_scope=True, received_at=None, responded_at=None,
                                   revisions=revs)

    # a rederive with no matching party keeps every mark
    store.apply_submittal_derivations(P, [derive(
        _rv(0, cur=False, mark=t0, keys=[], group=3), _rv(1, mark=t0, keys=[], group=2))],
        now=t0)
    rows = _rev_rows(store, "s1")
    assert rows[0]["nya_seen_by"] == [s1] and rows[1]["nya_seen_by"] == [s2]
    assert rows[0]["nya_first_seen_at"] == t0 and rows[1]["nya_first_seen_at"] == t0
    # undo of S1: row 0 cleared, keys replaced by the new (empty) ones; row 1 untouched
    store.apply_submittal_derivations(P, [derive(
        _rv(0, cur=False, group=3, unmark=True, expected=[s1]),
        _rv(1, mark=t0, keys=[], group=2))], now=t0)
    rows = _rev_rows(store, "s1")
    assert rows[0]["nya_first_seen_at"] is None and rows[0]["nya_seen_by"] == []
    assert rows[1]["nya_first_seen_at"] == t0 and rows[1]["nya_seen_by"] == [s2]
    # a second undo check on row 0 finds nothing to clear
    store.apply_submittal_derivations(P, [derive(
        _rv(0, cur=False, group=3, unmark=True, expected=[s1]),
        _rv(1, mark=t0, keys=[], group=2))], now=t0)
    assert _rev_rows(store, "s1")[0]["nya_first_seen_at"] is None


def test_void_and_inaccessible_regroup_revision_rows(store, clock):
    _sub_store(store)
    t0 = clock()
    for sid in ("s1", "s2"):
        store.upsert_submittals(P, [_with_revs(
            _sub(sid, revision=1), _rv(0, cur=False, mark=t0, keys=[ACCOUNT_KEY], group=3),
            _rv(1, mark=t0, keys=[ACCOUNT_KEY], group=1))], now=t0)
    store.upsert_submittals(P, [_with_revs(
        _sub("s1", revision=1, state="void", group=None),
        _rv(0, cur=False, mark=t0, group=None), _rv(1, mark=t0, group=None))], now=t0)
    store.set_submittal_detail_error(
        P, "s2", "forbidden", inaccessible=True, now=t0,
        revision_rows=(_rv(0, cur=False, mark=t0, group=None), _rv(1, mark=t0, group=None)))
    for sid in ("s1", "s2"):
        rows = _rev_rows(store, sid)
        assert [r["view_group"] for r in rows.values()] == [None, None]
        assert all(r["nya_first_seen_at"] == t0 for r in rows.values())


def test_revision_writes_move_submittal_generation_only(store, clock):
    _sub_store(store)
    t0 = clock()
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, group=2))], now=t0)
    rfi, sub = store.view_generation(P), store.view_generation(P, "submittal")
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0, group=2, mark=t0,
                                                           keys=[ACCOUNT_KEY]))], now=t0)
    assert store.view_generation(P, "submittal") != sub
    assert store.view_generation(P) == rfi


def test_unchanged_revision_rows_write_nothing(store, clock):
    _sub_store(store)
    t0 = clock()
    row = _with_revs(_sub("s1", revision=1), _rv(0, cur=False, mark=t0, keys=[ACCOUNT_KEY],
                                                 group=3, rec=t0),
                     _rv(1, group=2))
    store.upsert_submittals(P, [row], now=t0)
    sub = store.view_generation(P, "submittal")
    assert store.upsert_submittals(P, [row], now=clock.advance(minutes=5)) == {
        "inserted": 0, "updated": 0, "unchanged": 1}
    assert store.view_generation(P, "submittal") == sub


def test_health_counts_items_without_revision_rows(store, clock):
    _sub_store(store)
    t0 = clock()
    store.upsert_submittals(P, [_sub("s1"), _sub("s2", state="void", group=None)], now=t0)
    assert store.item_health(P, "submittal")["revision_rows_missing"] == 1
    store.upsert_submittals(P, [_with_revs(_sub("s1"), _rv(0))], now=t0)
    assert store.item_health(P, "submittal")["revision_rows_missing"] == 0


def test_review_days_setting_is_submittal_context(store, clock):
    _sub_store(store)
    rfi, sub = store.view_generation(P), store.view_generation(P, "submittal")
    store.set_config(P, "review_business_days:submittal", 15)
    assert store.view_generation(P, "submittal") != sub
    assert store.view_generation(P) == rfi


# ---------------------------------------------------------------- table rows per revision (Task 4)

def _rev_item(store, clock, sid, revs, *, state="in_review", number=None, cur=None):
    """Item `sid` at its highest revision of `revs` ({revision: (marked, group)})."""
    top = max(revs) if cur is None else cur
    rows = [_rv(r, cur=r == top, mark=clock() if marked else None, group=group,
                rec=clock() if marked else None)
            for r, (marked, group) in sorted(revs.items())]
    store.upsert_submittals(P, [_sub(sid, number=number or sid, revision=top, state=state,
                                     parties=[BALL_NYA], took_part=True, group=1,
                                     revisions=rows)], now=clock())


def test_revision_counts_and_view_rows(store, clock):
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (False, 3), 2: (True, 1)})
    _rev_item(store, clock, "s2", {0: (True, 3)}, state="closed")
    assert store.item_group_counts(P, "submittal") == {1: 1, 2: 0, 3: 2}
    closed = store.item_view_rows(P, "submittal", 3)
    assert [r.row_key for r in closed] == [row_key("s1", 0), row_key("s2", 0)]
    assert [(r.revision_no, r.is_current) for r in closed] == [(0, False), (0, True)]
    [now] = store.item_view_rows(P, "submittal", 1)
    assert (now.row_key, now.revision_no, now.is_current, now.rev_view_group) == (
        row_key("s1", 2), 2, True, 1)
    assert now.rev_nya_first_seen_at is not None and now.received_at == clock()
    assert len(store.item_view_rows(P, "submittal", None)) == 3


def test_view_rows_per_project(store, clock):
    _sub_store(store)
    store.create_project("other-proj", "Other", "acc", "a@nyase.com")
    _rev_item(store, clock, "s1", {0: (True, 1)})
    q_row = _rv(0, mark=clock(), group=1)
    store.upsert_submittals("other-proj", [_sub("q1", number="q1", parties=[BALL_NYA], took_part=True,
                                       group=1, revisions=[q_row])], now=clock())
    assert [r.row_key for r in store.item_view_rows(P, "submittal", None)] == [
        row_key("s1", 0)]
    assert store.item_group_counts(P, "submittal")[1] == 1
    assert [r.row_key for r in store.item_view_rows("other-proj", "submittal", None)] == [
        row_key("q1", 0)]


def test_item_versions_by_row_key(store, clock):
    from backend.store import SubmittalDerivation

    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, 1)})
    v0 = store.item_versions(P, "submittal")
    assert set(v0) == {row_key("s1", 0), row_key("s1", 1)}
    # the revision row alone: only its version moves
    store.upsert_submittals(P, [_sub("s1", number="s1", revision=1, parties=[BALL_NYA],
                                     took_part=True, group=1,
                                     revisions=[_rv(0, cur=False, mark=clock(), group=3,
                                                    rec=clock(), resp=clock())])],
                            now=clock())
    v1 = store.item_versions(P, "submittal")
    assert v1[row_key("s1", 0)] != v0[row_key("s1", 0)]
    assert v1[row_key("s1", 1)] == v0[row_key("s1", 1)]
    # the derived row: every row of the item moves
    store.apply_submittal_derivations(P, [SubmittalDerivation(
        "s1", took_part=True, seen_by=[], view_group=2, in_scope=True,
        received_at=clock(), responded_at=None)], now=clock())
    v2 = store.item_versions(P, "submittal")
    assert all(v2[k] != v1[k] for k in v1)


def test_decide_by_row_key(store, clock):
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, 1)})
    _sub_view(store)
    seen = []

    def spy(row):
        seen.append(row)
        return _sub_eval()(row)

    d0 = store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 0), "accepted", None,
                                  "base|rev:0", spy, SUB_BY, kind="submittal")
    assert seen[-1].revision_no == 0 and seen[-1].row_key == row_key("s1", 0)
    d1 = store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 1), "rejected", None,
                                  "base|rev:1", spy, SUB_BY, kind="submittal")
    assert seen[-1].revision_no == 1
    got = store.get_view_decisions(P, SUB_VIEW)
    assert got == {row_key("s1", 0): d0, row_key("s1", 1): d1}
    with pytest.raises(Conflict):  # an unknown revision row: evaluate(None)
        store.decide_view_atomic(P, SUB_VIEW, row_key("s1", 7), "accepted", None,
                                 "base|rev:7", spy, SUB_BY, kind="submittal")
    assert seen[-1] is None


def test_decide_bare_id_refused(store, clock):
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 1)})
    _sub_view(store)
    for decision, sig in (("accepted", "base|rev:0"), (None, None)):
        with pytest.raises(Conflict):
            store.decide_view_atomic(P, SUB_VIEW, "s1", decision, None, sig, _sub_eval(),
                                     SUB_BY, kind="submittal")
        with pytest.raises(Conflict):  # a malformed key too
            store.decide_view_atomic(P, SUB_VIEW, "s1~x", decision, None, sig, _sub_eval(),
                                     SUB_BY, kind="submittal")
    assert store.get_view_decisions(P, SUB_VIEW) == {}


@pytest.mark.db
def test_decide_two_revision_rows_at_once_pg(pg_store, clock):
    """Two decisions on two revision rows of one item, from two threads, both succeed (the
    item row lock serializes them; neither conflicts)."""
    store = pg_store
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, 1)})
    _sub_view(store)
    errors: list = []

    def go(rev):
        try:
            store.decide_view_atomic(P, SUB_VIEW, row_key("s1", rev), "accepted", None,
                                     f"base|rev:{rev}", _sub_eval(), SUB_BY, kind="submittal")
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)

    threads = [threading.Thread(target=go, args=(r,)) for r in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert set(store.get_view_decisions(P, SUB_VIEW)) == {row_key("s1", 0), row_key("s1", 1)}


def test_internal_changes_excludes_ignored_revision_row(store, clock, monkeypatch):
    from backend import internal_columns as ic

    monkeypatch.setattr(ic, "ROUTE_ITEM_KINDS", ("rfi", "submittal"))
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, 1)})
    col, _ = store.create_internal_column(P, ic.check_new_column(
        {"name": "Engr", "type": "text", "scope": "project", "itemKind": "submittal"}),
        by=IC_BY, by_name=IC_NAME)
    since = store.now() - timedelta(minutes=1)
    k0, k1 = row_key("s1", 0), row_key("s1", 1)
    for k, v in ((k0, "AB"), (k1, "CD")):
        store.set_internal_value(P, column_id=col["id"], rfi_id=k, value=v,
                                 expected_version=None, by=IC_BY, by_name=IC_NAME,
                                 audit={"column": col["id"]})
    cells = store.internal_cells(P, [(col["id"], k0), (col["id"], k1)], None)
    assert {k[1]: c["value"] for k, c in cells.items()} == {k0: "AB", k1: "CD"}
    changes = store.internal_changes_since(P, [col["id"]], since, 50, None)
    assert sorted(c["itemId"] for c in changes) == [k0, k1]
    # a draft item state hides its current row's cell only
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, None)}, state="draft")
    cells = store.internal_cells(P, [(col["id"], k0), (col["id"], k1)], None)
    assert [k[1] for k in cells] == [k0]
    # a void item hides every row's cells
    _rev_item(store, clock, "s1", {0: (True, None), 1: (True, None)}, state="void")
    assert store.internal_cells(P, [(col["id"], k0), (col["id"], k1)], None) == {}
    assert store.internal_changes_since(P, [col["id"]], since, 50, None) == []


def test_heads_and_numbers_by_row_key(store, clock):
    _sub_store(store)
    _rev_item(store, clock, "s1", {2: (True, 1)}, number="03 30 00-12")
    key = row_key("s1", 2)
    assert store.submittal_heads(P, [key]) == {key: ("03 30 00-12", "Doors")}
    assert store.submittal_heads(P, ["s1"]) == {"s1": ("03 30 00-12", "Doors")}
    assert store.submittal_numbers(P, [key, "s1", "nope", "s1~x"]) == {
        key: "03 30 00-12", "s1": "03 30 00-12"}


def test_item_scope_ids_are_submittal_ids(store, clock):
    _sub_store(store)
    _rev_item(store, clock, "s1", {0: (True, 3), 1: (True, 1)})
    assert store.item_scope_ids(P, "submittal") == {"s1"}


def test_new_revision_rows_not_new(store, clock):
    """Past revision rows a detail read adds get first_seen_at == their mark (one now)."""
    _sub_store(store)
    _rev_item(store, clock, "s1", {2: (True, 1)})
    clock.advance(minutes=5)
    store.set_submittal_detail(
        P, "s1", revisions=[{"number": n, "steps": []} for n in (0, 1, 2)],
        parties=[BALL_NYA], received_at=None, responded_at=None, took_part=True,
        view_group=1, sig="s", now=clock(),
        revision_rows=(_rv(0, cur=False, mark=clock(), group=3),
                       _rv(1, cur=False, mark=None, group=3),
                       _rv(2, mark=clock(), group=1)))
    seen = 0
    for _, row, _ in store.item_rows_versioned(P, "submittal", None).values():
        if row.revision_no == 0:
            assert row.rev_first_seen_at == row.rev_nya_first_seen_at == clock()
            seen += 1
    assert seen == 1


# ---------------------------------------------------------------- bulk fill (2.8.0)

def _bulk(store, col, items, *, allow=False, run=None):
    return store.set_internal_values_bulk(P, column_id=col["id"], items=items, by=IC_BY,
                                          by_name=IC_NAME, audit_run=run or {"source": "t"},
                                          allow_inactive=allow)


def _vals(store, col) -> dict:
    return {c["rfiId"]: (c["value"], c["version"])
            for c in store.internal_column_values(P, col["id"])}


def test_bulk_fill_empty_only_one_audit_one_notify(store, clock, live):
    hot = _lk_setup(store)
    _ic_set(store, hot, "r1", "A")
    _ic_set(store, hot, "r2", "A")
    _ic_set(store, hot, "r2", "", expected=1)  # cleared: tombstone at version 2
    _lk(store, "r4", key=LK_B, name="Bo", session=S_B)
    live.take()
    n_set = len(_ic_audits(store, "internal_value_set"))
    out = _bulk(store, hot, [("r1", "X"), ("r2", "B"), ("r3", "C"), ("r4", "D"),
                             ("s1~2", "E")], run={"source": "engr_backfill", "file": "a.xlsx"})
    assert out == {"written": ["r2", "r3", "s1~2"], "skipped_not_empty": ["r1"],
                   "locked": ["r4"]}
    assert _vals(store, hot) == {"r1": ("A", 1), "r2": ("B", 3), "r3": ("C", 1),
                                 "s1~2": ("E", 1)}
    [a] = _ic_audits(store, "internal_values_bulk_set")
    d = a["detail"]
    assert (d["column"], d["count"], d["requested"], d["skippedNotEmpty"], d["locked"]) == (
        "hot", 3, 5, 1, 1)
    assert d["run"] == {"source": "engr_backfill", "file": "a.xlsx"}
    assert len(_ic_audits(store, "internal_value_set")) == n_set  # no per-cell audit
    assert _kinds(live.take()) == [("columns", "inc-3", None)]
    # all filled now: nothing written, no audit, no notify
    again = _bulk(store, hot, [("r2", "Z"), ("r3", "C")])
    assert again == {"written": [], "skipped_not_empty": ["r2", "r3"], "locked": []}
    assert len(_ic_audits(store, "internal_values_bulk_set")) == 1
    assert live.take() == []


def test_bulk_fill_validates_all_before_writing(store, clock):
    from backend.internal_columns import InvalidValue

    hot = _lk_setup(store)
    with pytest.raises(InvalidValue):
        _bulk(store, hot, [("r1", "ok"), ("r2", "x" * 501)])
    with pytest.raises(InvalidValue) as e:
        _bulk(store, hot, [("r1", "ok"), ("r2", "  ")])
    assert e.value.code == "empty"
    with pytest.raises(ValueError, match="duplicate_item"):
        _bulk(store, hot, [("r1", "a"), ("r1", "b")])
    with pytest.raises(KeyError):
        _bulk(store, {"id": "nope"}, [("r1", "a")])
    assert _vals(store, hot) == {}
    assert _ic_audits(store, "internal_values_bulk_set") == []
    _ic_archive(store, "hot", True, 1)
    with pytest.raises(ValueError, match="archived"):
        _bulk(store, hot, [("r1", "a")])


def test_bulk_fill_person_rules(store, clock):
    from backend.store import PersonNotAssignable, UnknownPerson

    engr, es, jane = _person_setup(store)
    with pytest.raises(PersonNotAssignable):
        _bulk(store, engr, [("r1", [es]), ("r2", [es, jane])])
    with pytest.raises(UnknownPerson):
        _bulk(store, engr, [("r1", [es, "ffffffffffff"])])
    assert _vals(store, engr) == {}
    out = _bulk(store, engr, [("r1", [es]), ("r2", [jane, es]), ("r3", [jane])], allow=True)
    assert out["written"] == ["r1", "r2", "r3"]
    assert _vals(store, engr) == {"r1": ([es], 1), "r2": ([jane, es], 1), "r3": ([jane], 1)}
    [a] = _ic_audits(store, "internal_values_bulk_set")
    assert a["detail"]["inactivePeople"] == [{"person": jane, "status": "inactive", "cells": 2}]
    assert a["detail"]["itemKind"] == "rfi"
    # inactive people counted over the written cells only (r1 is filled: skipped)
    out = _bulk(store, engr, [("r1", [jane]), ("r4", [jane]), ("r5", [es])], allow=True)
    assert (out["written"], out["skipped_not_empty"]) == (["r4", "r5"], ["r1"])
    last = _ic_audits(store, "internal_values_bulk_set")[0]["detail"]
    assert last["inactivePeople"] == [{"person": jane, "status": "inactive", "cells": 1}]


def test_bulk_fill_takes_over_expired_lock_rows(store, clock):
    """An expired lock row does not hold the cell (it is written); a live one does."""
    hot = _lk_setup(store)
    _lk(store, "r1", key=LK_B, name="Bo", session=S_B, ttl=1)
    _lk(store, "r2", key=LK_A, name="Ann", session=S_A, ttl=60)
    clock.advance(seconds=5)
    if hasattr(store, "_pool"):  # Postgres judges expiry by its own now()
        with store._pool.connection() as conn:
            conn.execute("UPDATE cell_locks SET expires_at = now() - interval '1 second'"
                         " WHERE project_id = %s AND item_id = 'r1'", (P,))
    out = _bulk(store, hot, [("r1", "A"), ("r2", "B")])
    assert (out["written"], out["locked"]) == (["r1"], ["r2"])


# ---------------------------------------------------------------- auto-fill (migration 32)

AF_BY, AF_NAME = "autofill", "Auto-fill"
SSK = {"rule": "attachments", "v": 1, "contains": "SSK"}


def _af_setup(store):
    _ic_setup(store)
    ref = _ic_col(store, "Reference detail", scope="project")
    files = _ic_col(store, "SSK#", type_="files", scope="project")
    return ref, files


def test_migration_32_autofill_is_additive():
    from backend import db

    assert db.MIGRATIONS[-1] == (32, db._MIGRATION_AUTOFILL)
    sql = db._MIGRATION_AUTOFILL
    assert "ADD COLUMN autofill jsonb" in sql and "'files'" in sql
    assert "internal_autofill_dismissed" in db.DATA_TABLES


def test_autofill_rule_set_and_cleared(store, clock):
    from backend import internal_columns as ic

    ref, files = _af_setup(store)
    out = store.update_internal_column(P, ref["id"], expected_version=1, by=IC_BY,
                                       autofill={"rule": "detail_refs"})
    assert out["autofill"] == {"rule": "detail_refs", "v": 1} and out["version"] == 2
    [a] = _ic_audits(store, "internal_column_updated")
    assert a["detail"]["before"]["autofill"] is None
    assert a["detail"]["after"]["autofill"] == {"rule": "detail_refs", "v": 1}
    # a name change keeps the rule
    out = store.update_internal_column(P, ref["id"], expected_version=2, by=IC_BY,
                                       name="Reference details")
    assert out["autofill"] == {"rule": "detail_refs", "v": 1}
    listed = {c["id"]: c for c in store.list_internal_columns(P)}
    assert listed[ref["id"]]["autofill"] == {"rule": "detail_refs", "v": 1}
    with pytest.raises(ic.InvalidColumn) as e:  # Text -> Notes would break the rule
        store.update_internal_column(P, ref["id"], expected_version=3, by=IC_BY,
                                     type_="notes")
    assert e.value.code == "autofill_wrong_type"
    with pytest.raises(ic.InvalidColumn) as e:
        store.update_internal_column(P, files["id"], expected_version=1, by=IC_BY,
                                     autofill={"rule": "detail_refs"})
    assert e.value.code == "autofill_wrong_type"
    out = store.update_internal_column(P, files["id"], expected_version=1, by=IC_BY,
                                       autofill=SSK)
    assert out["autofill"] == SSK
    out = store.update_internal_column(P, ref["id"], expected_version=3, by=IC_BY,
                                       autofill=None)
    assert out["autofill"] is None
    hot = _ic_col(store, "Hot")  # view scope: no rule
    with pytest.raises(ic.InvalidColumn) as e:
        store.update_internal_column(P, hot["id"], expected_version=1, by=IC_BY,
                                     autofill={"rule": "detail_refs"})
    assert e.value.code == "autofill_project_scope"


def test_files_values_round_trip(store, clock):
    from backend.internal_columns import InvalidValue

    _ref, files = _af_setup(store)
    v = [{"src": "acc", "ref": "WyJhLnBkZiIsMF0", "name": "SSK-01.pdf"}]
    cell = _ic_set(store, files, "r1", v)
    assert cell["value"] == v and cell["version"] == 1
    assert _vals(store, files) == {"r1": (v, 1)}
    with pytest.raises(InvalidValue):
        _ic_set(store, files, "r2", [{"src": "web", "ref": "x", "name": "y"}])
    assert _ic_set(store, files, "r1", [], expected=1)["value"] is None


def test_bulk_fill_never_refills_a_cell_someone_else_cleared(store, clock):
    ref, _files = _af_setup(store)
    _ic_set(store, ref, "r1", "6/S7.236")
    _ic_set(store, ref, "r1", "", expected=1)  # a person cleared it
    store.set_internal_values_bulk(P, column_id=ref["id"], items=[("r2", "1/S1.1")],
                                   by=AF_BY, by_name=AF_NAME, audit_run={})
    store.update_autofilled_values(P, column_id=ref["id"], items=[("r2", None, 1)], by=AF_BY,
                                   by_name=AF_NAME, audit_run={})  # Auto-fill cleared it
    out = store.set_internal_values_bulk(
        P, column_id=ref["id"], items=[("r1", "6/S7.236"), ("r2", "2/S2.2"), ("r3", "3/S3.3")],
        by=AF_BY, by_name=AF_NAME, audit_run={"source": "autofill"}, refill_cleared_by=AF_BY)
    assert out == {"written": ["r2", "r3"], "skipped_not_empty": ["r1"], "locked": []}
    assert _vals(store, ref) == {"r2": ("2/S2.2", 3), "r3": ("3/S3.3", 1)}


def test_update_autofilled_values_only_autofill_cells(store, clock, live):
    ref, _files = _af_setup(store)
    store.set_internal_values_bulk(P, column_id=ref["id"],
                                   items=[("r1", "1/S1.1"), ("r2", "2/S2.2"), ("r4", "4/S4.4")],
                                   by=AF_BY, by_name=AF_NAME, audit_run={})
    _ic_set(store, ref, "r2", "mine", expected=1)  # a person owns r2 now
    _ic_set(store, ref, "r3", "typed")
    _lk(store, "r4", col=ref["id"], key=LK_B, name="Bo", session=S_B)
    live.take()
    out = store.update_autofilled_values(
        P, column_id=ref["id"], by=AF_BY, by_name=AF_NAME, audit_run={"run": 7},
        items=[("r1", "1/S1.1; 9/S9.9", 1), ("r2", "x", 2), ("r3", "y", 1),
               ("r4", "z", 1), ("r5", "w", 1)])
    assert out == {"written": ["r1"], "skipped": ["r2", "r3", "r5"], "locked": ["r4"]}
    assert _vals(store, ref)["r1"] == ("1/S1.1; 9/S9.9", 2)
    assert _vals(store, ref)["r2"] == ("mine", 2)
    [a] = _ic_audits(store, "internal_values_autofill_updated")
    assert (a["detail"]["count"], a["detail"]["items"], a["detail"]["run"]) == (
        1, ["r1"], {"run": 7})
    assert _kinds(live.take()) == [("cell", "r1", None)]
    # a stale version is skipped
    out = store.update_autofilled_values(P, column_id=ref["id"], by=AF_BY, by_name=AF_NAME,
                                         audit_run={}, items=[("r1", "q", 1)])
    assert out["skipped"] == ["r1"]
    meta = store.internal_cells_meta(P, ref["id"])
    assert (meta["r1"]["updatedBy"], meta["r1"]["version"]) == (AF_BY, 2)
    assert meta["r2"]["updatedBy"] == IC_BY


def test_update_autofilled_values_many_cells_send_one_columns_event(store, clock, live):
    from backend import internal_columns as ic

    ref, _files = _af_setup(store)
    n = ic.AUTOFILL_CELL_EVENTS_MAX + 1
    ids = [f"r{i:03d}" for i in range(n)]
    store.set_internal_values_bulk(P, column_id=ref["id"], items=[(i, "1/S1.1") for i in ids],
                                   by=AF_BY, by_name=AF_NAME, audit_run={})
    live.take()
    out = store.update_autofilled_values(P, column_id=ref["id"], by=AF_BY, by_name=AF_NAME,
                                         audit_run={}, items=[(i, "2/S2.2", 1) for i in ids])
    assert len(out["written"]) == n
    assert _kinds(live.take()) == [("columns", "project", None)]


def test_internal_cells_meta_of_some_items(store, clock):
    ref, _files = _af_setup(store)
    _ic_set(store, ref, "r1", "a")
    _ic_set(store, ref, "r2", "b")
    assert set(store.internal_cells_meta(P, ref["id"])) == {"r1", "r2"}
    assert set(store.internal_cells_meta(P, ref["id"], ["r2", "r9"])) == {"r2"}
    assert store.internal_cells_meta(P, ref["id"], []) == {}


def test_autofill_dismissed(store, clock):
    ref, files = _af_setup(store)
    assert store.dismiss_autofill(P, column_id=ref["id"], item_id="r1",
                                  values=["6/S7.236", "6/S7.236", "1/S1.1"], by=IC_BY) == 2
    assert store.dismiss_autofill(P, column_id=ref["id"], item_id="r1", values=["1/S1.1"],
                                  by=IC_BY) == 0
    store.dismiss_autofill(P, column_id=files["id"], item_id="r2", values=["ref"], by=IC_BY)
    got = store.autofill_dismissed(P, [ref["id"], files["id"]])
    assert got == {(ref["id"], "r1"): {"6/S7.236", "1/S1.1"}, (files["id"], "r2"): {"ref"}}
    assert store.autofill_dismissed(P, [ref["id"]], ["r2"]) == {}
    with pytest.raises(ValueError, match="bad_dismiss"):
        store.dismiss_autofill(P, column_id=ref["id"], item_id="r1", values=[""], by=IC_BY)


def test_rfi_ids_changed_since(store, clock, rfi_factory):
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    a, b = rfi_factory(), rfi_factory()
    store.upsert_detail_rows(P, [a, b], scope=_all)
    clock.advance(minutes=5)
    since = clock()
    clock.advance(minutes=1)
    assert store.rfi_ids_changed_since(P, since) == []
    store.upsert_detail_rows(P, [{**a, "title": "changed"}], scope=_all)
    assert store.rfi_ids_changed_since(P, since) == [a["id"]]


# ---------------------------------------------------------------- review rounds (migration 30)

def _round_rfi(store, rfi_factory, clock):
    """An RFI NYA answered, then ACC reopened (the sync sees the status move)."""
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r], scope=_all)
    answered = clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": "answered"}], scope=_all)
    clock.advance(hours=5)
    store.upsert_detail_rows(P, [{**r, "status": "open"}], scope=_all)
    return r, answered


def test_reopen_observed_writes_rounds_at_the_previous_write(store, clock, rfi_factory):
    from backend.rfi_rounds import RfiRound
    r, answered = _round_rfi(store, rfi_factory, clock)
    got = store.get_rfi(P, r["id"]).rounds
    assert [(x.round_no, x.started_at, x.start_source) for x in got] == [
        (1, None, "first"), (2, answered, "sync")]
    assert store.rfi_round_ids(P) == [r["id"]]
    assert store.rfi_round_ids(P, since=clock.advance(hours=1)) == []
    assert store.rfi_rounds_health(P) == {"unsplit": 1}
    assert store.rfi_round_ids(P, pending=True) == [r["id"]]  # a sync round: re-planned
    # the same reopen again (an edit while open) adds nothing
    store.upsert_detail_rows(P, [{**r, "status": "open", "title": "edited"}], scope=_all)
    assert len(store.get_rfi(P, r["id"]).rounds) == 2
    assert isinstance(got[0], RfiRound)


def test_single_round_rfi_stores_no_rounds(store, rfi_factory):
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open")
    store.upsert_detail_rows(P, [r], scope=_all)
    store.upsert_detail_rows(P, [{**r, "status": "answered"}], scope=_all)
    store.upsert_detail_rows(P, [{**r, "status": "closed"}], scope=_all)
    assert store.get_rfi(P, r["id"]).rounds == ()
    assert store.rfi_round_ids(P) == [] and store.rfi_rounds_health(P) == {"unsplit": 0}


def test_upsert_rfi_rounds_moves_keeps_first_seen_and_is_quiet(store, clock, rfi_factory):
    from backend.rfi_rounds import RfiRound
    r, answered = _round_rfi(store, rfi_factory, clock)
    stored = store.get_rfi(P, r["id"]).rounds
    log_at = answered + timedelta(hours=4)
    plan = [stored[0], RfiRound(2, log_at, "log", log_at, log_at)]
    gen = store.view_generation(P)
    assert store.upsert_rfi_rounds(P, {r["id"]: plan}) == 1
    assert store.view_generation(P) != gen
    got = store.get_rfi(P, r["id"]).rounds
    assert (got[1].started_at, got[1].start_source, got[1].nya_first_seen_at) == (
        log_at, "log", log_at)
    assert got[1].first_seen_at == stored[1].first_seen_at
    gen = store.view_generation(P)
    assert store.upsert_rfi_rounds(P, {r["id"]: plan}) == 0  # unchanged: nothing written
    assert store.view_generation(P) == gen
    assert store.rfi_rounds_health(P) == {"unsplit": 0}
    assert store.rfi_round_ids(P, pending=True) == []  # settled: no longer re-planned
    with pytest.raises(ValueError):
        store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(2, None, "log")]})


def test_unconfirmed_rounds_count_only_the_current_round(store, clock, rfi_factory):
    from backend.rfi_rounds import RfiRound
    r, answered = _round_rfi(store, rfi_factory, clock)
    assert store.unconfirmed_round_ids(P) == [r["id"]]
    assert store.rfi_rounds_health(P) == {"unsplit": 1}
    # a later round the log confirmed: the earlier sync round no longer counts
    later = answered + timedelta(hours=20)
    store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(3, later, "log", later, later)]})
    assert store.unconfirmed_round_ids(P) == []
    assert store.rfi_rounds_health(P) == {"unsplit": 0}
    # a newer round only the sync saw counts again
    newest = later + timedelta(hours=5)
    store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(4, newest, "sync", newest, newest)]})
    assert store.unconfirmed_round_ids(P) == [r["id"]]
    assert store.rfi_rounds_health(P) == {"unsplit": 1}
    store.mark_deleted(P, [r["id"]])
    assert store.unconfirmed_round_ids(P) == [] and store.rfi_rounds_health(P) == {"unsplit": 0}


def test_unconfirmed_round_stays_with_nya_until_the_log_confirms_it(store, clock, rfi_factory):
    """A co-reviewer answer created after the sync's early round start (the row's previous
    write) but before ACC's real reopen never drops the RFI out of "With NYA now" while only
    the sync saw the round; once the log confirms it the round starts at the log's time."""
    from backend.rfi_rounds import RfiRound
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}])
    store.upsert_detail_rows(P, [r], involved=_widened, scope=_all)
    store.set_received_v2(P, {r["id"]: (clock(), "h1")})
    t1 = clock.advance(hours=1)
    store.upsert_detail_rows(P, [{**r, "status": "answered"}], involved=_widened, scope=_all)
    early = _resp(ME, clock.advance(minutes=30))  # before ACC's real reopen
    reopen_at = clock.advance(minutes=30)
    clock.advance(hours=1)
    r = {**r, "status": "open", "responses": [early]}
    store.upsert_detail_rows(P, [r], involved=_widened, scope=_all)  # the sync sees the reopen
    assert [x.start_source for x in store.get_rfi(P, r["id"]).rounds] == ["first", "sync"]
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (1, t1)
    store.upsert_detail_rows(P, [{**r, "title": "edited"}], involved=_widened, scope=_all)
    assert _d(store, r["id"])["viewGroup"] == 1  # a stored sync round: still not answered
    store.refresh_involvement(P, _widened, "h-new")
    assert _d(store, r["id"])["viewGroup"] == 1
    # the log confirms the reopen after the early answer: still with NYA, start moved
    store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(2, reopen_at, "log", reopen_at,
                                                   reopen_at)]})
    gen = store.view_generation(P)
    entered = store.get_rfi(P, r["id"]).became_candidate_at
    assert store.regroup_after_rounds(P, [r["id"], "missing", r["id"] + "~2"],
                                      involved=_widened) == 1
    assert store.get_rfi(P, r["id"]).became_candidate_at == entered  # 1 -> 1: no new entry
    assert store.view_generation(P) != gen
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (
        1, reopen_at)
    gen = store.view_generation(P)
    assert store.regroup_after_rounds(P, [r["id"]], involved=_widened) == 0  # quiet
    assert store.view_generation(P) == gen
    # NYA answers in the confirmed round: answered as co-reviewer (group 2)
    again = _resp(ME, clock.advance(hours=1))
    store.upsert_detail_rows(P, [{**r, "title": "edited", "responses": [early, again]}],
                             involved=_widened, scope=_all)
    assert (_d(store, r["id"])["viewGroup"], _d(store, r["id"])["openRoundAt"]) == (
        2, reopen_at)


def test_regroup_after_rounds_heals_a_stored_group(store, clock, rfi_factory):
    """A row grouped by the old rule (answered in a sync-only round) is regrouped by the
    pass; single-round RFIs are left alone."""
    from backend.rfi_rounds import RfiRound
    store.create_project(P, "Proj", "acc", "a@nyase.com")
    store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}],
                    responses=[_resp(ME, clock())])
    single = rfi_factory(status="open", assignedTo=[{"id": OTHER}], coReviewers=[{"id": ME}],
                         responses=[_resp(ME, clock())])
    store.set_received_v2(P, {})
    store.upsert_detail_rows(P, [r, single], involved=_widened, scope=_all)
    store.set_received_v2(P, {r["id"]: (clock() - timedelta(hours=1), "h1"),
                              single["id"]: (clock() - timedelta(hours=1), "h1")})
    store.refresh_involvement(P, _widened, "h1")
    assert _d(store, r["id"])["viewGroup"] == 2 and _d(store, single["id"])["viewGroup"] == 2
    start = clock() - timedelta(minutes=30)
    store.upsert_rfi_rounds(P, {r["id"]: [RfiRound(1, None, "first", None, start),
                                          RfiRound(2, start, "sync", start, start)]})
    before = store.get_rfi(P, single["id"]).became_candidate_at
    now = clock.advance(minutes=5)
    assert store.regroup_after_rounds(P, [r["id"], single["id"]], involved=_widened) == 1
    assert _d(store, r["id"])["viewGroup"] == 1 and _d(store, single["id"])["viewGroup"] == 2
    # an entry into "With NYA now" is stamped, as the upsert does (`enters_with_nya`)
    assert store.get_rfi(P, r["id"]).became_candidate_at == now
    assert store.get_rfi(P, single["id"]).became_candidate_at == before
    clock.advance(minutes=5)
    assert store.regroup_after_rounds(P, [r["id"]], involved=_widened) == 0
    assert store.get_rfi(P, r["id"]).became_candidate_at == now  # quiet: kept
    assert store.regroup_after_rounds(P, [], involved=_widened) == 0


def test_unconfirmed_ends_when_the_log_is_read_after_the_round(store, clock, rfi_factory):
    """Once the RFI's activity log is stored after the sync saw the reopen, the round is never
    unconfirmed (the sync's start is the best known): counts, ids and the upsert's group."""
    r, _ = _round_rfi(store, rfi_factory, clock)
    assert store.unconfirmed_round_ids(P) == [r["id"]]
    store.set_activity_log(P, {r["id"]: ("sig-old", None, [])})  # read in the same instant
    clock.advance(minutes=1)
    store.set_activity_log(P, {r["id"]: ("sig-new", None, [
        {"id": "a1", "model": "rfi", "published": "2026-11-01T12:00:00Z",
         "differences": []}])})
    assert store.unconfirmed_round_ids(P) == []
    assert store.rfi_rounds_health(P) == {"unsplit": 0}
    assert store.get_rfi(P, r["id"]).rounds[-1].log_read
    assert store.rfi_round_inputs(P, [r["id"]])[r["id"]]["rounds"][-1].log_read


def test_unconfirmed_count_is_only_with_nya_now(store, clock, rfi_factory):
    r, _ = _round_rfi(store, rfi_factory, clock)
    assert _d(store, r["id"])["viewGroup"] == 1
    assert store.rfi_rounds_health(P) == {"unsplit": 1}
    store.upsert_detail_rows(P, [{**r, "status": "answered"}], scope=_all)  # group 2
    assert store.rfi_rounds_health(P) == {"unsplit": 0}
    assert store.unconfirmed_round_ids(P) == [r["id"]]  # the crawl order still reads it


def test_write_rounds_and_regroup_is_one_transaction(store, clock, rfi_factory, monkeypatch):
    from backend import rfi_rounds as rr
    from backend.rfi_rounds import RfiRound
    r, answered = _round_rfi(store, rfi_factory, clock)
    at = answered + timedelta(hours=4)
    plan = {r["id"]: [RfiRound(2, at, "log", at, at)]}
    real = rr.regroup_plan

    def boom(*a, **k):
        raise RuntimeError("regroup failed")
    monkeypatch.setattr(rr, "regroup_plan", boom)
    before = (store.get_rfi(P, r["id"]).rounds, _d(store, r["id"]))
    with pytest.raises(RuntimeError):
        store.write_rounds_and_regroup(P, plan, [r["id"]])
    assert (store.get_rfi(P, r["id"]).rounds, _d(store, r["id"])) == before  # nothing
    assert store.rfi_round_ids(P, pending=True) == [r["id"]]  # retried by the next pass
    monkeypatch.setattr(rr, "regroup_plan", real)
    assert store.write_rounds_and_regroup(P, plan, [r["id"]]) == (1, 1)
    assert store.get_rfi(P, r["id"]).rounds[1].start_source == "log"
    assert _d(store, r["id"])["openRoundAt"] == at
    assert store.write_rounds_and_regroup(P, plan, [r["id"]]) == (0, 0)  # quiet


def test_rfi_round_inputs(store, clock, rfi_factory):
    r, _ = _round_rfi(store, rfi_factory, clock)
    entries = [{"id": "a1", "model": "rfi", "published": "2026-11-01T12:00:00Z",
                "differences": []}]
    store.set_activity_log(P, {r["id"]: ("sig", None, entries)})
    got = store.rfi_round_inputs(P, [r["id"], "missing"])
    assert set(got) == {r["id"]}
    one = got[r["id"]]
    assert one["data"]["status"] == "open" and one["log"] == entries
    assert one["logCurrent"] is True and len(one["rounds"]) == 2
    assert one["nyaFirstSeenAt"] is not None and one["firstSeenAt"] is not None
