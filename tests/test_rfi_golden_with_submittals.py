"""The RFI golden file with Submittals switched on (plan 2026-12-06-submittals-per-revision,
Task 8 Step 2): the same RFI captures as `test_rfi_golden`, taken after Submittals are on,
three submittals of two revisions each are synced (NYA in both), a decision and an NYA value
are written on a revision row and the NYA review time is set. Compared with the **same**
`tests/golden/rfi_routes.json`: any difference is a submittal change leaking into an RFI
response. Never rewrites the file."""
from __future__ import annotations

import re

from backend import conditions_cli
from backend import sync_submittals as ss
from backend.submittal_revisions import REVIEW_DAYS_KEY, row_key
from backend.sync import NO_PICK_CHECK
from tests.test_app import AUTH, BASE, PM_AUTH, P
from tests.test_rfi_golden import GOLDEN, _dump, capture
from tests.test_sync_submittals import NYA_U, FakeSource, rec, rev, task

BY = "admin@nya.com"
SIDS = ("5b1d0c9e-7777-4a4a-8c8c-000000000001", "5b1d0c9e-7777-4a4a-8c8c-000000000002",
        "5b1d0c9e-7777-4a4a-8c8c-000000000003")


def _submittals_on(env, clock):
    store = env.store
    store.set_item_kinds(P, ["rfi", "submittal"], BY)
    src = FakeSource(
        [rec(sid, revision=2, ball=[("user", NYA_U)], number=f"0029{i}",
             title=f"INC3 - Steel {i}") for i, sid in enumerate(SIDS)],
        revisions={sid: (rev(1, [task("user", NYA_U, "completed")]),
                         rev(2, [task("user", NYA_U, "in_progress")])) for sid in SIDS})
    res = ss.run_submittal_sync(src, store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=clock)
    assert res["status"] in ("ok", "warning"), res
    code, _ = conditions_cli.seed_submittal_views(store, P, confirm=True)
    assert code == 0
    http = env.http
    key = row_key(SIDS[0], 1)
    rows = http.get(f"{BASE}/views/sub-inc-3/rows?group=all&fields=title", headers=AUTH).json()
    row = next(x for b in ("review", "items") for x in rows[b] if x["id"] == key)
    r = http.post(f"{BASE}/views/sub-inc-3/decisions", headers=AUTH, json={
        "rfiId": key, "decision": "accepted", "expectedVersion": row["decisionVersion"],
        "signature": row["signature"]})
    assert r.status_code == 200, r.text
    r = http.post(f"{BASE}/internal-columns", headers=PM_AUTH, json={
        "name": "Engr", "type": "text", "scope": "project", "itemKind": "submittal"})
    assert r.status_code == 201, r.text
    col = r.json()["column"]
    v = store.get_view_def(P, "sub-inc-3")
    store.update_view(P, "sub-inc-3", {"columns": [*v["columns"],
                                                   {"key": col["key"], "enabled": True}]},
                      v["version"], BY)
    r = http.put(f"{BASE}/views/sub-inc-3/internal-values", headers=AUTH, json={
        "rfiId": key, "columnId": col["id"], "value": "AB", "expectedVersion": None})
    assert r.status_code == 200, r.text
    store.set_config(P, REVIEW_DAYS_KEY, 10)


_STAMP = re.compile(r'"viewStamp": "[0-9a-f]{16}"')


def _no_stamp(text: str) -> str:
    return _STAMP.sub('"viewStamp": "<stamp>"', text)


def test_rfi_golden_with_submittals(clock):
    """Two checks: (1) with Submittals on and everything this plan adds (revision rows, a
    decision and an NYA value on a revision row, the review time), the RFI responses are
    byte-identical to Submittals merely switched on; (2) they equal the golden file except the
    opaque `viewStamp` cache token, which switching the kind on moves (the project row is an
    input of the RFI view generation, as before this plan)."""
    on = _dump(capture(clock, before=lambda env: env.store.set_item_kinds(
        P, ["rfi", "submittal"], BY)))
    got = _dump(capture(clock, before=lambda env: _submittals_on(env, clock)))
    assert got == on, "a submittal revision change leaked into an RFI response"
    assert _no_stamp(got) == _no_stamp(GOLDEN.read_text(encoding="utf-8")), (
        "an RFI response changed with Submittals on (a submittal change leaked into RFIs)")
