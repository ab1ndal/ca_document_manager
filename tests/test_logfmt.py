"""JSON / text log lines, request and sync-run ids on every record, uvicorn wiring."""
import io
import json
import logging
import sys

import pytest

from backend import logfmt, main as main_mod, obs
from backend.runtime import _log_sync_done
from backend.settings import Settings
from tests.test_contracts import BASE_ENV, env  # noqa: F401 - fixture


def _record(msg="hello", *, name="backend.x", level=logging.INFO, data=None, exc_info=None,
            args=()):
    rec = logging.getLogger(name).makeRecord(name, level, __file__, 1, msg, args, exc_info)
    if data is not None:
        rec.data = data
    return rec


def _json_line(rec) -> dict:
    line = logfmt.JsonFormatter().format(rec)
    assert "\n" not in line
    return json.loads(line)


@pytest.fixture
def root_restore():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for h in list(root.handlers):
        if h not in handlers:
            root.removeHandler(h)
    root.setLevel(level)


def test_json_line_has_base_keys_and_merged_data():
    out = _json_line(_record("sync done", data={"mode": "full", "changed": 3}))
    assert out["msg"] == "sync done" and out["level"] == "INFO" and out["logger"] == "backend.x"
    assert out["ts"].endswith("Z") and "T" in out["ts"]
    assert out["mode"] == "full" and out["changed"] == 3


def test_data_key_collision_is_prefixed():
    out = _json_line(_record("m", data={"msg": "other", "level": 5, "ok": 1}))
    assert out["msg"] == "m" and out["data_msg"] == "other" and out["data_level"] == 5
    assert out["ok"] == 1


def test_exception_is_one_line_with_exc_field_truncated_at_8kb():
    try:
        raise ValueError("x" * 20000)
    except ValueError:
        rec = _record("boom", level=logging.ERROR, exc_info=sys.exc_info())
    out = _json_line(rec)
    assert "ValueError" in out["exc"] and len(out["exc"]) <= logfmt.EXC_LIMIT
    assert out["truncated"] is True


def test_line_capped_at_16kb_and_marked_truncated():
    line = logfmt.JsonFormatter().format(_record("m", data={"big": "y" * 40000}))
    assert len(line) <= logfmt.LINE_LIMIT
    out = json.loads(line)
    assert out["truncated"] is True and out["msg"] == "m"


def test_rid_from_request_contextvar_and_run_from_sync_contextvar():
    t1, t2 = obs.request_id.set("rid-abcdef12"), obs.sync_run.set(42)
    try:
        rec = _record("x")
    finally:
        obs.request_id.reset(t1)
        obs.sync_run.reset(t2)
    out = _json_line(rec)
    assert out["rid"] == "rid-abcdef12" and out["run"] == 42


def test_child_logger_records_carry_rid_and_run(caplog):
    t1, t2 = obs.request_id.set("rid-child001"), obs.sync_run.set(7)
    try:
        with caplog.at_level(logging.INFO):
            logging.getLogger("backend.views").info("built")
            logging.getLogger("uvicorn.error").info("started")
    finally:
        obs.request_id.reset(t1)
        obs.sync_run.reset(t2)
    recs = [r for r in caplog.records if r.name in ("backend.views", "uvicorn.error")]
    assert len(recs) == 2
    for rec in recs:
        assert rec.rid == "rid-child001" and rec.run == 7
        out = _json_line(rec)
        assert out["rid"] == "rid-child001" and out["run"] == 7


def test_record_factory_installed_once(root_restore):
    calls = []
    saved = logging.getLogRecordFactory()

    def counting(*a, **k):
        calls.append(1)
        return logging.LogRecord(*a, **k)

    logging.setLogRecordFactory(counting)
    try:
        logfmt.install_record_factory()
        wrapped = logging.getLogRecordFactory()
        logfmt.configure("json")
        logfmt.configure("json")
        import backend.app  # noqa: F401 - importing the app must not replace the factory
        logfmt.install_record_factory()
        assert logging.getLogRecordFactory() is wrapped
        assert sum(isinstance(h, logfmt._Marker) for h in logging.getLogger().handlers) == 1
        rec = logging.getLogger("backend.fresh").makeRecord("backend.fresh", logging.INFO,
                                                            "f", 1, "m", (), None)
        assert hasattr(rec, "rid") and hasattr(rec, "run")
        assert len(calls) == 1  # the original factory ran exactly once for the record
    finally:
        logging.setLogRecordFactory(saved)


