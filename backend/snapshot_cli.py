"""Snapshot what every view returns, so a later change can prove a project is unchanged.

CLI:
  python -m backend.snapshot_cli take --project <id> --out backups/snapshot-<label>.json
  python -m backend.snapshot_cli compare <a.json> <b.json>   (exit 0 identical, 1 different)

A snapshot holds, per view, the sorted RFI ids in each bucket, each row's flag keys and the
stable counts. Timestamps, durations, sync/warnings and the per-user new/updated counts are left
out so two snapshots of unchanged data are identical.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.auth import User

VIEWS = tuple(f"INC {n}" for n in range(1, 7))
BUCKETS = ("items", "review", "rejected")
STABLE_COUNTS = ("items", "review", "rejected")
SNAPSHOT_USER = User("snapshot", "snapshot@localhost", "Snapshot", True)


def snapshot(views_service, user, project_id: str | None = None) -> dict:
    """Snapshot of every view, using each view's saved increment search term."""
    store = views_service.store
    project_id = project_id or views_service.project_id
    saved = store.get_config(project_id, "increments") or {}
    out: dict[str, dict] = {}
    for view in VIEWS:
        cfg = saved.get(view) if isinstance(saved, dict) else None
        q = (cfg.get("searchTerm") or "") if isinstance(cfg, dict) else ""
        res = views_service.get_view(view, user, q=q, fields="*")
        flags = {}
        for bucket in BUCKETS:
            for row in res[bucket]:
                flags[row["id"]] = sorted(row.get("flags") or [])
        out[view] = {
            **{b: sorted(r["id"] for r in res[b]) for b in BUCKETS},
            "flags": flags,
            "counts": {k: v for k, v in res["counts"].items() if k in STABLE_COUNTS},
        }
    return out


def diff(a: dict, b: dict) -> list[str]:
    """Human-readable differences between two snapshots (empty when identical)."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        lines.append(view)
        if va is None or vb is None:
            lines.append(f"  view only in {'second' if va is None else 'first'} snapshot")
            continue
        for bucket in BUCKETS:
            sa, sb = set(va.get(bucket, [])), set(vb.get(bucket, []))
            for sign, ids in (("-", sa - sb), ("+", sb - sa)):
                if ids:
                    lines.append(f"  {bucket}: " + " ".join(f"{sign}{i}" for i in sorted(ids)))
        fa, fb = va.get("flags", {}), vb.get("flags", {})
        for rid in sorted(set(fa) | set(fb)):
            if rid in fa and rid in fb and fa[rid] != fb[rid]:
                lines.append(f"  flags {rid}: {fa[rid]} -> {fb[rid]}")
        if va.get("counts") != vb.get("counts"):
            lines.append(f"  counts: {va.get('counts')} -> {vb.get('counts')}")
    return lines


def _store_from_env():
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    db.migrate(pool)
    return PostgresStore(pool, box=SecretBox.from_settings(settings)), pool


def _take(out_path: str, project_id: str) -> int:
    from backend.errors import NotFound
    from backend.projects import ProjectRegistry

    pool = None
    try:
        store, pool = _store_from_env()
        # the project's views exactly as the API builds them; a snapshot never calls ACC
        registry = ProjectRegistry(None, store, store, client_factory=lambda *a: None)
        try:
            views = registry.get(project_id).views
        except NotFound:
            print(f"project {project_id!r} not found", file=sys.stderr)
            return 2
        snap = snapshot(views, SNAPSHOT_USER)
    finally:
        if pool is not None:
            pool.close()
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, indent=2, sort_keys=True), encoding="utf-8")
    for view, v in snap.items():
        print(f"{view}: {v['counts']}")
    print(f"wrote {path}")
    return 0


def _compare(a_path: str, b_path: str) -> int:
    a = json.loads(Path(a_path).read_text(encoding="utf-8"))
    b = json.loads(Path(b_path).read_text(encoding="utf-8"))
    lines = diff(a, b)
    if not lines:
        print("identical")
        return 0
    print("\n".join(lines))
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.snapshot_cli",
        description="Snapshot every view of the project and compare snapshots.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    take = sub.add_parser("take", help="write a snapshot of every view")
    take.add_argument("--project", required=True, help="the project id")
    take.add_argument("--out", required=True, help="output JSON, e.g. backups/snapshot-x.json")
    cmp_ = sub.add_parser("compare", help="diff two snapshots (exit 1 if different)")
    cmp_.add_argument("a")
    cmp_.add_argument("b")
    args = parser.parse_args(argv)
    if args.cmd == "take":
        return _take(args.out, args.project)
    return _compare(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
