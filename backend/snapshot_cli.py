"""Snapshot what every view returns, so a later change can prove a project is unchanged.

CLI:
  python -m backend.snapshot_cli take --project <id> --out backups/snapshot-<label>.json
                                      [--catalog-source legacy|catalog]
  python -m backend.snapshot_cli compare <a.json> <b.json>   (exit 0 identical, 1 different)
  python -m backend.snapshot_cli prove --project <id> --axis catalog
                                      (exit 0 identical, 1 different, 2 unknown axis/project)

Format 2 (`{"format": 2, <section>: ...}`) holds one entry per section:
- `views`: per view, the sorted RFI ids in each bucket, each row's flag keys and the stable
  counts. Timestamps, durations, sync/warnings and the per-user new/updated counts are left out
  so two snapshots of unchanged data are identical.
- `values`: per view, per listed RFI (all buckets), the flattened cell text of every custom
  attribute in the stored RFI's `customAttributes` ({attr id: cell text}).
- `fields`: the catalog's visible fields per category, `[key, name, type, [[option id, name],
  ...]]` (named, non-hidden options), sorted by key: field *order* is compared as a set per
  category (spec decision 13).
A file without `"format"` is format 1 (just the `views` mapping); `compare` reads either.
A later piece adds a section by adding its differ to `SECTIONS`.

`take --catalog-source` builds the views from that catalog source for this run only (never
written to the DB or the environment). `prove --axis catalog` reads the store once (through
`MemoStore`: memoized, read-only), builds the snapshot for each value of the axis (`AXES`) side
by side at one fixed time and diffs every section; its output names RFIs by number and fields
and options by name, never by id. A deliberate difference that is not compared (the detail
panel's custom-field order, which follows the catalog's name order under `catalog`, Task 8) is
printed as `note:` lines and never fails the proof. Pieces 3/4 add axes to `AXES` (and notes to
`NOTES`).
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.auth import User
from backend.views import ViewService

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


def fields_section(catalog) -> dict:
    """Visible fields per category: `[key, name, type, sorted [[option id, name], ...]]`,
    sorted by key (order is compared as a set). Options: named and not hidden (what pickers
    show; a hidden option's name still reaches cells, which the `values` section compares)."""
    out: dict[str, list] = {}
    for f in catalog.visible_fields():
        options = sorted([o.id, o.name] for o in f.options if o.name and not o.hidden)
        out.setdefault(f.category, []).append([f.key, f.name, f.type, options])
    return {cat: sorted(entries, key=lambda e: e[0]) for cat, entries in out.items()}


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
    return {"format": FORMAT, "views": views, "values": values,
            "fields": fields_section(views_service._catalog())}


def normalize(snap: dict) -> dict:
    """The snapshot in format 2; a file without "format" is format 1 (the bare views mapping)."""
    if "format" not in snap:
        return {"format": FORMAT, "views": snap}
    return snap


def _same(value: str) -> str:
    return value


@dataclass(frozen=True)
class Labels:
    """How a diff names its two sides, RFIs and custom attributes. `compare` (files only) prints
    ids; `prove` passes RFI numbers and field names, so its output carries no ids."""
    first: str = "first snapshot"
    second: str = "second snapshot"
    rfi: Callable[[str], str] = _same
    field: Callable[[str], str] = _same

    def side(self, in_first: bool) -> str:
        return self.first if in_first else self.second


ID_LABELS = Labels()


def diff_views(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Bucket, flag and count differences per view."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        lines.append(view)
        if va is None or vb is None:
            lines.append(f"  view only in {labels.side(vb is None)}")
            continue
        for bucket in BUCKETS:
            sa, sb = set(va.get(bucket, [])), set(vb.get(bucket, []))
            for sign, ids in (("-", sa - sb), ("+", sb - sa)):
                if ids:
                    named = sorted(labels.rfi(i) for i in ids)
                    lines.append(f"  {bucket}: " + ", ".join(f"{sign}{n}" for n in named))
        fa, fb = va.get("flags", {}), vb.get("flags", {})
        for rid in sorted(set(fa) | set(fb), key=lambda r: (labels.rfi(r), r)):
            if rid in fa and rid in fb and fa[rid] != fb[rid]:
                lines.append(f"  flags {labels.rfi(rid)}: {fa[rid]} -> {fb[rid]}")
        if va.get("counts") != vb.get("counts"):
            lines.append(f"  counts: {va.get('counts')} -> {vb.get('counts')}")
    return lines


def diff_values(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Custom-attribute cell text differences per view and RFI."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        if va is None or vb is None:
            lines.append(f"  {view}: view only in {labels.side(vb is None)}")
            continue
        for rid in sorted(set(va) | set(vb), key=lambda r: (labels.rfi(r), r)):
            ra, rb = va.get(rid), vb.get(rid)
            if ra == rb:
                continue
            where = f"  {view} | {labels.rfi(rid)}"
            if ra is None or rb is None:
                lines.append(f"{where}: row only in {labels.side(rb is None)}")
                continue
            for attr in sorted(set(ra) | set(rb), key=lambda k: (labels.field(k), k)):
                if ra.get(attr) != rb.get(attr):
                    lines.append(f"{where} | {labels.field(attr)}: "
                                 f"{ra.get(attr)!r} -> {rb.get(attr)!r}")
    return ["values", *lines] if lines else []


def diff_fields(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Visible-field differences per category, compared as sets (membership, name, type and
    named options). Lines name fields and options, never their ids."""
    lines: list[str] = []
    for cat in sorted(set(a) | set(b)):
        ea = {e[0]: e for e in a.get(cat) or []}
        eb = {e[0]: e for e in b.get(cat) or []}
        for key in sorted(set(ea) | set(eb), key=lambda k: ((ea.get(k) or eb[k])[1], k)):
            fa, fb = ea.get(key), eb.get(key)
            if fa == fb:
                continue
            if fa is None or fb is None:
                lines.append(f"  {cat}: field {(fa or fb)[1]!r} only in "
                             f"{labels.side(fb is None)}")
                continue
            where = f"  {cat} | {fa[1]}"
            if fa[1] != fb[1]:
                lines.append(f"{where}: name {fa[1]!r} -> {fb[1]!r}")
            if fa[2] != fb[2]:
                lines.append(f"{where}: type {fa[2]!r} -> {fb[2]!r}")
            oa = {o[0]: o[1] for o in fa[3]}
            ob = {o[0]: o[1] for o in fb[3]}
            for oid in sorted(set(oa) | set(ob), key=lambda o: (oa.get(o) or ob[o], o)):
                if oid in oa and oid in ob:
                    if oa[oid] != ob[oid]:
                        lines.append(f"{where}: option {oa[oid]!r} -> {ob[oid]!r}")
                else:
                    lines.append(f"{where}: option {(oa.get(oid) or ob[oid])!r} only in "
                                 f"{labels.side(oid in oa)}")
    return ["fields", *lines] if lines else []


# section name -> differ of that section's content (called when both files have the section)
SECTIONS: dict[str, Callable[..., list[str]]] = {
    "views": diff_views,
    "values": diff_values,
    "fields": diff_fields,
}


def diff(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Human-readable differences between two snapshots, format 1 or 2 (empty when identical)."""
    a, b = normalize(a), normalize(b)
    lines: list[str] = []
    for name, differ in SECTIONS.items():
        if name not in a and name not in b:
            continue
        if name not in a or name not in b:
            lines.append(f"{name}: only in {labels.side(name in a)}")
            continue
        lines.extend(differ(a[name], b[name], labels))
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


# ---------------------------------------------------------------- axes and prove

# axis -> the two values `prove` builds side by side (first, second); pieces 3/4 add entries
AXES: dict[str, tuple[str, str]] = {"catalog": ("legacy", "catalog")}


def build_for_axis(views_service, axis: str, value: str) -> ViewService:
    """The same project's views with one axis set to `value` (in-process only, never stored).
    Unknown axis -> KeyError; a value the axis does not have -> ValueError."""
    if value not in AXES[axis]:
        raise ValueError(f"axis {axis!r} has no value {value!r}")
    # axis "catalog": the field catalog source
    return ViewService(views_service.store, views_service.project_id, now=views_service.now,
                       catalog_source=value)


def _detail_order_notes(first: ViewService, second: ViewService, labels: Labels) -> list[str]:
    """Under `catalog` the detail panel lists custom fields in the catalog's name order, under
    `legacy` in today's field-list order (Task 8, deliberate). Membership and names are compared
    strictly by the `fields` section (the detail panel shows exactly the visible custom fields
    an RFI carries); the order of the fields both sides show is only reported, never failed."""
    cat_a, cat_b = first._catalog(), second._catalog()
    order_a, order_b = ViewService._detail_order(cat_a), ViewService._detail_order(cat_b)
    common_a = [k for k in order_a if k in order_b]
    common_b = [k for k in order_b if k in order_a]
    if common_a == common_b:
        return []
    width = max(len(labels.first), len(labels.second)) + 1

    def order_line(side: str, catalog, keys: list[str]) -> str:
        names = catalog.attribute_names()
        return f"  {(side + ':').ljust(width)} " + " | ".join(names[k] for k in keys)

    return [
        "note: detail panel custom-field order differs (deliberate: the catalog orders by name;"
        " not compared, not a failure)",
        order_line(labels.first, cat_a, common_a),
        order_line(labels.second, cat_b, common_b),
    ]


# axis -> extra, non-failing notes about the two builds
NOTES: dict[str, Callable[[ViewService, ViewService, Labels], list[str]]] = {
    "catalog": _detail_order_notes,
}


def prove_labels(store, project_id: str, builds: list[ViewService], first: str,
                 second: str) -> Labels:
    """Labels naming RFIs by number and custom attributes by the first build's name (else the
    next build's); anything without one gets a numbered neutral name, never its id."""
    neutral: dict[tuple[str, str], str] = {}

    def unnamed(kind: str, ident: str) -> str:
        if (kind, ident) not in neutral:
            n = sum(1 for k, _ in neutral if k == kind) + 1
            neutral[(kind, ident)] = f"{kind} ({n})"
        return neutral[(kind, ident)]

    def rfi(rid: str) -> str:
        stored = store.get_rfi(project_id, rid)
        data = stored.data if stored is not None else {}
        number = str(data.get("customIdentifier") or "").strip()
        return f"RFI {number}" if number else unnamed("RFI without a number", rid)

    names = [b._catalog().attribute_names() for b in builds]

    def field(key: str) -> str:
        for n in names:
            if n.get(key):
                return n[key]
        return unnamed("unnamed field", key)

    return Labels(first=first, second=second, rfi=rfi, field=field)


def _now(store) -> datetime:
    clock = getattr(store, "now", None)
    return clock() if callable(clock) else datetime.now(timezone.utc)


def prove(store, project_id: str, axis: str) -> tuple[list[str], list[str]]:
    """(differences, notes) between the project's snapshots built for each value of `axis`,
    from ONE read of `store` (wrapped in `MemoStore`: memoized, read-only) at one fixed time.
    Unknown axis -> KeyError. No ACC calls."""
    first, second = AXES[axis]
    memo = MemoStore(store)
    at = _now(store)
    base = ViewService(memo, project_id, now=lambda: at)
    a, b = build_for_axis(base, axis, first), build_for_axis(base, axis, second)
    labels = prove_labels(memo, project_id, [a, b], first, second)
    lines = diff(snapshot(a, SNAPSHOT_USER), snapshot(b, SNAPSHOT_USER), labels)
    notes = NOTES[axis](a, b, labels) if axis in NOTES else []
    return lines, notes


# ---------------------------------------------------------------- CLI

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


def _take(out_path: str, project_id: str, catalog_source: str | None = None) -> int:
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
        if catalog_source is not None:  # this run only: nothing is written
            views = build_for_axis(views, "catalog", catalog_source)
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


def _prove(project_id: str, axis: str) -> int:
    if axis not in AXES:
        print(f"unknown axis {axis!r} (known: {', '.join(sorted(AXES))})", file=sys.stderr)
        return 2
    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(project_id) is None:
            print(f"project {project_id!r} not found", file=sys.stderr)
            return 2
        lines, notes = prove(store, project_id, axis)
    finally:
        if pool is not None:
            pool.close()
    first, second = AXES[axis]
    if lines:
        print(f"different ({first} -> {second}):")
        print("\n".join(lines))
    else:
        print("identical")
    if notes:
        print("\n".join(notes))
    return 1 if lines else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.snapshot_cli",
        description="Snapshot every view of the project and compare snapshots.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    take = sub.add_parser("take", help="write a format-2 snapshot of every view")
    take.add_argument("--project", required=True, help="the project id")
    take.add_argument("--out", required=True, help="output JSON, e.g. backups/snapshot-x.json")
    take.add_argument("--catalog-source", choices=AXES["catalog"],
                      help="build the views from this field catalog source (this run only)")
    cmp_ = sub.add_parser("compare", help="diff two snapshots, format 1 or 2 (exit 1 if different)")
    cmp_.add_argument("a")
    cmp_.add_argument("b")
    prove_ = sub.add_parser("prove", help="build the views for each value of an axis from one "
                                          "read of the store and diff them (exit 1 if different)")
    prove_.add_argument("--project", required=True, help="the project id")
    prove_.add_argument("--axis", required=True, help=f"one of: {', '.join(sorted(AXES))}")
    args = parser.parse_args(argv)
    if args.cmd == "take":
        return _take(args.out, args.project, args.catalog_source)
    if args.cmd == "prove":
        return _prove(args.project, args.axis)
    return _compare(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
