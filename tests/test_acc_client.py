import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from backend.acc import stats
from backend.acc.client import RATE_PAUSE, SCOPES, AccClient, authorize_url
from backend.errors import AccAuthExpired, AccError
from backend.settings import Settings
from tests.fakes import FakeHttp, InMemoryStore

PID = "proj-1"


@pytest.fixture(autouse=True)
def _no_rate_pause():
    """The 429 pause is process-wide: never let one test's pause reach another test."""
    RATE_PAUSE.reset()
    yield
    RATE_PAUSE.reset()


def make_settings() -> Settings:
    return Settings(
        app_env="dev", bind_host="127.0.0.1", aps_client_id="cid", aps_client_secret="secret",
        aps_redirect_uri="http://localhost:8000/callback",
        frontend_origins=("http://localhost:5173",), pg_host="h", pg_db="d", pg_user="u",
        entra_tenant_id=None, entra_api_audience=None, auth_mode="dev",
    )


class Sleeps(list):
    def __call__(self, s):
        self.append(s)


def connected_store(token="old", refresh="r1") -> InMemoryStore:
    store = InMemoryStore()
    store.replace_connection(PID, token, refresh, 3600, "u1", "User One")
    return store


def make_client(http, store=None, sleeps=None):
    return AccClient(make_settings(), store or connected_store(), PID, PID, http=http,
                     sleep=sleeps if sleeps is not None else Sleeps())


def sequence(*responses):
    """Handler returning the given results in order (an Exception instance is raised)."""
    it = iter(responses)
    lock = threading.Lock()

    def handler(*_):
        with lock:
            r = next(it)
        if isinstance(r, BaseException):
            raise r
        return r
    return handler


def token_calls(http):
    return [c for c in http.calls if "authentication/v2/token" in c["url"]]


# ---------------------------------------------------------------- retries

def test_retry_429_retry_after_int_and_date():
    future = datetime.now(timezone.utc) + timedelta(seconds=4)
    http = FakeHttp().route("GET", "/rfis/x", sequence(
        (429, {"e": 1}, {"Retry-After": "3"}),
        (503, {"e": 2}, {"Retry-After": format_datetime(future, usegmt=True)}),
        (200, {"id": "x"}),
    ))
    sleeps = Sleeps()
    client = make_client(http, sleeps=sleeps)
    assert client.rfi_detail("x") == {"id": "x"}
    assert len(http.calls) == 3
    assert sleeps[0] == 3
    assert 2 <= sleeps[1] <= 4
    assert all(c["timeout"] == (10, 60) for c in http.calls)


def test_retry_backoff_without_retry_after_and_cap():
    http = FakeHttp().route("GET", "/rfis/x", sequence(
        (500, None), (502, None, {"Retry-After": "120"}), (200, {"id": "x"})))
    sleeps = Sleeps()
    make_client(http, sleeps=sleeps).rfi_detail("x")
    assert sleeps == [0.5, 8]


def test_429_retry_after_honored_up_to_60s_5xx_still_capped():
    http = FakeHttp().route("GET", "/rfis/x", sequence(
        (429, None, {"Retry-After": "45"}), (429, None, {"Retry-After": "600"}),
        (200, {"id": "x"})))
    sleeps = Sleeps()
    clock = [1000.0]
    client = AccClient(make_settings(), connected_store(), PID, PID, http=http, sleep=sleeps,
                       monotonic=lambda: clock[0])
    assert client.rfi_detail("x") == {"id": "x"}
    assert sleeps == [45, 60]  # each honored once (no double wait for its own pause)

    http2 = FakeHttp().route("GET", "/rfis/x", sequence(
        (503, None, {"Retry-After": "45"}), (200, {"id": "x"})))
    sleeps2 = Sleeps()
    RATE_PAUSE.reset()
    make_client(http2, sleeps=sleeps2).rfi_detail("x")
    assert sleeps2 == [8]  # 5xx backoff unchanged


def test_429_pauses_every_client_in_the_process():
    clock = [1000.0]
    stats.reset()

    def client_for(http, sleeps):
        return AccClient(make_settings(), connected_store(), PID, PID, http=http,
                         sleep=sleeps, monotonic=lambda: clock[0])

    a_sleeps, b_sleeps = Sleeps(), Sleeps()
    a = client_for(FakeHttp().route("GET", "/rfis/x", sequence(
        (429, None, {"Retry-After": "30"}), (200, {"id": "x"}))), a_sleeps)
    assert a.rfi_detail("x") == {"id": "x"}
    assert a_sleeps == [30]

    clock[0] += 10  # a fake sleep does not move the clock: 20 s of the pause remain
    b_http = FakeHttp().route("GET", "/rfis/y", lambda *_: (200, {"id": "y"}))
    b = client_for(b_http, b_sleeps)
    assert b.rfi_detail("y") == {"id": "y"}
    assert b_sleeps == [20]
    totals = stats.snapshot()["totals"]
    assert totals["rate_limited"] == 1
    assert totals["rate_limit_waits"] == 1 and totals["rate_limit_wait_s"] == 20

    clock[0] += 25  # pause over: no wait
    b_sleeps.clear()
    b.rfi_detail("y")
    assert b_sleeps == []
    stats.reset()


def test_rate_pause_wait_is_bounded_and_429_on_last_attempt_still_pauses():
    clock = [50.0]
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (429, None, {"Retry-After": "5"}))
    sleeps = Sleeps()
    client = AccClient(make_settings(), connected_store(), PID, PID, http=http, sleep=sleeps,
                       monotonic=lambda: clock[0])
    with pytest.raises(AccError) as ei:
        client.rfi_detail("x")
    assert ei.value.status == 429
    assert sleeps == [5, 5]
    assert RATE_PAUSE.until() == 55.0  # the last 429 (no retry after it) still sets the pause

    RATE_PAUSE.extend(clock[0] + 500)
    later = Sleeps()
    other = AccClient(make_settings(), connected_store(), PID, PID, sleep=later,
                      http=FakeHttp().route("GET", "/rfis/y", lambda *_: (200, {})),
                      monotonic=lambda: clock[0])
    other.rfi_detail("y")
    assert later == [60]  # never more than RATE_LIMIT_MAX_DELAY


def test_retries_connection_errors():
    http = FakeHttp().route("GET", "/rfis/x", sequence(
        requests.ConnectionError("boom"), requests.Timeout("slow"), (200, {"id": "x"})))
    sleeps = Sleeps()
    assert make_client(http, sleeps=sleeps).rfi_detail("x") == {"id": "x"}
    assert sleeps == [0.5, 1.0]


def test_gives_up_after_3():
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (503, {"e": "down"}))
    sleeps = Sleeps()
    with pytest.raises(AccError) as ei:
        make_client(http, sleeps=sleeps).rfi_detail("x")
    assert ei.value.status == 503
    assert len(http.calls) == 3
    assert len(sleeps) == 2  # no sleep after the last attempt

    http2 = FakeHttp().route("GET", "/rfis/x", sequence(*[requests.ConnectionError("x")] * 3))
    with pytest.raises(AccError):
        make_client(http2).rfi_detail("x")
    assert len(http2.calls) == 3


