"""Snapshot what every view returns, so a later change can prove a project is unchanged.

CLI:
  python -m backend.snapshot_cli take --project <id> --out backups/snapshot-<label>.json
  python -m backend.snapshot_cli compare <a.json> <b.json>   (exit 0 identical, 1 different)

Format 2 (`{"format": 2, <section>: ...}`) holds one entry per section:
- `views`: per view, the sorted RFI ids in each bucket, each row's flag keys and the stable
  counts. Timestamps, durations, sync/warnings and the per-user new/updated counts are left out
  so two snapshots of unchanged data are identical.
- `values`: per view, per listed RFI (all buckets), the flattened cell text of every custom
  attribute in the stored RFI's `customAttributes` ({attr id: cell text}).
A file without `"format"` is format 1 (just the `views` mapping); `compare` reads either.
A later piece adds a section by adding its differ to `SECTIONS`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from backend.auth import User

FORMAT = 2
VIEWS = tuple(f"INC {n}" for n in range(1, 7))
BUCKETS = ("items", "review", "rejected")
STABLE_COUNTS = ("items", "review", "rejected")
SNAPSHOT_USER = User("snapshot", "snapshot@localhost", "Snapshot", True)


def _custom_attr_ids(data: dict | None) -> list[str]:
    out: list[str] = []
    for attr in (data or {}).get("customAttributes") or []:
        if isinstance(attr, dict) and attr.get("id") and attr["id"] not in out:
            out.append(attr["id"])
    return out


def snapshot(views_service, user, project_id: str | None = None) -> dict:
    """Format-2 snapshot of every view, using each view's saved increment search term."""
    store = views_service.store
    project_id = project_id or views_service.project_id
    saved = store.get_config(project_id, "increments") or {}
    raw_attrs: dict[str, list[str]] = {}  # rfi id -> custom attribute ids of the stored RFI

    def attr_ids(rid: str) -> list[str]:
        if rid not in raw_attrs:
            stored = store.get_rfi(project_id, rid)
            raw_attrs[rid] = _custom_attr_ids(stored.data if stored is not None else None)
        return raw_attrs[rid]

    views: dict[str, dict] = {}
    values: dict[str, dict] = {}
    for view in VIEWS:
        cfg = saved.get(view) if isinstance(saved, dict) else None
        q = (cfg.get("searchTerm") or "") if isinstance(cfg, dict) else ""
        res = views_service.get_view(view, user, q=q, fields="*")
        flags: dict[str, list] = {}
        cells: dict[str, dict] = {}
        for bucket in BUCKETS:
            for row in res[bucket]:
                flags[row["id"]] = sorted(row.get("flags") or [])
                # an empty attribute has no cell (flatten skips it), so it is left out here too
                cells[row["id"]] = {a: row[a] for a in attr_ids(row["id"]) if a in row}
        views[view] = {
            **{b: sorted(r["id"] for r in res[b]) for b in BUCKETS},
            "flags": flags,
            "counts": {k: v for k, v in res["counts"].items() if k in STABLE_COUNTS},
        }
        values[view] = cells
    return {"format": FORMAT, "views": views, "values": values}


def normalize(snap: dict) -> dict:
    """The snapshot in format 2; a file without "format" is format 1 (the bare views mapping)."""
    if "format" not in snap:
        return {"format": FORMAT, "views": snap}
    return snap


def diff_views(a: dict, b: dict) -> list[str]:
    """Bucket, flag and count differences per view."""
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


def diff_values(a: dict, b: dict) -> list[str]:
    """Custom-attribute cell text differences per view and RFI."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        if va is None or vb is None:
            lines.append(f"  {view}: view only in {'second' if va is None else 'first'} snapshot")
            continue
        for rid in sorted(set(va) | set(vb)):
            ra, rb = va.get(rid), vb.get(rid)
            if ra == rb:
                continue
            if ra is None or rb is None:
                lines.append(f"  {view} {rid}: row only in "
                             f"{'second' if ra is None else 'first'} snapshot")
                continue
            for attr in sorted(set(ra) | set(rb)):
                if ra.get(attr) != rb.get(attr):
                    lines.append(f"  {view} {rid} {attr}: {ra.get(attr)!r} -> {rb.get(attr)!r}")
    return ["values", *lines] if lines else []


# section name -> differ of that section's content (called when both files have the section)
SECTIONS: dict[str, Callable[[dict, dict], list[str]]] = {
    "views": diff_views,
    "values": diff_values,
}


def diff(a: dict, b: dict) -> list[str]:
    """Human-readable differences between two snapshots, format 1 or 2 (empty when identical)."""
    a, b = normalize(a), normalize(b)
    lines: list[str] = []
    for name, differ in SECTIONS.items():
        if name not in a and name not in b:
            continue
        if name not in a or name not in b:
            lines.append(f"{name}: only in {'second' if name not in a else 'first'} snapshot")
            continue
        lines.extend(differ(a[name], b[name]))
    return lines


READ_PREFIXES = ("get_", "list_", "open_", "sync_", "all_", "candidate_")


def _freeze(value: Any) -> Any:
    """A hashable stand-in for call arguments (lists, sets and dicts included)."""
    if isinstance(value, dict):
        return ("dict", tuple(sorted((repr(k), _freeze(v)) for k, v in value.items())))
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(repr(_freeze(v)) for v in value)))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_freeze(v) for v in value))
    try:
        hash(value)
    except TypeError:
        return ("repr", repr(value))
    return value


class MemoStore:
    """A read-once, read-only wrapper of a store. Calls whose name starts with READ_PREFIXES are
    memoized by (name, args, sorted kwargs) and return the same object on repeat; every other
    method raises RuntimeError, so nothing built on it can write."""

    def __init__(self, store):
        self._store = store
        self._memo: dict[tuple, Any] = {}

    def __getattr__(self, name: str):
        attr = getattr(self._store, name)
        if not callable(attr):
            return attr
        if not name.startswith(READ_PREFIXES):
            def refused(*args, **kwargs):
                raise RuntimeError("read-only snapshot store")
            return refused

        def read(*args, **kwargs):
            key = (name, _freeze(args), _freeze(sorted(kwargs.items())))
            if key not in self._memo:
                self._memo[key] = attr(*args, **kwargs)
            return self._memo[key]
        return read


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
    for view, v in snap["views"].items():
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
    take = sub.add_parser("take", help="write a format-2 snapshot of every view")
    take.add_argument("--project", required=True, help="the project id")
    take.add_argument("--out", required=True, help="output JSON, e.g. backups/snapshot-x.json")
    cmp_ = sub.add_parser("compare", help="diff two snapshots, format 1 or 2 (exit 1 if different)")
    cmp_.add_argument("a")
    cmp_.add_argument("b")
    args = parser.parse_args(argv)
    if args.cmd == "take":
        return _take(args.out, args.project)
    return _compare(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
