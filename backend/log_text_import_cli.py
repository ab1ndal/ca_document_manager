"""One-time import of columns of NYA's Excel RFI log into project NYA columns (runbook
`docs/runbooks/autofill-columns.md`, mapping `docs/superpowers/specs/
2026-12-11-inc3-log-backfill-mapping.md`), plus the SSK# check report.

  python -m backend.log_text_import_cli --project <id> --xlsx <file> [--sheet RFIs]
      [--mapping <file.json> [--create-column] | --header "Detail Ref" --column "Reference detail"]
      [--confirm --by <upn>]
  python -m backend.log_text_import_cli --project <id> --xlsx <file> --ssk-check
      [--ssk-header "SSK#"] [--ssk-column "SSK#"]

A separate CLI, not an `engr_backfill_cli` mode: the Engr backfill's people matching, aliases
and team merging do not apply here. It reuses that CLI's workbook helpers, RFI number matching
(`log_reconcile.number_key`, live RFIs only) and review-round mapping (`round_infos` /
`_plan_round_rows`: with `RFI_ROUNDS` on, the log rows of an RFI listed as several rounds map
to the round rows by "RFI Rec'd").

A mapping file (JSON, no data values) names every log column to import, so a whole backfill is
one dry run and one confirm: `{"sheet": "RFIs", "columns": [{"header": <log header, or the
start of it>, "column": <app column name>, "clean": <log_import_clean rule id>, "view":
<view name, view-scope columns only>, "skip": [<RFI numbers>], "create": true}]}`. Without
one, `--header` / `--column` import one Text column (rule `detail_ref`).

Per column: each log cell cleaned by its rule (`log_import_clean`; a cell it can't read is
listed under `unparseable`, never written); numbers in `skip` listed under `skipped`. Several
log rows of one cell: Text rules join their distinct values "; ", Notes "\\n"; other types must
agree (else `logRowsDisagree`). Only EMPTY cells are filled: a stored value is `alreadySame`
(Text / Notes compared with whitespace and case folded) or `alreadyDifferent` (listed, never
written). `create: true` columns missing from the project: `--create-column` creates them
(project scope, RFIs; audited `internal_column_created` by the store) at `--confirm`, a dry run
says "would create"; without the flag a missing column is refused. Dry run by default;
`--confirm --by <upn>` writes through `Store.set_internal_values_bulk` (one transaction per
BULK_BATCH cells, empty cells only, cells under a live lock skipped; the operator's identity,
so auto-fill treats the cells as person-written) and adds one `log_text_import` audit (counts
per column, numbers only). Lists name RFI numbers, never ids.

`--ssk-check` (read only): per RFI number of the log, the SSK# Files column's file names (all
its review round rows, extension dropped) against the log's SSK# text (";" / "," / line
separated, extension dropped; case and whitespace folded): `match`, `differ` (with what is only
in the log / only in ACC), `onlyInLog` (no files), `onlyInAcc` (log blank), and log numbers
with SSK# text that are `notFound`, `voidDraftPrivateOrDeleted` or `numberMatchesSeveralRfis`.

Exit 0 ok; 1 anything listed (import: already different, unparseable, invalid, disagreeing log
rows, round mismatches, a number matching several RFIs, locked / failed writes; ssk-check: any
RFI not a match); 2 bad file / sheet / header / mapping, unknown project or column, `--confirm`
without `--by`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from backend import engr_backfill_cli as eb
from backend import log_import_clean as lc
from backend.detail_refs import fold
from backend.log_reconcile import NUMBER_HEADERS, _number_text, number_key

AUDIT_ACTION = "log_text_import"
DEFAULT_HEADER = "Detail Ref"
DEFAULT_COLUMN = "Reference detail"
DEFAULT_SSK = "SSK#"
BULK_BATCH = eb.BULK_BATCH
ROUND_FAILING = ("moreLogRowsThanRounds", "recdFarFromRound")
FAILING = ("alreadyDifferent", "unparseable", "invalid", "logRowsDisagree",
           "numberMatchesSeveralRfis", *ROUND_FAILING)
_SPEC_KEYS = {"header", "column", "clean", "view", "skip", "create"}
_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")


@dataclass(frozen=True)
class Spec:
    header: str          # the log header (or the start of it)
    column: str          # the app column's name (or id)
    clean: str           # a `log_import_clean.CLEANERS` id
    view: str | None = None   # view-scope columns: the view's name
    skip: tuple[str, ...] = ()  # RFI numbers never imported (listed)
    create: bool = False  # created by `--create-column` when missing (project scope)


def load_mapping(path: Path) -> tuple[str | None, list[Spec]]:
    """(sheet or None, specs) of a mapping file; Refused when it is not one."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise eb.Refused(f"cannot read the mapping {str(path)!r}: {e}") from None
    cols = doc.get("columns") if isinstance(doc, dict) else None
    if not isinstance(cols, list) or not cols:
        raise eb.Refused("the mapping needs a non-empty \"columns\" list")
    specs = []
    for i, c in enumerate(cols, 1):
        if not isinstance(c, dict) or set(c) - _SPEC_KEYS or not all(
                isinstance(c.get(k), str) and c[k].strip() for k in ("header", "column", "clean")):
            raise eb.Refused(f"mapping column {i}: needs header, column, clean (strings); "
                             f"allowed keys {sorted(_SPEC_KEYS)}")
        if c["clean"] not in lc.CLEANERS:
            raise eb.Refused(f"mapping column {i}: unknown clean {c['clean']!r} "
                             f"(known: {', '.join(lc.CLEANERS)})")
        if c.get("create") and (c.get("view") or c["clean"] == "choice"):
            raise eb.Refused(f"mapping column {i}: only project columns without options can "
                             "be created")
        specs.append(Spec(c["header"].strip(), c["column"].strip(), c["clean"],
                          (c.get("view") or "").strip() or None,
                          tuple(str(s) for s in c.get("skip") or ()), bool(c.get("create"))))
    sheet = doc.get("sheet")
    return (sheet if isinstance(sheet, str) and sheet.strip() else None), specs


