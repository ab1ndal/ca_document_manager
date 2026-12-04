"""Run the API: `python -m backend.main` (from the repo root). PORT defaults to 8000."""
from __future__ import annotations

import logging
import os

import uvicorn

from backend.settings import Settings


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()  # fail fast (and apply the dev-auth guard) before binding
    uvicorn.run("backend.app:create_app", factory=True, host=settings.bind_host,
                port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
