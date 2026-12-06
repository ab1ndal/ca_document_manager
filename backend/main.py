"""Run the API: `python -m backend.main` (from the repo root). PORT defaults to 8000."""
from __future__ import annotations

import os

import uvicorn

from backend import live, logfmt
from backend.settings import Settings

# Seconds uvicorn waits for open requests at shutdown before it cancels them (a backstop:
# live streams end first with `bye{shutdown}`, `_Server.handle_exit`). Without it an
# in-flight request was waited for without limit.
GRACEFUL_SHUTDOWN_SECONDS = 10


def uvicorn_kwargs(settings: Settings) -> dict:
    """uvicorn keeps no logging config of its own (its lines propagate to root and come out in
    our format) and prints no access log (the request middleware logs every request once)."""
    return {"factory": True, "host": settings.bind_host,
            "port": int(os.environ.get("PORT", "8000")), "log_config": None,
            "access_log": False, "timeout_graceful_shutdown": GRACEFUL_SHUTDOWN_SECONDS}


class _Server(uvicorn.Server):
    """uvicorn's server, plus: on SIGTERM / SIGINT the live streams end with `bye{shutdown}`
    (a random retry of 1-8 s) before uvicorn waits on open requests (best effort)."""

    def handle_exit(self, sig, frame) -> None:
        live.run_shutdown_hook()
        super().handle_exit(sig, frame)


def main() -> None:
    settings = Settings.from_env()  # fail fast (and apply the dev-auth guard) before binding
    logfmt.configure(settings.log_format)
    config = uvicorn.Config("backend.app:create_app", **uvicorn_kwargs(settings))
    _Server(config).run()


if __name__ == "__main__":
    main()
