"""Give freed memory back to the OS after big transient work (a sync run, a pre-warm pass).

`trim()` runs `gc.collect()` and then, on Linux (glibc) only, `malloc_trim(0)`, which returns
the free pages glibc keeps in its arenas (the App Service plan counts them as ours until the
kernel reclaims them overnight; see docs/ops/2026-12-08-alerts-memory-connections.md).
At most once per `MIN_INTERVAL_S` process-wide; never raises.
"""
from __future__ import annotations

import ctypes
import gc
import logging
import sys
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

MIN_INTERVAL_S = 60.0

_mu = threading.Lock()
_last: float | None = None  # monotonic time of the last trim (None = never)
_malloc_trim: Callable[[int], int] | None = None
_loaded = False


def _libc_trim() -> Callable[[int], int] | None:
    """glibc's `malloc_trim`, loaded once; None off Linux or without glibc."""
    global _malloc_trim, _loaded
    if not _loaded:
        _loaded = True
        if sys.platform.startswith("linux"):
            try:
                _malloc_trim = ctypes.CDLL("libc.so.6").malloc_trim
            except (OSError, AttributeError):  # musl / no glibc: gc only
                _malloc_trim = None
    return _malloc_trim


def trim(reason: str = "", *, monotonic: Callable[[], float] = time.monotonic) -> bool:
    """Collect garbage and trim the C heap unless a trim ran in the last `MIN_INTERVAL_S`
    seconds. True when it ran. Never raises."""
    global _last
    try:
        now = monotonic()
        with _mu:
            if _last is not None and now - _last < MIN_INTERVAL_S:
                return False
            _last = now
        gc.collect()
        fn = _libc_trim()
        if fn is not None:
            fn(0)
        return True
    except Exception:  # noqa: BLE001 - memory hygiene never breaks the caller
        log.warning("memory trim after %s failed", reason or "work", exc_info=True)
        return False


def reset() -> None:
    """Tests only: forget the last trim."""
    global _last
    with _mu:
        _last = None
