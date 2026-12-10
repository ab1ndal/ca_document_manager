"""Field catalog maintenance: rescan stored RFIs, name fields from activity logs.

CLI (run from the repo root):
  python -m backend.catalog_cli discover --project <id>
  python -m backend.catalog_cli names-from-history --project <id> [--dry-run] [--per 6]
  python -m backend.catalog_cli party-names --project <id> [--dry-run]

`discover` rescans the stored RFIs into the catalog (`discovery.rescan`; DB only, no ACC).
Exit codes: 0 ok, 2 unknown project / refused.

`names-from-history` names custom fields/options still unnamed in the catalog from RFI activity
logs (`history_names`, as the sync does): first every stored (crawled) log (DB only), then for
each one still unnamed up to `--per` example RFIs without a stored log, read live via the
project's ACC client (read-only; `--no-live` skips this). It runs under the project's sync lock
(a running sync -> exit 1, nothing done) and writes `name_sync` only if the ACC connection is
unchanged (else exit 2; `--dry-run` writes nothing); prints counts and what stays unnamed
(labels, never ids). Exit 1 also when every live read failed and no stored log was read.

`party-names` names companies and roles (the "What counts as NYA" picker, submittal parties)
from every stored RFI activity log (`history_names.party_names`; DB only, no ACC): written to
`submittal_lookups` as source "history", never over a payload / admin / export name. Prints
counts (no names, no ids). `--dry-run` writes nothing. Exit 0 ok, 2 unknown project.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from backend import history_names, item_kinds
from backend.catalog import load_catalog
from backend.discovery import ITEM_KIND, rescan


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _need_project(store, project_id: str) -> None:
    if store.get_project(project_id) is None:
        raise KeyError(project_id)


def discover(store, project_id: str) -> dict:
    """Rescan the project's stored RFIs into the catalog. Unknown project -> KeyError."""
    _need_project(store, project_id)
    return {"projectId": project_id,
            "discovered": rescan(store, project_id, datetime.now(timezone.utc))}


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
    ValueError, nothing written). Unknown project -> KeyError; RFIs turned off for the project
    -> ValueError (nothing read: the logs are RFI logs)."""
    _need_project(store, project_id)
    if item_kinds.RFI not in item_kinds.enabled_kinds(store.get_project(project_id)):
        raise ValueError("RFIs are turned off for this project: nothing read (turn RFIs on"
                         " in Project setup -> Document types)")
    with store.try_sync_lock(project_id) as lock:
        if lock is None:
            raise Busy(project_id)
        gen = (store.get_acc_identity(project_id) or {}).get("version")
        catalog = load_catalog(store, project_id, ITEM_KIND)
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
            catalog = load_catalog(store, project_id, ITEM_KIND)
    return {"projectId": project_id, "unnamedFields": len(fields),
            "unnamedOptions": len(options), "storedLogsRead": len(stored),
            "rfisRead": len(rids) - failed, "readFailed": failed, **counts,
            "stillUnnamed": _still_unnamed(catalog, left_f, left_o), "dryRun": dry_run}


def party_names(store, project_id: str, dry_run: bool = False) -> dict:
    """Company / role names from every stored RFI activity log (DB only). Unknown project ->
    KeyError. Returns counts: logs read, names found and (would be) written per kind."""
    from backend.store import plan_party_names

    _need_project(store, project_id)
    logs = store.received_backlog(project_id, "", 2 ** 31 - 1)  # "" matches no stored hash
    found: history_names.PartyNames = {k: {} for k in history_names.PARTY_KINDS}
    for rid in sorted(logs):
        found = history_names.merge_party_names(found, history_names.party_names(logs[rid]))
    lookups = store.get_submittal_lookups(project_id)
    written = {}
    for kind in history_names.PARTY_KINDS:
        if dry_run:
            _, written[kind] = plan_party_names(lookups.get(f"{kind}_names") or {},
                                                found[kind], history_names.PARTY_SOURCE)
        else:
            written[kind] = (store.set_party_names(project_id, kind, found[kind],
                                                   history_names.PARTY_SOURCE)
                             if found[kind] else 0)
    return {"projectId": project_id, "logsRead": len(logs),
            "companiesFound": len(found["company"]), "rolesFound": len(found["role"]),
            "companiesWritten": written["company"], "rolesWritten": written["role"],
            "dryRun": dry_run}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.catalog_cli",
        description="Rescan stored RFIs into the field catalog, or name fields from activity"
                    " logs.")
    sub = parser.add_subparsers(dest="cmd", required=True)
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
    party = sub.add_parser("party-names",
                           help="name companies and roles from stored RFI activity logs")
    party.add_argument("--project", required=True, help="the project id")
    party.add_argument("--dry-run", action="store_true", help="report only; change nothing")
    args = parser.parse_args(argv)

    pool = None
    try:
        store, pool = _store_from_env()
        if args.cmd == "discover":
            out = discover(store, args.project)
        elif args.cmd == "party-names":
            out = party_names(store, args.project, dry_run=args.dry_run)
        else:
            out = names_from_history(store, args.project, dry_run=args.dry_run,
                                     per=args.per, live=not args.no_live)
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
