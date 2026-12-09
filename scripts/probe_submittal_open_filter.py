"""Read-only live probe (2.5.1, faster submittal sync): is ACC's items-list open-state filter
honoured, and does a parallel page fetch list the same items as the sequential one?

GET only (ACC) and SELECT only (database: no migration, no write; a token refresh may store the
refreshed token, as the app does). Run from the repo root of a worktree of the deployed main:

    ENV_FILE=.env.production PG_ALLOW_REMOTE=1 python scripts/probe_submittal_open_filter.py \
        --project <id> [--out backups/probe-open-filter.json]

Prints (and writes with --out) counts only: totals, state counts, id-set differences (sizes),
durations. Never ids, names or bodies beyond ACC's error text for a refused filter."""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo root, for `backend`

OPEN_ACC = ("sbc-1", "mgr-1", "rev", "mgr-2")
LIMIT = 50


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)

    from backend import db
    from backend.acc.client import AccClient
    from backend.acc.submittals import (CLI_PER_MINUTE, LIST_SORT, SUBMITTALS_BUCKET,
                                        set_process_rate)
    from backend.errors import AccError
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    set_process_rate(CLI_PER_MINUTE)
    settings = Settings.from_env(require_entra=False)
    pool = db.make_pool(settings, max_size=2)  # no db.migrate: read only
    pool.open()
    report: dict = {"project": "<given>", "calls": 0}
    try:
        store = PostgresStore(pool, box=SecretBox.from_settings(settings))
        with pool.connection() as conn:
            conn.execute("SET default_transaction_read_only = on")
            rows = conn.execute(
                "SELECT state, count(*) FROM submittals WHERE project_id = %s"
                " AND deleted_at IS NULL GROUP BY state", (args.project,)).fetchall()
            conn.rollback()
        report["storedStates"] = {r[0]: int(r[1]) for r in rows}
        project = store.get_project(args.project) or {}
        platform = (project.get("connector_settings") or {}).get("project_id")
        client = AccClient(settings, store, args.project, platform)

        def get(params: dict) -> dict:
            SUBMITTALS_BUCKET.take()  # the CLI rate (200/min), as the adapter's calls
            report["calls"] += 1
            return client.submittals_get("items", {"limit": LIMIT, "sort": LIST_SORT, **params})

        def page1(params: dict) -> dict:
            try:
                p = get({"offset": 0, **params})
            except AccError as e:
                return {"status": e.status, "error": (e.body or "")[:400]}
            res = [r for r in p.get("results") or [] if isinstance(r, dict)]
            return {"status": 200, "total": (p.get("pagination") or {}).get("totalResults"),
                    "pageStates": dict(Counter(r.get("stateId") for r in res))}

        cands = {"none": {}, "open_comma": {"filter[stateId]": ",".join(OPEN_ACC)},
                 "draft": {"filter[stateId]": "draft"},
                 "sbc-2": {"filter[stateId]": "sbc-2"},
                 "bogus": {"filter[stateId]": "bogus"}}
        for s in OPEN_ACC:
            cands[s] = {"filter[stateId]": s}
        report["page1"] = {k: page1(v) for k, v in cands.items()}
        singles = [report["page1"][s].get("total") for s in OPEN_ACC]
        report["sumOfOpenSingles"] = sum(int(t) for t in singles if t is not None)

        def listing(params: dict, workers: int) -> tuple[dict, float]:
            t0 = time.monotonic()
            first = get({"offset": 0, **params})
            total = int((first.get("pagination") or {}).get("totalResults") or 0)
            pages = {0: first}
            offsets = list(range(LIMIT, total, LIMIT))
            if workers == 1:
                for o in offsets:
                    pages[o] = get({"offset": o, **params})
            else:
                with ThreadPoolExecutor(workers) as ex:
                    for o, p in zip(offsets, ex.map(lambda o: get({"offset": o, **params}),
                                                    offsets)):
                        pages[o] = p
            rows = [r for o in sorted(pages) for r in pages[o].get("results") or []]
            by_id = {r["id"]: r.get("stateId") for r in rows}
            return {"total": total, "rows": len(rows), "distinct": len(by_id),
                    "states": dict(Counter(by_id.values())), "_ids": by_id}, \
                time.monotonic() - t0

        seq, t_seq = listing({}, 1)
        par, t_par = listing({}, 3)
        opn, t_opn = listing(cands["open_comma"], 3)
        open_in_full = {i for i, s in seq["_ids"].items() if s in OPEN_ACC}
        report["fullSequential"] = {**{k: v for k, v in seq.items() if k != "_ids"},
                                    "seconds": round(t_seq, 1)}
        report["fullParallel3"] = {**{k: v for k, v in par.items() if k != "_ids"},
                                   "seconds": round(t_par, 1),
                                   "sameIdsAsSequential": set(par["_ids"]) == set(seq["_ids"]),
                                   "sameStates": par["_ids"] == seq["_ids"]}
        report["openFiltered3"] = {
            **{k: v for k, v in opn.items() if k != "_ids"}, "seconds": round(t_opn, 1),
            "onlyOpenStates": set(opn["states"]) <= set(OPEN_ACC),
            "openInFullList": len(open_in_full),
            "inFilterNotFullOpen": len(set(opn["_ids"]) - open_in_full),
            "fullOpenNotInFilter": len(open_in_full - set(opn["_ids"]))}
    finally:
        pool.close()
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
