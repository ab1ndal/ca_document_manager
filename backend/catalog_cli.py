"""Field catalog maintenance: seed it from the legacy field list, or rescan stored RFIs.

CLI (run from the repo root):
  python -m backend.catalog_cli seed-legacy --project <id> [--dry-run]
      [--out backups/catalog-seed-<id>.json]
  python -m backend.catalog_cli discover --project <id>

`seed-legacy` writes the `fieldList.json` custom field and option names as manual names
(`by` "seed:fieldList.json") and the project's learned export labels as import names, then
rescans the stored RFIs (`discovery.rescan`). Both come from `catalog_legacy.legacy_rows`, so the
seeded catalog names everything as the legacy source does. Idempotent: a second run reports all
counts 0. After a real run it writes the whole catalog (`catalog_json(..., all_=True)`) to
`--out`. `--dry-run` computes the same counts against a copy of the catalog and writes nothing
(no file either). `discover` only rescans. Both read the DB only (no ACC). Exit codes: 0 ok,
2 unknown project / refused. Deleted with `fieldList.json` (Task 17): `seed-legacy` goes.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from backend.catalog import catalog_json, load_catalog
from backend.catalog_legacy import legacy_rows
from backend.discovery import ITEM_KIND, Discovery, rescan
from backend.store import plan_discovered, plan_names

SEED_BY = "seed:fieldList.json"
IMPORT_BY = "seed:attribute_labels"


def _store_from_env():
    """(store, pool) for the configured Postgres database."""
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.secrets_box import SecretBox
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)  # also loads .env
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
    except BaseException:
        pool.close()
        raise
    return PostgresStore(pool, box=SecretBox.from_settings(settings)), pool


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
    args = parser.parse_args(argv)

    pool = None
    try:
        store, pool = _store_from_env()
        if args.cmd == "discover":
            out = discover(store, args.project)
        else:
            out = {"projectId": args.project,
                   **seed_legacy(store, args.project, dry_run=args.dry_run)}
            if not args.dry_run:
                out["out"] = args.out or f"backups/catalog-seed-{args.project}.json"
                _write_catalog(store, args.project, out["out"])
    except KeyError as e:
        print(f"unknown project: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
