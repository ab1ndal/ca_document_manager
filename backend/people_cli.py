"""The NYA firm list and project people from the command line (people-directory plan, Task 6).

Run from the repo root; the local database unless `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`
with the user's OK. Every `--confirm` write first prints the database host. Without `--confirm`
nothing is written (a dry run printing what would change).

  python -m backend.people_cli firm-refresh [--csv <file>] [--confirm] [--by <upn>]
  python -m backend.people_cli graph-check
  python -m backend.people_cli firm-review-export --out backups/firm-review.json
  python -m backend.people_cli firm-review --file backups/firm-review.json [--confirm] [--by <upn>]
  python -m backend.people_cli firm-list [--status active|inactive|left]
      [--review new|kept|excluded] [--emails]
  python -m backend.people_cli firm-status --email <e> --status active|inactive|left
      [--confirm] [--by <upn>]
  python -m backend.people_cli import --project <id> --file backups/people-<id>.json
      [--create-firm-people] [--confirm] [--by <upn>]
  python -m backend.people_cli reserve-from-audit --project <id> [--confirm] [--by <upn>]

`firm-refresh` reads Microsoft Graph with the local credential (the Azure CLI sign-in; the App
Service managed identity on Azure), or the Entra admin center's "Download users" file (`--csv`),
and prints the plan: counts plus one line per added / linked / disabled / missing / unclear
person (names and emails on the operator's screen only, never ids). `--confirm` applies it under
the refresh lease. `graph-check` says only whether the credential's Graph token carries
`User.Read.All` and when it was issued (Pacific); never the token.

`firm-review-export` writes the people still "Not yet reviewed" as `{"keep": [], "leaveOut":
[{upn, name, suggestion}], "review": [{upn, name, jobTitle, department}]}` for an offline prune;
`firm-review` applies a file's `keep` / `leaveOut` (and optional `inactive` / `left`) lists, by
UPN, else email (strings or `{upn}` / `{email}` objects).

`import` adds a project's people from `{"staff": [{email, role, initials?, inactive?, name?}],
"outside": [{name, company?, email?, initials?, inactive?}], "companies": [{label, initials?,
inactive?}]}`: staff come from the NYA list (`--create-firm-people` adds the missing ones as
manual NYA people; `name` needed then); `inactive: true` staff get a directory row and reserved
initials but never access (also for people who left NYA). Idempotent: people already listed are
`exists` and never changed. `reserve-from-audit` finds members deleted before the people
directory (old audit rows naming an email, no member row now) and, with `--confirm`, re-adds
those whose initials the audit recorded as inactive staff; initials are never guessed.

Files: written only under `backups/` (git-ignored); a file read inside the repository must be
git-ignored too. Exit codes: 0 ok; 1 warnings, conflicts, unknown people, a refresh running or
initials unknown; 2 unknown project, unreadable / malformed file, refused path, a Graph error or
no credential.
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from backend import people_directory as pd
from backend.entra_directory import GraphDirectory, GraphError, default_credential, GRAPH_SCOPE
from backend.entra_people import CsvFormatError, parse_users_csv, plan_counts, plan_refresh
from backend.initials import check_initials
from backend.store import (FIRM_STATUSES, FIRM_REVIEW_STATES, PROJECT_ROLES, InitialsTaken,
                           PersonConflict, StalePerson, check_email)

DEFAULT_BY = "cli"
PACIFIC = ZoneInfo("America/Los_Angeles")
GRAPH_ROLE = "User.Read.All"
AUDIT_SCAN_LIMIT = 1_000_000
OLD_MEMBER_ACTIONS = ("member_added", "member_removed", "role_changed", "member_name_filled",
                      "member_initials_set")

GRAPH_WORDS = {
    "graph_no_credential": "No Azure sign-in for Microsoft Graph: run `az login` (or use --csv).",
    "graph_unauthorized": "Microsoft Graph refused the sign-in (401).",
    "graph_forbidden": ("Microsoft Graph refused: the sign-in lacks the User.Read.All permission."
                        " IT grants it; a recent grant can take up to a day to work. Until then,"
                        " use the users file (--csv)."),
    "graph_throttled": "Microsoft Graph is busy (throttled). Try again in a few minutes.",
    "graph_timeout": "Microsoft Graph took too long. Try again.",
    "graph_unreachable": "Microsoft Graph could not be reached (network).",
    "graph_bad_next_link": "Microsoft Graph sent a page link that does not point back at Graph.",
    "graph_too_many_pages": "Microsoft Graph sent more pages than expected.",
    "graph_failed": "Microsoft Graph answered with an error.",
    "refresh_failed": "The refresh failed; nothing was applied (see the log).",
    "lease_lost": "Another refresh took over; nothing more was applied.",
}
CSV_WORDS = {
    "too_large": "The users file is too large.",
    "bad_encoding": "The users file is not UTF-8 text.",
}
CONFLICT_WORDS = {
    "person_left_out": "left out of the NYA list (\"Not NYA staff\")",
    "person_former": "left NYA",
    "person_firm_inactive": "inactive at NYA",
    "person_inactive": "inactive on this project",
    "person_exists": "already listed",
    "person_on_projects": "assigned to projects: mark them inactive there first",
    "person_no_email": "no email on the NYA list",
    "directory_full": "the project's list is full",
    "not_in_firm_list": "not on the NYA list",
}
REVIEW_WORDS = {"new": "to review", "kept": "kept", "excluded": "left out"}
NO_ENABLED = ("accountEnabled was not returned; disabled accounts can't be flagged from this"
              " sign-in")


class Refused(Exception):
    """Exit 2 with this message."""


# ------------------------------------------------------------------ wiring (tests replace these)

def _store_from_env():
    """(store, pool, settings)."""
    from backend.pg_store import open_store
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    store, pool = open_store(settings)
    return store, pool, settings


def _directory_factory() -> GraphDirectory:
    return GraphDirectory()


def _credential():
    return default_credential()


def _git_ignored(path: Path) -> bool | None:
    """True / False from `git check-ignore`; None when git cannot tell (not installed, not a
    repository)."""
    try:
        r = subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=Path.cwd(),
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(r.returncode)


# ------------------------------------------------------------------ helpers

def _out(line: str = "") -> None:
    print(line)


def _err(line: str) -> None:
    print(line, file=sys.stderr)


def check_path(path: str, *, write: bool) -> Path:
    """A file the CLI writes must be under `backups/` and git-ignored; a file it reads inside
    the repository (the current directory) must be git-ignored. Refused -> Refused; git unable
    to tell -> a warning, allowed."""
    p = Path(path).resolve()
    root = Path.cwd().resolve()
    backups = root / "backups"
    if write and backups != p.parent and backups not in p.parents:
        raise Refused(f"refused path {path}: files are written only under backups/")
    if write or root in p.parents:
        state = _git_ignored(p)
        if state is False:
            raise Refused(f"refused path {path}: it is not git-ignored (employment data must"
                          " never reach git)")
        if state is None:
            _err(f"warning: git could not check that {path} is ignored")
    return p


def _read_json(path: str):
    p = check_path(path, write=False)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"cannot read {path}: {e}") from None


def _where(settings) -> str:
    host = getattr(settings, "pg_host", "?")
    db = getattr(settings, "pg_db", "?")
    return f"database: {host} / {db}"


def _domains(settings) -> frozenset[str]:
    return frozenset(getattr(settings, "firm_email_domains", frozenset()) or ())


def _user_name(u) -> str:
    return (u.display_name or f"{u.given_name} {u.surname}".strip()) or "(no name)"


def _row_name(r) -> str:
    return (r.display_name or f"{r.given_name} {r.surname}".strip()) or "(no name)"


def _ident(email: str) -> str:
    return (email or "").strip().lower()


def _firm_refusal(p: dict, *, inactive: bool) -> str | None:
    if p["reviewState"] == "excluded":
        return "person_left_out"
    if inactive:
        return None
    if p["firmStatus"] == "left":
        return "person_former"
    if p["firmStatus"] == "inactive":
        return "person_firm_inactive"
    return None


def _conflict_words(e: Exception) -> str:
    if isinstance(e, InitialsTaken):
        where = f" on {e.project}" if e.project else " NYA-wide"
        return f"conflict: initials held by {e.holder}{where}"
    if isinstance(e, PersonConflict):
        return f"refused: {CONFLICT_WORDS.get(e.code, e.code)}"
    if isinstance(e, StalePerson):
        return "skipped: changed meanwhile, run again"
    code = getattr(e, "code", None) or str(e)
    return f"refused: {code}"


# ------------------------------------------------------------------ firm-refresh

def print_plan(plan, users, rows) -> None:
    """Counts, then one line per person (names and emails; never ids)."""
    by_id = {r.id: r for r in rows}
    counts = plan_counts(plan)
    _out("plan: " + (", ".join(f"{k} {v}" for k, v in counts.items()
                                if k != "skipped" and v) or "no changes"))
    if counts["skipped"]:
        _out("skipped: " + ", ".join(f"{k} {v}" for k, v in counts["skipped"].items()))
    for u in plan.adds:
        _out(f"add       {_user_name(u)}  {u.upn}")
    for _rid, u in plan.links:
        _out(f"link      {_user_name(u)}  {u.upn}")
    for _rid, u in plan.relinks:
        _out(f"relink    {_user_name(u)}  {u.upn}")
    for rid in plan.disabled:
        r = by_id.get(rid)
        if r is not None:
            _out(f"disabled  {_row_name(r)}  {r.upn or r.mail}")
    for rid in plan.missing:
        r = by_id.get(rid)
        if r is not None:
            _out(f"missing   {_row_name(r)}  {r.upn or r.mail}")
    for u in plan.ambiguous:
        _out(f"unclear   {_user_name(u)}  {u.upn}  (an Admin answers Same person / New person,"
             " or the email matches several people)")
    for w in plan.warnings:
        _out(f"warning: {w}")


def _no_enabled(users) -> bool:
    users = list(users)
    return bool(users) and all(u.account_enabled is None for u in users)


def firm_refresh(store, settings, *, csv_path: str | None, confirm: bool, by: str) -> int:
    from backend.firm_refresh import FirmDirectoryRefresher

    warn = False
    if csv_path:
        p = check_path(csv_path, write=False)
        try:
            data = p.read_bytes()
        except OSError as e:
            raise Refused(f"cannot read {csv_path}: {e}") from None
        try:
            csv = parse_users_csv(data)
        except CsvFormatError as e:
            if e.code == "missing_columns":
                raise Refused("not a users download: missing column(s) "
                              + ", ".join(e.columns)) from None
            raise Refused(CSV_WORDS.get(e.code, e.code)) from None
        rows = store.firm_refresh_rows()
        plan = plan_refresh(rows, csv.users, complete=False, domains=_domains(settings),
                            source="csv", fields=csv.fields,
                            skipped=dict(_count(r for _l, r in csv.skipped)))
        print_plan(plan, csv.users, rows)
        if "no_account_enabled" in csv.warnings:
            _out(f"warning: {NO_ENABLED}")
            warn = True
        if plan.warnings or plan.ambiguous:
            warn = True
        if not confirm:
            _out("dry run: nothing written (add --confirm to apply)")
            return 1 if warn else 0
        _out(_where(settings))
        refresher = FirmDirectoryRefresher(store, _directory_factory, settings)
        result = refresher.run_csv(data, by=by, confirm=True)
        return _refresh_exit(result, warn)

    rows = store.firm_refresh_rows()
    if not confirm:
        try:
            result = _directory_factory().list_users(priority="high")
        except GraphError as e:
            raise Refused(GRAPH_WORDS.get(e.code, e.code)) from None
        plan = plan_refresh(rows, result.users, complete=result.complete,
                            domains=_domains(settings), source="graph", skipped=result.skipped)
        print_plan(plan, result.users, rows)
        if _no_enabled(result.users):
            _out(f"warning: {NO_ENABLED}")
            warn = True
        _out("dry run: nothing written (add --confirm to apply)")
        return 1 if warn or plan.warnings or plan.ambiguous else 0
    _out(_where(settings))
    seen = {"no_enabled": False}

    def on_plan(plan, users):
        print_plan(plan, users, rows)
        if _no_enabled(users):
            _out(f"warning: {NO_ENABLED}")
            seen["no_enabled"] = True

    refresher = FirmDirectoryRefresher(store, _directory_factory, settings)
    result = refresher.run(trigger="cli", by=by, on_plan=on_plan)
    return _refresh_exit(result, seen["no_enabled"])


def _count(items) -> dict:
    out: dict[str, int] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return out


def _refresh_exit(result: dict, warn: bool) -> int:
    status = result.get("status")
    if status == "skipped":
        _out("a refresh is running: nothing applied; try again in a few minutes")
        return 1
    if status == "error":
        raise Refused(GRAPH_WORDS.get(result.get("error"), result.get("error") or "error"))
    written = result.get("applied") if "applied" in result else \
        (result.get("counts") or {}).get("written")
    if result.get("error"):
        _out(f"warning: {GRAPH_WORDS.get(result['error'], result['error'])}")
        return 1
    _out("applied: " + json.dumps(written or {}, sort_keys=True))
    return 1 if warn or status == "warning" else 0


# ------------------------------------------------------------------ graph-check

def _claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


def graph_check() -> int:
    try:
        token = _credential().get_token(GRAPH_SCOPE).token
    except Exception as e:  # noqa: BLE001 - every credential failure is one answer
        _err(f"{GRAPH_WORDS['graph_no_credential']} ({type(e).__name__})")
        return 2
    claims = _claims(token)
    roles = claims.get("roles") or []
    has = GRAPH_ROLE in roles
    iat = claims.get("iat")
    issued = (datetime.fromtimestamp(int(iat), timezone.utc).astimezone(PACIFIC)
              .strftime("%Y-%m-%d %H:%M %Z") if isinstance(iat, (int, float)) else "unknown")
    _out(f"User.Read.All in the token: {'yes' if has else 'no'}")
    _out(f"token issued: {issued}")
    if not has:
        _out("A grant can take up to a day to reach a managed identity's token.")
    return 0 if has else 1


# ------------------------------------------------------------------ firm review (offline prune)

def _key_of(p: dict) -> str:
    return p.get("upn") or p.get("email") or ""


def firm_review_export(store, settings, out: str) -> int:
    path = check_path(out, write=True)
    leave, review = [], []
    for p in store.list_firm_people(domains=_domains(settings)):
        if p["reviewState"] != "new":
            continue
        if p.get("suggestion"):
            leave.append({"upn": _key_of(p), "name": p["name"],
                          "suggestion": p["suggestion"].get("code")})
        else:
            review.append({"upn": _key_of(p), "name": p["name"], "jobTitle": p["jobTitle"],
                           "department": p["department"]})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"keep": [], "leaveOut": leave, "review": review}, indent=2,
                               ensure_ascii=False), encoding="utf-8")
    _out(f"wrote {out}: {len(leave)} suggested to leave out, {len(review)} to review")
    return 0


def _entry_key(x) -> str:
    if isinstance(x, str):
        return _ident(x)
    if isinstance(x, dict):
        return _ident(x.get("upn") or x.get("email") or "")
    return ""


def _index(people: list[dict]) -> Callable[[str], dict | None]:
    by_upn = {p["upn"]: p for p in people if p.get("upn")}
    by_mail: dict[str, list[dict]] = {}
    for p in people:
        if p.get("email"):
            by_mail.setdefault(p["email"], []).append(p)

    def find(key: str) -> dict | None:
        if key in by_upn:
            return by_upn[key]
        hits = by_mail.get(key) or []
        return hits[0] if len(hits) == 1 else None
    return find


def firm_review(store, settings, file: str, *, confirm: bool, by: str) -> int:
    data = _read_json(file)
    lists = ("keep", "leaveOut", "inactive", "left")
    if not isinstance(data, dict) or any(not isinstance(data.get(k, []), list) for k in lists):
        raise Refused(f"{file}: expected an object with keep / leaveOut / inactive / left lists")
    people = store.list_firm_people(domains=_domains(settings))
    find = _index(people)
    problems = 0
    wanted: dict[str, tuple[dict, str]] = {}  # id -> (person, review state)
    statuses: dict[str, tuple[dict, str]] = {}
    for name, state in (("keep", "kept"), ("leaveOut", "excluded")):
        for x in data.get(name, []):
            key = _entry_key(x)
            p = find(key) if key else None
            if p is None:
                _out(f"unknown   {key or repr(x)}: not on the NYA list (or several share it)")
                problems += 1
                continue
            if p["id"] in wanted and wanted[p["id"]][1] != state:
                _out(f"conflict  {p['name']}  {key}: in both keep and leaveOut; skipped")
                problems += 1
                wanted.pop(p["id"])
                continue
            wanted[p["id"]] = (p, state)
    for name in ("inactive", "left"):
        for x in data.get(name, []):
            key = _entry_key(x)
            p = find(key) if key else None
            if p is None:
                _out(f"unknown   {key or repr(x)}: not on the NYA list (or several share it)")
                problems += 1
                continue
            statuses[p["id"]] = (p, name)
    changes = {pid: (p, s) for pid, (p, s) in wanted.items() if p["reviewState"] != s}
    for p, s in changes.values():
        _out(f"{'keep' if s == 'kept' else 'leave out':<9} {p['name']}  {_key_of(p)}"
             f"  (now: {REVIEW_WORDS[p['reviewState']]})")
    status_changes = {pid: (p, s) for pid, (p, s) in statuses.items() if p["firmStatus"] != s}
    for p, s in status_changes.values():
        _out(f"{s:<9} {p['name']}  {_key_of(p)}  (now: {p['firmStatus']})")
    _out(f"{len(changes)} review change(s), {len(status_changes)} status change(s),"
         f" {len(wanted) + len(statuses) - len(changes) - len(status_changes)} unchanged")
    if not confirm:
        _out("dry run: nothing written (add --confirm to apply)")
        return 1 if problems else 0
    _out(_where(settings))
    versions = {pid: p["version"] for pid, (p, _s) in changes.items()}
    pending = dict(changes)
    while pending:
        batch = [{"id": pid, "state": s, "version": versions[pid]}
                 for pid, (_p, s) in sorted(pending.items())]
        try:
            for q in store.set_firm_review(batch, by=by):
                versions[q["id"]] = q["version"]
            break
        except StalePerson as e:
            current = e.current if isinstance(e.current, list) else [e.current]
            stale = {c["id"] for c in current if c} & set(pending) or set(pending)
            for pid in sorted(stale):
                _out(f"skipped   {pending[pid][0]['name']}: changed since it was read")
                pending.pop(pid)
                problems += 1
        except PersonConflict as e:
            pid = (e.person or {}).get("id")
            if pid not in pending:
                raise
            _out(f"skipped   {pending[pid][0]['name']}: {CONFLICT_WORDS.get(e.code, e.code)}")
            pending.pop(pid)
            problems += 1
    for pid, (p, s) in sorted(status_changes.items()):
        try:
            store.set_firm_status(pid, s, expected_version=versions.get(pid, p["version"]),
                                  by=by)
        except (StalePerson, PersonConflict, ValueError) as e:
            _out(f"skipped   {p['name']}: {_conflict_words(e)}")
            problems += 1
    _out("applied")
    return 1 if problems else 0


def firm_list(store, settings, *, status: str | None, review: str | None,
              emails: bool) -> int:
    people = store.list_firm_people(domains=_domains(settings))
    shown = 0
    for p in people:
        if status and p["firmStatus"] != status or review and p["reviewState"] != review:
            continue
        shown += 1
        parts = [p["name"] or "(no name)", p["initials"] or "-", REVIEW_WORDS[p["reviewState"]],
                 p["firmStatus"], f"entra {p['entraState']}", f"projects {len(p['projects'])}"]
        if emails:
            parts.append(_key_of(p))
        _out("  ".join(parts))
    _out(f"{shown} of {len(people)} people")
    return 0


def firm_status(store, settings, email: str, status: str, *, confirm: bool, by: str) -> int:
    p = store.find_firm_person(emails=[_ident(email)])
    if p is None:
        _out(f"{email}: not on the NYA list (or several people share it)")
        return 1
    if p["firmStatus"] == status:
        _out(f"{p['name']}: already {status}; nothing to change")
        return 0
    _out(f"{p['name']}: {p['firmStatus']} -> {status}")
    if not confirm:
        _out("dry run: nothing written (add --confirm to apply)")
        return 0
    _out(_where(settings))
    try:
        store.set_firm_status(p["id"], status, expected_version=p["version"], by=by)
    except (StalePerson, ValueError) as e:
        _out(_conflict_words(e))
        return 1
    _out("applied")
    return 0


# ------------------------------------------------------------------ project import

class _Project:
    """What a dry run needs to predict the store's answers (one read)."""

    def __init__(self, store, project_id: str):
        self.people = store.list_directory(project_id)
        self.firm = {p["id"]: p for p in store.list_firm_people()}
        self.held: dict[str, str] = {}  # initials -> holder label in the project
        for p in self.people:
            for value in [p.get("initials")] + list(p.get("initialsHistory") or []):
                if value:
                    self.held.setdefault(value.upper(), p["name"] or "(no name)")
        self.firm_held: dict[str, str] = {}
        for f in self.firm.values():
            for value in [f.get("initials")] + list(f.get("initialsHistory") or []):
                if value:
                    self.firm_held.setdefault(value.upper(), f["id"])

    def staff_row(self, firm_person_id: str) -> dict | None:
        return next((p for p in self.people if p["kind"] == "staff"
                     and p.get("firmPersonId") == firm_person_id), None)

    def held_by_other(self, value: str, row_id: str | None = None) -> str | None:
        holder = self.held.get(value)
        if holder is None:
            return None
        mine = next((p for p in self.people if p["id"] == row_id), None)
        if mine is not None and value in [mine.get("initials")] + list(
                mine.get("initialsHistory") or []):
            return None
        return holder


