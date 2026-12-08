"""The serving build's version (`/api/health`, sync run rows). Its own module so the sync
code can stamp runs without importing the app (`backend.app` re-exports it)."""
from __future__ import annotations

import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
_BUILD_FILE = os.path.join(_HERE, "BUILD")
_VERSION_FILE = os.path.join(_HERE, "VERSION")
_SHA_RE = re.compile(r"[0-9a-f]{7,40}")
_SEMVER_RE = re.compile(r"\d+\.\d+\.\d+")
_DEFAULT = "2.0.0-dev"


def _release(version_file) -> str:
    """The release in `backend/VERSION` (bumped by each PR to main, tagged `v<it>` after the
    merge); missing or not `X.Y.Z` -> the dev default."""
    try:
        with open(version_file, encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return _DEFAULT
    return text if _SEMVER_RE.fullmatch(text) else _DEFAULT


def _app_version(build_file=_BUILD_FILE, version_file=_VERSION_FILE) -> str:
    """`APP_VERSION` if set, else the release in `backend/VERSION`, plus `+<commit[:12]>` when
    the deploy package carries `backend/BUILD` (written by CI): /api/health then tells which
    build is serving."""
    base = os.environ.get("APP_VERSION") or _release(version_file)
    try:
        with open(build_file, encoding="utf-8") as f:
            sha = f.read().strip().lower()
    except OSError:
        return base
    return f"{base}+{sha[:12]}" if _SHA_RE.fullmatch(sha) else base


APP_VERSION = _app_version()
