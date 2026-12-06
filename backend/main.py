"""Run the API: `python -m backend.main` (from the repo root). PORT defaults to 8000."""
from __future__ import annotations

import os

import uvicorn

from backend import logfmt
from backend.settings import Settings


def uvicorn_kwargs(settings: Settings) -> dict:
    """uvicorn keeps no logging config of its own (its lines propagate to root and come out in
    our format) and prints no access log (the request middleware logs every request once)."""
    return {"factory": True, "host": settings.bind_host,
            "port": int(os.environ.get("PORT", "8000")), "log_config": None,
            "access_log": False}


def main() -> None:
    settings = Settings.from_env()  # fail fast (and apply the dev-auth guard) before binding
    logfmt.configure(settings.log_format)
    uvicorn.run("backend.app:create_app", **uvicorn_kwargs(settings))


if __name__ == "__main__":
    main()
