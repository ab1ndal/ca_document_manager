"""Field catalog maintenance: seed it from the legacy field list, or rescan stored RFIs.

CLI (run from the repo root):
  python -m backend.catalog_cli seed-legacy --project <id> [--dry-run]
      [--out backups/catalog-seed-<id>.json]
  python -m backend.catalog_cli discover --project <id>
  python -m backend.catalog_cli names-from-history --project <id> [--dry-run] [--per 6]
  python -m backend.catalog_cli legacy-check --project <id>

`seed-legacy` writes the `fieldList.json` custom field and option names as manual names
(`by` "seed:fieldList.json") and the project's learned export labels as import names, then
rescans the stored RFIs (`discovery.rescan`). Both come from `catalog_legacy.legacy_rows`, so the
seeded catalog names everything as the legacy source does. Idempotent: a second run reports all
counts 0. After a real run it writes the whole catalog (`catalog_json(..., all_=True)`) to
`--out`. `--dry-run` computes the same counts against a copy of the catalog and writes nothing
(no file either). `discover` only rescans. Both read the DB only (no ACC). Exit codes: 0 ok,
2 unknown project / refused. Deleted with `fieldList.json` (Task 17): `seed-legacy` goes.

`names-from-history` names custom fields/options still unnamed in the catalog from RFI activity
logs (`history_names`, as the sync does): first every stored (crawled) log (DB only), then for
each one still unnamed up to `--per` example RFIs without a stored log, read live via the
project's ACC client (read-only; `--no-live` skips this). It runs under the project's sync lock
(a running sync -> exit 1, nothing done) and writes `name_sync` only if the ACC connection is
unchanged (else exit 2; `--dry-run` writes nothing); prints counts and what stays unnamed
(labels, never ids). Exit 1 also when every live read failed and no stored log was read.

`legacy-check` (temporary, read-only; deleted with `fieldList.json`) runs the gates before the
legacy field list goes: G-B1 the project's Increment field (found by name) has the same options
in the field list and the catalog (same ids, same folded names; an option only the catalog has
is a `note:` line, added in ACC); G-B2 every learned export label (`attribute_labels`) has a
catalog name for its field / option. Prints labels only, never ids. Exit 1 on any difference
or no single Increment field, 2 unknown project.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from backend import history_names
from backend.catalog import catalog_json, load_catalog
from backend.catalog_legacy import legacy_rows
from backend.discovery import ITEM_KIND, Discovery, rescan
from backend.fields import increment_options
from backend.named_fields import INCREMENT, find_field
from backend.store import fold_name, plan_discovered, plan_names

SEED_BY = "seed:fieldList.json"
IMPORT_BY = "seed:attribute_labels"


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


def _names(rows: dict, col: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """The `col` names of `legacy_rows` output as `set_catalog_names` field/option maps."""
    fields = {r["field_key"]: r[col] for r in rows["fields"] if r[col]}
    options: dict[str, dict[str, str]] = {}
    for o in rows["options"]:
        if o[col]:
            options.setdefault(o["field_key"], {})[o["option_id"]] = o[col]
    return fields, options


def _dry_run(store, project_id: str, steps, seen_at: datetime) -> dict:
    """The counts the seed would report, planned against a copy of the catalog."""
    cat = store.get_catalog(project_id, ITEM_KIND)
    fields = {r["field_key"]: dict(r) for r in cat["fields"]}
    options = {(r["field_key"], r["option_id"]): dict(r) for r in cat["options"]}
    named = {"fields": 0, "options": 0}
    for source, (f, o), by in steps:
        new_f, new_o, counts = plan_names(fields, options, source, f, o, by, seen_at)
        fields.update({r["field_key"]: r for r in new_f})
        options.update({(r["field_key"], r["option_id"]): r for r in new_o})
        named = {k: named[k] + counts[k] for k in named}
    found = Discovery()
    found.add_all(store.list_rfis(project_id))
    _, _, discovered = plan_discovered(fields, options, found.result(), seen_at, seen_at)
    return {"fieldsNamed": named["fields"], "optionsNamed": named["options"],
            "discovered": discovered}


def seed_legacy(store, project_id: str, dry_run: bool = False) -> dict:
    """Seed the catalog from the field list (manual) + learned labels (import), then rescan.
    Unknown project -> KeyError."""
    _need_project(store, project_id)
    rows = legacy_rows(store.get_attribute_labels(project_id))
    steps = [("seed", _names(rows, "name_manual"), SEED_BY),
             ("import", _names(rows, "name_import"), IMPORT_BY)]
    seen_at = datetime.now(timezone.utc)
    if dry_run:
        return {**_dry_run(store, project_id, steps, seen_at), "dryRun": True}
    fields_named = options_named = 0
    for source, (f, o), by in steps:
        counts = store.set_catalog_names(project_id, ITEM_KIND, source, f, o, by)
        fields_named += counts["fields"]
        options_named += counts["options"]
    return {"fieldsNamed": fields_named, "optionsNamed": options_named,
            "discovered": rescan(store, project_id, seen_at), "dryRun": False}


def discover(store, project_id: str) -> dict:
    """Rescan the project's stored RFIs into the catalog. Unknown project -> KeyError."""
    _need_project(store, project_id)
    return {"projectId": project_id,
            "discovered": rescan(store, project_id, datetime.now(timezone.utc))}