def test_non_retryable_status_raises_immediately_and_404():
    http = FakeHttp().route("GET", "/rfis/gone", lambda *_: (404, {"msg": "nope"}))
    with pytest.raises(AccError) as ei:
        make_client(http).rfi_detail("gone")
    assert ei.value.status == 404
    assert len(http.calls) == 1


def test_no_credentials_and_empty_body():
    with pytest.raises(AccAuthExpired):
        make_client(FakeHttp(), store=InMemoryStore()).rfi_detail("x")
    http = FakeHttp().route("POST", "search:rfis", lambda *_: (204, None))
    assert make_client(http).search_rfis({"limit": 1}) == {}
    call = http.calls[0]
    assert call["url"].endswith(f"construction/rfis/v3/projects/{PID}/search:rfis")
    assert call["json"] == {"limit": 1}
    assert call["headers"]["Authorization"] == "Bearer old"


# ---------------------------------------------------------------- 401 / refresh

def test_parallel_401_refreshes_once_no_deadlock():
    store = connected_store("old", "r1")

    def rfi(method, url, headers, *_):
        if headers.get("Authorization") == "Bearer new":
            return 200, {"id": url.rsplit("/", 1)[-1]}
        return 401, {"error": "expired"}

    def token(method, url, headers, params, json, data):
        time.sleep(0.05)  # widen the race window
        assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "r1"
        return 200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}

    http = FakeHttp().route("GET", "/rfis/", rfi).route("POST", "authentication/v2/token", token)
    client = make_client(http, store=store)
    barrier = threading.Barrier(8)
    results, errors = {}, []

    def worker(i):
        try:
            barrier.wait(timeout=5)
            results[i] = client.rfi_detail(f"r{i}")
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    t0 = time.monotonic()
    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert time.monotonic() - t0 < 5
    assert not any(t.is_alive() for t in threads)
    assert errors == []
    assert results == {i: {"id": f"r{i}"} for i in range(8)}
    assert len(token_calls(http)) == 1
    assert store.get_credentials(PID).refresh_token == "r2"


def test_refresh_uses_form_body_and_no_semaphore():
    store = connected_store("old", "r1")
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda m, u, h, *_: (200, {"ok": 1}) if h["Authorization"] == "Bearer new" else (401, None))
    http.route("POST", "authentication/v2/token",
               lambda *_: (200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}))
    assert make_client(http, store=store).rfi_detail("x") == {"ok": 1}
    tc = token_calls(http)[0]
    assert tc["json"] is None
    assert tc["data"]["client_id"] == "cid" and tc["data"]["client_secret"] == "secret"
    assert "Authorization" not in tc["headers"]
    assert tc["timeout"] == (10, 20)  # token endpoint only: shorter read timeout


def test_invalid_grant_acc_auth_expired():
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (401, None))
    http.route("POST", "authentication/v2/token",
               lambda *_: (400, {"error": "invalid_grant", "error_description": "expired"}))
    with pytest.raises(AccAuthExpired):
        make_client(http).rfi_detail("x")
    client = make_client(FakeHttp().route("POST", "authentication/v2/token",
                                          lambda *_: (401, {"error": "invalid_grant"})))
    with pytest.raises(AccAuthExpired):
        client._refresh("r1")


def test_transient_token_error_is_acc_error():
    store = connected_store()
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (401, None))
    http.route("POST", "authentication/v2/token", lambda *_: (503, {"error": "unavailable"}))
    with pytest.raises(AccError):
        make_client(http, store=store).rfi_detail("x")
    assert store.get_credentials(PID).access_token == "old"  # nothing replaced

    for handler in (lambda *_: (400, {"error": "invalid_client"}),
                    sequence(requests.ConnectionError("down")),
                    lambda *_: (200, {"no": "token"})):
        c = make_client(FakeHttp().route("POST", "authentication/v2/token", handler))
        with pytest.raises(AccError):
            c._refresh("r1")


def test_second_401_after_refresh_is_auth_expired():
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (401, None))
    http.route("POST", "authentication/v2/token",
               lambda *_: (200, {"access_token": "new", "expires_in": 3600}))
    with pytest.raises(AccAuthExpired):
        make_client(http).rfi_detail("x")
    assert len(token_calls(http)) == 1


# ---------------------------------------------------------------- semaphore

