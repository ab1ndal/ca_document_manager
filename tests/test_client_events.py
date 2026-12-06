"""`POST /api/client-events`: browser error / view-load reports (rate-limited, in memory)."""
from __future__ import annotations

import asyncio
import json
import logging
import pathlib
import typing

import pytest
from starlette.requests import Request

from backend import client_events as ce
from backend import obs
from backend.rfi_rules import GROUP_KEYS
from tests.test_app import ADMIN_AUTH, AUTH, OUTSIDER_AUTH, P, make

URL = "/api/client-events"
LIMITS = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                     "client_events_limits.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _fresh():
    obs.reset()
    ce.reset()
    yield
    obs.reset()
    ce.reset()


@pytest.fixture
def env(clock):
    return make(clock)


def post(env, body, headers=AUTH, **kw):
    return env.http.post(URL, json=body, headers=headers, **kw)


def err(**kw):
    return {"kind": "error", "message": "boom", "source": "https://app/assets/index-abc.js",
            "line": 10, "col": 2, **kw}


def test_client_events_requires_sign_in(env):
    assert env.http.post(URL, json={"events": []}).status_code == 401
    assert post(env, {"events": []}).status_code == 204


def test_error_event_logged_scrubbed_and_in_ring_buffer(env, caplog):
    with caplog.at_level(logging.INFO, logger="backend.client"):
        r = post(env, {"page": "main", "build": "abc123", "events": [
            err(message="failed for jane.doe@nya.com", stack="at x (y.js:1)\n  token=sekret")]})
    assert r.status_code == 204
    (rec,) = [x for x in caplog.records if x.getMessage() == "client error"]
    assert rec.levelno == logging.WARNING
    assert rec.data["message"] == "failed for <redacted>" and rec.data["source"] == "index-abc.js"
    assert "sekret" not in rec.data["stack"] and rec.data["page"] == "main"
    (ring,) = obs.recent_client_errors()
    assert ring["message"] == "failed for <redacted>" and ring["count"] == 1
    assert ring["build"] == "abc123" and "stack" not in ring
    post(env, {"page": "main", "build": "abc123",
               "events": [err(message="failed for jane.doe@nya.com")]})
    assert obs.recent_client_errors()[0]["count"] == 2  # a repeat bumps the entry
    assert obs.metrics()["client"]["errors"] == 2


def test_scrub_removes_emails_jwts_uuids_and_oauth_values():
    text = ("a@b.com eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig "
            "0e3f6c8a-1b2d-4c5e-9f70-1a2b3c4d5e6f deadbeefdeadbeefdeadbeef "
            "/callback?code=abc&state=xyz&nonce=n1 ok")
    out = ce.scrub(text)
    for secret in ("a@b.com", "eyJhbGci", "0e3f6c8a", "deadbeefdeadbeef", "abc", "xyz", "n1"):
        assert secret not in out, secret
    assert out.endswith(" ok") and "code=<redacted>" in out
    assert ce.scrub(None) is None


def test_view_load_updates_histogram_not_log_unless_over_8s(env, caplog):
    with caplog.at_level(logging.INFO, logger="backend.client"):
        post(env, {"events": [{"kind": "view_load", "ms": 900, "serverMs": 400,
                               "totalMs": 420, "outcome": "ok", "group": "with_nya"}]})
        assert not [x for x in caplog.records if x.name == "backend.client"]
        post(env, {"events": [{"kind": "view_load", "ms": 9000, "outcome": "ok",
                               "retried": True}]})
    (rec,) = [x for x in caplog.records if x.name == "backend.client"]
    assert rec.levelno == logging.INFO and rec.data["ms"] == 9000
    vl = obs.metrics()["client"]["view_load"]
    assert vl["n"] == 2 and vl["retried"] == 1 and vl["server"]["p50_ms"] == 400.0
    assert vl["outcomes"]["ok"] == 2