# ------------------------------------------------------------------ the workbook

def _header_index(folded: list[str], header: str) -> int | None:
    want = eb._fold_header(header)
    exact = [j for j, f in enumerate(folded) if f == want]
    if exact:
        return exact[0]
    starts = [j for j, f in enumerate(folded) if want and f.startswith(want)]
    return starts[0] if len(starts) == 1 else None


def read_columns(path: Path, sheet: str, headers: list[str]
                 ) -> tuple[list[eb.LogRow], dict[str, list[str]]]:
    """(rows with an RFI number, sheet order; {header: the cell text of each row}). The header
    row: the first of the first HEADER_SCAN_ROWS rows with an RFI number header and every
    `headers` (folded; equal, else the only header starting with it). ValueError otherwise."""
    import openpyxl

    try:
        wb = openpyxl.load_workbook(Path(path), read_only=True, data_only=True)
    except Exception as e:  # not a workbook
        raise ValueError(f"cannot open {str(path)!r} as a workbook: {e}") from None
    try:
        if sheet not in wb.sheetnames:
            raise ValueError(f"no sheet {sheet!r} (sheets: {', '.join(wb.sheetnames)})")
        it = wb[sheet].iter_rows(values_only=True)
        num_col = recd_col = None
        cols: dict[str, int] = {}
        missing: list[str] = list(headers)
        at = 0
        for i, row in enumerate(it):
            if i >= eb.HEADER_SCAN_ROWS:
                break
            folded = [eb._fold_header(c) for c in row]
            n = next((j for j, f in enumerate(folded) if f in NUMBER_HEADERS), None)
            if n is None:
                continue
            found = {h: _header_index(folded, h) for h in headers}
            missing = [h for h, j in found.items() if j is None]
            if not missing:
                num_col, cols, at = n, found, i + 1
                recd_col = next((j for h in eb.RECD_HEADERS for j, f in enumerate(folded)
                                 if f == h), None)
                break
        if num_col is None:
            raise ValueError(f"no header row with an RFI number and {', '.join(map(repr, missing))}"
                             f" in the first {eb.HEADER_SCAN_ROWS} rows of sheet {sheet!r}")
        rows: list[eb.LogRow] = []
        raws: dict[str, list[str]] = {h: [] for h in headers}
        for i, row in enumerate(it, start=at + 1):
            raw = row[num_col] if num_col < len(row) else None
            if raw is None:
                continue
            number = _number_text(raw)
            key = number_key(number)
            if not key:
                continue
            recd = (eb._date(row[recd_col]) if recd_col is not None and recd_col < len(row)
                    else None)
            rows.append(eb.LogRow(i, number, key, "", recd))
            for h, j in cols.items():
                raws[h].append(eb._text(row[j]) if j < len(row) else "")
        return rows, raws
    finally:
        wb.close()