@pytest.mark.timing
def test_semaphore_caps_at_8():
    state = {"cur": 0, "max": 0}
    lock = threading.Lock()

    def slow(*_):
        with lock:
            state["cur"] += 1
            state["max"] = max(state["max"], state["cur"])
        time.sleep(0.05)
        with lock:
            state["cur"] -= 1
        return 200, {"ok": True}

    client = make_client(FakeHttp().route("GET", "/rfis/", slow))
    threads = [threading.Thread(target=client.rfi_detail, args=(f"r{i}",)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert state["max"] == 8


def test_semaphore_released_during_backoff_sleep():
    """A thread sleeping in backoff must not hold a permit."""
    from backend.acc import client as mod

    seen = []

    def sleeper(s):
        seen.append(mod.ACC_SEMAPHORE._value)

    http = FakeHttp().route("GET", "/rfis/x", sequence((503, None), (200, {"ok": 1})))
    make_client(http, sleeps=sleeper).rfi_detail("x")
    assert seen == [8]


# ---------------------------------------------------------------- connect

def token_http():
    return FakeHttp().route(
        "POST", "authentication/v2/token",
        lambda *_: (200, {"access_token": "fresh", "refresh_token": "rf", "expires_in": 3600}))


def test_connect_makes_no_rfi_calls():
    store = InMemoryStore()
    http = token_http()
    client = AccClient(make_settings(), store, PID, None, http=http, sleep=Sleeps())
    client.connect_with_code("code", by="admin@nya.com")
    assert len(http.calls) == 1  # only the token exchange
    tok = http.calls[0]
    assert tok["data"]["grant_type"] == "authorization_code" and tok["data"]["code"] == "code"
    assert tok["data"]["redirect_uri"] == "http://localhost:8000/callback"
    creds = store.get_credentials(PID)
    assert (creds.access_token, creds.refresh_token) == ("fresh", "rf")
    assert store.get_acc_identity(PID) is None  # connected, but no platform user yet
    assert store.list_audit(PID)[0]["action"] == "connected"
    assert store.list_audit(PID)[0]["by"] == "admin@nya.com"

    bad_token = FakeHttp().route("POST", "authentication/v2/token",
                                 lambda *_: (400, {"error": "invalid_grant"}))
    store = InMemoryStore()
    with pytest.raises(AccError):
        make_client(bad_token, store=store).connect_with_code("code")
    assert store.get_credentials(PID) is None


def identify_http(me_status=200, search_status=200):
    http = FakeHttp()
    http.route("GET", "/users/me",
               lambda *_: (me_status, {"user": {"id": "acc-u", "name": "Ann",
                                                 "email": "ann@acc.com"}}))
    http.route("POST", "search:rfis",
               lambda *_: (search_status, {"results": [], "pagination": {"totalResults": 0}}))
    return http


def test_identify_returns_user_and_probes():
    http = identify_http()
    assert make_client(http).identify() == {"user_id": "acc-u", "name": "Ann",
                                            "email": "ann@acc.com"}
    me, search = http.calls
    assert me["url"].endswith(f"construction/rfis/v3/projects/{PID}/users/me")
    assert search["json"]["limit"] == 1 and search["json"]["filter"]["includeHidden"] is True


def test_identify_403_raises():
    for http in (identify_http(me_status=403), identify_http(search_status=403)):
        with pytest.raises(AccError) as ei:
            make_client(http).identify()
        assert ei.value.status == 403


def test_exchange_code_stores_nothing_and_identify_with_raw_token():
    """F2: the new account is verified with its raw token before anything is stored."""
    store = connected_store(token="old-at", refresh="old-rt")
    creds0, ident0 = store.get_credentials(PID), store.get_acc_identity(PID)
    http = identify_http()
    http.route("POST", "authentication/v2/token",
               lambda *_: (200, {"access_token": "new-at", "refresh_token": "new-rt",
                                 "expires_in": 3600}))
    client = make_client(http, store=store)
    tok = client.exchange_code("code")
    assert (tok["access_token"], tok["refresh_token"], tok["expires_in"]) == (
        "new-at", "new-rt", 3600)
    assert store.get_credentials(PID) == creds0 and store.get_acc_identity(PID) == ident0
    who = client.identify(access_token="new-at")
    assert who["user_id"] == "acc-u"
    rfi_calls = [c for c in http.calls if "authentication" not in c["url"]]
    assert rfi_calls and all(c["headers"]["Authorization"] == "Bearer new-at"
                             for c in rfi_calls)
    assert store.get_credentials(PID) == creds0  # still nothing stored

    # a raw-token 401 never refreshes the stored (other account's) credentials
    http = identify_http(me_status=401)
    with pytest.raises(AccAuthExpired):
        make_client(http, store=store).identify(access_token="new-at")
    assert token_calls(http) == [] and store.get_credentials(PID) == creds0

    no_refresh = FakeHttp().route("POST", "authentication/v2/token",
                                  lambda *_: (200, {"access_token": "a", "expires_in": 60}))
    with pytest.raises(AccError):
        make_client(no_refresh, store=store).exchange_code("code")


def test_platform_project_not_set():
    client = AccClient(make_settings(), connected_store(), PID, None, http=FakeHttp(),
                       sleep=Sleeps())
    for call in (client.identify, client.rfi_types, client.location_nodes,
                 lambda: client.search_rfis({}), lambda: client.rfi_detail("r1"),
                 lambda: client.folder_contents("urn:x"),
                 lambda: client.folder_files("urn:x"),
                 lambda: list(client.iter_version("urn:v")),
                 lambda: client.rfi_activities("r1")):
        with pytest.raises(AccError) as ei:
            call()
        assert ei.value.status == 0 and "platform project not set" in str(ei.value)


def test_list_hubs():
    http = FakeHttp().route("GET", "project/v1/hubs", lambda *_: (200, {"data": [
        {"id": "b.h1", "attributes": {"name": "Hub One", "region": "US"}},
        {"id": "b.h2", "attributes": {"name": "Hub Two"}}]}))
    assert make_client(http).list_hubs() == [
        {"id": "b.h1", "name": "Hub One", "region": "US"},
        {"id": "b.h2", "name": "Hub Two", "region": ""}]
    assert http.calls[0]["url"].endswith("project/v1/hubs")


def test_list_projects_pages_and_strips_b_prefix():
    def handler(method, url, headers, params, json, data):
        if not params or not params.get("page[number]"):
            return 200, {"data": [{"id": "b.p1", "attributes": {"name": "P1"}}],
                         "links": {"next": {"href": "https://x/next"}}}
        return 200, {"data": [{"id": "p2", "attributes": {"name": "P2"}}]}
    http = FakeHttp().route("GET", "project/v1/hubs/b.h1/projects", handler)
    assert make_client(http).list_projects("b.h1") == [{"id": "p1", "name": "P1"},
                                                       {"id": "p2", "name": "P2"}]
    assert len(http.calls) == 2


def test_scopes_unchanged():
    assert SCOPES == "data:read account:read offline_access"


def test_authorize_url():
    url = authorize_url(make_settings(), "st8")
    p = urlparse(url)
    q = parse_qs(p.query)
    assert url.startswith("https://developer.api.autodesk.com/authentication/v2/authorize?")
    assert q == {"response_type": ["code"], "client_id": ["cid"],
                 "redirect_uri": ["http://localhost:8000/callback"],
                 "scope": ["data:read account:read offline_access"], "state": ["st8"]}


# ---------------------------------------------------------------- types / version

def test_rfi_types_paginates():
    pages = {0: [{"id": f"t{i}", "name": f"T{i}"} for i in range(200)],
             200: [{"id": "t200", "name": "T200"}, {"id": "t201", "name": None}]}

    def handler(method, url, headers, params, *_):
        off = int(params["offset"])
        return 200, {"results": pages[off],
                     "pagination": {"limit": 200, "offset": off, "totalResults": 202}}

    http = FakeHttp().route("GET", "/rfi-types", handler)
    types = make_client(http).rfi_types()
    assert len(types) == 201 and types["t200"] == "T200" and "t201" not in types
    assert [c["params"]["offset"] for c in http.calls] == [0, 200]


def test_credentials_version():
    store = connected_store()
    client = make_client(FakeHttp(), store=store)
    assert client.credentials_version() == store.get_acc_identity(PID)["version"]
    with pytest.raises(AccAuthExpired):
        make_client(FakeHttp(), store=InMemoryStore()).credentials_version()
    store.clear_connection(PID)  # identity kept, connected=False
    with pytest.raises(AccAuthExpired):
        client.credentials_version()


# ---------------------------------------------------------------- download

FOLDER = "urn:adsk.wipprod:fs.folder:co.ABC"
ITEM = "urn:adsk.wipprod:dm.lineage:XYZ"
VERSION = "urn:adsk.wipprod:fs.file:vf.XYZ?version=1"
STORAGE = "urn:adsk.objects:os.object:wip.dm.prod/abc def.pdf"


def download_http(signed_body):
    http = FakeHttp()
    http.route("GET", "/contents", lambda *_: (200, {"data": [{
        "id": ITEM, "attributes": {"displayName": 'a/b:c?.pdf'},
        "relationships": {"tip": {"data": {"id": VERSION}}}}]}))
    http.route("GET", "/versions/", lambda *_: (200, {"data": {"relationships": {
        "storage": {"data": {"id": STORAGE}}}}}))
    http.route("GET", "signeds3download", lambda *_: (200, signed_body))
    http.route("GET", "s3.example", lambda *_: (200, b"PDFBYTES"))
    return http


def test_download_quotes_and_no_bearer_on_s3():
    from backend.acc import client as mod

    http = download_http({"url": "https://s3.example/file?sig=1"})
    seen = []
    orig = http.request

    def spy(method, url, **kw):
        if "s3.example" in url:
            seen.append(mod.ACC_SEMAPHORE._value)
        return orig(method, url, **kw)

    http.request = spy
    data = b"".join(make_client(http).iter_version(VERSION))
    assert data == b"PDFBYTES"
    version, signed, s3 = http.calls
    assert f"/data/v1/projects/b.{PID}/versions/" in version["url"]  # DM needs b.
    assert "/versions/urn%3Aadsk.wipprod%3Afs.file%3Avf.XYZ%3Fversion%3D1" in version["url"]
    assert signed["url"].endswith(
        "oss/v2/buckets/wip.dm.prod/objects/abc%20def.pdf/signeds3download")
    assert signed["params"] == {"minutesExpiration": 5, "public-resource-fallback": "true"}
    assert signed["headers"]["Authorization"] == "Bearer old"
    assert s3["url"] == "https://s3.example/file?sig=1"
    assert "Authorization" not in s3["headers"]
    assert s3["timeout"] == (10, 60)
    assert s3["stream"] is True  # streamed, never the whole file in one read
    assert seen == [8]  # S3 GET does not take a permit


def test_download_bad_storage_urn_502():
    http = FakeHttp().route("GET", "/versions/", lambda *_: (200, {"data": {"relationships": {
        "storage": {"data": {"id": "urn:other:thing"}}}}}))
    with pytest.raises(AccError) as ei:
        b"".join(make_client(http).iter_version(VERSION))
    assert ei.value.status == 502


def test_folder_files_all_pages_sizes_and_skips_folders():
    def item(i, name, version, kind="items", **attrs):
        out = {"type": kind, "id": f"urn:item:{i}", "attributes": {"displayName": name, **attrs}}
        if version:
            out["relationships"] = {"tip": {"data": {"id": version}}}
        return out

    pages = {
        0: {"data": [item(1, " A.pdf ", "v1", lastModifiedTime="2026-11-30T10:00:00.000Z"),
                     item(2, "Sub", None, kind="folders"),
                     item(3, "no tip.pdf", None)],
            "included": [{"type": "versions", "id": "v1", "attributes": {"storageSize": 1234}}],
            "links": {"next": {"href": "https://x/contents?page%5Bnumber%5D=1"}}},
        1: {"data": [item(4, "B.pdf", "v2")], "included": [], "links": {}},
    }

    def handler(method, url, headers, params, json, data):
        return 200, pages[int((params or {}).get("page[number]", 0))]

    http = FakeHttp().route("GET", "/contents", handler)
    files = make_client(http).folder_files(FOLDER)
    assert files == [
        {"name": "A.pdf", "versionId": "v1", "size": 1234, "modifiedAt": "2026-11-30T10:00:00.000Z"},
        {"name": "B.pdf", "versionId": "v2", "size": None, "modifiedAt": None},
    ]
    assert len(http.calls) == 2


def test_download_streams_in_chunks_and_wraps_transport_errors():
    import requests as rq
    from tests.fakes import FakeResponse

    class Broken(FakeResponse):
        def iter_content(self, chunk_size=8192):
            yield b"part"
            raise rq.exceptions.ChunkedEncodingError("SECRET?sig=1")

    http = download_http({"url": "https://s3.example/file?sig=SECRET"})
    http.route("GET", "s3.example", lambda *_: Broken(200, b""))
    http._routes.insert(0, http._routes.pop())
    gen = make_client(http).iter_version(VERSION)
    assert next(gen) == b"part"
    with pytest.raises(AccError) as ei:
        next(gen)
    assert ei.value.status == 0 and "SECRET" not in str(ei.value)

    http = download_http({"url": "https://s3.example/file"})
    http.route("GET", "s3.example", lambda *_: (_ for _ in ()).throw(rq.exceptions.InvalidURL("x")))
    http._routes.insert(0, http._routes.pop())
    with pytest.raises(AccError) as ei:
        list(make_client(http).iter_version(VERSION))
    assert ei.value.status == 0

    http = download_http({"url": "https://s3.example/file"})
    chunks = list(make_client(http).iter_version(VERSION, chunk_size=3))
    assert chunks == [b"PDF", b"BYT", b"ES"]


def test_download_missing_url_502():
    http = download_http({"nourl": True})
    with pytest.raises(AccError) as ei:
        b"".join(make_client(http).iter_version(VERSION))
    assert ei.value.status == 502
    assert not any("s3.example" in c["url"] for c in http.calls)


# ---------------------------------------------------------------- secrets never leak

def test_redact_url_drops_query():
    from backend.acc.client import redact_url
    assert redact_url("https://s3.example/a/b.pdf?X-Amz-Signature=SECRET&X-Amz-Credential=K") \
        == "https://s3.example/a/b.pdf"


def test_s3_failure_does_not_leak_signed_url(caplog):
    http = download_http({"url": "https://s3.example/file?X-Amz-Signature=SECRET"})
    http.route("GET", "s3.example", lambda *_: (403, b"<Error>SignatureDoesNotMatch SECRET</Error>", {}))
    # first-match routing: put the failing S3 route ahead of the default one
    http._routes.insert(0, http._routes.pop())
    with caplog.at_level("DEBUG"), pytest.raises(AccError) as ei:
        b"".join(make_client(http).iter_version(VERSION))
    assert "SECRET" not in str(ei.value) and "SECRET" not in (ei.value.body or "")
    assert "SECRET" not in caplog.text


def test_retry_log_and_error_do_not_leak_query(caplog):
    http = FakeHttp().route("GET", "s3.example", sequence(*[requests.ConnectionError("SECRET")] * 3))
    client = make_client(http)
    with caplog.at_level("DEBUG"), pytest.raises(AccError) as ei:
        client._send("GET", "https://s3.example/f?sig=SECRET", use_semaphore=False)
    assert "SECRET" not in str(ei.value) and "SECRET" not in (ei.value.body or "")
    assert "SECRET" not in caplog.text


def test_connect_requires_refresh_token():
    http = FakeHttp()
    http.route("POST", "authentication/v2/token",
               lambda *_: (200, {"access_token": "fresh", "expires_in": 3600}))
    store = InMemoryStore()
    with pytest.raises(AccError) as ei:
        make_client(http, store=store).connect_with_code("code")
    assert ei.value.status == 502
    assert store.get_credentials(PID) is None and store.get_acc_identity(PID) is None


def test_non_json_2xx_is_acc_error_502():
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (200, b"<html>gateway</html>", {}))
    with pytest.raises(AccError) as ei:
        make_client(http).rfi_detail("x")
    assert ei.value.status == 502


# ---------------------------------------------------------------- lookups (read-only)

def test_folder_contents_b_prefix_quotes_and_pages():
    pages = {
        0: {"data": [{"id": "i1"}], "links": {"next": {"href": "https://x/contents?page%5Bnumber%5D=1"}}},
        1: {"data": [{"id": "i2"}], "links": {}},
    }

    def handler(method, url, headers, params, json, data):
        return 200, pages[int((params or {}).get("page[number]", 0))]

    http = FakeHttp().route("GET", "/contents", handler)
    items = make_client(http).folder_contents(FOLDER)
    assert [i["id"] for i in items] == ["i1", "i2"]
    first, second = http.calls
    assert first["url"].endswith(
        f"data/v1/projects/b.{PID}/folders/urn%3Aadsk.wipprod%3Afs.folder%3Aco.ABC/contents")
    assert first["headers"]["Authorization"] == "Bearer old"
    assert first["timeout"] == (10, 60)
    assert second["params"]["page[number]"] == 1


def test_folder_contents_keeps_existing_b_prefix_and_retries():
    store = connected_store()
    http = FakeHttp().route("GET", "/contents", sequence((503, {}), (200, {"data": []})))
    sleeps = Sleeps()
    client = AccClient(make_settings(), store, PID, f"b.{PID}", http=http, sleep=sleeps)
    assert client.folder_contents(FOLDER) == []
    assert f"/projects/b.{PID}/folders/" in http.calls[-1]["url"]
    assert "b.b." not in http.calls[-1]["url"]
    assert len(sleeps) == 1


def test_folder_contents_404_raises():
    http = FakeHttp().route("GET", "/contents", lambda *_: (404, {"errors": []}))
    with pytest.raises(AccError) as e:
        make_client(http).folder_contents(FOLDER)
    assert e.value.status == 404


def test_location_nodes_paginates():
    nodes = [{"id": f"n{i}", "parentId": None, "type": "Root", "name": f"N{i}"} for i in range(203)]

    def handler(method, url, headers, params, json, data):
        off = int(params["offset"])
        lim = int(params["limit"])
        return 200, {"results": nodes[off:off + lim],
                     "pagination": {"limit": lim, "offset": off, "totalResults": len(nodes)}}

    http = FakeHttp().route("GET", "/trees/default/nodes", handler)
    got = make_client(http).location_nodes()
    assert [n["id"] for n in got] == [n["id"] for n in nodes]
    assert http.calls[0]["url"].endswith(
        f"construction/locations/v2/projects/{PID}/trees/default/nodes")
    assert [c["params"]["offset"] for c in http.calls] == [0, 200]


def test_store_calls_use_project_and_paths_use_platform_project():
    """The connection row is the project's own; ACC paths use the platform project id."""
    store = InMemoryStore()
    store.replace_connection("proj-x", "tok-x", "r-x", 3600, "u1", "User One")
    store.replace_connection("proj-y", "tok-y", "r-y", 3600, "u2", "User Two")
    http = FakeHttp().route("GET", "/rfis/r1", lambda *_: (200, {"id": "r1"}))
    client = AccClient(make_settings(), store, "proj-x", "plat-1", http=http, sleep=Sleeps())
    assert client.rfi_detail("r1") == {"id": "r1"}
    call = http.calls[-1]
    assert call["url"].endswith("construction/rfis/v3/projects/plat-1/rfis/r1")
    assert call["headers"]["Authorization"] == "Bearer tok-x"
    assert client.credentials_version() == store.get_acc_identity("proj-x")["version"]


# ---------------------------------------------------------------- RFI attachment records

def _record(i, **kw):
    return {"attachmentId": f"a{i}", "rfiId": "r1", "attachmentType": "rfiResponse",
            "displayName": f"Real {i}.pdf", "fileName": f"5c84c8fa-0392-4b0b-a175-{i:012d}.pdf",
            "domainEntityId": "resp-1", "createdBy": "U1", "createdAt": None,
            "deletedAt": None, **kw}


def test_rfi_attachments_single_page_without_pagination():
    http = FakeHttp().route("GET", "/rfis/r%201/attachments",
                            lambda *_: (200, {"results": [_record(1), "junk"]}))
    out = make_client(http).rfi_attachments("r 1")
    assert [r["displayName"] for r in out] == ["Real 1.pdf"]
    assert "construction/rfis/v3/projects/proj-1/rfis/r%201/attachments" in http.calls[0]["url"]
    assert http.calls[0]["method"] == "GET"


def test_rfi_attachments_paginates_by_offset():
    pages = {0: [_record(i) for i in range(200)], 200: [_record(200)]}

    def handler(method, url, headers, params, *_):
        off = int((params or {}).get("offset") or 0)
        return 200, {"results": pages[off],
                     "pagination": {"limit": 200, "offset": off, "totalResults": 201}}

    http = FakeHttp().route("GET", "/attachments", handler)
    out = make_client(http).rfi_attachments("r1")
    assert len(out) == 201
    assert [int((c["params"] or {}).get("offset") or 0) for c in http.calls] == [0, 200]
    assert all(c["params"]["limit"] == 200 for c in http.calls)


def test_rfi_attachments_follows_next_token_and_stops_on_repeat():
    def handler(method, url, headers, params, *_):
        token = (params or {}).get("nextToken")
        if token is None:
            return 200, {"results": [_record(1)], "pagination": {"nextToken": "t2"}}
        return 200, {"results": [_record(2)], "pagination": {"nextToken": "t2"}}

    http = FakeHttp().route("GET", "/attachments", handler)
    out = make_client(http).rfi_attachments("r1")
    assert [r["attachmentId"] for r in out] == ["a1", "a2"]
    assert len(http.calls) == 2


def test_rfi_attachments_404_raises():
    http = FakeHttp().route("GET", "/attachments", lambda *_: (404, {}))
    with pytest.raises(AccError) as e:
        make_client(http).rfi_attachments("r1")
    assert e.value.status == 404


# ---------------------------------------------------------------- early refresh

def test_token_near_expiry_refreshes_before_the_call():
    store = connected_store()
    now = [store.get_credentials(PID).expires_at - timedelta(seconds=60)]
    http = FakeHttp()
    http.route("GET", "/rfis/x",
               lambda m, u, h, *_: (200, {"ok": 1}) if h["Authorization"] == "Bearer new" else (401, None))
    http.route("POST", "authentication/v2/token",
               lambda *_: (200, {"access_token": "new", "refresh_token": "r2", "expires_in": 3600}))
    client = AccClient(make_settings(), store, PID, PID, http=http, sleep=Sleeps(),
                       now=lambda: now[0])
    assert client.rfi_detail("x") == {"ok": 1}
    rfi_calls = [c for c in http.calls if "/rfis/x" in c["url"]]
    assert len(rfi_calls) == 1  # no wasted 401
    assert len(token_calls(http)) == 1


def test_fresh_token_does_not_refresh():
    store = connected_store()
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (200, {"ok": 1}))
    assert make_client(http, store=store).rfi_detail("x") == {"ok": 1}
    assert token_calls(http) == []