def legacy_check(store, project_id: str) -> tuple[bool, list[str]]:
    """(passed, report lines) for gates G-B1 and G-B2 (module docstring). Reads only.
    Unknown project -> KeyError."""
    _need_project(store, project_id)
    catalog = load_catalog(store, project_id, ITEM_KIND, source="catalog")
    lines: list[str] = []
    ok = True
    found = find_field(catalog, INCREMENT)
    if found.key is None:
        ok = False
        lines.append(f"G-B1 Increment options: fail ({found.describe()})")
    else:
        listed = increment_options(found.key)
        named = catalog.option_labels().get(found.key) or {}
        diffs = []
        for oid, label in listed.items():
            if oid not in named:
                diffs.append(f'option "{label}" only in field list')
            elif fold_name(label) != fold_name(named[oid]):
                diffs.append(f'named "{label}" in field list, "{named[oid]}" in catalog')
        notes = [f'note: option "{named[oid]}" only in catalog (added in ACC)'
                 for oid in named if oid not in listed]
        ok = not diffs
        lines.append("G-B1 Increment options: " + ("same" if ok else "different"))
        lines += diffs + notes
    learned = store.get_attribute_labels(project_id)
    uncovered = []
    attrs = learned.get("attributes") or {}
    for key, label in attrs.items():
        f = catalog.field(key)
        if f is None or not f.name:
            uncovered.append(f'field "{label}" has no catalog name')
    n_opts = 0
    for key, opts in (learned.get("options") or {}).items():
        f = catalog.field(key)
        field_label = attrs.get(key) or (f.label if f is not None else "Custom field")
        for oid, label in (opts or {}).items():
            n_opts += 1
            opt = f.option(oid) if f is not None else None
            if opt is None or not opt.name:
                uncovered.append(f'option "{field_label} / {label}" has no catalog name')
    lines.append("G-B2 learned labels: " + (
        f"covered ({len(attrs)} fields, {n_opts} options)" if not uncovered
        else f"{len(uncovered)} not covered"))
    lines += uncovered
    return ok and not uncovered, lines


def _client_for(store, project_id: str):
    from backend.conditions_cli import _client_for as build

    return build(store, project_id)


def _attr_values(values) -> list[str]:
    out = []
    for v in values if isinstance(values, list) else ():
        vid = v.get("id") if isinstance(v, dict) else v
        if isinstance(vid, str) and vid:
            out.append(vid)
    return out


