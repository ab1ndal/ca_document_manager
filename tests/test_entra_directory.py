"""Microsoft Graph user reader (backend/entra_directory.py): a stub session, a fake credential and a
fake sleep; no real Graph call. Fixture people are invented."""
from __future__ import annotations

import logging
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from backend import entra_directory as ed
from backend.entra_directory import GraphDirectory, GraphError

BASE = "https://graph.microsoft.com/v1.0"
NEXT = (BASE + "/users?$select=id,displayName&$top=999"
        "&$skiptoken=RFNwdAIAAQAAACpVc2VyXzEyMzQ1Njc4LTEyMzQtMTIzNC0xMjM0LTEyMzQ1Njc4OTAxMg")


def _oid(n: int) -> str:
    return f"0a1b2c3d-0000-4000-8000-{n:012d}"


def _graph_user(n: int, **kw) -> dict:
    u = {"id": _oid(n), "displayName": f"Zelda Quill{n}", "givenName": "Zelda",
         "surname": f"Quill{n}", "userPrincipalName": f"zquill{n}@example-test.com",
         "mail": f"zelda.quill{n}@example-test.com", "accountEnabled": True,
         "userType": "Member", "jobTitle": "Engineer", "department": "Structures",
         "createdDateTime": "2025-01-01T00:00:00Z"}
    u.update(kw)
    return u


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def page(users, next_link=None):
    body = {"value": users}
    if next_link:
        body["@odata.nextLink"] = next_link
    return Resp(200, body)