def test_failed_early_refresh_falls_back_to_current_token():
    store = connected_store()
    now = store.get_credentials(PID).expires_at - timedelta(seconds=30)
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (200, {"ok": 1}))
    http.route("POST", "authentication/v2/token", lambda *_: (503, None))
    client = AccClient(make_settings(), store, PID, PID, http=http, sleep=Sleeps(),
                       now=lambda: now)
    assert client.rfi_detail("x") == {"ok": 1}
    assert store.get_credentials(PID).access_token == "old"


def test_dead_refresh_token_on_early_refresh_is_auth_expired():
    store = connected_store()
    now = store.get_credentials(PID).expires_at - timedelta(seconds=30)
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (200, {"ok": 1}))
    http.route("POST", "authentication/v2/token", lambda *_: (400, {"error": "invalid_grant"}))
    client = AccClient(make_settings(), store, PID, PID, http=http, sleep=Sleeps(),
                       now=lambda: now)
    with pytest.raises(AccAuthExpired):
        client.rfi_detail("x")


def test_failed_early_refresh_cools_down():
    store = connected_store()
    t = [store.get_credentials(PID).expires_at - timedelta(seconds=90)]
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (200, {"ok": 1}))
    http.route("POST", "authentication/v2/token", lambda *_: (503, None))
    client = AccClient(make_settings(), store, PID, PID, http=http, sleep=Sleeps(),
                       now=lambda: t[0])
    client.rfi_detail("x")
    first = len(token_calls(http))
    assert first >= 1
    t[0] += timedelta(seconds=30)
    client.rfi_detail("x")
    assert len(token_calls(http)) == first  # within the cooldown: no new attempt
    t[0] += timedelta(seconds=31)
    client.rfi_detail("x")
    assert len(token_calls(http)) > first  # cooldown over: tries again


