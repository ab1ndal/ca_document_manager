"""Mon-Fri day arithmetic, no holidays (phase 1). Shared by the dashboard and the submittal
NYA review due date (moved from `dashboard_metrics`, which re-exports both names)."""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


@lru_cache(maxsize=1 << 16)
def business_days(start: date, end: date) -> int:
    """Mon-Fri days in (`start`, `end`] (same day = 0; Fri -> Mon = 1; never negative).
    No holidays (phase 1)."""
    if end <= start:
        return 0
    weeks, rest = divmod((end - start).days, 7)
    wd = start.weekday()
    return weeks * 5 + sum(1 for i in range(1, rest + 1) if (wd + i) % 7 < 5)


@lru_cache(maxsize=1 << 16)
def add_business_days(d: date, n: int) -> date:
    """The `n`-th Mon-Fri day after `d`."""
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d
