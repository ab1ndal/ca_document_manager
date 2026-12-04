"""Process-wide ACC call counters (no ids, no query strings, no credentials).

Keyed by project, method and a path template with ids replaced by `{id}`, so the key set stays
small. `snapshot()` returns plain dicts for logs or an admin endpoint; a caller that wants the
calls of one run takes a snapshot before and after and calls `diff()`.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from urllib.parse import urlsplit

BASE_HOST = "developer.api.autodesk.com"
# A segment after one of these is an id. `rfis` is followed by an API version ("v3") in
# `construction/rfis/v3/...`, which is kept.
_ID_AFTER = frozenset({"projects", "hubs", "folders", "versions", "buckets", "objects",
                       "items", "rfis"})
_VERSION_SEG = re.compile(r"^v\d+$")

_lock = threading.Lock()
_calls: dict[tuple, int] = defaultdict(int)      # (project, method, template, status) -> n
_retries: dict[tuple, int] = defaultdict(int)    # (project, method, template) -> n
_truncated: dict[tuple, int] = defaultdict(int)  # (project, template) -> n
_totals: dict[str, float] = defaultdict(float)   # retry_sleep_s, semaphore_wait_ms, gave_up,
#                                                    rate_limited, rate_limit_wait_s, ...


def template(url: str) -> str:
    """`construction/rfis/v3/projects/{id}/rfis/{id}/activities`; any other host (pre-signed
    S3 URLs carry credentials in the query) is reduced to `external`."""
    parts = urlsplit(url)
    if parts.hostname != BASE_HOST:
        return "external"
    segs = [s for s in parts.path.split("/") if s]
    out: list[str] = []
    for i, seg in enumerate(segs):
        prev = segs[i - 1] if i else ""
        if prev in _ID_AFTER and not _VERSION_SEG.match(seg):
            out.append("{id}")
        else:
            out.append(seg)
    return "/".join(out)


def record_call(project: str, method: str, url: str, status: int | str) -> None:
    key = (project, method.upper(), template(url), str(status))
    with _lock:
        _calls[key] += 1


def record_retry(project: str, method: str, url: str, retry_after_s: float) -> None:
    key = (project, method.upper(), template(url))
    with _lock:
        _retries[key] += 1
        _totals["retry_sleep_s"] += retry_after_s


def record_semaphore_wait(ms: float) -> None:
    with _lock:
        _totals["semaphore_wait_ms"] += ms
        _totals["semaphore_acquires"] += 1
        if ms > _totals["semaphore_wait_max_ms"]:
            _totals["semaphore_wait_max_ms"] = ms


def record_rate_limited() -> None:
    """One 429 answer from ACC (or another host)."""
    with _lock:
        _totals["rate_limited"] += 1


def record_rate_limit_wait(seconds: float) -> None:
    """A call waited out the process-wide 429 pause."""
    with _lock:
        _totals["rate_limit_wait_s"] += seconds
        _totals["rate_limit_waits"] += 1


def record_truncated(project: str, url: str) -> None:
    """A paged read stopped at its page cap while ACC said more pages remain."""
    with _lock:
        _truncated[(project, template(url))] += 1
        _totals["truncated"] += 1


def record_unparseable_activity(n: int) -> None:
    """Activity-log entries whose shape we could not read (`backend.history`)."""
    with _lock:
        _totals["activity_unparseable"] += n


def record_token_refresh_lost() -> None:
    """A token refresh may have reached ACC but its answer never came back."""
    with _lock:
        _totals["token_refresh_lost"] += 1


def record_gave_up() -> None:
    with _lock:
        _totals["gave_up"] += 1


def snapshot() -> dict:
    with _lock:
        return {
            "calls": [{"project": p, "method": m, "path": t, "status": s, "n": n}
                      for (p, m, t, s), n in sorted(_calls.items())],
            "retries": [{"project": p, "method": m, "path": t, "n": n}
                        for (p, m, t), n in sorted(_retries.items())],
            "truncated": [{"project": p, "path": t, "n": n}
                          for (p, t), n in sorted(_truncated.items())],
            "totals": dict(_totals),
        }


def calls_by_project(project: str) -> dict[str, int]:
    """`{"GET construction/rfis/v3/projects/{id}/rfis/{id}": n, ...}` for one project (every
    status), for a before/after `diff` around a sync run."""
    out: dict[str, int] = defaultdict(int)
    with _lock:
        for (p, m, t, _s), n in _calls.items():
            if p == project:
                out[f"{m} {t}"] += n
    return dict(out)


def diff(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {k: after[k] - before.get(k, 0) for k in after if after[k] - before.get(k, 0)}


def reset() -> None:
    """Tests only."""
    with _lock:
        _calls.clear()
        _retries.clear()
        _truncated.clear()
        _totals.clear()
