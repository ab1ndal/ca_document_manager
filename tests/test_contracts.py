"""Task 0 contracts: columns, settings guard, InMemoryStore smoke tests, fakes."""
from datetime import datetime, timedelta, timezone

import pytest

from backend import settings as settings_mod
from backend.errors import AccError, Conflict
from backend.rfi_columns import extract_columns
from backend.settings import Settings
from tests import fixtures
from tests.fakes import FakeHttp, jwks, make_jwt

UTC = timezone.utc

ENV_KEYS = [
    "APP_ENV", "BIND_HOST", "APS_CLIENT_ID", "APS_CLIENT_SECRET", "APS_REDIRECT_URI",
    "ACC_PROJECT_ID", "FRONTEND_URL", "PG_HOST", "PG_DB", "PG_USER",
    "ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE", "AUTH_MODE",
    "TOKEN_ENC_KEYS", "TOKEN_ENC_ALLOW_PLAINTEXT",
    "PG_PORT", "PG_PASSWORD", "PG_ALLOW_REMOTE", "ENV_FILE", "LOG_FORMAT",
]

BASE_ENV = {
    "APP_ENV": "prod",
    "APS_CLIENT_ID": "cid",
    "APS_CLIENT_SECRET": "secret",
    "APS_REDIRECT_URI": "https://api.example.com/callback",
    "ACC_PROJECT_ID": "proj-1",
    "FRONTEND_URL": "https://app.example.com,https://alt.example.com",
    "PG_HOST": "pg.example.com",
    "PG_DB": "cadocmgr_test",
    "PG_USER": "someone@example.com",
    "ENTRA_TENANT_ID": "tenant",
    "ENTRA_API_AUDIENCE": "11111111-2222-3333-4444-555555555555",
    "TOKEN_ENC_KEYS": fixtures.TEST_TOKEN_KEY,
}

# a local database (password auth): what APP_ENV=dev runs against
LOCAL_DB = {"PG_HOST": "localhost", "PG_PASSWORD": "local-pw"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Isolated environment: no real .env, only what the test sets."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: False)
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)

    def set_env(**values):
        for k, v in values.items():
            if v is None:
                monkeypatch.delenv(k, raising=False)
            else:
                monkeypatch.setenv(k, v)

    return set_env


# ---------------------------------------------------------------- columns

def test_extract_columns():
    rfi = {
        "id": "r1",
        "customIdentifier": "05887",
        "status": "openRev1",
        "assignedTo": [{"id": "U1", "type": "user"}, {"id": "U2", "type": "user"}],
        "rfiTypeId": "t-1",
        "createdAt": "2026-02-04T19:33:52.814Z",
        "updatedAt": "2026-02-04T20:30:54Z",
    }
    cols = extract_columns(rfi)
    assert cols == {
        "custom_identifier": "05887",
        "status": "openRev1",
        "assigned_ids": ["U1", "U2"],
        "rfi_type_id": "t-1",
        "created_at": datetime(2026, 2, 4, 19, 33, 52, 814000, tzinfo=UTC),
        "acc_updated_at": datetime(2026, 2, 4, 20, 30, 54, tzinfo=UTC),
    }
    assert cols["created_at"].tzinfo is not None

    empty = extract_columns({"id": "r2", "assignedTo": None})
    assert empty["assigned_ids"] == []
    assert empty["created_at"] is None and empty["acc_updated_at"] is None


# ---------------------------------------------------------------- settings

def test_settings_loads_full_env(env):
    env(**BASE_ENV)
    s = Settings.from_env()
    assert s.app_env == "prod"
    assert s.bind_host == "0.0.0.0"
    assert s.auth_mode == "entra"
    assert s.frontend_origins == ("https://app.example.com", "https://alt.example.com")
    assert not hasattr(s, "project_id")  # ACC_PROJECT_ID: only the register-existing CLI
    with pytest.raises(Exception):
        s.app_env = "dev"  # frozen


