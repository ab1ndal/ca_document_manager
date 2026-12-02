"""Highlight rules, legacy migration: write `flags.json` as a project's rules, switch the source.

CLI (run from the repo root):
  python -m backend.highlights_cli import-legacy --project <id> [--dry-run] [--replace]
  python -m backend.highlights_cli set-source --project <id> legacy|rules [--by <upn>]

`import-legacy` converts `userInput/flags.json` through the project's field catalog
(`highlights_legacy.convert_legacy`, catalog source `catalog`) and writes the rules in one
`replace_highlight_rules` (audited `highlight_rules_migrated`, by `import:flags.json`): legacy
keys as ids, file order, color as in the file. It prints the condition JSON of each rule. Any
attribute or label the catalog can't name -> exit 2 listing every one, nothing written (fix the
catalog data, then rerun). It refuses when the project already has rules unless `--replace`, and
it NEVER changes `highlight_source`. `--dry-run` writes nothing. `set-source` is the separate,
audited switch (`highlight_source_set`, only when it changes); `legacy` is the instant rollback.
Unknown project -> exit 2. Reads and writes the DB only (no ACC). `import-legacy` is deleted
with the legacy flags path (plan Task 12).
"""
from __future__ import annotations

import argparse
import json
import sys

from backend import flags
from backend.catalog import load_catalog
from backend.conditions import project as cp
from backend.highlights import KIND, SOURCES, compile_rules
from backend.highlights_legacy import convert_legacy

IMPORT_BY = "import:flags.json"
SOURCE_BY = "highlights_cli"


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


def _summary(rule: dict) -> dict:
    return {"id": rule["id"], "name": rule["name"], "color": rule["color"],
            "leaves": len(rule["condition"]["root"]["all"]), "condition": rule["condition"]}


def import_legacy(store, pid: str, *, dry_run: bool = False, replace: bool = False,
                  by: str = IMPORT_BY) -> dict:
    """Write `flags.json` as the project's highlight rules (never the source). Unknown project
    -> KeyError; rules present and not `replace` -> ValueError("rules_exist"); a converted rule
    that doesn't compile -> ValueError("rule_not_compiled: <name>: <message>"). Anything the
    catalog can't name -> `missing` (names only) and nothing written."""
    _need_project(store, pid)
    if store.list_highlight_rules(pid, KIND) and not replace:
        raise ValueError("rules_exist")
    catalog = load_catalog(store, pid, source="catalog")
    result = convert_legacy(flags.load_rules(), catalog)
    if result.missing:
        return {"rules": [], "missing": list(result.missing), "written": False}
    ctx = cp.context(store, pid, catalog=catalog)
    for rule in compile_rules(result.rules, ctx):
        if not rule.active:
            raise ValueError(f"rule_not_compiled: {rule.label}: {rule.error}")
    if not dry_run:
        store.replace_highlight_rules(pid, KIND, result.rules, by=by)
    return {"rules": [_summary(r) for r in result.rules], "missing": [],
            "written": not dry_run}


def set_source(store, pid: str, source: str, *, by: str = SOURCE_BY) -> dict:
    """Set the project's `highlight_source` (audited when it changes). Unknown project ->
    KeyError; unknown source -> ValueError."""
    _need_project(store, pid)
    before = store.get_project(pid).get("highlight_source")
    after = store.set_highlight_source(pid, source, by=by)["highlight_source"]
    return {"projectId": pid, "from": before, "to": after}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.highlights_cli",
        description="Highlight rules: import the legacy flags.json rules, switch the source.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser(
        "import-legacy", help="write flags.json as the project's rules (never the source)",
        description="Convert flags.json through the project's field catalog and write the "
                    "rules; never changes the highlight source. Exit 2: unknown project, a "
                    "name the catalog can't resolve (nothing written), or rules already "
                    "exist without --replace.")
    imp.add_argument("--project", required=True, help="the project id")
    imp.add_argument("--dry-run", action="store_true", help="print the rules; write nothing")
    imp.add_argument("--replace", action="store_true",
                     help="replace the project's existing highlight rules")
    src = sub.add_parser("set-source", help="switch where the project's highlights come from")
    src.add_argument("--project", required=True, help="the project id")
    src.add_argument("source", choices=SOURCES)
    src.add_argument("--by", default=SOURCE_BY, help="who switched it (UPN), for the audit")
    args = parser.parse_args(argv)

    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        if args.cmd == "import-legacy":
            out = {"projectId": args.project,
                   **import_legacy(store, args.project, dry_run=args.dry_run,
                                   replace=args.replace)}
            if out["missing"]:
                print("refused: the field catalog has no name for:", file=sys.stderr)
                for name in out["missing"]:
                    print(f"  {name}", file=sys.stderr)
                print("nothing written; name these (import an ACC export or Setup -> "
                      "Fields), then rerun", file=sys.stderr)
                return 2
        else:
            out = set_source(store, args.project, args.source, by=args.by)
    except ValueError as e:
        msg = {"rules_exist": "the project already has highlight rules; use --replace to "
                              "replace them"}.get(str(e), str(e))
        msg = msg.replace("rule_not_compiled: ", "a converted rule can't be checked "
                                                 "(nothing written): ", 1)
        print(f"refused: {msg}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