def _bool(x) -> bool:
    return x is True


def _read_import(file: str) -> dict:
    data = _read_json(file)
    if not isinstance(data, dict) or any(
            not isinstance(data.get(k, []), list) or
            any(not isinstance(e, dict) for e in data.get(k, []))
            for k in ("staff", "outside", "companies")):
        raise Refused(f"{file}: expected an object with staff / outside / companies lists of"
                      " objects")
    return data


def import_people(store, settings, project_id: str, file: str, *, confirm: bool, by: str,
                  create_firm_people: bool) -> int:
    if store.get_project(project_id) is None:
        raise Refused(f"unknown project: {project_id!r}")
    data = _read_import(file)
    state = _Project(store, project_id)
    problems = 0
    if confirm:
        _out(_where(settings))

    def line(kind: str, label: str, verdict: str) -> None:
        _out(f"{kind:<8} {label}: {verdict}")

    for e in data.get("staff", []):
        email = _ident(e.get("email"))
        label = email or "(no email)"
        inactive = _bool(e.get("inactive"))
        role = e.get("role") or "staff"
        try:
            check_email(email)
            if role not in PROJECT_ROLES:
                raise ValueError("role must be pm or staff")
            typed = check_initials(e["initials"]) if e.get("initials") else None
        except ValueError as x:
            line("staff", label, f"refused: {x}")
            problems += 1
            continue
        found = store.find_firm_person(emails=[email])
        if found is None:
            name = str(e.get("name") or "").strip()
            if not create_firm_people:
                line("staff", label, "not on the NYA list (add it in the People tab, or run"
                     " with --create-firm-people and a name)")
                problems += 1
                continue
            if not name:
                line("staff", label, "not on the NYA list and no name in the file")
                problems += 1
                continue
            holder = state.held.get(typed) if typed else None
            if holder is not None:
                line("staff", label, f"conflict: initials {typed} held by {holder}")
                problems += 1
                continue
            verdict = "add (new on the NYA list" + (", inactive)" if inactive else ")")
            if not confirm:
                line("staff", label, verdict)
                continue
            try:
                firm_typed = typed if typed and typed not in state.firm_held else None
                found = store.add_firm_person_manual(email=email, name=name,
                                                     initials=firm_typed, by=by)
                state.firm_held.update({v: found["id"] for v in [found["initials"]] if v})
            except (InitialsTaken, PersonConflict, ValueError) as x:
                line("staff", label, _conflict_words(x))
                problems += 1
                continue
        label = f"{found['name']} {email}"
        row = state.staff_row(found["id"])
        if row is not None:
            if row["status"] in ("inactive",) and not inactive:
                line("staff", label, "reactivate? (inactive here; reactivate on the setup page)")
            elif row["status"] == "active" and inactive:
                line("staff", label, "exists (active here; the file says inactive: mark"
                     " inactive on the setup page)")
            else:
                line("staff", label, "exists")
            continue
        refusal = _firm_refusal(found, inactive=inactive)
        if refusal:
            line("staff", label, f"refused: {CONFLICT_WORDS[refusal]}"
                 + ("" if inactive else " (inactive: true lists them without access)"))
            problems += 1
            continue
        if typed == found.get("initials"):
            typed = None
        if typed:
            holder = state.held_by_other(typed)
            other = state.firm_held.get(typed)
            if holder is None and other is not None and other != found["id"]:
                holder = (state.firm.get(other) or {}).get("name") or "another NYA person"
        else:
            holder = state.held_by_other(found["initials"]) if found.get("initials") else None
        if holder is not None:
            value = typed or found["initials"]
            line("staff", label, f"conflict: initials {value} held by {holder}"
                 + ("" if typed else " (give project-only initials in the file)"))
            problems += 1
            continue
        if not confirm:
            line("staff", label, "add" + (" (inactive)" if inactive else ""))
            continue
        try:
            out = store.assign_firm_person(project_id, found["id"], role, by=by,
                                           initials=typed, inactive=inactive)
        except (InitialsTaken, PersonConflict, ValueError) as x:
            line("staff", label, _conflict_words(x))
            problems += 1
            continue
        state.people.append(out)
        if out.get("initials"):
            state.held.setdefault(out["initials"], out["name"])
        line("staff", label, f"added ({out['status']}, {out.get('initials') or 'no initials'})")

    for kind, key, entries in (("outside_person", "name", data.get("outside", [])),
                               ("company", "label", data.get("companies", []))):
        word = "outside" if kind == "outside_person" else "company"
        for e in entries:
            inactive = _bool(e.get("inactive"))
            try:
                clean = pd.check_person_input(kind, name=e.get(key), company=e.get("company"),
                                              email=e.get("email"), initials=e.get("initials"))
            except pd.PersonInputError as x:
                line(word, str(e.get(key) or "(no name)"), f"refused: {x.code}")
                problems += 1
                continue
            label = clean["name"] + (f" ({clean['company']})" if clean["company"] else "")
            dup = pd.find_duplicate(state.people, clean["name"], clean["company"])
            if dup is not None:
                if dup["status"] != "active" and not inactive:
                    line(word, label, "reactivate? (inactive here; reactivate on the setup page)")
                else:
                    line(word, label, "exists")
                continue
            typed = clean["initials"]
            holder = state.held.get(typed) if typed else None
            if holder is not None:
                line(word, label, f"conflict: initials {typed} held by {holder}")
                problems += 1
                continue
            if not confirm:
                line(word, label, "add" + (" (inactive)" if inactive else ""))
                continue
            try:
                out = store.add_directory_person(project_id, kind, name=clean["name"],
                                                 company=clean["company"],
                                                 email=clean["email"], initials=typed, by=by)
                if inactive:
                    out = store.set_directory_active(project_id, out["id"], False,
                                                     expected_version=out["version"], by=by)
            except (InitialsTaken, PersonConflict, pd.PersonInputError, StalePerson,
                    ValueError) as x:
                line(word, label, _conflict_words(x))
                problems += 1
                continue
            state.people.append(out)
            if out.get("initials"):
                state.held.setdefault(out["initials"], out["name"])
            line(word, label, f"added ({out['status']}, {out.get('initials')})")
    if not confirm:
        _out("dry run: nothing written (add --confirm to apply)")
    return 1 if problems else 0


