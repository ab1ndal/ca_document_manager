"""Register the existing (pre-projects) project in place, or undo that.

CLI (the project id is `ACC_PROJECT_ID`, the existing project's ACC id):
  python -m backend.projects_cli register-existing --name "<name>"
      [--seed-people <file.json>] [--by <upn>] [--dry-run]
  python -m backend.projects_cli unregister-existing [--by <upn>]

`register-existing` creates the project with the id every stored row already carries,
relabels today's 'global' ACC connection to it (same tokens, no new sign-in) and stores the
optional seed names (`{acc user id: name}`, a file kept outside the repo) as `people` rows of
source "seed". No data row is rewritten. `--dry-run` prints what would happen, including the
rows already stored under the id, and changes nothing. Exit codes: 0 ok, 2 refused/invalid.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from backend.store import LEGACY_CONNECTION_ID

DEFAULT_BY = "cli"


def _store_from_env():
    """(store, project id from ACC_PROJECT_ID, pool)."""
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)  # also loads .env
    project_id = (os.environ.get("ACC_PROJECT_ID") or "").strip() or None
    pool = db.make_pool(settings, max_size=2)
    pool.open()
    try:
        db.migrate(pool)
    except BaseException:
        pool.close()
        raise
    return PostgresStore(pool), project_id, pool


def _read_seed(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("the seed file must be a JSON object of id -> name strings")
    return data


def plan(store, project_id: str, name: str, seed: dict[str, str]) -> dict:
    """What `register-existing` would do (read only)."""
    ident = store.get_acc_identity(LEGACY_CONNECTION_ID)
    present = bool(ident) or store.get_credentials(LEGACY_CONNECTION_ID) is not None
    registered = store.get_project(project_id) is not None
    counts = store.project_row_counts(project_id)
    return {
        "dryRun": True,
        "projectId": project_id,
        "name": name,
        "alreadyRegistered": registered,
        "wouldRegister": not registered and (present or any(counts.values())),
        "globalConnection": {"present": present,
                             "accountName": (ident or {}).get("name"),
                             "connected": bool((ident or {}).get("connected"))},
        "seedPeople": len(seed),
        "rowsUnderProject": counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.projects_cli",
        description="Register the existing project (ACC_PROJECT_ID) in place, or undo it.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    reg = sub.add_parser("register-existing", help="register the existing project in place")
    reg.add_argument("--name", required=True, help="the project's display name")
    reg.add_argument("--seed-people", help="JSON file {acc user id: name} (kept outside the repo)")
    reg.add_argument("--by", default=DEFAULT_BY, help="who registers it (audit log)")
    reg.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    unreg = sub.add_parser("unregister-existing", help="undo register-existing")
    unreg.add_argument("--by", default=DEFAULT_BY, help="who unregisters it (audit log)")
    args = parser.parse_args(argv)

    seed: dict[str, str] = {}
    if args.cmd == "register-existing":
        try:
            seed = _read_seed(args.seed_people)
        except (OSError, ValueError) as e:
            print(f"cannot read the seed file: {e}", file=sys.stderr)
            return 2

    pool = None
    try:
        store, project_id, pool = _store_from_env()
        if not project_id:
            print("ACC_PROJECT_ID is not set", file=sys.stderr)
            return 2
        if args.cmd == "unregister-existing":
            store.unregister_existing(project_id, args.by)
            out = {"projectId": project_id, "unregistered": True}
        elif args.dry_run:
            out = plan(store, project_id, args.name, seed)
        else:
            out = {"projectId": project_id,
                   **store.register_existing(project_id, args.name, args.by, seed)}
    except (ValueError, KeyError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