def test_download_after_listing_skips_versions_call():
    http = FakeHttp()
    http.route("GET", "signeds3download",
               lambda *_: (200, {"url": "https://s3.example/file?sig=1"}))
    http.route("GET", "s3.example", lambda *_: (200, b"PDFBYTES"))
    http.route("GET", "/contents", lambda *_: (200, {
        "data": [{"id": ITEM, "attributes": {"displayName": "a.pdf"},
                  "relationships": {"tip": {"data": {"id": VERSION}}}}],
        "included": [{"type": "versions", "id": VERSION, "attributes": {"storageSize": 8},
                      "relationships": {"storage": {"data": {"id": STORAGE}}}}]}))
    client = make_client(http)
    client.folder_files("urn:folder")
    assert b"".join(client.iter_version(VERSION)) == b"PDFBYTES"
    assert not [c for c in http.calls if "/versions/" in c["url"]]
    signed = [c for c in http.calls if "signeds3download" in c["url"]]
    assert signed[0]["url"].endswith(
        "oss/v2/buckets/wip.dm.prod/objects/abc%20def.pdf/signeds3download")


def test_listing_without_storage_still_reads_version():
    http = download_http({"url": "https://s3.example/file?sig=1"})
    client = make_client(http)
    client.folder_files("urn:folder")  # the default listing has no `included`
    assert b"".join(client.iter_version(VERSION)) == b"PDFBYTES"
    assert [c for c in http.calls if "/versions/" in c["url"]]