def test_settings_token_keys(env):
    from backend.secrets_box import SecretBox, generate_key
    k2 = generate_key()
    env(**{**BASE_ENV, "TOKEN_ENC_KEYS": f" {k2} , {fixtures.TEST_TOKEN_KEY} ,"})
    s = Settings.from_env()
    assert s.token_enc_keys == (k2, fixtures.TEST_TOKEN_KEY)  # current first
    assert not s.token_plaintext_allowed
    assert k2 not in repr(s)  # keys never end up in a repr / log line
    assert SecretBox.from_settings(s).encrypting


def test_settings_prod_refuses_missing_token_keys(env):
    # prod: no keys -> refused, even with the plaintext escape hatch
    for allow in (None, "1"):
        env(**{**BASE_ENV, "TOKEN_ENC_KEYS": None, "TOKEN_ENC_ALLOW_PLAINTEXT": allow})
        with pytest.raises(RuntimeError, match="TOKEN_ENC_KEYS"):
            Settings.from_env()
        with pytest.raises(RuntimeError, match="TOKEN_ENC_KEYS"):
            Settings.from_env(require_entra=False)  # the CLIs too


def test_settings_dev_plaintext_only_when_allowed(env):
    from backend.secrets_box import SecretBox
    env(**{**BASE_ENV, **LOCAL_DB, "APP_ENV": "dev", "TOKEN_ENC_KEYS": None})
    with pytest.raises(RuntimeError, match="TOKEN_ENC_ALLOW_PLAINTEXT"):
        Settings.from_env()
    env(TOKEN_ENC_ALLOW_PLAINTEXT="1")
    s = Settings.from_env()
    assert s.token_enc_keys == () and s.token_plaintext_allowed
    box = SecretBox.from_settings(s)
    assert not box.encrypting and box.seal("t") == "t"
    # a key wins over the escape hatch
    env(TOKEN_ENC_KEYS=fixtures.TEST_TOKEN_KEY)
    s = Settings.from_env()
    assert not s.token_plaintext_allowed and SecretBox.from_settings(s).encrypting


def test_settings_malformed_token_key(env):
    env(**{**BASE_ENV, "TOKEN_ENC_KEYS": f"{fixtures.TEST_TOKEN_KEY},not-a-key-SECRETISH"})
    with pytest.raises(RuntimeError) as e:
        Settings.from_env()
    assert "#2" in str(e.value) and "SECRETISH" not in str(e.value)


def test_secret_box_from_directly_built_prod_settings_refuses():
    """Settings built in code (not from_env) are re-checked where the store is built."""
    import dataclasses as dc
    from backend.secrets_box import SecretBox, TokenCryptoError
    s = dc.replace(_settings_stub(), app_env="prod", token_plaintext_allowed=True)
    with pytest.raises(TokenCryptoError):
        SecretBox.from_settings(s)


def _settings_stub() -> Settings:
    return Settings(app_env="dev", bind_host="127.0.0.1", aps_client_id="c",
                    aps_client_secret="s", aps_redirect_uri="http://localhost/cb",
                    frontend_origins=("http://localhost:5173",), pg_host="h", pg_db="d",
                    pg_user="u", entra_tenant_id=None, entra_api_audience=None,
                    auth_mode="dev")


def test_settings_parse_firm_lists(env):
    env(**{**BASE_ENV, "FIRM_ADMINS": " A@x.com, b@x.com ,", "FIRM_PRINCIPALS": "P@x.com"})
    s = Settings.from_env()
    assert s.firm_admins == frozenset({"a@x.com", "b@x.com"})
    assert s.firm_principals == frozenset({"p@x.com"})
    env(**{**BASE_ENV, "FIRM_ADMINS": None, "FIRM_PRINCIPALS": None})
    s = Settings.from_env()
    assert s.firm_admins == frozenset() and s.firm_principals == frozenset()


def test_settings_do_not_need_acc_project_id(env):
    env(**{**BASE_ENV, "ACC_PROJECT_ID": None})
    assert not hasattr(Settings.from_env(), "project_id")


def test_settings_missing_env(env):
    env(**{**BASE_ENV, "APS_CLIENT_SECRET": None, "PG_USER": None, "ENTRA_TENANT_ID": None})
    with pytest.raises(RuntimeError) as e:
        Settings.from_env()
    msg = str(e.value)
    assert "APS_CLIENT_SECRET" in msg and "PG_USER" in msg and "ENTRA_TENANT_ID" in msg