# ------------------------------------------------------------------ reserve-from-audit

def deleted_members(store, project_id: str) -> list[dict]:
    """Members named by old audit rows (an `email` in the detail) with no member row now:
    `[{email, role, initials, source}]` (initials "" = unknown), by email."""
    current = {m["email"] for m in store.list_members(project_id) if m.get("email")}
    for p in store.list_directory(project_id):
        for k in ("email", "memberEmail"):
            if p.get(k):
                current.add(_ident(p[k]))
    found: dict[str, dict] = {}
    for a in reversed(store.list_audit(project_id, limit=AUDIT_SCAN_LIMIT)):  # oldest first
        if a["action"] not in OLD_MEMBER_ACTIONS:
            continue
        d = a.get("detail") or {}
        email = _ident(d.get("email") if isinstance(d.get("email"), str) else "")
        if not email or "@" not in email:
            continue
        m = found.setdefault(email, {"email": email, "role": "staff", "initials": "",
                                     "source": ""})
        role = d.get("to") if a["action"] == "role_changed" else d.get("role")
        if role in PROJECT_ROLES:
            m["role"] = role
        value = d.get("to") if a["action"] == "member_initials_set" else d.get("initials")
        if isinstance(value, str) and value.strip():
            m["initials"] = value.strip().upper()
            m["source"] = f"{a['action']} {a['at'][:10]}"
    return [m for e, m in sorted(found.items()) if e not in current]