def test_rid_absent_outside_request_is_omitted():
    out = _json_line(_record("x"))
    assert "rid" not in out and "run" not in out


def test_text_format_unchanged_when_log_format_text():
    rec = _record("plain %s", args=("line",))
    expected = logging.Formatter(logfmt.TEXT_FORMAT).format(_record("plain %s", args=("line",)))
    got = logfmt.TextFormatter().format(rec)
    # same shape (the asctime of two records may differ by a ms): compare without the time
    assert got.split(" ", 2)[2] == expected.split(" ", 2)[2]
    assert got.endswith("backend.x: plain line")


def _capture(fmt):
    logfmt.configure(fmt)
    handler = next(h for h in logging.getLogger().handlers if isinstance(h, logfmt._Marker))
    buf = io.StringIO()
    handler.setStream(buf)
    return buf


def test_text_format_sync_done_keeps_payload(root_restore):
    buf = _capture("text")
    _log_sync_done("p", "full", {"status": "ok", "changed": 2, "durations_ms": {"total": 5}}, {})
    line = buf.getvalue()
    assert "sync done" in line and '"mode":"full"' in line and '"project":"p"' in line
    assert '"changed":' in line


def test_text_format_request_line_keeps_route_and_ms(root_restore):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()

    @app.get("/api/x")
    def x():
        return {}

    app.add_middleware(obs.RequestLogMiddleware)
    buf = _capture("text")
    TestClient(app).get("/api/x")
    line = [ln for ln in buf.getvalue().splitlines() if "backend.request" in ln][0]
    assert '"route":"/api/x"' in line and '"ms":' in line


def test_sync_done_line_greppable_mode_full(root_restore):
    buf = _capture("json")
    _log_sync_done("p", "full", {"status": "ok", "changed": 2}, {"GET /x": 3})
    line = [ln for ln in buf.getvalue().splitlines() if "sync done" in ln][0]
    assert '"msg":"sync done"' in line and '"mode":"full"' in line
    assert json.loads(line)["acc_calls"] == 3


def test_uvicorn_kwargs_disable_access_log_and_own_log_config(env, monkeypatch):  # noqa: F811
    env(**BASE_ENV)
    monkeypatch.setenv("PORT", "8123")
    kw = main_mod.uvicorn_kwargs(Settings.from_env())
    assert kw["log_config"] is None and kw["access_log"] is False
    assert kw["factory"] is True and kw["port"] == 8123 and kw["host"] == "0.0.0.0"


def test_settings_rejects_unknown_log_format(env):  # noqa: F811
    env(**BASE_ENV, LOG_FORMAT="xml")
    with pytest.raises(RuntimeError, match="LOG_FORMAT"):
        Settings.from_env()
    env(LOG_FORMAT="TEXT")
    assert Settings.from_env().log_format == "text"
    env(LOG_FORMAT=None)
    assert Settings.from_env().log_format == "json"


def test_settings_live_updates_switch(env):  # noqa: F811
    env(**BASE_ENV)
    assert Settings.from_env().live_updates is True  # default on
    for off in ("0", "false", "OFF", "no"):
        env(LIVE_UPDATES=off)
        assert Settings.from_env().live_updates is False, off
    env(LIVE_UPDATES="1")
    assert Settings.from_env().live_updates is True


def test_main_configures_logging_before_uvicorn_run(env, monkeypatch, capsys,  # noqa: F811
                                                    root_restore):
    env(**BASE_ENV)
    seen = {}

    def fake_run(self, sockets=None):
        seen.update(target=self.config.app, access_log=self.config.access_log)
        logging.getLogger("uvicorn.error").error("bind failed")

    monkeypatch.setattr(main_mod._Server, "run", fake_run)
    main_mod.main()
    assert seen["target"] == "backend.app:create_app" and seen["access_log"] is False
    lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()
             if "bind failed" in ln]
    assert lines and lines[0]["logger"] == "uvicorn.error" and lines[0]["level"] == "ERROR"


def test_extra_rid_is_never_passed():
    """Only the single `data` key goes through `extra` (rid/run in extra would raise)."""
    import pathlib
    import re
    for path in pathlib.Path("backend").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"extra=\{\s*['\"](rid|run)['\"]", text), path