def test_settings_sync_cli_without_entra(env):
    env(**{**BASE_ENV, "ENTRA_TENANT_ID": None, "ENTRA_API_AUDIENCE": None})
    with pytest.raises(RuntimeError):
        Settings.from_env()
    s = Settings.from_env(require_entra=False)
    assert s.entra_tenant_id is None and s.entra_api_audience is None


def test_dev_auth_refused_outside_loopback_dev(env):
    local = {**BASE_ENV, **LOCAL_DB, "FRONTEND_URL": "http://localhost:5173", "AUTH_MODE": "dev"}
    # prod env + dev auth -> refused
    env(**{**local, "APP_ENV": "prod"})
    with pytest.raises(RuntimeError):
        Settings.from_env()
    # dev env but public bind host -> refused
    env(**{**local, "APP_ENV": "dev", "BIND_HOST": "0.0.0.0"})
    with pytest.raises(RuntimeError):
        Settings.from_env()
    # dev env, loopback, but a non-local origin -> refused
    env(**{**local, "APP_ENV": "dev", "BIND_HOST": "127.0.0.1",
           "FRONTEND_URL": "http://localhost:5173,https://app.example.com"})
    with pytest.raises(RuntimeError):
        Settings.from_env()
    # dev env, default (loopback) bind host, local origins -> allowed
    env(**{**local, "APP_ENV": "dev", "BIND_HOST": None})
    s = Settings.from_env()
    assert s.auth_mode == "dev" and s.bind_host == "127.0.0.1"
    for host in ("localhost", "::1"):
        env(BIND_HOST=host)
        assert Settings.from_env().bind_host == host


# ---------------------------------------------------------------- database host (local vs Azure)

def test_settings_remote_host_uses_entra_no_password(env):
    env(**BASE_ENV)
    s = Settings.from_env()
    assert s.pg_host == "pg.example.com" and s.pg_port == 5432 and s.pg_password is None
    assert not settings_mod.is_local_host(s.pg_host)


def test_settings_default_host_is_azure(env):
    env(**{**BASE_ENV, "PG_HOST": None})
    assert Settings.from_env().pg_host == settings_mod.DEFAULT_PG_HOST


def test_settings_local_host_password_auth(env):
    env(**{**BASE_ENV, **LOCAL_DB, "PG_PORT": "5433"})
    s = Settings.from_env()
    assert s.pg_host == "localhost" and s.pg_port == 5433 and s.pg_password == "local-pw"
    assert "local-pw" not in repr(s)  # never in a repr / log line


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "LOCALHOST"])
def test_is_local_host(host):
    assert settings_mod.is_local_host(host)


@pytest.mark.parametrize("host", ["pg.example.com", settings_mod.DEFAULT_PG_HOST, "", None,
                                  "localhost.example.com", "10.0.0.1"])
def test_is_not_local_host(host):
    assert not settings_mod.is_local_host(host)


def test_settings_local_host_requires_password(env):
    env(**{**BASE_ENV, "PG_HOST": "127.0.0.1"})
    with pytest.raises(RuntimeError, match="PG_PASSWORD"):
        Settings.from_env()
    with pytest.raises(RuntimeError, match="PG_PASSWORD"):
        Settings.from_env(require_entra=False)  # the CLIs too


def test_settings_password_with_remote_host_refused(env):
    env(**{**BASE_ENV, "PG_PASSWORD": "pw-SECRETISH"})
    with pytest.raises(RuntimeError, match="PG_PASSWORD") as e:
        Settings.from_env()
    assert "SECRETISH" not in str(e.value)


def test_settings_bad_port(env):
    for bad in ("abc", "0", "70000"):
        env(**{**BASE_ENV, **LOCAL_DB, "PG_PORT": bad})
        with pytest.raises(RuntimeError, match="PG_PORT"):
            Settings.from_env()