# ------------------------------------------------------------------ planning

def _live_rfi(by_key: dict, key: str):
    """(the one live RFI of a number key, or the reason it has none)."""
    live = [m for m in by_key.get(key, []) if not m["deleted"] and not m.get("ignored")]
    if not live:
        return None, ("voidDraftPrivateOrDeleted" if by_key.get(key) else "notFound")
    if len(live) > 1:
        return None, "numberMatchesSeveralRfis"
    return live[0], None


def _marks_by_key(marks: list[dict]) -> dict[str, list[dict]]:
    by_key: dict[str, list[dict]] = {}
    for m in marks:
        by_key.setdefault(number_key(m["number"]), []).append(m)
    return by_key


def _combine(rule: str, values: list):
    """The cell value of several log rows' cleaned values, or None when they disagree."""
    if rule in lc.JOINED:
        parts = [p.strip() for v in values for p in str(v).split(";") if p.strip()]
        out: list[str] = []
        for p in parts:
            if fold(p) not in {fold(o) for o in out}:
                out.append(p)
        return "; ".join(out)
    if rule == "notes":
        out = []
        for v in values:
            if fold(v) not in {fold(o) for o in out}:
                out.append(v)
        return "\n".join(out)
    distinct = {json.dumps(v) for v in values}
    return values[0] if len(distinct) == 1 else None


def _same(column: dict, a, b) -> bool:
    if column.get("type") in ("text", "notes"):
        return fold(str(a)) == fold(str(b))
    return a == b


def _shown(column: dict, value):
    """A value as a person reads it in the report: a Choice option by its label, not its id."""
    if column.get("type") == "choice":
        return next((o["label"] for o in column.get("options") or [] if o["id"] == value),
                    value)
    return value


def plan_column(spec: Spec, column: dict, rows: list[eb.LogRow], raws: list[str],
                marks: list[dict], stored: dict[str, object],
                rounds: dict[str, dict] | None = None) -> dict:
    """-> {"writes": {item id: value}, "numbers": {item id: label}, "report": counts + lists
    (RFI numbers / labels only)}. `rounds` as `engr_backfill_cli.plan` (None = rounds off)."""
    from backend import internal_columns as ic

    by_key = _marks_by_key(marks)
    skip = {number_key(s) for s in spec.skip}
    cleaned: dict[int, object] = {}
    lists: dict[str, list] = {k: [] for k in (
        "alreadyDifferent", "unparseable", "invalid", "logRowsDisagree", "skipped",
        "notFound", "voidDraftPrivateOrDeleted", "numberMatchesSeveralRfis", "notesAsWritten")}
    grouped: dict[str, list[eb.LogRow]] = {}
    for r, raw in zip(rows, raws):
        if not raw.strip():
            continue
        if r.key in skip:
            if r.number not in lists["skipped"]:
                lists["skipped"].append(r.number)
            continue
        got = lc.clean(spec.clean, raw, column)
        if got.problem:
            lists["unparseable"].append({"rfi": r.number, "row": r.row, "log": raw,
                                         "reason": got.problem})
            continue
        if got.value is None:
            continue
        if got.notes:
            lists["notesAsWritten"].append({"rfi": r.number, "notes": got.notes})
        cleaned[r.row] = got.value
        grouped.setdefault(r.key, []).append(replace(r, engr=raw))
    round_lists: dict[str, list] = {k: [] for k in eb.ROUND_LISTS}
    entries: list[tuple[str, str, list[eb.LogRow]]] = []
    for key, group in grouped.items():
        rfi, why = _live_rfi(by_key, key)
        if rfi is None:
            lists[why].append(group[0].number)
            continue
        label = rfi["number"] or group[0].number
        info = (rounds or {}).get(rfi["id"])
        if info is not None:
            entries.extend(eb._plan_round_rows(rfi["id"], label, group, info, stored, False,
                                               round_lists))
        else:
            entries.append((rfi["id"], label, group))
    writes: dict[str, object] = {}
    numbers: dict[str, str] = {}
    already = 0
    for item, label, group in entries:
        value = _combine(spec.clean, [cleaned[r.row] for r in group])
        if value is None:
            lists["logRowsDisagree"].append({"rfi": label, "log": [r.engr for r in group]})
            continue
        try:
            value = ic.validate_value(column, value)
        except ic.InvalidValue as e:
            lists["invalid"].append({"rfi": label, "reason": str(e)})
            continue
        have = stored.get(item)
        if have is not None:
            if _same(column, have, value):
                already += 1
            else:
                lists["alreadyDifferent"].append({"rfi": label, "stored": _shown(column, have),
                                                  "log": _shown(column, value)})
            continue
        writes[item] = value
        numbers[item] = label
    counts = {"wouldWrite": len(writes), "alreadySame": already,
              **{k: len(v) for k, v in lists.items()}}
    report = {"header": spec.header, "column": column.get("name") or spec.column,
              "clean": spec.clean, "counts": counts, **lists}
    if rounds is not None:
        for k in eb.ROUND_LISTS:
            if k != "lateValues":
                counts[k] = len(round_lists[k])
                report[k] = round_lists[k]
    return {"writes": writes, "numbers": numbers, "report": report}


