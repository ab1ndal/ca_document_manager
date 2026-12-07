"""The store-only submittal re-derive at volume (submittals plan, Task 8; Postgres only,
wall-clock: `-m timing`, run on its own): a submittal settings save re-derives every stored item
inside the request, so `apply_rules(kind="submittal")` over 3,000 real-size stored items (the
UCSF item payload as `source.raw`, list parties and stored revisions with review tasks) stays
under `REDERIVE_BUDGET_SECONDS` (the client deadline covers the lock wait plus this)."""
from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path

import pytest

import backend.app_conditions as ac
from backend import submittal_parties
from backend.acc import submittals as accs
from backend.conditions import project as cproject
from backend.sources.submittals import Party
from backend.sync import NO_PICK_CHECK
from tests import fixtures as fx
from tests.test_sync_submittals import FakeSource, rev, task

pytestmark = [pytest.mark.db, pytest.mark.timing]

P = fx.PROJECT_ID
BY = "admin@nya.com"
N = 3000
FIXTURES = Path(__file__).parent / "fixtures" / "submittals"


def _records() -> tuple[list, dict]:
    payload = json.loads((FIXTURES / "item.json").read_text(encoding="utf-8"))
    base = accs.record_from_acc(payload)
    records, revisions = [], {}
    for i in range(N):
        sid = f"s{i:05d}"
        ball = ((("company", f"C{i % 40}"),) if i % 3 else (("user", fx.NYA_USER_ID),))
        # NYA's log shape (~1.6 revisions per item): 3 of 5 items with one revision, then 2,
        # then 3 or 4 (about 5,100 revision rows in all)
        count = (1, 1, 1, 2, 3 + (i // 5) % 2)[i % 5]
        rec = dataclasses.replace(
            base, source_id=sid, number=f"{i:05d}", number_sort=f"{i:05d}",
            revision=count - 1,
            title=f"INC {1 + i % 6} - {base.title or 'Item'} {i}",
            ball_in_court=tuple(Party(k, v, None) for k, v in ball),
            raw={**payload, "id": sid})
        records.append(rec)
        revisions[sid] = tuple(
            rev(n, [task("company", f"C{(i + n) % 40}"), task("user", f"U{i % 25}")])
            for n in range(count))
    return records, revisions


def test_rederive_3000_within_budget(pg_store, clock):
    from backend import sync_submittals as ss

    store = pg_store
    store.create_project(P, "Perf", "acc", BY)
    store.replace_connection(P, "at", "rt", 3600, fx.NYA_USER_ID, "NYA")
    store.set_item_kinds(P, ["rfi", "submittal"], BY)
    records, revisions = _records()
    res = ss.run_submittal_sync(FakeSource(records, revisions=revisions), store, P, "full",
                                expect_platform=NO_PICK_CHECK, now=clock, detail_cap=N)
    assert res["status"] in ("ok", "warning"), res
    # a setup party (one of 40 companies) that marks more items: a re-derive with writes
    store.put_settings_doc(P, submittal_parties.CONFIG_KEY, [{"kind": "company", "id": "C7"}],
                           0, BY)
    with store.try_sync_lock(P, kind="submittal") as lock:
        assert lock is not None
        t = time.perf_counter()
        out = cproject.apply_rules(store, P, rederive_limit=None, kind="submittal")
        elapsed = time.perf_counter() - t
    print(f"\nrederive {N} submittals: {elapsed:.2f} s, {out}")
    assert out["marked"] > 0
    assert out["revisionRows"] > int(1.6 * N)  # every revision row re-derived
    assert elapsed < ac.REDERIVE_BUDGET_SECONDS
