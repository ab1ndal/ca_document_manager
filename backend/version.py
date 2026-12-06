"""The serving build's version (`/api/health`, sync run rows). Its own module so the sync
code can stamp runs without importing the app (`backend.app` re-exports it)."""
from __future__ import annotations

import os
import re

_BUILD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BUILD")
_SHA_RE = re.compile(r"[0-9a-f]{7,40}")


def _app_version(build_file=_BUILD_FILE) -> str:
    """`APP_VERSION` (default 2.0.0-dev) plus `+<commit[:12]>` when the deploy package carries
    `backend/BUILD` (written by CI): /api/health then tells which build is serving."""
    base = os.environ.get("APP_VERSION", "2.0.0-dev")
    try:
        with open(build_file, encoding="utf-8") as f:
            sha = f.read().strip().lower()
    except OSError:
        return base
    return f"{base}+{sha[:12]}" if _SHA_RE.fullmatch(sha) else base


APP_VERSION = _app_version()
