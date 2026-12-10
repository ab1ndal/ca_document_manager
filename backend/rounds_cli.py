"""Review rounds backfill (plan `docs/superpowers/plans/2026-12-09-rfi-review-rounds.md`,
Task 6; runbook `docs/runbooks/rfi-review-rounds.md`).

    python -m backend.rounds_cli backfill --project <id> [--confirm] [--by <upn>]
        [--batch 200] [--yield-seconds 90]

DB only (the stored activity logs and the rounds the sync saw reopen; never ACC). Numbers every
stored RFI's review rounds from its activity log (`rounds_pass.plan_rfis`, the same pass the sync
runs at the end of each run) and writes received / mark per round, guarded (a second run writes
nothing). Without `--confirm` nothing is written: the counts it would write. With it, each batch
of `--batch` RFIs runs under the project's sync lock (waits up to 30 min; never free -> exit 1,
nothing more written), released for `--yield-seconds` between batches so syncs get in. One
`rfi_rounds_backfilled` audit row with the counts.

Also lists, by RFI number and column name (never ids), the RFIs split into rounds whose NYA cells
on the round-1 row (the bare RFI id, today's single row) were last written after round 2 began:
values typed during a later round that stay on round 1 until a PM moves them (the copy action
copies the other way; nothing is moved here).

Exit 0 ok; 1 the lock never came free, or RFIs still pending (an unread or old-format log with a
reopen the sync saw: `--backfill-history` reads it, then run this again); 2 unknown project.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from backend import rounds_pass

BY = "rounds_cli"
LOCK_WAIT = 1800.0
LOCK_RETRY = 10.0
YIELD_SECONDS = 90.0


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _rules(store, pid: str):
    """(received rule over activity entries or None, involved(data) or None): the project's
    received rule as the sync compiles it; a rule that does not compile -> (None, None), the
    fallback (assigned to the connected account) and the round starts count."""
    from backend.conditions import history as chistory
    from backend.conditions import project as cproject
    from backend.conditions.model import CompileError

    try:
        ctx = cproject.context(store, pid)
    except Exception:  # noqa: BLE001 - the fallback rules
        return None, None
    got = cproject._received_rule(store, pid, ctx)
    if isinstance(got, CompileError):
        return None, None
    compiled = got[0]
    return (lambda entries: chistory.received_at(entries, compiled)), compiled.matches


def _ids(store, pid: str) -> list[str]:
    """Every stored RFI with an activity log or stored rounds (a reopen needs one of them)."""
    ids = set(store.get_activity_signatures(pid)) | set(store.rfi_round_ids(pid))
    return sorted(ids, key=lambda x: x.encode("utf-8"))


def late_values(store, pid: str, round2: dict) -> list[dict]:
    """[{rfi, column, writtenAt, round2From}]: NYA cells on the round-1 row (the bare id) of
    an RFI split into rounds written after its round 2 began (`round2`: RFI id -> round 2's
    start, as planned, so a dry run lists them too; labels only)."""
    cols = [c for c in store.list_internal_columns(pid, kind="rfi") if not c.get("archived")]
    if not cols or not round2:
        return []
    names = {c["id"]: c["name"] for c in cols}
    ids = sorted(round2, key=lambda x: x.encode("utf-8"))
    out = []
    rows = store.get_rfis(pid, ids)
    for i in range(0, len(ids), 500):
        times = store.get_internal_value_times(pid, list(names), ids[i:i + 500])
        for (col, rid), at in sorted(times.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            two = round2.get(rid)
            if two is None or at <= two:
                continue
            row = rows.get(rid)
            number = (row.data.get("customIdentifier") if row is not None else None)
            out.append({"rfi": str(number or "(no number)"),
                        "column": names.get(col, "(column)"),
                        "writtenAt": at.isoformat(), "round2From": two.isoformat()})
    return out


def backfill(store, pid: str, *, confirm: bool = False, by: str = BY, batch: int = 200,
             yield_seconds: float = YIELD_SECONDS, sleep=time.sleep,
             now=lambda: datetime.now(timezone.utc)) -> tuple[int, dict]:
    """See the module doc. -> (exit code, report)."""
    from backend.sync import waiting_sync_lock

    if store.get_project(pid) is None:
        raise KeyError(pid)
    rule, involved = _rules(store, pid)
    user_id = (store.get_acc_identity(pid) or {}).get("user_id")
    ids = _ids(store, pid)
    total = rounds_pass.PassResult()
    code = 0
    batch = max(1, int(batch))
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        if not confirm:
            total.merge(rounds_pass.plan_rfis(store, pid, chunk, received_rule=rule,
                                              involved=involved, user_id=user_id, now=now(),
                                              write=False))
            continue
        if i and yield_seconds > 0:
            sleep(yield_seconds)
        with waiting_sync_lock(store, pid, sleep, LOCK_WAIT, LOCK_RETRY) as held:
            if held is None:
                code = 1
                break
            total.merge(rounds_pass.plan_rfis(store, pid, chunk, received_rule=rule,
                                              involved=involved, user_id=user_id, now=now()))
    report = {"projectId": pid, "confirm": confirm, "rfisRead": total.read,
              "rfisWithRounds": total.multi, "roundsAdded": total.added,
              "roundsMoved": total.moved,
              ("roundsWritten" if confirm else "roundsToWrite"): total.written,
              "pending": total.unsplit,
              **({"regrouped": total.regrouped} if confirm else {}),
              "warnings": {k: sorted(set(v)) for k, v in sorted(total.warnings.items())}}
    if code:
        report["error"] = "sync_running"
        report["note"] = "a sync held the lock the whole time; run it again"
    elif total.unsplit:
        code = 1
        report["note"] = ("RFIs reopened by the sync whose activity log is not read yet: run "
                          "`python -m backend.sync --backfill-history`, then this again")
    report["lateValues"] = late_values(store, pid, total.round2)
    if confirm and total.read:
        store.add_audit(pid, by, "rfi_rounds_backfilled",
                        {"rfis": total.read, "withRounds": total.multi,
                         "added": total.added, "moved": total.moved,
                         "written": total.written, "pending": total.unsplit,
                         "regrouped": total.regrouped, "complete": code == 0})
    return code, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.rounds_cli",
        description="Reopened RFIs as one row per review round: backfill the stored rounds.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    bf = sub.add_parser(
        "backfill", help="number every stored RFI's review rounds from its activity log",
        description="DB only. Dry run without --confirm. With it: batches under the "
                    "project's sync lock. Exit 1: the lock never came free or RFIs pending "
                    "(read their history, run again). Exit 2: unknown project.")
    bf.add_argument("--project", required=True, help="the project id")
    bf.add_argument("--confirm", action="store_true", help="really write the rounds")
    bf.add_argument("--by", default=BY, help="audit name (e.g. your upn)")
    bf.add_argument("--batch", type=int, default=200, help="RFIs per batch (default 200)")
    bf.add_argument("--yield-seconds", type=float, default=YIELD_SECONDS,
                    help="lock released between batches (default 90)")
    args = parser.parse_args(argv)
    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        if args.confirm:
            from backend.settings import Settings

            s = Settings.from_env(require_entra=False)
            print(f"database: {getattr(s, 'pg_host', '?')} / {getattr(s, 'pg_db', '?')}",
                  file=sys.stderr)
        code, out = backfill(store, args.project, confirm=args.confirm, by=args.by,
                             batch=args.batch, yield_seconds=args.yield_seconds)
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
