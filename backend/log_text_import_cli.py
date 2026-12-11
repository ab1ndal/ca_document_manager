"""One-time import of a text column of NYA's Excel RFI log into a project NYA Text column
(runbook `docs/runbooks/autofill-columns.md`; first use: "Detail Ref" -> "Reference detail").

  python -m backend.log_text_import_cli --project <id> --xlsx <file> [--sheet RFIs]
      [--header "Detail Ref"] [--column "Reference detail"] [--confirm --by <upn>]

A separate CLI, not an `engr_backfill_cli` mode: the Engr backfill's people matching, aliases
and team merging do not apply to free text, and a text mode would branch most of its
functions. It reuses that CLI's workbook reading (`read_log` with another value header), RFI
number matching (`log_reconcile.number_key`, live RFIs only) and review-round mapping
(`round_infos` / `_plan_round_rows`: with `RFI_ROUNDS` on, the log rows of an RFI listed as
several rounds map to the round rows by "RFI Rec'd").

Only EMPTY cells are filled; a blank log cell is skipped. Several log rows of an RFI listed as
one row: their distinct texts joined "; " (sheet order). A stored value that differs (compared
with whitespace and case folded) is a conflict: listed, never written. Texts over the Text
limit are listed (`tooLong`), not written. Dry run by default; `--confirm --by <upn>` writes
through `Store.set_internal_values_bulk` (one transaction per BULK_BATCH cells, empty cells
only, cells under a live lock skipped) and adds one `log_text_import` audit (counts, numbers
only). Exit 0 ok; 1 anything listed (conflicts, too long, round mismatches, a number matching
several RFIs, locked / failed writes); 2 bad file / sheet / header, unknown project or column,
`--confirm` without `--by`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend import engr_backfill_cli as eb
from backend.detail_refs import fold
from backend.log_reconcile import number_key

AUDIT_ACTION = "log_text_import"
DEFAULT_HEADER = "Detail Ref"
DEFAULT_COLUMN = "Reference detail"
BULK_BATCH = eb.BULK_BATCH
ROUND_FAILING = ("moreLogRowsThanRounds", "recdFarFromRound")


def _joined(texts: list[str]) -> str:
    out: list[str] = []
    for t in texts:
        if t and fold(t) not in {fold(o) for o in out}:
            out.append(t)
    return "; ".join(out)


def plan(rows: list[eb.LogRow], marks: list[dict], stored: dict[str, object],
         rounds: dict[str, dict] | None = None, max_len: int = 500) -> dict:
    """-> {"writes": {item id: text}, "numbers": {item id: label}, "report": counts + lists
    (labels only)}. `rounds` as `engr_backfill_cli.plan` (None = rounds off)."""
    by_key: dict[str, list[dict]] = {}
    for m in marks:
        by_key.setdefault(number_key(m["number"]), []).append(m)
    grouped: dict[str, list[eb.LogRow]] = {}
    for r in rows:
        grouped.setdefault(r.key, []).append(r)
    not_found, not_listed, several = [], [], []
    round_lists: dict[str, list] = {k: [] for k in eb.ROUND_LISTS}
    entries: list[tuple[str, str, list[eb.LogRow]]] = []
    for key, group in grouped.items():
        group = [r for r in group if r.engr]
        if not group:
            continue
        shown = group[0].number
        live = [m for m in by_key.get(key, []) if not m["deleted"] and not m.get("ignored")]
        if not live:
            (not_listed if by_key.get(key) else not_found).append(shown)
            continue
        if len(live) > 1:
            several.append(shown)
            continue
        rfi = live[0]
        info = (rounds or {}).get(rfi["id"])
        if info is not None:
            entries.extend(eb._plan_round_rows(rfi["id"], rfi["number"] or shown, group, info,
                                               stored, False, round_lists))
        else:
            entries.append((rfi["id"], rfi["number"] or shown, group))
    writes: dict[str, str] = {}
    numbers: dict[str, str] = {}
    conflicts, too_long = [], []
    already = 0
    for item, label, group in entries:
        text = _joined([r.engr for r in group])
        have = stored.get(item)
        if have is not None:
            if fold(str(have)) == fold(text):
                already += 1
            else:
                conflicts.append({"rfi": label, "stored": have, "log": text})
            continue
        if len(text) > max_len:
            too_long.append(label)
            continue
        writes[item] = text
        numbers[item] = label
    report = {
        "rowsRead": len(rows), "rfiNumbers": len(grouped),
        "counts": {"toWrite": len(writes), "alreadySame": already,
                   "conflictsStored": len(conflicts), "tooLong": len(too_long),
                   "notFound": len(not_found), "voidDraftPrivateOrDeleted": len(not_listed),
                   "numberMatchesSeveralRfis": len(several)},
        "conflictsStored": conflicts, "tooLong": too_long, "notFound": not_found,
        "voidDraftPrivateOrDeleted": not_listed, "numberMatchesSeveralRfis": several,
    }
    if rounds is not None:
        report["reviewRounds"] = True
        for k in eb.ROUND_LISTS:
            if k != "lateValues":
                report["counts"][k] = len(round_lists[k])
                report[k] = round_lists[k]
    return {"writes": writes, "numbers": numbers, "report": report}


def listed(report: dict) -> bool:
    c = report["counts"]
    return any(c.get(k) for k in ("conflictsStored", "tooLong", "numberMatchesSeveralRfis",
                                  *ROUND_FAILING)) \
        or any(report.get(k) for k in ("locked", "failed", "conflictsAtWrite", "auditFailed"))


def find_column(store, project_id: str, wanted: str) -> dict:
    from backend import internal_columns as ic

    cols = [c for c in store.list_internal_columns(project_id, kind="rfi")
            if c.get("archivedAt") is None and c.get("type") == "text"
            and c.get("scope") == "project" and ic.kind_of(c) == "rfi"]
    hit = [c for c in cols if c["id"] == wanted] \
        or [c for c in cols if eb.fold_name(c["name"]) == eb.fold_name(wanted)]
    if len(hit) != 1:
        names = ", ".join(repr(c["name"]) for c in cols) or "none"
        raise eb.Refused(f"{'no' if not hit else 'several'} project Text column(s) {wanted!r}"
                         f" (Text columns: {names})")
    return hit[0]


def write(store, project_id: str, column: dict, the_plan: dict, *, by: str,
          file_name: str, sheet: str) -> dict:
    """The planned cells, BULK_BATCH per bulk call. A batch refused or failing as a whole is
    listed under `failed` and the next is tried."""
    out = {"written": 0, "locked": [], "conflictsAtWrite": [], "failed": []}
    items = list(the_plan["writes"].items())
    numbers = the_plan["numbers"]
    for start in range(0, len(items), BULK_BATCH):
        batch = items[start:start + BULK_BATCH]
        try:
            got = store.set_internal_values_bulk(
                project_id, column_id=column["id"], items=batch, by=by, by_name=None,
                audit_run={"source": AUDIT_ACTION, "file": file_name, "sheet": sheet,
                           "batch": start // BULK_BATCH + 1})
        except Exception as e:  # noqa: BLE001 - earlier batches are committed; list, go on
            out["failed"].extend({"rfi": numbers[i], "error": eb._reason(e)} for i, _ in batch)
            continue
        out["written"] += len(got["written"])
        out["locked"].extend(numbers[i] for i in got["locked"])
        out["conflictsAtWrite"].extend(numbers[i] for i in got["skipped_not_empty"])
    return out


def run(store, settings, *, project: str, xlsx: str, sheet: str, header: str,
        column_name: str, confirm: bool, by: str | None) -> int:
    from backend import internal_columns as ic
    from backend import rfi_rounds

    path = Path(xlsx)
    if not path.is_file():
        raise eb.Refused(f"no file {xlsx!r}")
    try:
        rows = eb.read_log(path, sheet, value_headers=(eb._fold_header(header),))
    except ValueError as e:
        raise eb.Refused(str(e)) from None
    if store.get_project(project) is None:
        raise eb.Refused(f"project {project!r} not found")
    column = find_column(store, project, column_name)
    stored = {c["rfiId"]: c["value"] for c in store.internal_column_values(project, column["id"])}
    marks = store.rfi_marks(project)
    rounds = None
    if rfi_rounds.enabled():
        keys = {r.key for r in rows}
        rounds = eb.round_infos(store, project, (
            m["id"] for m in marks if not m["deleted"] and not m.get("ignored")
            and number_key(m["number"]) in keys))
    the_plan = plan(rows, marks, stored, rounds, ic.MAX_TEXT)
    report = {"column": column["name"], "header": header, "sheet": sheet, **the_plan["report"]}
    if not confirm:
        report["dryRun"] = True
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        return 1 if listed(report) else 0
    print(f"database: {getattr(settings, 'pg_host', '?')} / {getattr(settings, 'pg_db', '?')}")
    result = write(store, project, column, the_plan, by=by, file_name=path.name, sheet=sheet)
    c = the_plan["report"]["counts"]
    detail = {"column": column["id"], "columnName": column["name"], "file": path.name,
              "sheet": sheet, "header": header, "rowsRead": the_plan["report"]["rowsRead"],
              **c, "written": result["written"], "locked": result["locked"][:200],
              "conflictsAtWrite": result["conflictsAtWrite"][:200],
              "failed": len(result["failed"]),
              "conflictRfis": [x["rfi"] for x in the_plan["report"]["conflictsStored"]][:200]}
    try:
        store.add_audit(project, by, "log_text_import", detail)
    except Exception as e:  # noqa: BLE001 - the cells are written; report the audit failure
        report["auditFailed"] = eb._reason(e)
    report.update(dryRun=False, **result)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 1 if listed(report) else 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m backend.log_text_import_cli",
                                description="Fill an NYA Text column from a column of the "
                                            "Excel RFI log (empty cells only).")
    p.add_argument("--project", required=True)
    p.add_argument("--xlsx", required=True, help="NYA's Excel RFI log")
    p.add_argument("--sheet", default="RFIs")
    p.add_argument("--header", default=DEFAULT_HEADER, help="the log column to read")
    p.add_argument("--column", default=DEFAULT_COLUMN,
                   help="the project Text column (name or id)")
    p.add_argument("--confirm", action="store_true", help="write (default: a dry run)")
    p.add_argument("--by", help="who acts (audit log; required with --confirm)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    by = (args.by or "").strip() or None
    if args.confirm and not by:
        eb._err("--confirm needs --by <upn>")
        return 2
    pool = None
    try:
        store, pool, settings = eb._store_from_env()
        return run(store, settings, project=args.project, xlsx=args.xlsx, sheet=args.sheet,
                   header=args.header, column_name=args.column, confirm=args.confirm, by=by)
    except eb.Refused as e:
        eb._err(str(e))
        return 2
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