class StubSession:
    """Answers queued responses in order and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.requests.append({"url": url, "params": params, "headers": dict(headers or {}),
                              "timeout": timeout, "allow_redirects": allow_redirects})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeCredential:
    def __init__(self, wall, *, lifetime=3600, fail=None):
        self.wall = wall
        self.lifetime = lifetime
        self.fail = fail
        self.calls = 0

    def get_token(self, scope):
        assert scope == "https://graph.microsoft.com/.default"
        self.calls += 1
        if self.fail:
            raise self.fail
        return SimpleNamespace(token=f"secret-token-{self.calls}",
                               expires_on=self.wall() + self.lifetime)


class Clock:
    def __init__(self):
        self.t = 1_000.0

    def __call__(self):
        return self.t


def make(*responses, lifetime=3600, fail=None):
    clock = Clock()
    wall = Clock()
    sleeps: list[float] = []

    def sleep(s):
        sleeps.append(s)
        clock.t += s
        wall.t += s

    session = StubSession(*responses)
    cred = FakeCredential(wall, lifetime=lifetime, fail=fail)
    d = GraphDirectory(cred, session=session, sleep=sleep, clock=clock, wall=wall)
    return SimpleNamespace(d=d, session=session, cred=cred, sleeps=sleeps, clock=clock, wall=wall)


def test_first_url_has_select_filter_top():
    """R2.3: `$select` + `$top`, no `$filter` (guests dropped client-side)."""
    g = make(page([_graph_user(1)]))
    g.d.list_users()
    (req,) = g.session.requests
    assert req["url"] == BASE + "/users"
    assert req["params"]["$select"].split(",") == list(ed.GRAPH_SELECT)
    assert req["params"]["$top"] == "999"
    assert "$filter" not in req["params"]
    assert req["allow_redirects"] is False
    assert req["headers"]["Authorization"] == "Bearer secret-token-1"
    prepared = requests.Request("GET", req["url"], params=req["params"]).prepare()
    query = parse_qs(urlsplit(prepared.url).query)
    assert query["$top"] == ["999"] and "accountEnabled" in query["$select"][0]


def test_follows_next_link_verbatim():
    g = make(page([_graph_user(1)], NEXT), page([_graph_user(2)]))
    result = g.d.list_users()
    assert [r["url"] for r in g.session.requests] == [BASE + "/users", NEXT]
    assert g.session.requests[1]["params"] is None  # nothing re-encoded or added
    assert [u.oid for u in result.users] == [_oid(1), _oid(2)]
    assert result.pages == 2


def test_complete_only_without_next_link():
    g = make(page([_graph_user(1)], NEXT), page([]))
    assert g.d.list_users().complete is True
    g = make(page([_graph_user(1)], NEXT), page([_graph_user(2)], NEXT))
    with pytest.raises(GraphError) as e:
        g.d.list_users(max_pages=2)
    assert e.value.code == "graph_too_many_pages"


def test_guests_and_bad_ids_counted_as_skipped():
    g = make(page([_graph_user(1), _graph_user(2, userType="Guest"),
                   _graph_user(3, userPrincipalName="x_y.com#EXT#@t.onmicrosoft.com"),
                   _graph_user(4, id="not-a-guid"), _graph_user(5, userType=None)]))
    result = g.d.list_users()
    assert [u.oid for u in result.users] == [_oid(1), _oid(5)]
    assert result.skipped == {"guest": 2, "no_id": 1}


def test_retry_after_honoured_and_capped():
    g = make(Resp(429, headers={"Retry-After": "120"}), page([_graph_user(1)]))
    result = g.d.list_users()
    assert g.sleeps == [60.0]
    assert len(result.users) == 1


def test_retry_after_missing_or_junk_waits_ten():
    g = make(Resp(503), Resp(504, headers={"Retry-After": "soon"}), page([]))
    g.d.list_users()
    assert g.sleeps == [10.0, 10.0]


def test_throttled_after_four_tries():
    g = make(*[Resp(429, headers={"Retry-After": "1"}) for _ in range(4)])
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_throttled" and e.value.status == 429
    assert len(g.session.requests) == 4 and g.sleeps == [1.0, 1.0, 1.0]


def test_401_refreshes_token_once():
    g = make(Resp(401), page([_graph_user(1)]))
    assert len(g.d.list_users().users) == 1
    auths = [r["headers"]["Authorization"] for r in g.session.requests]
    assert auths == ["Bearer secret-token-1", "Bearer secret-token-2"]
    g = make(Resp(401), Resp(401))
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_unauthorized" and g.cred.calls == 2


def test_403_is_graph_forbidden():
    """R2.8 O5: the cached token is dropped on a 403 too (one retry with a fresh token)."""
    g = make(Resp(403), Resp(403))
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_forbidden" and e.value.status == 403
    assert g.cred.calls == 2 and len(g.session.requests) == 2
    g = make(Resp(403), page([_graph_user(1)]))  # granted meanwhile: the fresh token works
    assert len(g.d.list_users().users) == 1


def test_other_status_is_graph_failed():
    for resp in (Resp(400), Resp(500), Resp(302, headers={"Location": "https://x.test/"}),
                 Resp(200, ValueError("not json")), Resp(200, {"no": "value"})):
        g = make(resp)
        with pytest.raises(GraphError) as e:
            g.d.list_users()
        assert e.value.code == "graph_failed", resp.status_code


def test_network_error_is_graph_unreachable():
    for exc in (requests.ConnectionError("boom"), requests.Timeout("slow")):
        g = make(exc)
        with pytest.raises(GraphError) as e:
            g.d.list_users()
        assert e.value.code == "graph_unreachable"


def test_no_credential():
    g = make(fail=RuntimeError("no identity"))
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_no_credential" and g.session.requests == []


def test_default_credential_built_lazily_and_failure_is_no_credential():
    built = []

    def factory():
        built.append(1)
        raise RuntimeError("CredentialUnavailableError")

    d = GraphDirectory(session=StubSession(), credential_factory=factory)
    assert built == []
    with pytest.raises(GraphError) as e:
        d.list_users()
    assert e.value.code == "graph_no_credential" and built == [1]


def test_graph_credential_managed_identity_on_app_service(monkeypatch):
    import azure.identity as ai

    class MI:
        pass

    class Cli:
        pass

    monkeypatch.setattr(ai, "ManagedIdentityCredential", MI)
    monkeypatch.setattr(ai, "AzureCliCredential", Cli)
    assert isinstance(ed.default_credential({"WEBSITE_HOSTNAME": "api.azurewebsites.net"}), MI)
    assert isinstance(ed.default_credential({}), Cli)
    # a stray client secret never switches the credential type (no DefaultAzureCredential)
    assert isinstance(ed.default_credential({"AZURE_CLIENT_ID": "x",
                                             "AZURE_CLIENT_SECRET": "y"}), Cli)


def test_failure_on_page_two_raises():
    g = make(page([_graph_user(1)], NEXT), Resp(500))
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_failed" and e.value.status == 500


def test_page_cap():
    g = make(*[page([_graph_user(i)], NEXT) for i in range(3)])
    with pytest.raises(GraphError) as e:
        g.d.list_users(max_pages=3)
    assert e.value.code == "graph_too_many_pages" and len(g.session.requests) == 3


def test_priority_header():
    g = make(page([]))
    g.d.list_users()
    assert g.session.requests[0]["headers"]["x-ms-throttle-priority"] == "low"
    g = make(page([]))
    g.d.list_users(priority="high")
    assert g.session.requests[0]["headers"]["x-ms-throttle-priority"] == "high"
    with pytest.raises(ValueError):
        g.d.list_users(priority="urgent")


def test_token_cached_until_near_expiry():
    g = make(page([]), page([]), page([]), lifetime=3600)
    g.d.list_users()
    g.d.list_users()
    assert g.cred.calls == 1
    g.wall.t += 3600 - 299  # inside the last 5 minutes: renewed
    g.d.list_users()
    assert g.cred.calls == 2
    assert g.session.requests[-1]["headers"]["Authorization"] == "Bearer secret-token-2"


@pytest.mark.parametrize("link", [
    "https://evil.example.com/v1.0/users?$skiptoken=x",
    "http://graph.microsoft.com/v1.0/users?$skiptoken=x",
    "https://graph.microsoft.com/beta/users?$skiptoken=x",
    "https://graph.microsoft.com/v1.0/groups?$skiptoken=x",
    "https://graph.microsoft.com/v1.0/users/../me?$skiptoken=x",
    "https://user:pw@graph.microsoft.com/v1.0/users?$skiptoken=x",
    "https://graph.microsoft.com.evil.example/v1.0/users",
    12,
])
def test_next_link_other_host_refused_without_token(link):
    g = make(page([_graph_user(1)], link), page([_graph_user(2)]))
    with pytest.raises(GraphError) as e:
        g.d.list_users()
    assert e.value.code == "graph_bad_next_link"
    assert len(g.session.requests) == 1  # nothing (and no token) sent to the other place


def test_on_page_runs_after_each_page_and_can_stop_the_read():
    seen = []
    g = make(page([_graph_user(1)], NEXT), page([_graph_user(2)]))
    g.d.list_users(on_page=seen.append)
    assert seen == [1, 2]

    class Stop(Exception):
        pass

    def stop(n):
        raise Stop()

    g = make(page([_graph_user(1)], NEXT), page([_graph_user(2)]))
    with pytest.raises(Stop):
        g.d.list_users(on_page=stop)
    assert len(g.session.requests) == 1


def test_graph_deadline_raises_graph_timeout():
    """R2.4: a sleep that would pass the run's deadline stops the read."""
    g = make(Resp(429, headers={"Retry-After": "30"}), Resp(429, headers={"Retry-After": "30"}),
             page([]))
    with pytest.raises(GraphError) as e:
        g.d.list_users(deadline_s=45)
    assert e.value.code == "graph_timeout" and g.sleeps == [30.0]
    # a request is never started past the deadline, and its timeout never runs past it
    g = make(page([_graph_user(1)], NEXT), page([]))

    def slow(n):
        g.clock.t += 100

    with pytest.raises(GraphError) as e:
        g.d.list_users(deadline_s=50, on_page=slow)
    assert e.value.code == "graph_timeout" and len(g.session.requests) == 1
    g = make(page([]))
    g.d.list_users(deadline_s=12)
    assert g.session.requests[0]["timeout"] == (5, 12)


def test_logs_have_no_token_names_or_emails(caplog):
    caplog.set_level(logging.DEBUG)
    users = [_graph_user(i) for i in range(1, 4)]
    g = make(Resp(429, headers={"Retry-After": "2"}), page(users[:2], NEXT), Resp(401),
             page(users[2:]))
    g.d.list_users()
    g2 = make(page(users[:1], NEXT), Resp(403), Resp(403))
    with pytest.raises(GraphError):
        g2.d.list_users()
    text = caplog.text
    assert "pages=" in text and "graph_forbidden" in text
    for u in users:
        for value in (u["id"], u["displayName"], u["surname"], u["userPrincipalName"],
                      u["mail"]):
            assert value not in text
    assert "secret-token" not in text and "skiptoken" not in text.lower()