def reserve_from_audit(store, settings, project_id: str, *, confirm: bool, by: str) -> int:
    if store.get_project(project_id) is None:
        raise Refused(f"unknown project: {project_id!r}")
    members = deleted_members(store, project_id)
    if not members:
        _out("no deleted members found in the audit log")
        return 0
    state = _Project(store, project_id) if confirm else None
    if confirm:
        _out(_where(settings))
    problems = 0
    for m in members:
        email = m["email"]
        if not m["initials"]:
            _out(f"{email}: initials unknown (derived at sign-in, never audited): supply them"
                 " in the import file")
            problems += 1
            continue
        head = f"{m['initials']} {email}: initials {m['initials']} (from {m['source']})"
        if not confirm:
            _out(head)
            continue
        try:
            value = check_initials(m["initials"])
        except ValueError:
            _out(f"{head}: refused: not 1-4 letters; supply them in the import file")
            problems += 1
            continue
        found = store.find_firm_person(emails=[email])
        created = False
        if found is None:
            if value in state.firm_held:
                _out(f"{head}: conflict: {value} are another NYA person's initials; supply"
                     " this person in the import file")
                problems += 1
                continue
            try:
                found = store.add_firm_person_manual(email=email, name=email, initials=value,
                                                     by=by)
            except (InitialsTaken, PersonConflict, ValueError) as x:
                _out(f"{head}: {_conflict_words(x)}")
                problems += 1
                continue
            state.firm_held[value] = found["id"]
            created = True
        typed = None if value == found.get("initials") else value
        try:
            out = store.assign_firm_person(project_id, found["id"], m["role"], by=by,
                                           initials=typed, inactive=True)
        except (InitialsTaken, PersonConflict, ValueError) as x:
            _out(f"{head}: {_conflict_words(x)}")
            problems += 1
            continue
        note = " (added to the NYA list named by their email: name them in the People tab)" \
            if created else ""
        _out(f"{head}: re-added inactive, {out.get('initials') or 'no initials'}{note}")
    if not confirm:
        _out("dry run: nothing written (add --confirm to re-add the known ones as inactive)")
    return 1 if problems else 0