def test_rate_limit_per_user_and_global_drops_counted_still_204(env):
    batch = {"events": [err(message=f"m{i}") for i in range(20)]}
    assert post(env, batch).status_code == 204
    assert post(env, batch).status_code == 204  # only 10 of these fit the 30/min bucket
    assert post(env, batch).status_code == 204  # limited: dropped before reading
    c = obs.metrics()["client"]
    assert c["errors"] == 30 and c["dropped"] == 10 + 1
    lim = ce.RateLimiter(per_user_per_min=100, global_per_min=5, clock=lambda: 0.0)
    assert lim.allow("a", 3) == 3 and lim.allow("b", 3) == 2 and lim.allow("c", 1) == 0


def test_oversized_body_413_and_too_many_events_422(env):
    big = {"events": [err(stack="x" * 1500)] * 10, "pad": "y" * 20000}
    assert post(env, big).status_code == 413
    assert post(env, {"events": [err()] * 21}).status_code == 422
    assert post(env, {"events": [err(message="x" * 301)]}).status_code == 422
    assert obs.metrics()["client"]["errors"] == 0


def _request(chunks: list[bytes], headers=()):
    sent = []

    async def receive():
        if chunks:
            sent.append(1)
            return {"type": "http.request", "body": chunks.pop(0), "more_body": bool(chunks)}
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": "http", "method": "POST", "path": URL, "headers": list(headers)}
    return Request(scope, receive), sent


def test_content_length_over_16kb_413_without_reading_body():
    req, sent = _request([b"x" * 10], headers=[(b"content-length", b"20000")])
    with pytest.raises(ce.BodyTooLarge):
        asyncio.run(ce.read_bounded(req))
    assert sent == []


def test_chunked_1mb_body_413_reads_at_most_16kb_plus_one_chunk():
    chunks = [b"x" * 4096] * 256  # 1 MB, no content-length
    req, sent = _request(list(chunks))
    with pytest.raises(ce.BodyTooLarge):
        asyncio.run(ce.read_bounded(req))
    assert len(sent) == ce.MAX_BODY // 4096 + 1  # stopped right after passing the limit
    req, _ = _request([b'{"events":', b"[]}"])
    assert asyncio.run(ce.read_bounded(req)) == b'{"events":[]}'


def test_rate_limited_user_body_not_parsed(env, monkeypatch):
    calls = []
    real = ce.ClientEvents.model_validate_json

    def spy(data, *a, **k):
        calls.append(1)
        return real(data, *a, **k)

    monkeypatch.setattr(ce.ClientEvents, "model_validate_json", staticmethod(spy))
    monkeypatch.setattr(ce, "_LIMITER", ce.RateLimiter(per_user_per_min=1))
    post(env, {"events": [err()]})
    post(env, {"events": [err()]})
    assert len(calls) == 1 and obs.metrics()["client"]["dropped"] == 1


def test_project_id_not_viewable_by_user_stored_as_null(env):
    post(env, {"events": [err(projectId=P)]}, headers=OUTSIDER_AUTH)
    post(env, {"events": [{"kind": "view_load", "ms": 5, "projectId": P}]},
         headers=OUTSIDER_AUTH)
    assert obs.recent_client_errors()[0]["project"] is None
    assert obs.metrics()["client"]["projects"] == []


def test_viewable_project_id_kept(env):
    post(env, {"events": [err(projectId=P), {"kind": "view_load", "ms": 5, "projectId": P}]})
    assert obs.recent_client_errors()[0]["project"] == P
    assert [p["project"] for p in obs.metrics()["client"]["projects"]] == [P]


def test_viewable_ids_cached_60s_one_store_read(env, monkeypatch):
    t = [0.0]
    monkeypatch.setattr(ce, "_VIEWABLE", ce.ViewableCache(clock=lambda: t[0]))
    reads = []
    real = env.store.memberships
    monkeypatch.setattr(env.store, "memberships", lambda *a: reads.append(1) or real(*a))
    for _ in range(3):
        post(env, {"events": [err(projectId=P)]})
    assert len(reads) == 1
    t[0] = 61.0
    post(env, {"events": [err(projectId=P)]})
    assert len(reads) == 2


