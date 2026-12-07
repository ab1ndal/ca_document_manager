"""Verified offset paging (pure: no store, no sync imports; the submittal sync and the ACC
adapter both use it)."""
from __future__ import annotations

import logging
from typing import Callable

logger = logging.getLogger(__name__)

# A runaway guard: a source that keeps answering full pages past its own total never loops
# for ever (2,968 UCSF items at 50 a page are 60 pages).
MAX_PAGES = 2000


def page_verified(fetch_page: Callable[[int], tuple[list, int | None]], *,
                  page_size: int) -> tuple[list, bool]:
    """Every row of an offset-paged read, and whether the row count matches the source's total.

    `fetch_page(offset)` returns `(rows, total)` for one page (`total` None = the source gave
    none). Reading stops on an empty page, on the total reached, on a short page when there is
    no total, or at MAX_PAGES. `count_ok` is True only when the rows read equal the last total
    the source gave (no total at all: True when the read ended on a short or empty page)."""
    rows: list = []
    total: int | None = None
    saw_total = False
    offset = 0
    ended = False
    for _ in range(MAX_PAGES):
        page, page_total = fetch_page(offset)
        page = list(page or [])
        if page_total is not None:
            total = int(page_total)
            saw_total = True
        rows.extend(page)
        offset += len(page)
        if not page:
            ended = True
            break
        if saw_total and offset >= total:
            ended = True
            break
        if not saw_total and len(page) < page_size:
            ended = True
            break
    if not ended:
        logger.warning("paged read stopped at the %d-page guard", MAX_PAGES)
        return rows, False
    if saw_total:
        return rows, len(rows) == total
    return rows, True