def listed(report: dict) -> bool:
    return (any(report["counts"].get(k) for k in FAILING)
            or any(report.get(k) for k in ("locked", "failed", "conflictsAtWrite")))


# ------------------------------------------------------------------ columns

def find_column(store, project_id: str, wanted: str, types: tuple[str, ...],
                view: str | None = None) -> dict | None:
    """The one non-archived RFI column named (or with id) `wanted` of one of `types`: project
    scope, or the scope of the view named `view`. None when there is none; Refused when
    several match or `view` names no view."""
    from backend import internal_columns as ic

    view_id = None
    if view is not None:
        hits = [v for v in store.list_all_views(project_id, "rfi")
                if eb.fold_name(v.get("name") or "") == eb.fold_name(view)]
        if len(hits) != 1:
            raise eb.Refused(f"{'no' if not hits else 'several'} RFI view(s) named {view!r}")
        view_id = hits[0]["id"]
    cols = [c for c in store.list_internal_columns(project_id, kind="rfi")
            if c.get("archivedAt") is None and c.get("type") in types
            and ic.kind_of(c) == "rfi"
            and (c.get("scope") == "view" and c.get("viewId") == view_id if view_id
                 else c.get("scope") == "project")]
    hit = [c for c in cols if c["id"] == wanted] \
        or [c for c in cols if eb.fold_name(c["name"]) == eb.fold_name(wanted)]
    if len(hit) > 1:
        raise eb.Refused(f"several {'/'.join(types)} columns {wanted!r}")
    return hit[0] if hit else None


def _column_for(store, project_id: str, spec: Spec, *, create: bool) -> tuple[dict, str]:
    """(the spec's column, "exists" | "would create"); Refused when missing and not created."""
    types = lc.TYPES[spec.clean]
    col = find_column(store, project_id, spec.column, types, spec.view)
    if col is not None:
        return col, "exists"
    if spec.create and create:
        return {"id": None, "name": spec.column, "type": types[0], "options": [],
                "scope": "project"}, "would create"
    where = f"view {spec.view!r}" if spec.view else "project"
    hint = " (--create-column creates it)" if spec.create else ""
    raise eb.Refused(f"no {'/'.join(types)} {where} column {spec.column!r}{hint}")