def test_rate_limiter_evicts_idle_users():
    t = [0.0]
    lim = ce.RateLimiter(clock=lambda: t[0])
    for i in range(50):
        lim.allow(f"u{i}", 1)
    assert len(lim) == 50
    t[0] = 700.0
    lim.allow("fresh", 1)
    assert len(lim) == 1


def test_client_events_do_not_kick_prewarm_or_move_generation(env, monkeypatch):
    from backend import runtime
    kicks, forgets = [], []
    monkeypatch.setattr(env.app.state.registry, "kick_prewarm",
                        lambda *a, **k: kicks.append(a))
    monkeypatch.setattr(runtime, "forget_generation", lambda pid: forgets.append(pid))
    g = env.store.view_generation(P)
    post(env, {"events": [err(projectId=P), {"kind": "view_load", "ms": 5, "projectId": P}]})
    assert kicks == [] and forgets == [] and env.store.view_generation(P) == g


def test_unknown_project_id_format_ignored_not_rejected(env):
    r = post(env, {"events": [err(projectId="NOT A PROJECT!"), err(requestId="bad id\n")]})
    assert r.status_code == 204
    assert all(e["project"] is None and e["requestId"] is None
               for e in obs.recent_client_errors())


def test_dashboard_page_accepted(env):
    assert post(env, {"page": "dashboard", "events": [err()]}).status_code == 204
    assert obs.metrics()["client"]["errors"] == 1
    assert post(env, {"page": "reports", "events": [err()]}).status_code == 422


def test_view_load_default_group_with_nya_accepted(env, caplog):
    with caplog.at_level(logging.WARNING, logger="backend.client"):
        r = post(env, {"events": [{"kind": "view_load", "ms": 5, "group": "with_nya"},
                                  {"kind": "view_load", "ms": 6, "group": "open_other"},
                                  err()]})
    assert r.status_code == 204
    assert obs.metrics()["client"]["view_load"]["n"] == 2
    assert [x.getMessage() for x in caplog.records] == ["client error"]


def test_group_enum_matches_rfi_rules_group_keys():
    assert typing.get_args(ce.Event.model_fields["group"].annotation)[0].__args__ == GROUP_KEYS


def test_largest_client_batch_accepted_204(env):
    assert LIMITS["maxPostBytes"] <= LIMITS["serverLimit"] - 4096
    assert LIMITS["serverLimit"] == ce.MAX_BODY
    long = 'é"\n€' * 100

    def event(i):
        return {"kind": "error", "message": ('"\n' + "€" * 300)[:300],
                "source": ("s" * 80), "line": 1, "col": 1,
                "stack": (long * 10)[:1500], "projectId": P, "requestId": "rid-00000001",
                "ms": 1, "serverMs": 1, "totalMs": 1, "outcome": "ok", "retried": True,
                "cachedFirst": False, "group": "with_nya"}

    events = []
    body = {"page": "main", "build": "b" * 40, "events": events}
    while len(events) < 20:
        events.append(event(len(events)))
        if len(json.dumps(body, ensure_ascii=False).encode("utf-8")) > LIMITS["maxPostBytes"]:
            events.pop()
            break
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    assert len(raw) <= LIMITS["maxPostBytes"] and events
    r = env.http.post(URL, content=raw,
                      headers={**AUTH, "Content-Type": "application/json"})
    assert r.status_code == 204
    assert obs.metrics()["client"]["errors"] == len(events)


def test_admin_sees_errors_in_metrics(env):
    post(env, {"events": [err()]})
    body = env.http.get("/api/admin/metrics", headers=ADMIN_AUTH).json()
    assert body["process"]["client"]["errors"] == 1