def test_callers_queued_behind_a_failed_early_refresh_do_not_retry_it():
    store = connected_store()
    t = [store.get_credentials(PID).expires_at - timedelta(seconds=90)]
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (200, {"ok": 1}))
    http.route("POST", "authentication/v2/token", lambda *_: (503, None))
    client = AccClient(make_settings(), store, PID, PID, http=http, sleep=Sleeps(),
                       now=lambda: t[0])
    stale = store.get_credentials(PID)
    client.rfi_detail("x")  # the first caller's early refresh fails
    first = len(token_calls(http))
    # a caller that read the credentials before the failure, queued on the refresh lock
    assert client._refresh_if_expiring(stale) is stale
    assert len(token_calls(http)) == first


# ---------------------------------------------------------------- paging helpers

def _pages_http(pages):
    """FakeHttp answering GET /paged with `pages` in order (each a JSON body)."""
    return FakeHttp().route("GET", "/paged", sequence(*[(200, p) for p in pages]))


def _offset_read(http, **kw):
    client = make_client(http)
    return client, list(client._offset_pages("x/paged", limit=2, **kw))


def test_offset_pages_requests_and_stop_conditions():
    stats.reset()
    # stops when the total is reached; the first request has no offset unless asked
    http = _pages_http([{"results": [1, 2], "pagination": {"totalResults": 3}},
                        {"results": [3], "pagination": {"totalResults": 3}}])
    client, got = _offset_read(http)
    assert got == [[1, 2], [3]]
    assert [c["params"] for c in http.calls] == [{"limit": 2}, {"limit": 2, "offset": 2}]
    http = _pages_http([{"results": [1], "pagination": {"totalResults": 1}}])
    assert _offset_read(http, offset_first=True)[1] == [[1]]
    assert http.calls[0]["params"] == {"limit": 2, "offset": 0}
    # no total, or an empty page, ends it
    assert _offset_read(_pages_http([{"results": [1]}]))[1] == [[1]]
    assert _offset_read(_pages_http([{"results": [],
                                      "pagination": {"totalResults": 9}}]))[1] == [[]]
    # a nextToken is ignored unless followed
    http = _pages_http([{"results": [1], "pagination": {"nextToken": "a"}}])
    assert _offset_read(http)[1] == [[1]]
    # followed tokens win over the offset; a repeated token stops
    http = _pages_http([{"results": [1], "pagination": {"nextToken": "a", "totalResults": 1}},
                        {"results": [2], "pagination": {"nextToken": "b"}},
                        {"results": [3], "pagination": {"nextToken": "a"}}])
    client, got = _offset_read(http, follow_token=True)
    assert got == [[1], [2], [3]]
    assert [c["params"] for c in http.calls] == [
        {"limit": 2}, {"limit": 2, "nextToken": "a"}, {"limit": 2, "nextToken": "b"}]
    # a token on an empty page stops
    http = _pages_http([{"results": [], "pagination": {"nextToken": "a"}}])
    assert _offset_read(http, follow_token=True)[1] == [[]]
    # offsets count the `rows` of each page
    http = _pages_http([{"results": [{"a": 1}, "junk"], "pagination": {"totalResults": 2}},
                        {"results": [{"b": 2}], "pagination": {"totalResults": 2}}])
    rows = lambda p: [r for r in p["results"] if isinstance(r, dict)]  # noqa: E731
    assert _offset_read(http, rows=rows)[1] == [[{"a": 1}], [{"b": 2}]]
    assert http.calls[1]["params"] == {"limit": 2, "offset": 1}
    assert client.truncated_total() == 0
    stats.reset()