def test_settings_dev_refuses_remote_host_unless_allowed(env):
    env(**{**BASE_ENV, "APP_ENV": "dev"})
    with pytest.raises(RuntimeError, match="PG_ALLOW_REMOTE") as e:
        Settings.from_env()
    assert "ENV_FILE=.env.production" in str(e.value)
    with pytest.raises(RuntimeError, match="PG_ALLOW_REMOTE"):
        Settings.from_env(require_entra=False)  # the CLIs too
    env(PG_HOST=None)  # the Azure default counts as remote
    with pytest.raises(RuntimeError, match="PG_ALLOW_REMOTE"):
        Settings.from_env()
    env(PG_ALLOW_REMOTE="0")
    with pytest.raises(RuntimeError, match="PG_ALLOW_REMOTE"):
        Settings.from_env()
    env(PG_ALLOW_REMOTE="1")
    s = Settings.from_env()
    assert s.app_env == "dev" and s.pg_host == settings_mod.DEFAULT_PG_HOST
    # a local database never needs the override
    env(**LOCAL_DB, PG_ALLOW_REMOTE=None)
    assert Settings.from_env().pg_host == "localhost"


def test_settings_prod_remote_host_unchanged(env):
    env(**{**BASE_ENV, "PG_ALLOW_REMOTE": None})
    assert Settings.from_env().pg_host == "pg.example.com"