def _create(store, project_id: str, column: dict, by: str) -> dict:
    from backend import internal_columns as ic
    from backend.errors import DuplicateName

    try:
        definition = ic.check_new_column({"name": column["name"], "type": column["type"],
                                          "scope": "project"})
        created, _ = store.create_internal_column(project_id, definition, by=by, by_name=None)
    except (ic.InvalidColumn, DuplicateName, ValueError) as e:
        raise eb.Refused(f"cannot create the column {column['name']!r}: {eb._reason(e)}") \
            from None
    return created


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


# ------------------------------------------------------------------ runs

def _rounds(store, project: str, rows, marks):
    from backend import rfi_rounds

    if not rfi_rounds.enabled():
        return None
    keys = {r.key for r in rows}
    return eb.round_infos(store, project, (
        m["id"] for m in marks if not m["deleted"] and not m.get("ignored")
        and number_key(m["number"]) in keys))


def _read(path: Path, sheet: str, headers: list[str]):
    if not path.is_file():
        raise eb.Refused(f"no file {str(path)!r}")
    try:
        return read_columns(path, sheet, headers)
    except ValueError as e:
        raise eb.Refused(str(e)) from None


def run(store, settings, *, project: str, xlsx: str, sheet: str, specs: list[Spec],
        create: bool, confirm: bool, by: str | None) -> int:
    path = Path(xlsx)
    rows, raws = _read(path, sheet, [s.header for s in specs])
    if store.get_project(project) is None:
        raise eb.Refused(f"project {project!r} not found")
    found = [_column_for(store, project, s, create=create) for s in specs]
    marks = store.rfi_marks(project)
    rounds = _rounds(store, project, rows, marks)
    plans = []
    for spec, (col, state) in zip(specs, found):
        stored = ({} if col["id"] is None else
                  {c["rfiId"]: c["value"] for c in store.internal_column_values(project, col["id"])})
        plans.append(plan_column(spec, col, rows, raws[spec.header], marks, stored, rounds))
        plans[-1]["report"]["columnState"] = state
    report = {"sheet": sheet, "rowsRead": len(rows), "rfiNumbers": len({r.key for r in rows}),
              "reviewRounds": rounds is not None, "columns": [p["report"] for p in plans]}
    if not confirm:
        report["dryRun"] = True
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        return 1 if any(listed(p["report"]) for p in plans) else 0
    print(f"database: {getattr(settings, 'pg_host', '?')} / {getattr(settings, 'pg_db', '?')}")
    # every missing column first: a refused creation then stops the run before any cell write
    for (col, _state), p in zip(found, plans):
        if col["id"] is None:
            col.update(_create(store, project, col, by))
            p["report"]["columnState"] = "created"
    audit_cols = []
    for (col, state), p in zip(found, plans):
        result = write(store, project, col, p, by=by, file_name=path.name, sheet=sheet)
        p["report"].update(result)
        audit_cols.append({"column": col["id"], "columnName": col["name"],
                           "header": p["report"]["header"], "created": state != "exists",
                           **p["report"]["counts"], "written": result["written"],
                           "locked": result["locked"][:200],
                           "conflictsAtWrite": result["conflictsAtWrite"][:200],
                           "failed": len(result["failed"])})
    try:
        store.add_audit(project, by, "log_text_import", {"file": path.name, "sheet": sheet,
                                                    "rowsRead": len(rows), "columns": audit_cols})
    except Exception as e:  # noqa: BLE001 - the cells are written; report the audit failure
        report["auditFailed"] = eb._reason(e)
    report["dryRun"] = False
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 1 if any(listed(p["report"]) for p in plans) or report.get("auditFailed") else 0


def _ssk_names(text: str) -> dict[str, str]:
    """{folded name without extension: as written} of a ";" / "," / line separated list."""
    out: dict[str, str] = {}
    for part in re.split(r"[;,\r\n]+", text or ""):
        name = _EXT.sub("", part.strip()).strip()
        if name:
            out.setdefault(fold(name), name)
    return out