def test_offset_pages_max_page_guard():
    stats.reset()
    more = {"results": [1, 2], "pagination": {"totalResults": 100}}
    client, got = _offset_read(_pages_http([more] * 3), max_pages=3)
    assert len(got) == 3 and client.truncated_total() == 1
    # done exactly at the cap: not flagged
    last = {"results": [1, 2], "pagination": {"totalResults": 6}}
    client, got = _offset_read(_pages_http([last] * 3), max_pages=3)
    assert len(got) == 3 and client.truncated_total() == 0
    stats.reset()


def test_link_pages_requests_stop_and_guard():
    stats.reset()
    nxt = {"data": [1], "links": {"next": {"href": "https://x/next"}}}
    http = _pages_http([nxt, {"data": [2], "links": {}}])
    client = make_client(http)
    assert [p["data"] for p in client._link_pages("x/paged", 5)] == [[1], [2]]
    assert [c["params"] for c in http.calls] == [None, {"page[number]": 1}]
    http = _pages_http([{"data": [], "links": {"next": {"href": "https://x/next"}}}])
    client = make_client(http)
    assert len(list(client._link_pages("x/paged", 5))) == 1
    http = _pages_http([nxt] * 2)
    client = make_client(http)
    assert len(list(client._link_pages("x/paged", 2))) == 2
    assert client.truncated_total() == 1
    stats.reset()


# ---------------------------------------------------------------- page caps (truncation)

def _endless_offset(method, url, headers, params, *_):
    off = int((params or {}).get("offset") or 0)
    return 200, {"results": [{"id": f"e{off}"}], "pagination": {"totalResults": 10 ** 6}}


def _endless_token(method, url, headers, params, *_):
    n = int(((params or {}).get("nextToken") or "t0")[1:])
    return 200, {"results": [{"id": f"e{n}"}], "pagination": {"nextToken": f"t{n + 1}"}}


def _endless_links(method, url, headers, params, *_):
    return 200, {"data": [{"id": "x", "type": "items"}],
                 "links": {"next": {"href": "https://x/next"}}}


@pytest.mark.parametrize("route,handler,read,pages,template", [
    ("/activities", _endless_token, lambda c: c.rfi_activities("r-secret"), 20,
     "construction/rfis/v3/projects/{id}/rfis/{id}/activities"),
    ("/activities", _endless_offset, lambda c: c.rfi_activities("r-secret"), 20,
     "construction/rfis/v3/projects/{id}/rfis/{id}/activities"),
    ("/comments", _endless_offset, lambda c: c.rfi_comments("r-secret"), 10,
     "construction/rfis/v3/projects/{id}/rfis/{id}/comments"),
    ("/attachments", _endless_token, lambda c: c.rfi_attachments("r-secret"), 10,
     "construction/rfis/v3/projects/{id}/rfis/{id}/attachments"),
    ("/contents", _endless_links, lambda c: c.folder_contents("urn:secret"), 10,
     "data/v1/projects/{id}/folders/{id}/contents"),
    ("/contents", _endless_links, lambda c: c.folder_files("urn:secret"), 10,
     "data/v1/projects/{id}/folders/{id}/contents"),
    ("/projects", _endless_links, lambda c: c.list_projects("b.hub-secret"), 50,
     "project/v1/hubs/{id}/projects"),
])
def test_page_cap_with_more_pages_is_flagged_and_warned(route, handler, read, pages, template,
                                                        caplog):
    stats.reset()
    http = FakeHttp().route("GET", route, handler)
    client = make_client(http)
    with caplog.at_level("WARNING"):
        out = read(client)
    assert len(http.calls) == pages
    if read.__code__.co_names[-1] != "folder_files":  # folder_files skips tip-less items
        assert len(out) == pages  # what was read is still returned
    assert client.truncations == {template: 1}
    assert client.truncated_total() == 1
    snap = stats.snapshot()
    assert snap["totals"]["truncated"] == 1
    assert snap["truncated"] == [{"project": PID, "path": template, "n": 1}]
    warned = [r.getMessage() for r in caplog.records if "page cap" in r.getMessage()]
    assert warned and template in warned[0]
    assert not any("secret" in r.getMessage() for r in caplog.records)  # no ids logged
    stats.reset()


def test_reads_that_end_on_their_own_are_not_flagged():
    stats.reset()
    pages = {0: [{"id": f"a{i}"} for i in range(50)], 50: [{"id": "last"}]}

    def acts(method, url, headers, params, *_):
        off = int((params or {}).get("offset") or 0)
        return 200, {"results": pages[off], "pagination": {"totalResults": 51}}

    http = FakeHttp().route("GET", "/activities", acts)
    client = make_client(http)
    assert len(client.rfi_activities("r1")) == 51
    # exactly at the cap but done: 20 pages whose last one has no next link
    calls = {"n": 0}

    def links(method, url, headers, params, *_):
        calls["n"] += 1
        nxt = {"next": {"href": "https://x"}} if calls["n"] < 50 else {}
        return 200, {"data": [{"id": f"p{calls['n']}"}], "links": nxt}

    client.http = FakeHttp().route("GET", "/projects", links)
    assert len(client.list_projects("b.h")) == 50
    assert client.truncated_total() == 0
    assert stats.snapshot()["totals"].get("truncated", 0) == 0


# ---------------------------------------------------------------- lost refresh answer (C5)

@pytest.mark.parametrize("exc,lost", [
    (requests.ReadTimeout("slow"), True),
    (requests.ConnectionError("reset"), True),
    (requests.ConnectTimeout("never connected"), False),
])
def test_lost_refresh_answer_is_logged_without_tokens(exc, lost, caplog):
    stats.reset()
    store = connected_store("old-access", "r1-secret")
    http = FakeHttp()
    http.route("GET", "/rfis/x", lambda *_: (401, None))
    http.route("POST", "authentication/v2/token", sequence(exc))
    client = make_client(http, store=store)
    with caplog.at_level("WARNING"):
        with pytest.raises(AccError) as ei:
            client.rfi_detail("x")
    assert ei.value.status == 0
    msgs = [r.getMessage() for r in caplog.records]
    assert any("refresh response lost" in m and "may be stale" in m for m in msgs) is lost
    assert (client.refresh_response_lost_at is not None) is lost
    assert stats.snapshot()["totals"].get("token_refresh_lost", 0) == (1 if lost else 0)
    assert not any("r1-secret" in m or "old-access" in m for m in msgs)
    assert token_calls(http)[0]["timeout"] == (10, 20)
    assert store.get_credentials(PID).refresh_token == "r1-secret"  # refresh_locked unchanged
    stats.reset()


