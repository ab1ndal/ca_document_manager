"""Verified offset paging (pure: no store, no sync imports; the submittal sync and the ACC
adapter both use it)."""
from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

logger = logging.getLogger(__name__)

# A runaway guard: a source that keeps answering full pages past its own total never loops
# for ever (2,968 UCSF items at 50 a page are 60 pages).
MAX_PAGES = 2000


def page_verified(fetch_page: Callable[[int], tuple[list, int | None]], *,
                  page_size: int, workers: int = 1,
                  on_page: Callable[[int, int | None], None] | None = None
                  ) -> tuple[list, bool]:
    """Every row of an offset-paged read, and whether the row count matches the source's total.

    `fetch_page(offset)` returns `(rows, total)` for one page (`total` None = the source gave
    none). Reading stops on an empty page, on the total reached, on a short page when there is
    no total, or at MAX_PAGES. `count_ok` is True only when the rows read equal the last total
    the source gave (no total at all: True when the read ended on a short or empty page).

    `workers` > 1: once a page gave a total, the pages up to it are fetched ahead, at most
    `workers` at a time (on pool threads, `fetch_page` must be thread-safe), and consumed in
    offset order exactly as the sequential read would: the same rows, the same stop. A page
    that comes back short of `page_size` before the total moves the next offset off the page
    grid: the pages fetched ahead are dropped (the ones not started are cancelled) and the read
    goes on one page at a time, as does a read past the first total (a grown list). An error
    raises when its page is consumed; a page past the stop is never looked at.
    `on_page(n, page_total)`: called on the caller's thread after the n-th consumed page."""
    rows: list = []
    total: int | None = None
    saw_total = False
    offset = 0
    ended = False
    pool: ThreadPoolExecutor | None = None
    ahead: dict[int, Future] = {}
    try:
        for n in range(MAX_PAGES):
            fut = ahead.pop(offset, None)
            if fut is None and ahead:  # off the grid: what was fetched ahead is not used
                for f in ahead.values():
                    f.cancel()
                ahead.clear()
            page, page_total = fut.result() if fut is not None else fetch_page(offset)
            page = list(page or [])
            if page_total is not None:
                total = int(page_total)
                saw_total = True
            rows.extend(page)
            offset += len(page)
            if on_page is not None:
                on_page(n + 1, page_total)
            if not page:
                ended = True
                break
            if saw_total and offset >= total:
                ended = True
                break
            if not saw_total and len(page) < page_size:
                ended = True
                break
            if workers > 1 and saw_total and pool is None:
                pool = ThreadPoolExecutor(workers, thread_name_prefix="page-ahead")
                last = min(total, offset + (MAX_PAGES - n - 1) * page_size)
                for o in range(offset, last, page_size):
                    ahead[o] = pool.submit(fetch_page, o)
    finally:
        for f in ahead.values():
            f.cancel()
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
    if not ended:
        logger.warning("paged read stopped at the %d-page guard", MAX_PAGES)
        return rows, False
    if saw_total:
        return rows, len(rows) == total
    return rows, True
