"""Highlight rules: move a project row still on the retired `legacy` source to `rules`.

CLI (run from the repo root):
  python -m backend.highlights_cli set-source --project <id> rules [--by <upn>] [--force]

The legacy `flags.json` source is retired (views always serve the project's rules; a row
still on `legacy` is served its rules and logged at ERROR). `set-source` writes the row's
`highlight_source` (audited `highlight_source_set`, only when it changes); `legacy` is refused.
`set-source rules` on a project with no enabled rule (no row would be highlighted) is refused
unless `--force`. Unknown project -> exit 2. Reads and writes the DB only (no ACC); opening the
store applies any pending migrations, so run it only from the deployed code.
"""
from __future__ import annotations

import argparse
import json
import sys

from backend.highlights import KIND

SOURCE_BY = "highlights_cli"
MESSAGES = {
    "no_enabled_rules": "the project has no enabled highlight rules, so switching to rules "
                        "would remove every highlight; add or enable a rule first, or use "
                        "--force to switch anyway",
}


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


def set_source(store, pid: str, source: str, *, by: str = SOURCE_BY,
               force: bool = False) -> dict:
    """Set the project's `highlight_source` (audited when it changes). Unknown project ->
    KeyError; a source other than `rules` -> ValueError (the store refuses it); `rules` while
    the project has no enabled rule (and is not already on rules) ->
    ValueError("no_enabled_rules") unless `force`."""
    _need_project(store, pid)
    before = store.get_project(pid).get("highlight_source")
    if (source == "rules" and before != "rules" and not force
            and not any(r.get("enabled", True) for r in store.list_highlight_rules(pid, KIND))):
        raise ValueError("no_enabled_rules")
    after = store.set_highlight_source(pid, source, by=by)["highlight_source"]
    return {"projectId": pid, "from": before, "to": after}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.highlights_cli",
        description="Highlight rules: move a project still on the retired legacy source to "
                    "its rules. Run only from the deployed code: opening the store applies "
                    "pending migrations.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    src = sub.add_parser("set-source", help="move the project's highlights to its rules")
    src.add_argument("--project", required=True, help="the project id")
    src.add_argument("source", choices=("rules",))
    src.add_argument("--by", default=SOURCE_BY, help="who switched it (UPN), for the audit")
    src.add_argument("--force", action="store_true",
                     help="switch to rules even when the project has no enabled rule")
    args = parser.parse_args(argv)

    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(args.project) is None:
            print(f"unknown project: {args.project!r}", file=sys.stderr)
            return 2
        out = set_source(store, args.project, args.source, by=args.by, force=args.force)
    except ValueError as e:
        print(f"refused: {MESSAGES.get(str(e), str(e))}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