def test_lost_code_exchange_is_not_a_lost_refresh(caplog):
    http = FakeHttp().route("POST", "authentication/v2/token",
                            sequence(requests.ReadTimeout("slow")))
    client = AccClient(make_settings(), InMemoryStore(), PID, None, http=http, sleep=Sleeps())
    with caplog.at_level("WARNING"):
        with pytest.raises(AccError):
            client.exchange_code("code")
    assert client.refresh_response_lost_at is None
    assert not any("refresh response lost" in r.getMessage() for r in caplog.records)


def test_rate_pause_extended_while_sleeping_is_waited_out_within_the_budget():
    """A concurrent 429 that extends the pause while this call sleeps: the call waits again
    (never sends inside the pause), but never more than RATE_LIMIT_MAX_DELAY per attempt."""
    clock = [50.0]
    RATE_PAUSE.extend(70.0)
    sent_at = []

    def sleep(s):
        clock[0] += s
        if clock[0] == 70.0:
            RATE_PAUSE.extend(100.0)  # another caller hit a 429 meanwhile

    def handler(*_):
        sent_at.append(clock[0])
        return (200, {"id": "x"})

    client = AccClient(make_settings(), connected_store(), PID, PID, sleep=sleep,
                       http=FakeHttp().route("GET", "/rfis/x", handler),
                       monotonic=lambda: clock[0])
    assert client.rfi_detail("x") == {"id": "x"}
    assert sent_at == [100.0]

    RATE_PAUSE.reset()
    clock[0] = 0.0
    RATE_PAUSE.extend(50.0)
    sent_at.clear()

    def sleep_extending(s):
        clock[0] += s
        RATE_PAUSE.extend(clock[0] + 50)  # keeps getting extended

    client.sleep = sleep_extending
    client.rfi_detail("x")
    assert sent_at == [60.0]  # bounded: 60 s per attempt


def test_rate_pause_extended_while_queued_for_the_permit_is_waited_out(monkeypatch):
    import backend.acc.client as client_mod
    clock = [0.0]
    real = client_mod.ACC_SEMAPHORE
    extended = []

    class Sem:
        def acquire(self):
            real.acquire()
            if not extended:  # a 429 elsewhere while this call queued for a permit
                extended.append(1)
                RATE_PAUSE.extend(clock[0] + 20)

        def release(self):
            real.release()

        def __enter__(self):
            self.acquire()

        def __exit__(self, *a):
            self.release()

    monkeypatch.setattr(client_mod, "ACC_SEMAPHORE", Sem())
    sent_at = []

    def sleep(s):
        clock[0] += s

    def handler(*_):
        sent_at.append(clock[0])
        return (200, {})

    client = AccClient(make_settings(), connected_store(), PID, PID, sleep=sleep,
                       http=FakeHttp().route("GET", "/rfis/x", handler),
                       monotonic=lambda: clock[0])
    client.rfi_detail("x")
    assert sent_at == [20.0]


# ---------------------------------------------------------------- deadlines (one-file download)

def _clocked(http, start=100.0):
    """A client whose sleeps move its monotonic clock."""
    clock = [start]
    sleeps = Sleeps()

    def sleep(s):
        sleeps.append(s)
        clock[0] += s
    client = AccClient(make_settings(), connected_store(), PID, PID, http=http, sleep=sleep,
                       monotonic=lambda: clock[0])
    return client, clock, sleeps


def test_deadline_bounds_retries_and_http_timeouts():
    """With a deadline, a retry whose backoff would end past it is never started, every
    timeout fits in the time left, and running out is AccError(0) (as a dropped connection)."""
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (503, {}, {"Retry-After": "4"}))
    client, clock, sleeps = _clocked(http)
    with pytest.raises(AccError) as ei:
        client.request("GET", client._rfi_path("rfis/x"), deadline=clock[0] + 6.0)
    assert ei.value.status == 0
    assert len(http.calls) == 2 and sleeps == [4.0]  # the third attempt would start after 108
    assert http.calls[0]["timeout"] == (6.0, 6.0) and http.calls[1]["timeout"] == (2.0, 2.0)
    assert clock[0] <= 106.0


def test_deadline_already_past_sends_nothing():
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (200, {}))
    client, clock, _ = _clocked(http)
    with pytest.raises(AccError) as ei:
        client.request("GET", client._rfi_path("rfis/x"), deadline=clock[0] - 1)
    assert ei.value.status == 0 and http.calls == []


def test_deadline_never_waits_out_a_rate_pause_that_ends_after_it():
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (200, {}))
    client, clock, sleeps = _clocked(http)
    RATE_PAUSE.extend(clock[0] + 30)
    with pytest.raises(AccError) as ei:
        client.request("GET", client._rfi_path("rfis/x"), deadline=clock[0] + 5)
    assert ei.value.status == 0 and http.calls == [] and sum(sleeps) == 0


def test_deadline_bounds_the_wait_for_an_acc_permit():
    import backend.acc.client as client_mod
    http = FakeHttp().route("GET", "/rfis/x", lambda *_: (200, {}))
    client = make_client(http)
    taken = 0
    try:
        while client_mod.ACC_SEMAPHORE.acquire(blocking=False):
            taken += 1
        started = time.monotonic()
        with pytest.raises(AccError) as ei:
            client.request("GET", client._rfi_path("rfis/x"), deadline=time.monotonic() + 0.2)
        assert ei.value.status == 0 and http.calls == []
        assert time.monotonic() - started < 5
    finally:
        for _ in range(taken):
            client_mod.ACC_SEMAPHORE.release()


def test_deadline_reaches_the_folder_listing_and_the_s3_read():
    http = download_http({"url": "https://s3.example/file?sig=1"})
    client, clock, _ = _clocked(http)
    deadline = clock[0] + 30.0
    files = client.folder_files(FOLDER, deadline=deadline)
    assert b"".join(client.iter_version(files[0]["versionId"], deadline=deadline)) == b"PDFBYTES"
    assert http.calls and all(c["timeout"] == (10, 30.0) for c in http.calls)
    # no deadline: the usual timeouts
    http2 = download_http({"url": "https://s3.example/file?sig=1"})
    b"".join(make_client(http2).iter_version(VERSION))
    assert all(c["timeout"] == (10, 60) for c in http2.calls)


def test_deadline_stops_a_retrying_s3_get():
    http = download_http({"url": "https://s3.example/file?sig=1"})
    http.route("GET", "s3.example", lambda *_: (503, b"", {"Retry-After": "5"}))
    http._routes.insert(0, http._routes.pop())
    client, clock, _ = _clocked(http)
    with pytest.raises(AccError) as ei:
        b"".join(client.iter_version(VERSION, deadline=clock[0] + 8.0))
    assert ei.value.status == 0
    assert len([c for c in http.calls if "s3.example" in c["url"]]) == 2