def _examples(store, project_id: str, fields: set[str], options: set[tuple[str, str]],
              per: int, skip: set[str] = frozenset()) -> list[str]:
    """Ids of up to `per` stored RFIs (not in `skip`) carrying each of `fields` / `options`."""
    want: dict = {}
    picked: list[str] = []
    for rfi in store.list_rfis(project_id):
        rid = rfi.get("id")
        attrs = rfi.get("customAttributes")
        if not rid or rid in skip or not isinstance(attrs, list):
            continue
        hit = False
        for a in attrs:
            key = a.get("id") if isinstance(a, dict) else None
            if not isinstance(key, str):
                continue
            targets: list = [key] if key in fields else []
            targets += [(key, oid) for oid in _attr_values(a.get("values"))
                        if (key, oid) in options]
            for t in targets:
                if len(want.setdefault(t, [])) < per:
                    want[t].append(rid)
                    hit = True
        if hit:
            picked.append(rid)
    return picked


def _still_unnamed(catalog, fields: set[str], options: set[tuple[str, str]]) -> dict:
    """Labels ("Unnamed field 2", "Materiality / Unnamed option 1") of what stays unnamed."""
    out_f, out_o = [], []
    for f in catalog.fields:
        if f.key in fields:
            out_f.append(f.label)
        for o in f.options:
            if (f.key, o.id) in options:
                out_o.append(f"{f.label} / {o.label}")
    return {"fields": out_f, "options": out_o}


class Busy(Exception):
    """Another session holds the project's sync lock."""


def _planned(store, project_id, fields, options, found_f, found_o):
    """(counts, field keys left unnamed, option ids left unnamed) if the found names were
    applied now (a read: nothing written)."""
    f_names, o_names, clear = history_names.preview(store, project_id, found_f, found_o)
    counts = {"fieldsNamed": len(f_names),
              "optionsNamed": sum(len(v) for v in o_names.values()),
              "cleared": len(clear["fields"]) + sum(len(v) for v in clear["options"].values())}
    return (counts, fields - set(f_names),
            options - {(k, oid) for k, v in o_names.items() for oid in v})


def names_from_history(store, project_id: str, client=None, dry_run: bool = False,
                       per: int = 6, live: bool = True) -> dict:
    """Name still-unnamed custom fields/options from activity logs: first every stored
    (crawled) log, no ACC call; then, unless `live` is False, up to `per` example RFIs without
    a stored log per field/option still unnamed, read from ACC (read-only; `client` defaults
    to the project's ACC client). Runs under the project's sync lock (held elsewhere -> Busy)
    and writes only while the lock is alive and the ACC connection unchanged (else
    ValueError, nothing written). Unknown project -> KeyError."""
    _need_project(store, project_id)
    with store.try_sync_lock(project_id) as lock:
        if lock is None:
            raise Busy(project_id)
        gen = (store.get_acc_identity(project_id) or {}).get("version")
        catalog = load_catalog(store, project_id, ITEM_KIND, source="catalog")
        fields = {f.key for f in catalog.fields if f.origin == "custom" and not f.name}
        options = {(f.key, o.id) for f in catalog.fields if f.origin == "custom"
                   for o in f.options if not o.name}
        found: list[dict] = [{}, {}]

        def take(entries) -> None:
            f, o = history_names.harvest(entries)
            found[0] = history_names.merge_latest(found[0], f)
            found[1] = history_names.merge_latest(found[1], o)

        stored: set[str] = set()
        if fields or options:
            ids = [r["id"] for r in store.list_rfis(project_id) if r.get("id")]
            sigs = store.get_history_signatures(project_id, ids)
            stored = {rid for rid, (act, _) in sigs.items() if act is not None}
            for rid in sorted(stored):
                take(store.get_rfi_history(project_id, rid).get("activity") or [])
        _, left_f, left_o = _planned(store, project_id, fields, options, *found)
        rids = (_examples(store, project_id, left_f, left_o, max(1, per), skip=stored)
                if live else [])
        if rids and client is None:
            client = _client_for(store, project_id)
        failed = 0
        for rid in rids:
            try:
                entries = client.rfi_activities(rid)
            except Exception as e:  # noqa: BLE001 - one RFI; counted and reported
                print(f"activity log not read: {type(e).__name__}", file=sys.stderr)
                failed += 1
                continue
            take(entries)
        if dry_run:
            counts, left_f, left_o = _planned(store, project_id, fields, options, *found)
        else:
            if not lock.alive() or (
                    (store.get_acc_identity(project_id) or {}).get("version") != gen):
                raise ValueError("the sync lock was lost or the ACC connection changed;"
                                 " nothing written")
            counts = history_names.apply(store, project_id, *found)
            now_f, now_o = history_names.unnamed(store.get_catalog(project_id, ITEM_KIND))
            left_f, left_o = fields & now_f, options & now_o
            catalog = load_catalog(store, project_id, ITEM_KIND, source="catalog")
    return {"projectId": project_id, "unnamedFields": len(fields),
            "unnamedOptions": len(options), "storedLogsRead": len(stored),
            "rfisRead": len(rids) - failed, "readFailed": failed, **counts,
            "stillUnnamed": _still_unnamed(catalog, left_f, left_o), "dryRun": dry_run}


