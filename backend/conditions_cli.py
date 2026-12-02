"""Condition builder, UCSF migration: write today's rules as data, check received dates, switch mode.

CLI (run from the repo root):
  python -m backend.conditions_cli migrate-legacy --project <id> [--dry-run] [--replace]
      [--out backups/conditions-<id>.json]
  python -m backend.conditions_cli received-check --project <id> [--live] [--sample 300]
  python -m backend.conditions_cli mode --project <id> legacy|shadow|conditions [--confirm]

`migrate-legacy` writes the `inc` tag set, the scope, the received definition, the views
`inc-1`..`inc-6` (from the saved INC configs), their decisions (tombstones too; a decision keeps
a new signature only while its legacy one is still fresh) and copies the visits `INC n` ->
`inc-n`. It refuses when any view exists unless `--replace` (only while the project is in legacy
mode), and it NEVER changes the mode. Run it while no one is deciding: a decision made between
reading the plan and writing it is not copied (`snapshot_cli prove --axis conditions` shows it;
rerunning with `--replace`, still in legacy mode, recovers that and a partly written run).
`--dry-run` writes nothing and prints the plan. `received-check` compares the stored "received by"
date with the condition engine's (DB only; `--live` also reads activity logs from ACC, read-only);
exit 0 = no differences, 1 otherwise. `mode` prints the shadow counters first and changes the mode
(audited) only with `--confirm`. Unknown project -> exit 2.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import random
import sys
from pathlib import Path

from backend import activity
from backend.conditions import history
from backend.conditions import project as cp
from backend.conditions.engine import compile_base
from backend.conditions.model import CompileError
from backend.conditions.tags import TagSet
from backend.conditions_legacy import (LEGACY_TAG_SET, legacy_received, legacy_scope,
                                       legacy_signature_fresh, legacy_view)
from backend.history import trim_activity
from backend.store import CONDITIONS_MODES, ViewDecision

INCS = range(1, 7)
BY = "migrate-legacy"
KIND = "rfi"


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _client_for(store, project_id: str):
    """The project's ACC client (live `received-check` only; read-only calls)."""
    from backend.acc.client import AccClient
    from backend.settings import Settings

    project = store.get_project(project_id)
    platform = (project.get("connector_settings") or {}).get("project_id")
    return AccClient(Settings.from_env(require_entra=False), store, project_id, platform)


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


# ---------------------------------------------------------------- migrate-legacy

def _plan(store, pid: str) -> dict:
    """Everything `migrate_legacy` would write; compiled and checked before any write."""
    ctx = cp.context(store, pid)
    ctx = dataclasses.replace(ctx, tag_sets={LEGACY_TAG_SET["id"]: TagSet.from_json(LEGACY_TAG_SET)})
    saved = store.get_config(pid, "increments") or {}
    views, bases = [], {}
    for n in INCS:
        view = legacy_view(n, saved.get(f"INC {n}"), ctx.catalog)
        base = compile_base(view["base_filter"], ctx)
        if isinstance(base, CompileError):
            raise ValueError(f"legacy view inc-{n} does not compile: {'; '.join(base.messages)}")
        views.append(view)
        bases[n] = base
    types = store.get_config(pid, "rfi_types") or {}
    decisions: dict[str, list[ViewDecision]] = {}
    fresh = stale = 0
    for n in INCS:
        rows = []
        for rid, d in store.get_decisions(pid, n).items():
            stored = store.get_rfi(pid, rid)
            is_fresh = stored is not None and legacy_signature_fresh(
                stored.data, d.signature, types)
            sig = bases[n].signature(stored.data) if is_fresh else None
            fresh, stale = fresh + is_fresh, stale + (not is_fresh)
            rows.append(ViewDecision(rid, f"inc-{n}", d.decision, sig, d.version, d.decided_at,
                                     d.decided_by))
        decisions[f"inc-{n}"] = rows
    return {"tagSets": [LEGACY_TAG_SET], "scope": {KIND: legacy_scope()},
            "received": legacy_received(), "views": views, "decisions": decisions,
            "visits": {f"INC {n}": f"inc-{n}" for n in INCS},
            "fresh": fresh, "stale": stale}


