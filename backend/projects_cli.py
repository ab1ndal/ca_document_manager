"""Register the existing (pre-projects) project in place, or undo that; backfill member names.

CLI (for the first two, the project id is `ACC_PROJECT_ID`, the existing project's ACC id):
  python -m backend.projects_cli register-existing --name "<name>"
      [--seed-people <file.json>] [--by <upn>] [--dry-run]
  python -m backend.projects_cli unregister-existing [--by <upn>]
  python -m backend.projects_cli backfill-member-names --project <id> --file <file.json>
      [--by <upn>] [--dry-run]
  python -m backend.projects_cli set-conditions-mode --project <id> [--by <upn>]

`register-existing` creates the project with the id every stored row already carries,
relabels today's 'global' ACC connection to it (same tokens, no new sign-in) and stores the
optional seed names (`{acc user id: name}`, a file kept outside the repo) as `people` rows of
source "seed". No data row is rewritten. `--dry-run` prints what would happen, including the
rows already stored under the id, and changes nothing. Exit codes: 0 ok, 2 refused/invalid.

`backfill-member-names` reads `{email: display name}` (a file kept outside the repo) and, for
each listed member of the project, sets the display name only when it is empty and the initials
(backend/initials.py) only when they are empty, from the stored name; then gives initials to
every other member who already has a name but none. Nothing is ever overwritten; each change is
audited `member_name_filled` by `--by`. Emails that are not members are reported and skipped.
The output lists emails and initials, never names. `--dry-run` reports the same, changing nothing.

`set-conditions-mode` is the escape hatch for a project row still on the retired `legacy` /
`shadow` mode (served as conditions and logged at ERROR meanwhile): it sets `conditions`
(audited `conditions_mode_set` by `--by`). A row already on `conditions` is left alone (no
write, no audit row, exit 0); an unknown project exits 2.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from backend.initials import unique_initials
from backend.store import LEGACY_CONNECTION_ID, check_email, check_member_name

DEFAULT_BY = "cli"


def _store_from_env():
    """(store, project id from ACC_PROJECT_ID, pool)."""
    from backend.pg_store import open_from_env

    store, pool = open_from_env()  # loads .env first, so ACC_PROJECT_ID is set from it
    return store, (os.environ.get("ACC_PROJECT_ID") or "").strip() or None, pool


def _read_seed(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("the seed file must be a JSON object of id -> name strings")
    return data


def _read_names(path: str) -> dict[str, str]:
    """`{email: display name}` -> {normalized email: trimmed name}; bad shape -> ValueError."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("the names file must be a JSON object of email -> name strings")
    return {check_email(k): check_member_name(v) for k, v in data.items()}


def backfill_member_names(store, project_id: str, names: dict[str, str], by: str,
                          dry_run: bool) -> dict:
    """Fill empty names, then empty initials (see the module doc). Unknown project -> KeyError."""
    if store.get_project(project_id) is None:
        raise KeyError(project_id)
    members = {m["email"]: m for m in store.list_members(project_id)}
    order = [e for e in names if e in members]
    order += sorted(e for e, m in members.items()
                    if e not in names and m["name"] and not m["initials"])
    taken = [m["initials"] for m in members.values() if m["initials"]]
    changed = []
    for email in order:
        if dry_run:
            m = members[email]
            name = names.get(email, "")
            name_set = bool(name) and not m["name"]
            initials = "" if m["initials"] else unique_initials(m["name"] or name, taken)
            if initials:
                taken.append(initials)
            out = {"email": email, "nameSet": name_set, "initials": initials}
        else:
            out = store.fill_member_name(project_id, email, names.get(email, ""), by)
        if out["nameSet"] or out["initials"]:
            changed.append(out)
    return {"projectId": project_id, "dryRun": dry_run, "changed": changed,
            "unchanged": len(order) - len(changed),
            "notMembers": sorted(e for e in names if e not in members)}


def set_conditions_mode(store, project_id: str, by: str) -> dict:
    """Set the project's `conditions_mode` to `conditions` unless it already is (then nothing
    is written). Unknown project -> KeyError."""
    project = store.get_project(project_id)
    if project is None:
        raise KeyError(project_id)
    before = project.get("conditions_mode") or "legacy"
    if before == "conditions":
        return {"projectId": project_id, "mode": "conditions", "changed": False}
    store.set_conditions_mode(project_id, "conditions", by)
    return {"projectId": project_id, "mode": "conditions", "before": before, "changed": True}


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
    fill = sub.add_parser("backfill-member-names",
                          help="fill empty member names and initials from a JSON file")
    fill.add_argument("--project", required=True, help="the project id")
    fill.add_argument("--file", required=True,
                      help="JSON file {email: display name} (kept outside the repo)")
    fill.add_argument("--by", default=DEFAULT_BY, help="who backfills (audit log)")
    fill.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    mode = sub.add_parser("set-conditions-mode",
                          help="set a project still on the retired legacy mode to conditions")
    mode.add_argument("--project", required=True, help="the project id")
    mode.add_argument("--by", default=DEFAULT_BY, help="who sets it (audit log)")
    args = parser.parse_args(argv)

    seed: dict[str, str] = {}
    names: dict[str, str] = {}
    if args.cmd == "register-existing":
        try:
            seed = _read_seed(args.seed_people)
        except (OSError, ValueError) as e:
            print(f"cannot read the seed file: {e}", file=sys.stderr)
            return 2
    if args.cmd == "backfill-member-names":
        try:
            names = _read_names(args.file)
        except (OSError, ValueError) as e:
            print(f"cannot read the names file: {e}", file=sys.stderr)
            return 2

    pool = None
    try:
        store, project_id, pool = _store_from_env()
        if args.cmd in ("backfill-member-names", "set-conditions-mode"):
            project_id = args.project
        if not project_id:
            print("ACC_PROJECT_ID is not set", file=sys.stderr)
            return 2
        if args.cmd == "backfill-member-names":
            out = backfill_member_names(store, project_id, names, args.by, args.dry_run)
        elif args.cmd == "set-conditions-mode":
            if store.get_project(project_id) is None:
                print(f"unknown project: {project_id!r}", file=sys.stderr)
                return 2
            out = set_conditions_mode(store, project_id, args.by)
        elif args.cmd == "unregister-existing":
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