# ------------------------------------------------------------------ main

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m backend.people_cli",
                                     description="The NYA firm list and project people.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def confirm_by(p):
        p.add_argument("--confirm", action="store_true", help="write (default: a dry run)")
        p.add_argument("--by", default=DEFAULT_BY, help="who acts (audit log)")

    p = sub.add_parser("firm-refresh", help="refresh the NYA list from Entra (Graph or a CSV)")
    p.add_argument("--csv", help="the Entra admin center's users download")
    confirm_by(p)
    sub.add_parser("graph-check", help="does the Graph token carry User.Read.All?")
    p = sub.add_parser("firm-review-export", help="write the people still to review")
    p.add_argument("--out", required=True, help="a file under backups/")
    p = sub.add_parser("firm-review", help="apply an offline review file")
    p.add_argument("--file", required=True)
    confirm_by(p)
    p = sub.add_parser("firm-list", help="list the NYA list")
    p.add_argument("--status", choices=FIRM_STATUSES)
    p.add_argument("--review", choices=FIRM_REVIEW_STATES)
    p.add_argument("--emails", action="store_true", help="also print emails")
    p = sub.add_parser("firm-status", help="set someone active / inactive / left at NYA")
    p.add_argument("--email", required=True)
    p.add_argument("--status", required=True, choices=FIRM_STATUSES)
    confirm_by(p)
    p = sub.add_parser("import", help="add a project's people from a file")
    p.add_argument("--project", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--create-firm-people", action="store_true",
                   help="add staff missing from the NYA list as manual NYA people")
    confirm_by(p)
    p = sub.add_parser("reserve-from-audit",
                       help="re-add members deleted before the people directory as inactive")
    p.add_argument("--project", required=True)
    confirm_by(p)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.cmd == "graph-check":
        return graph_check()
    pool = None
    try:
        store, pool, settings = _store_from_env()
        if args.cmd == "firm-refresh":
            return firm_refresh(store, settings, csv_path=args.csv, confirm=args.confirm,
                                by=args.by)
        if args.cmd == "firm-review-export":
            return firm_review_export(store, settings, args.out)
        if args.cmd == "firm-review":
            return firm_review(store, settings, args.file, confirm=args.confirm, by=args.by)
        if args.cmd == "firm-list":
            return firm_list(store, settings, status=args.status, review=args.review,
                             emails=args.emails)
        if args.cmd == "firm-status":
            return firm_status(store, settings, args.email, args.status,
                               confirm=args.confirm, by=args.by)
        if args.cmd == "import":
            return import_people(store, settings, args.project, args.file,
                                 confirm=args.confirm, by=args.by,
                                 create_firm_people=args.create_firm_people)
        return reserve_from_audit(store, settings, args.project, confirm=args.confirm,
                                  by=args.by)
    except Refused as e:
        _err(str(e))
        return 2
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