def test_settings_env_file_load_order(env, monkeypatch, tmp_path, caplog):
    """ENV_FILE wins; else `.env.local` in the current directory; else no file (`.env` is
    retired: never loaded, only a warning when it is the only file there)."""
    calls = []
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: calls.append(a) or False)
    env(**BASE_ENV)
    # nothing there: environment only (as on Azure), no warning
    with caplog.at_level("WARNING", logger="backend.settings"):
        Settings.from_env()
    assert calls == [] and ".env" not in caplog.text
    # an old `.env` alone is never read, only warned about
    (tmp_path / ".env").write_text("PG_HOST=old.example.com\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="backend.settings"):
        Settings.from_env()
    assert calls == []
    assert ".env is no longer read" in caplog.text and "local_db_setup" in caplog.text
    assert "ENV_FILE=.env.production" in caplog.text
    # `.env.local` in the current directory
    caplog.clear()
    (tmp_path / ".env.local").write_text("PG_HOST=localhost\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="backend.settings"):
        Settings.from_env()
    assert calls == [(str(tmp_path / ".env.local"),)] and "no longer read" not in caplog.text
    # ENV_FILE beats `.env.local`
    prod = tmp_path / ".env.production"
    prod.write_text("PG_HOST=pg.example.com\n", encoding="utf-8")
    env(ENV_FILE=str(prod))
    calls.clear()
    Settings.from_env()
    assert calls == [(str(prod),)]
    env(ENV_FILE=str(tmp_path / "missing.env"))
    with pytest.raises(RuntimeError, match="ENV_FILE"):
        Settings.from_env()


def test_env_file_path_helper(tmp_path):
    assert settings_mod.env_file_path({}, tmp_path) is None
    (tmp_path / ".env").write_text("X=1\n", encoding="utf-8")
    assert settings_mod.env_file_path({}, tmp_path) is None  # `.env` is retired
    (tmp_path / ".env.local").write_text("X=1\n", encoding="utf-8")
    assert settings_mod.env_file_path({}, tmp_path) == str(tmp_path / ".env.local")
    assert settings_mod.env_file_path({"ENV_FILE": " .env.production "}, tmp_path) == (
        ".env.production")
    assert (settings_mod.LOCAL_ENV_FILE, settings_mod.PROD_ENV_FILE) == (
        ".env.local", ".env.production")


def test_settings_env_file_values_are_loaded(env, monkeypatch, tmp_path):
    """The real python-dotenv: ENV_FILE's values land in the environment, not `.env.local`'s;
    without ENV_FILE `.env.local`'s do, never `.env`'s."""
    from dotenv import load_dotenv
    monkeypatch.setattr(settings_mod, "load_dotenv", load_dotenv)
    (tmp_path / ".env").write_text("PG_HOST=retired.example.com\nPG_DB=retired\n",
                                   encoding="utf-8")
    (tmp_path / ".env.local").write_text(
        "PG_HOST=localhost\nPG_PASSWORD=x\nPG_DB=from_local\n", encoding="utf-8")
    other = tmp_path / ".env.other"
    other.write_text("PG_HOST=other.example.com\nPG_DB=from_other\n", encoding="utf-8")
    env(**{**BASE_ENV, "PG_HOST": None, "PG_DB": None, "ENV_FILE": str(other)})
    s = Settings.from_env()
    assert s.pg_host == "other.example.com" and s.pg_db == "from_other"
    for k in ("PG_HOST", "PG_DB", "PG_PASSWORD", "ENV_FILE"):
        monkeypatch.delenv(k, raising=False)
    s = Settings.from_env()
    assert s.pg_host == "localhost" and s.pg_db == "from_local"


# ---------------------------------------------------------------- InMemoryStore

P = "proj-1"
ME = fixtures.NYA_USER_ID


def test_candidate_transition_sets_became_candidate_at(memory_store, clock, rfi_factory):
    memory_store.replace_connection(P, "at", "rt", 3600, ME, "NYA")
    r = rfi_factory(status="draft", assignedTo=[{"id": ME, "type": "user"}])
    t0 = clock.now()
    memory_store.upsert_search_rows(P, [r])
    stored = memory_store.get_rfi(P, r["id"])
    assert stored.became_candidate_at is None
    assert stored.first_seen_at == t0
    assert memory_store.candidate_ids(P, ME) == set()

    clock.advance(minutes=5)
    t1 = clock.now()
    memory_store.upsert_search_rows(P, [{**r, "status": "open"}])
    assert memory_store.get_rfi(P, r["id"]).became_candidate_at == t1
    assert memory_store.candidate_ids(P, ME) == {r["id"]}

    # staying a candidate does not move the timestamp
    clock.advance(minutes=5)
    memory_store.upsert_detail_rows(P, [{**r, "status": "openRev1", "title": "x"}])
    stored = memory_store.get_rfi(P, r["id"])
    assert stored.became_candidate_at == t1 and stored.first_seen_at == t0
    assert [c.data["id"] for c in memory_store.open_candidates(P, ME)] == [r["id"]]

    # deleted rows are not candidates
    memory_store.mark_deleted(P, {r["id"]})
    assert memory_store.candidate_ids(P, ME) == set()
    assert memory_store.all_ids(P) == set()


def test_decision_tombstone_versioning(memory_store):
    ok = lambda row: ("sig1", True)  # noqa: E731
    d1 = memory_store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "sig1", ok, "oid|upn")
    assert d1.version == 1 and d1.decision == "accepted"
    # stale expected_version None ("no row ever") now conflicts
    with pytest.raises(Conflict):
        memory_store.decide_view_atomic(P, "inc-3", "r1", "rejected", None, "sig1", ok, "oid|upn")
    d2 = memory_store.decide_view_atomic(P, "inc-3", "r1", None, 1, "sig1", ok, "oid|upn")
    assert d2.version == 2 and d2.decision is None
    assert memory_store.get_view_decisions(P, "inc-3")["r1"].decision is None  # tombstone kept
    # ABA: a writer still holding version 1 must fail after the clear
    with pytest.raises(Conflict):
        memory_store.decide_view_atomic(P, "inc-3", "r1", "accepted", 1, "sig1", ok, "oid|upn")
    d3 = memory_store.decide_view_atomic(P, "inc-3", "r1", "accepted", 2, "sig1", ok, "oid|upn")
    assert d3.version == 3


def test_decision_conflicts_on_signature_and_eligibility(memory_store):
    with pytest.raises(Conflict):
        memory_store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "old",
                                   lambda row: ("new", True), "x")
    with pytest.raises(Conflict):
        memory_store.decide_view_atomic(P, "inc-3", "r1", "accepted", None, "s",
                                   lambda row: ("s", False), "x")
    called = []
    with pytest.raises(ValueError):
        memory_store.decide_view_atomic(P, "inc-3", "r1", "maybe", None, "s",
                                   lambda row: called.append(1) or ("s", True), "x")
    assert called == []
    assert memory_store.get_view_decisions(P, "inc-3") == {}


