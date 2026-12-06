"""`backend.main`: the uvicorn server subclass ends live streams on SIGTERM before uvicorn
waits on open requests, and uvicorn's graceful shutdown is bounded (plan
2026-12-06-cell-lock-live-updates, Task 4)."""
from __future__ import annotations

import signal

import uvicorn

from backend import live
from backend import main as main_mod
from tests.test_contracts import BASE_ENV, env  # noqa: F401 - fixture
from backend.settings import Settings


def test_server_subclass_runs_shutdown_hook():
    calls: list[str] = []
    live.set_shutdown_hook(lambda: calls.append("bye"))
    try:
        server = main_mod._Server(uvicorn.Config("backend.app:create_app", factory=True, log_config=None))
        server.handle_exit(signal.SIGTERM, None)
        assert calls == ["bye"] and server.should_exit is True
    finally:
        live.set_shutdown_hook(None)


def test_shutdown_hook_failure_never_blocks_exit():
    def boom():
        raise RuntimeError("loop closed")

    live.set_shutdown_hook(boom)
    try:
        server = main_mod._Server(uvicorn.Config("backend.app:create_app", factory=True, log_config=None))
        server.handle_exit(signal.SIGTERM, None)  # logged, never raised
        assert server.should_exit is True
    finally:
        live.set_shutdown_hook(None)


def test_uvicorn_kwargs_graceful_timeout(env):  # noqa: F811
    env(**BASE_ENV)
    kw = main_mod.uvicorn_kwargs(Settings.from_env())
    assert kw["timeout_graceful_shutdown"] == main_mod.GRACEFUL_SHUTDOWN_SECONDS == 10
    config = uvicorn.Config("backend.app:create_app", **kw)
    assert config.timeout_graceful_shutdown == 10
