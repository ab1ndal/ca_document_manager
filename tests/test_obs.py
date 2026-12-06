import gc
import json
import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend import obs


@pytest.fixture(autouse=True)
def _reset():
    obs.reset()
    yield
    obs.reset()


def make_app():
    app = FastAPI()

    @app.get("/api/projects/{pid}/rfis/{rid}")
    def rfi(pid: str, rid: str):
        return {"rid": obs.request_id.get()}

    @app.get("/api/boom")
    def boom():
        raise HTTPException(503, "down")

    @app.get("/api/health")
    def health():
        return {"ok": True}

    app.add_middleware(obs.RequestLogMiddleware)
    return app


def lines(caplog):
    return [r.data for r in caplog.records if r.name == "backend.request"]


def test_request_line_is_structured_record(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="backend.request"):
        resp = client.get("/api/projects/p-123/rfis/r-456")
    (rec,) = [r for r in caplog.records if r.name == "backend.request"]
    assert rec.getMessage() == "request"
    assert set(rec.data) == {"rid", "method", "route", "status", "ms", "project"}
    assert rec.data["rid"] == resp.headers["x-request-id"] == rec.rid
    json.dumps(rec.data)  # plain JSON values


def test_project_id_logged_from_path_params(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="backend.request"):
        client.get("/api/projects/ucsf-1/rfis/r-1")
        client.get("/api/projects/NOT_A_PROJECT/rfis/r-1")
        client.get("/api/boom")
    got = [line.get("project") for line in lines(caplog)]
    assert got == ["ucsf-1", None, None]


def test_rid_reaches_sync_endpoint_logs(caplog):
    app = FastAPI()

    @app.get("/api/sync-def")
    def sync_def():  # a plain def route runs in anyio's worker thread
        logging.getLogger("backend.views").info("inside the route")
        return {}

    app.add_middleware(obs.RequestLogMiddleware)
    with caplog.at_level(logging.INFO):
        resp = TestClient(app).get("/api/sync-def")
    (rec,) = [r for r in caplog.records if r.getMessage() == "inside the route"]
    assert rec.rid == resp.headers["x-request-id"]


def test_logs_route_template_not_ids_and_echoes_request_id(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="backend.request"):
        resp = client.get("/api/projects/p-123/rfis/r-456?q=secret")
    rid = resp.headers["x-request-id"]
    assert resp.json() == {"rid": rid}  # the handler sees the same id
    (line,) = lines(caplog)
    assert line["route"] == "/api/projects/{pid}/rfis/{rid}"
    assert line["status"] == 200 and line["rid"] == rid
    text = caplog.text
    assert "p-123" not in text and "r-456" not in text and "secret" not in text


def test_sane_incoming_request_id_is_kept_bad_one_replaced():
    client = TestClient(make_app())
    ok = client.get("/api/health", headers={"X-Request-Id": "abcdef12-3456"})
    assert ok.headers["x-request-id"] == "abcdef12-3456"
    bad = client.get("/api/health", headers={"X-Request-Id": "evil\nlog line"})
    assert bad.headers["x-request-id"] != "evil\nlog line"


def test_errors_and_health_counted_health_not_logged(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="backend.request"):
        client.get("/api/health")
        client.get("/api/boom")
        client.get("/nope")
    logged = lines(caplog)
    assert [line["route"] for line in logged] == ["/api/boom", "unmatched"]
    assert logged[0]["status"] == 503
    routes = {(r["method"], r["route"]): r for r in obs.metrics()["routes"]}
    assert routes[("GET", "/api/health")]["n"] == 1
    assert routes[("GET", "/api/boom")]["errors"] == 1


def test_slow_request_logs_warning(caplog, monkeypatch):
    monkeypatch.setattr(obs, "SLOW_REQUEST_MS", 0.0)
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="backend.request"):
        client.get("/api/health")
    (rec,) = [r for r in caplog.records if r.name == "backend.request"]
    assert rec.levelno == logging.WARNING
    assert obs.metrics()["routes"][0]["slow"] == 1


def test_gc_timing_records_collections():
    obs.install_gc_timing()
    obs.install_gc_timing()  # idempotent
    assert gc.callbacks.count(obs._gc_callback) == 1
    try:
        gc.collect()
        stats = obs.metrics()["gc"]
        assert stats["gen2_count"] >= 1 and "gen2_ms" in stats
    finally:
        gc.callbacks.remove(obs._gc_callback)


def test_gc_during_metrics_lock_does_not_deadlock():
    import threading
    obs.install_gc_timing()
    done = threading.Event()

    def run():
        with obs._lock:  # a collection starting while the lock is held on this thread
            gc.collect()
        obs.metrics()
        done.set()

    t = threading.Thread(target=run, daemon=True)
    try:
        t.start()
        assert done.wait(5), "gc callback deadlocked on the metrics lock"
    finally:
        gc.callbacks.remove(obs._gc_callback)


def test_unknown_methods_counted_as_other(caplog):
    with caplog.at_level(logging.INFO, logger="backend.request"):
        for i in range(5):
            obs._finish(f"MADEUP{i}", "unmatched", 405, 1.0, "rid-0001")
        obs._finish("PATCH", "unmatched", 405, 1.0, "rid-0002")
    keys = {(r["method"], r["route"]) for r in obs.metrics()["routes"]}
    assert keys == {("OTHER", "unmatched"), ("PATCH", "unmatched")}
    assert [line["method"] for line in lines(caplog)] == ["OTHER"] * 5 + ["PATCH"]