def _write_catalog(store, project_id: str, out: str) -> None:
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = catalog_json(load_catalog(store, project_id, ITEM_KIND, source="catalog"),
                        all_=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.catalog_cli",
        description="Seed the field catalog from the legacy field list, or rescan stored RFIs.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    seed = sub.add_parser("seed-legacy", help="seed names from fieldList.json + learned labels")
    seed.add_argument("--project", required=True, help="the project id")
    seed.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    seed.add_argument("--out", help="catalog JSON written after seeding "
                                    "(default backups/catalog-seed-<id>.json)")
    disc = sub.add_parser("discover", help="rescan stored RFIs for custom fields and options")
    disc.add_argument("--project", required=True, help="the project id")
    hist = sub.add_parser("names-from-history",
                          help="name unnamed custom fields/options from RFI activity logs")
    hist.add_argument("--project", required=True, help="the project id")
    hist.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    hist.add_argument("--per", type=int, default=6,
                      help="example RFIs read per unnamed field or option (default 6)")
    hist.add_argument("--no-live", action="store_true",
                      help="stored activity logs only; no ACC calls")
    check = sub.add_parser("legacy-check",
                           help="gates before the field list goes (read-only)")
    check.add_argument("--project", required=True, help="the project id")
    args = parser.parse_args(argv)

    pool = None
    try:
        store, pool = _store_from_env()
        if args.cmd == "legacy-check":
            passed, lines = legacy_check(store, args.project)
            for line in lines:
                print(line)
            return 0 if passed else 1
        if args.cmd == "discover":
            out = discover(store, args.project)
        elif args.cmd == "names-from-history":
            out = names_from_history(store, args.project, dry_run=args.dry_run,
                                     per=args.per, live=not args.no_live)
        else:
            out = {"projectId": args.project,
                   **seed_legacy(store, args.project, dry_run=args.dry_run)}
            if not args.dry_run:
                out["out"] = args.out or f"backups/catalog-seed-{args.project}.json"
                _write_catalog(store, args.project, out["out"])
    except KeyError as e:
        print(f"unknown project: {e}", file=sys.stderr)
        return 2
    except Busy:
        print("skipped: a sync of this project is running; try again later", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if (args.cmd == "names-from-history" and out["readFailed"] and not out["rfisRead"]
            and not out["storedLogsRead"]):
        return 1  # every activity log read failed: nothing was learned
    return 0


if __name__ == "__main__":
    sys.exit(main())
