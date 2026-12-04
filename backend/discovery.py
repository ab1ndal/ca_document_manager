"""Field discovery: which custom RFI fields and dropdown options a sync saw.

`Discovery` accumulates `acc.fields.discover_rfi` over the RFIs one sync run handles (search
pages, details, the custom-attributes pass; fed from several threads) so the run can record
them once, at its end, with `Store.record_discovered`. `rescan` does the same over every stored
RFI (the full sync's safety net and the catalog CLI). Neither ever fails a sync: a bad RFI is
logged and skipped here; the caller turns a failing `record_discovered` into one warning.
"""
from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Iterable
from datetime import datetime

from backend.acc.fields import discover_rfi
from backend.store import DiscoveredField, Store, error_text

logger = logging.getLogger(__name__)

ITEM_KIND = "rfi"


class Discovery:
    """Thread-safe accumulator of the custom fields seen in RFIs."""

    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._found: dict[str, DiscoveredField] = {}

    def add(self, rfi) -> None:
        """Merge what one RFI carries. Never raises: a malformed RFI is logged and skipped."""
        try:
            found = discover_rfi(rfi)
        except Exception as e:  # noqa: BLE001 - discovery must never break a sync
            rid = rfi.get("id") if isinstance(rfi, dict) else None
            logger.warning("field discovery skipped RFI %s: %s", rid,
                           error_text(e, limit=200))
            return
        if not found:
            return
        with self._mu:
            for key, field in found.items():
                have = self._found.get(key)
                if have is None:
                    self._found[key] = field
                else:
                    have.merge(field)

    def add_all(self, rfis: Iterable) -> None:
        for rfi in rfis:
            self.add(rfi)

    def result(self) -> dict[str, DiscoveredField]:
        """A copy of everything seen so far (safe to hand to the store while adds continue)."""
        with self._mu:
            return copy.deepcopy(self._found)


def rescan(store: Store, project_id: str, seen_at: datetime) -> int:
    """Discover over every stored (non-deleted) RFI of the project and record it as seen at
    `seen_at`. Returns `record_discovered`'s count of rows inserted or changed."""
    found = Discovery()
    found.add_all(store.list_rfis(project_id))
    return store.record_discovered(project_id, ITEM_KIND, found.result(), seen_at)