def test_search_upsert_preserves_custom_attributes(memory_store, rfi_factory):
    r = rfi_factory()
    memory_store.upsert_detail_rows(P, [r])
    assert memory_store.open_without_detail(P) == []
    search_row = {k: v for k, v in r.items() if k not in ("customAttributes", "draftResponses")}
    search_row["title"] = "Renamed"
    memory_store.upsert_search_rows(P, [search_row])
    stored = memory_store.get_rfi(P, r["id"])
    assert stored.data["title"] == "Renamed"
    assert stored.data["customAttributes"] == r["customAttributes"]
    assert stored.has_detail is True

    fresh = rfi_factory()
    memory_store.upsert_search_rows(P, [fresh])
    assert memory_store.open_without_detail(P) == [fresh["id"]]


def test_sync_lock_is_exclusive_and_released(memory_store):
    with memory_store.try_sync_lock(P) as lock:
        assert lock is not None and lock.alive()
        with memory_store.try_sync_lock(P) as again:
            assert again is None
    with pytest.raises(RuntimeError):
        with memory_store.try_sync_lock(P) as lock:
            raise RuntimeError("boom")
    with memory_store.try_sync_lock(P) as lock:
        assert lock is not None


def test_sync_state_and_health(memory_store, clock):
    from datetime import datetime as _dt, timezone as _tz
    clock.set(_dt(2026, 11, 25, 20, 0, tzinfo=_tz.utc))  # 12:00 PT: inside the sync hours
    memory_store.start_sync(P, "incremental")
    assert memory_store.sync_health(P)["running"] is True
    # an unfinished previous run is recorded as interrupted
    memory_store.start_sync(P, "incremental")
    assert memory_store.get_sync_state(P, "incremental")["error"] == "interrupted"
    wm = clock.now()
    memory_store.finish_sync(P, "incremental", "ok", {"n": 1}, [], None, wm)
    memory_store.start_sync(P, "full")
    memory_store.finish_sync(P, "full", "warning", {}, ["w"], None, None)
    st = memory_store.get_sync_state(P, "incremental")
    assert st["watermark"] == wm and st["last_success_at"] == wm
    h = memory_store.sync_health(P)
    assert h["running"] is False and h["stale"] is False
    clock.advance(minutes=31)
    assert memory_store.sync_health(P)["stale"] is True
    memory_store.start_sync(P, "incremental")
    memory_store.finish_sync(P, "incremental", "error", {}, [], "acc down", None)
    st = memory_store.get_sync_state(P, "incremental")
    assert st["watermark"] == wm and st["last_success_at"] == wm  # unchanged
    assert memory_store.sync_health(P)["lastError"] == "acc down"


def test_oauth_state_single_use(memory_store, clock):
    state, nonce = memory_store.create_oauth_state(P, "admin-oid", "admin@nya.com")
    assert memory_store.consume_oauth_state(state, "wrong") is None
    state, nonce = memory_store.create_oauth_state(P, "admin-oid", "admin@nya.com")
    assert memory_store.consume_oauth_state(state, nonce) == (P, "admin-oid", "admin@nya.com", ())
    assert memory_store.consume_oauth_state(state, nonce) is None
    state, nonce = memory_store.create_oauth_state(P, "admin-oid", "admin@nya.com")
    clock.advance(minutes=11)
    assert memory_store.consume_oauth_state(state, nonce) is None