def _put(store, pid: str, key: str, value, by: str) -> None:
    store.put_settings_doc(pid, key, value, store.get_settings_doc(pid, key)["version"], by)


def migrate_legacy(store, pid: str, *, dry_run: bool = False, replace: bool = False,
                   by: str = BY) -> dict:
    """Write UCSF's legacy rules as condition data (never the mode). Unknown project ->
    KeyError; any view present and not `replace` -> ValueError("views_exist"); `replace`
    outside legacy mode -> ValueError("mode_not_legacy").

    Run it while no one is deciding: the decisions are read into the plan first and written
    after, so a decision made in between is not copied (prove reports it). A run that stopped
    part way (or missed a decision) is recovered by running again with `replace` while the
    project is still in legacy mode; legacy decisions and visits are only read, never
    changed."""
    _need_project(store, pid)
    existing = store.list_views(pid, KIND, None)
    if existing and not replace:
        raise ValueError("views_exist")
    mode = store.get_project(pid).get("conditions_mode") or "legacy"
    if replace and existing and mode != "legacy":
        raise ValueError("mode_not_legacy")
    plan = _plan(store, pid)
    counts = {"tagSets": len(plan["tagSets"]), "views": len(plan["views"]),
              "decisions": sum(len(r) for r in plan["decisions"].values()),
              "freshDecisions": plan["fresh"], "staleDecisions": plan["stale"], "visits": 0}
    if dry_run:
        shown = {**plan, "decisions": {v: [dataclasses.asdict(r) for r in rows]
                                       for v, rows in plan["decisions"].items()}}
        for k in ("fresh", "stale"):
            shown.pop(k)
        return {**counts, "dryRun": True, "plan": json.loads(json.dumps(shown, default=str))}
    legacy_ids = {f"inc-{n}" for n in INCS}
    for view in existing:
        if view["id"] in legacy_ids:
            store.delete_view(pid, view["id"], view["version"], by)
            store.replace_view_decisions(pid, view["id"], [])
    _put(store, pid, "tag_sets:rfi", plan["tagSets"], by)
    _put(store, pid, "scope", plan["scope"], by)
    _put(store, pid, "received:rfi", plan["received"], by)
    for view in plan["views"]:
        store.create_view(pid, KIND, view, by)
        store.replace_view_decisions(pid, view["id"], plan["decisions"][view["id"]])
    counts["visits"] = store.copy_visits(pid, plan["visits"])
    return {**counts, "dryRun": False}


# ---------------------------------------------------------------- received-check

def _number(store, pid: str, rid: str) -> str:
    row = store.get_rfi(pid, rid)
    return str((row.data.get("customIdentifier") if row else None) or "").strip()


def _name(store, pid: str, rid: str) -> str:
    """"RFI <number>", or neutral text when the RFI has no number (never its id)."""
    number = _number(store, pid, rid)
    return f"RFI {number}" if number else "RFI (no number)"


