"""Live checks against real ACC (read-only) and the dev database (`PG_DB`, normally
cadocmgr) after a full sync. Run:
`RUN_LIVE=1 LIVE_PROJECT=<project id> poetry run pytest -m live -v`.

ACC is only searched/read; nothing is written to ACC. The latency bound is location-dependent
(each DB round trip from a laptop to Azure is ~45 ms vs ~1 ms in-region): override with
`LIVE_VIEW_LATENCY_MS` when running off-Azure."""
from __future__ import annotations

import os
import statistics
import time

import pytest

pytestmark = pytest.mark.live

OPEN = ["open", "openRev1", "openRev2"]


@pytest.fixture(scope="module")
def env():
    from backend import db
    from backend.acc.client import AccClient
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings
    from backend.views import ViewService

    settings = Settings.from_env(require_entra=False)
    pool = db.make_pool(settings, max_size=3)
    pool.open()
    store = PostgresStore(pool, box=SecretBox.from_settings(settings))
    pid = os.environ.get("LIVE_PROJECT")
    if not pid:
        pool.close()
        pytest.skip("LIVE_PROJECT (a registered project id) not set")
    platform = ((store.get_project(pid) or {}).get("connector_settings") or {}).get("project_id")
    ident = store.get_acc_identity(pid)
    if not platform or not ident or not ident.get("connected"):
        pool.close()
        pytest.skip("project not registered or ACC not connected in this database")
    if not (store.get_sync_state(pid, "full") or {}).get("last_success_at"):
        pool.close()
        pytest.skip("no successful full sync yet")
    acc = AccClient(settings, store, pid, platform)
    yield {"settings": settings, "store": store, "acc": acc, "pid": pid,
           "user_id": ident["user_id"], "views": ViewService(store, pid)}
    pool.close()


def _search_ids(acc, flt: dict) -> set[str]:
    ids, offset = set(), 0
    while True:
        page = acc.search_rfis({"limit": 200, "offset": offset, "filter": {**flt, "includeHidden": True},
                                "sort": [{"field": "createdAt", "order": "ASC"}]})
        results = page.get("results") or []
        ids |= {r["id"] for r in results}
        offset += len(results)
        if not results or offset >= page["pagination"]["totalResults"]:
            return ids


_PER_USER = {"isEditable", "permittedActions"}  # detail-only permission flags, not RFI data


def _norm(value):
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items() if k not in _PER_USER}
    return value


def _user():
    from backend.auth import User
    return User(oid="live-test", upn="live-test@local", name="live test", is_admin=False)


def test_full_sync_count_matches_acc_total(env):
    total = env["acc"].search_rfis({"limit": 1, "offset": 0, "filter": {"includeHidden": True}})[
        "pagination"]["totalResults"]
    stored = len(env["store"].all_ids(env["pid"]))
    # RFIs created between the last sync and now may be missing; allow a small drift.
    assert abs(stored - total) <= max(5, total // 500), (stored, total)


def test_candidates_equal_acc_assignedTo_search(env):
    acc_ids = _search_ids(env["acc"], {"status": OPEN, "assignedTo": [env["user_id"]]})
    stored = env["store"].candidate_ids(env["pid"], env["user_id"])
    assert stored == acc_ids, {"only_db": sorted(stored - acc_ids)[:10],
                               "only_acc": sorted(acc_ids - stored)[:10]}


def test_stored_open_rows_equal_detail(env):
    from backend.fields import load_field_list

    keys = [f["key"] for f in load_field_list()["groups"] if f.get("category") != "customAttributes"]
    rows = env["store"].open_candidates(env["pid"], env["user_id"])
    assert rows, "no open candidates stored"
    mismatches = []
    for row in rows[:60]:  # bounded: ~1.3 s per detail call
        detail = env["acc"].rfi_detail(row.data["id"])
        if detail.get("updatedAt") != row.data.get("updatedAt"):
            continue  # changed since the last sync; the next incremental picks it up
        for k in keys:
            if _norm(detail.get(k)) != _norm(row.data.get(k)):
                mismatches.append((row.data.get("customIdentifier"), k))
        if detail.get("customAttributes") != row.data.get("customAttributes"):
            mismatches.append((row.data.get("customIdentifier"), "customAttributes"))
    assert not mismatches, mismatches[:20]


def test_inc3_structural_all_present(env):
    """Every open NYA-assigned RFI typed 'INC 3 - Structural RFI' must appear in the INC 3 view
    (items or review) — the type is the strongest signal; nothing may be silently dropped."""
    types = env["store"].get_config(env["pid"], "rfi_types") or {}
    inc3_types = {tid for tid, name in types.items() if name.strip().upper().startswith("INC 3")}
    assert inc3_types, "INC 3 RFI type not found in the synced types"
    expected = {r.data["id"] for r in env["store"].open_candidates(env["pid"], env["user_id"])
                if r.data.get("rfiTypeId") in inc3_types}
    view = env["views"].get_view("INC 3", _user())
    shown = {r["id"] for r in view["items"] + view["review"] + view["rejected"]}
    assert expected <= shown, sorted(expected - shown)


def test_view_latency_under_500ms(env):
    limit = float(os.environ.get("LIVE_VIEW_LATENCY_MS", "500"))
    env["views"].get_view("INC 3", _user())  # warm the pool connection
    times = []
    for _ in range(5):
        t = time.perf_counter()
        env["views"].get_view("INC 3", _user())
        times.append((time.perf_counter() - t) * 1000)
    assert statistics.median(times) < limit, f"median {statistics.median(times):.0f} ms > {limit} ms"