def test_connection_lifecycle_and_refresh(memory_store):
    s, _ = memory_store.create_oauth_state(P, "a", "a@nya.com")
    g1 = memory_store.replace_connection(P, "at1", "rt1", 3600, ME, "NYA")
    assert memory_store.consume_oauth_state(s, _) is None  # states cleared
    assert memory_store.get_acc_identity(P)["version"] == g1
    creds = memory_store.get_credentials(P)
    assert creds.access_token == "at1"
    cv1 = creds.version
    calls = []

    def do_refresh(rt):
        calls.append(rt)
        return {"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600}

    c2 = memory_store.refresh_locked(P, cv1, do_refresh)
    assert c2.access_token == "at2" and c2.version > cv1 and calls == ["rt1"]
    # stale caller gets the already-refreshed creds without refreshing again
    assert memory_store.refresh_locked(P, cv1, do_refresh).access_token == "at2"
    assert calls == ["rt1"]
    g2 = memory_store.clear_connection(P)
    assert g2 > g1
    assert memory_store.get_credentials(P) is None
    ident = memory_store.get_acc_identity(P)
    assert ident == {"user_id": ME, "name": "NYA", "email": "", "connected": False,
                     "version": g2, "connected_at": ident["connected_at"],
                     "connected_by": "system"}


def test_refresh_does_not_bump_generation(memory_store):
    """A routine token refresh must not fence a running sync: only replace/clear move the
    connection generation, while Credentials.version moves on every credential write."""
    g1 = memory_store.replace_connection(P, "at1", "rt1", 3600, ME, "NYA")
    cv1 = memory_store.get_credentials(P).version
    refreshed = memory_store.refresh_locked(
        P, cv1, lambda rt: {"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600})
    assert refreshed.version > cv1
    assert memory_store.get_acc_identity(P)["version"] == g1
    memory_store.refresh_locked(
        P, refreshed.version,
        lambda rt: {"access_token": "at3", "refresh_token": "rt3", "expires_in": 3600})
    assert memory_store.get_acc_identity(P)["version"] == g1
    # reconnect: new generation, and the credential version keeps increasing
    g2 = memory_store.replace_connection(P, "at4", "rt4", 3600, ME, "NYA")
    assert g2 > g1 and memory_store.get_acc_identity(P)["version"] == g2
    assert memory_store.get_credentials(P).version > refreshed.version
    # a refresher holding a pre-reconnect credential version does not refresh again
    assert memory_store.refresh_locked(P, cv1, lambda rt: 1 / 0).access_token == "at4"
    g3 = memory_store.clear_connection(P)
    assert g3 > g2 and memory_store.get_acc_identity(P)["version"] == g3


def test_visits_keep_larger(memory_store, clock):
    t = clock.now()
    memory_store.set_last_seen(P, "oid", "INC 3", t)
    memory_store.set_last_seen(P, "oid", "INC 3", t - timedelta(hours=1))
    assert memory_store.get_last_seen(P, "oid", "INC 3") == t
    assert memory_store.get_last_seen(P, "oid", "INC 4") is None


# ---------------------------------------------------------------- fakes

def test_fixtures_real_world_strings():
    by_ident = {r["customIdentifier"]: r for r in fixtures.REAL_RFIS}
    assert by_ident["05887"]["title"] == "NC3 - ALL - MC13x31.8 Increase Due To Lack Of Availability"
    assert fixtures.RFI_TYPES[by_ident["05819"]["rfiTypeId"]] == "INC 2 - Structural RFI "
    assert by_ident["05819"]["question"] == "Coordinate with INC3 slab edge."
    assert fixtures.RFI_TYPES[by_ident["00928"]["rfiTypeId"]] == "INC 3 - Structural RFI"


def test_fake_acc_paging_and_shift(fake_acc, rfi_factory):
    for _ in range(5):
        fake_acc.add(rfi_factory())
    body = {"filter": {"includeHidden": True}, "sort": [{"field": "createdAt", "order": "ASC"}],
            "limit": 2, "offset": 0}
    first = fake_acc.search_rfis(body)
    assert first["pagination"] == {"limit": 2, "offset": 0, "totalResults": 5}
    fake_acc.shift_on_page(1)
    second = fake_acc.search_rfis({**body, "offset": 2})
    third = fake_acc.search_rfis({**body, "offset": 4})
    third_more = fake_acc.search_rfis({**body, "offset": 6})
    seen = [r["id"] for r in first["results"] + second["results"] + third["results"]
            + third_more["results"]]
    assert second["pagination"]["totalResults"] == 5  # totals still match
    deleted, added = fake_acc.shift_events[0]
    live = {r["id"] for r in fake_acc.rfis.values() if not r.get("_deleted")}
    assert len(live - set(seen)) == 1  # one row skipped
    with pytest.raises(AccError) as e:
        fake_acc.rfi_detail(deleted)
    assert e.value.status == 404
    offsets = [c[1]["offset"] for c in fake_acc.calls if c[0] == "search_rfis"]
    assert offsets == [0, 2, 4, 6]


def test_fake_acc_filters_and_edit(fake_acc, rfi_factory):
    a = fake_acc.add(rfi_factory(status="open"))
    b = fake_acc.add(rfi_factory(status="closed"))
    res = fake_acc.search_rfis({"filter": {"status": ["open"], "includeHidden": True}})
    assert [r["id"] for r in res["results"]] == [a["id"]]
    assert "customAttributes" not in res["results"][0]
    before = fake_acc.rfi_detail(b["id"])["updatedAt"]
    fake_acc.edit(b["id"], status="open")
    after = fake_acc.rfi_detail(b["id"])["updatedAt"]
    assert after > before
    since = after.replace("Z", "").split(".")[0] + "Z"
    res = fake_acc.search_rfis({"filter": {"updatedAt": f"{since}..9999-12-31T23:59:59Z",
                                           "includeHidden": True}})
    assert [r["id"] for r in res["results"]] == [b["id"]]
    fake_acc.fail_with = AccError(503)
    with pytest.raises(AccError):
        fake_acc.rfi_types()


@pytest.mark.parametrize("rng", [
    "2026-11-01T00:00:00Z..",                          # open-ended high
    "..2026-11-01T00:00:00Z",                          # open-ended low
    "2026-11-01T00:00:00Z",                            # no range at all
    "2026-11-01T00:00:00.500Z..9999-12-31T23:59:59Z",  # sub-second
    "2026-11-01T00:00:00+00:00..9999-12-31T23:59:59Z",  # not Z form
])
def test_fake_acc_rejects_non_closed_ranges(fake_acc, rfi_factory, rng):
    fake_acc.add(rfi_factory())
    for fld in ("updatedAt", "createdAt"):
        with pytest.raises(AccError) as e:
            fake_acc.search_rfis({"filter": {fld: rng, "includeHidden": True}})
        assert e.value.status == 400 and e.value.body == "PATTERN"


def test_fake_acc_accepts_closed_range(fake_acc, rfi_factory):
    fake_acc.add(rfi_factory())
    res = fake_acc.search_rfis({"filter": {
        "updatedAt": "2000-01-01T00:00:00Z..9999-12-31T23:59:59Z", "includeHidden": True}})
    assert res["pagination"]["totalResults"] == 1


def test_fake_http_routes():
    http = FakeHttp()
    http.route("GET", "/things", lambda m, u, h, p, j, d: (200, {"ok": True}, {"X": "1"}))
    resp = http.request("GET", "https://x/things?a=1", params={"a": 1})
    assert resp.status_code == 200 and resp.json() == {"ok": True} and resp.headers["X"] == "1"
    assert http.calls[0]["method"] == "GET"


def test_make_jwt_round_trip():
    import jwt
    token = make_jwt({"sub": "x", "aud": "a"})
    header = jwt.get_unverified_header(token)
    jwk = next(k for k in jwks()["keys"] if k["kid"] == header["kid"])
    pub = jwt.PyJWK(jwk).key
    assert jwt.decode(token, pub, algorithms=["RS256"], audience="a")["sub"] == "x"


def test_retired_catalog_source_env_warns(env, monkeypatch, caplog):
    """`FIELD_CATALOG_SOURCE` is retired: a leftover setting only warns (never a startup
    failure); unset -> no warning."""
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: False)
    env(**BASE_ENV)
    monkeypatch.delenv("FIELD_CATALOG_SOURCE", raising=False)
    with caplog.at_level("WARNING", logger="backend.settings"):
        Settings.from_env()
    assert "FIELD_CATALOG_SOURCE" not in caplog.text
    monkeypatch.setenv("FIELD_CATALOG_SOURCE", "legacy")
    with caplog.at_level("WARNING", logger="backend.settings"):
        Settings.from_env()
    assert "FIELD_CATALOG_SOURCE is retired and ignored" in caplog.text