def received_check(store, pid: str, *, live_client=None, sample: int = 300,
                   seed: int = 0) -> list[str]:
    """Differences between the legacy "received by" date and the condition engine's, one line
    per RFI (named by number). DB mode: every RFI with stored activity entries, the stored date
    vs the engine on the stored (trimmed) entries. `live_client`: the full activity logs of all
    in-scope RFIs plus `sample` random others are read (read-only) and both rules run on them.
    A definition that does not compile -> one line saying so. Unknown project -> KeyError."""
    _need_project(store, pid)
    ctx = cp.context(store, pid)
    compiled = history.compile_received(cp.received_definition(store, pid), ctx)
    if isinstance(compiled, CompileError):
        return [f"received definition does not compile: {'; '.join(compiled.messages)}"]
    user = ctx.connection_user_id
    lines: list[str] = []
    failed: set[str] = set()
    if live_client is None:
        entries = store.received_backlog(pid, "", 2 ** 31 - 1)  # "" matches no stored hash
        stored = store.get_rfi_derived(pid, list(entries))
        pairs = {rid: ((stored.get(rid) or {}).get("receivedAt"),
                       history.received_at(trim_activity(e), compiled))
                 for rid, e in entries.items()}
    else:
        scope = store.scope_ids(pid)
        others = sorted(store.all_ids(pid) - scope)
        picked = random.Random(seed).sample(others, min(max(sample, 0), len(others)))
        pairs = {}
        for rid in sorted(scope) + picked:
            try:
                full = live_client.rfi_activities(rid)
            except Exception:  # noqa: BLE001 - one unreadable RFI is a difference, not a crash
                failed.add(rid)
                continue
            pairs[rid] = (activity.received_at(full, user), history.received_at(full, compiled))
    found = {rid: f"{_name(store, pid, rid)}: legacy {old} but conditions {new}"
             for rid, (old, new) in pairs.items() if old != new}
    found.update({rid: f"{_name(store, pid, rid)}: could not read activity history"
                  for rid in failed})
    for rid in sorted(found, key=lambda r: (_number(store, pid, r), r)):
        lines.append(found[rid])
    return lines


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.conditions_cli",
        description="UCSF condition-builder migration: rules as data, received check, mode.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    mig = sub.add_parser(
        "migrate-legacy", help="write today's rules as tag set/scope/views (never the mode)",
        description="Write today's rules as tag set, scope, received definition and views "
                    "inc-1..inc-6 with their decisions; never changes the mode. Run while no "
                    "one is deciding: a decision made during the run is not copied (rerun with "
                    "--replace in legacy mode to recover). Exit 2: unknown project or refused.")
    mig.add_argument("--project", required=True, help="the project id")
    mig.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    mig.add_argument("--replace", action="store_true",
                     help="delete views inc-1..inc-6 and their decisions first "
                          "(legacy mode only)")
    mig.add_argument("--out", help="summary JSON file (default backups/conditions-<id>.json)")
    chk = sub.add_parser("received-check", help="compare stored received dates with the rule")
    chk.add_argument("--project", required=True, help="the project id")
    chk.add_argument("--live", action="store_true", help="also read ACC activity logs (read-only)")
    chk.add_argument("--sample", type=int, default=300, help="live: random RFIs outside scope")
    mode = sub.add_parser("mode", help="show or switch the conditions mode")
    mode.add_argument("--project", required=True, help="the project id")
    mode.add_argument("mode", choices=CONDITIONS_MODES)
    mode.add_argument("--confirm", action="store_true", help="really change the mode")
    args = parser.parse_args(argv)

    pool = None
    code = 0
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        if args.cmd == "migrate-legacy":
            out = {"projectId": args.project,
                   **migrate_legacy(store, args.project, dry_run=args.dry_run,
                                    replace=args.replace)}
            if not args.dry_run:
                path = Path(args.out or f"backups/conditions-{args.project}.json")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str),
                                encoding="utf-8")
                out["out"] = str(path)
        elif args.cmd == "received-check":
            client = _client_for(store, args.project) if args.live else None
            lines = received_check(store, args.project, live_client=client, sample=args.sample)
            out = {"projectId": args.project, "differences": len(lines), "lines": lines}
            code = 1 if lines else 0
        else:
            project = store.get_project(args.project)
            out = {"projectId": args.project, "mode": project.get("conditions_mode"),
                   "shadow": store.get_shadow(args.project)}
            if args.confirm:
                store.set_conditions_mode(args.project, args.mode, "conditions_cli")
                out["mode"] = args.mode
                out["changed"] = True
            else:
                out["changed"] = False
                out["note"] = f"not changed; add --confirm to set {args.mode}"
    except ValueError as e:
        msg = {"mode_not_legacy": "--replace only works while the project is in legacy mode "
                                  "(switch it back with the mode command first)",
               "views_exist": "views already exist; use --replace to rebuild them"
               }.get(str(e), str(e))
        print(f"refused: {msg}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