def ssk_check(store, *, project: str, xlsx: str, sheet: str, header: str,
              column_name: str) -> int:
    path = Path(xlsx)
    rows, raws = _read(path, sheet, [header])
    if store.get_project(project) is None:
        raise eb.Refused(f"project {project!r} not found")
    col = find_column(store, project, column_name, ("files",))
    if col is None:
        raise eb.Refused(f"no project Files column {column_name!r}")
    acc: dict[str, dict[str, str]] = {}
    for c in store.internal_column_values(project, col["id"]):
        names = acc.setdefault(str(c["rfiId"]).split("~", 1)[0], {})
        for f in c["value"] or []:
            names.update(_ssk_names(str(f.get("name") or "")))
    by_key = _marks_by_key(store.rfi_marks(project))
    log: dict[str, tuple[str, dict[str, str]]] = {}
    for r, raw in zip(rows, raws[header]):
        number, names = log.setdefault(r.key, (r.number, {}))
        names.update(_ssk_names(raw))
    out = {k: [] for k in ("differ", "onlyInLog", "onlyInAcc", "notFound",
                           "voidDraftPrivateOrDeleted", "numberMatchesSeveralRfis")}
    match = 0
    for key, (number, names) in log.items():
        rfi, why = _live_rfi(by_key, key)
        if rfi is None:
            if names:
                out[why].append(number)
            continue
        label = rfi["number"] or number
        files = acc.get(rfi["id"], {})
        if not names and not files:
            continue
        if not files:
            out["onlyInLog"].append({"rfi": label, "log": list(names.values())})
        elif not names:
            out["onlyInAcc"].append({"rfi": label, "acc": list(files.values())})
        elif set(names) == set(files):
            match += 1
        else:
            out["differ"].append({
                "rfi": label,
                "onlyInLog": [v for k, v in names.items() if k not in files],
                "onlyInAcc": [v for k, v in files.items() if k not in names]})
    report = {"sheet": sheet, "header": header, "column": col["name"],
              "counts": {"match": match, **{k: len(v) for k, v in out.items()}}, **out}
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 1 if any(out.values()) else 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m backend.log_text_import_cli",
                                description="Fill NYA columns from columns of the Excel RFI "
                                            "log (empty cells only), or check SSK#.")
    p.add_argument("--project", required=True)
    p.add_argument("--xlsx", required=True, help="NYA's Excel RFI log")
    p.add_argument("--sheet", help="default: the mapping's sheet, else RFIs")
    p.add_argument("--mapping", help="JSON: the log columns to import (one run for all)")
    p.add_argument("--create-column", action="store_true",
                   help="create the mapping's `create` columns when missing")
    p.add_argument("--header", help=f"one log column to read (default {DEFAULT_HEADER!r})")
    p.add_argument("--column", help=f"its project Text column (default {DEFAULT_COLUMN!r})")
    p.add_argument("--ssk-check", action="store_true",
                   help="compare the SSK# Files column with the log's SSK# (read only)")
    p.add_argument("--ssk-header", default=DEFAULT_SSK)
    p.add_argument("--ssk-column", default=DEFAULT_SSK)
    p.add_argument("--confirm", action="store_true", help="write (default: a dry run)")
    p.add_argument("--by", help="who acts (audit log; required with --confirm)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    by = (args.by or "").strip() or None
    if args.confirm and not by:
        eb._err("--confirm needs --by <upn>")
        return 2
    if args.mapping and (args.header or args.column):
        eb._err("--mapping names the columns: leave out --header / --column")
        return 2
    if args.ssk_check and (args.confirm or args.mapping):
        eb._err("--ssk-check only reads: leave out --confirm / --mapping")
        return 2
    pool = None
    try:
        sheet, specs = (load_mapping(Path(args.mapping)) if args.mapping else (None, [
            Spec(args.header or DEFAULT_HEADER, args.column or DEFAULT_COLUMN, "detail_ref")]))
        sheet = args.sheet or sheet or "RFIs"
        store, pool, settings = eb._store_from_env()
        if args.ssk_check:
            return ssk_check(store, project=args.project, xlsx=args.xlsx, sheet=sheet,
                             header=args.ssk_header, column_name=args.ssk_column)
        return run(store, settings, project=args.project, xlsx=args.xlsx, sheet=sheet,
                   specs=specs, create=args.create_column, confirm=args.confirm, by=by)
    except eb.Refused as e:
        eb._err(str(e))
        return 2
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
