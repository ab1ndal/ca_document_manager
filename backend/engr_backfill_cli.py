"""One-time backfill of a project's NYA Person column ("Engineer assigned") from the "Engr"
column of NYA's Excel RFI log (runbook `docs/runbooks/engr-backfill.md`).

  python -m backend.engr_backfill_cli --project <id> --xlsx <file> [--sheet RFIs]
      [--column "Engineer assigned"] [--confirm --by <upn>]

Reads the log's sheet (header row: the first of the first HEADER_SCAN_ROWS rows holding both an
RFI number header and an Engr header), matches each row's RFI number to the stored RFIs as
`snapshot_cli reconcile-log` does (`log_reconcile`: first token of the cell, `number_key`) and
each Engr cell to the project's people (`people_directory.match_person_cell`: initials, current
or reserved, then the full name; case folded, "AMa" is "AMA", never "AM"; a cell without commas
but with spaces, "SJ YH", is retried split on the spaces). A cell is all-or-nothing: any part
unmatched / ambiguous, or over 8 people, and nothing is written for that RFI.

Only EMPTY cells are filled. An RFI whose stored value differs is a conflict (listed, never
written). Several log rows of one RFI are its review rounds: rounds with different teams are
listed under `conflictsDuplicateRows` and not written (they wait for per-round RFI rows), unless
`--merge-rounds` merges them (everyone named in any round, first-appearance order; the log has no
lead), listed under `roundsMerged`. `--alias FROM=TO` (repeatable) rewrites a whole token
before matching: a misspelling ("AMa=AM"), a second name of one company ("SIDEPLATE=SP"), or a
joined pair ("HBW-CDC=HBW, CDC"); case folded.

Without `--confirm` nothing is written (dry run). With it (and `--by`) the planned cells are
written `--bulk` (the default): BULK_BATCH cells per `Store.set_internal_values_bulk` call (one
transaction, empty cells only, one `internal_values_bulk_set` audit and one live `columns`
event per call). `--per-cell` keeps the old path: each cell through `Store.set_internal_value`
(compare-and-set from empty, live `cell` notify, `internal_value_set` audit,
`inactive_person_assigned` for inactive people). Either way a cell someone is editing (a live
cell lock) is skipped and listed. One `engr_backfill` audit row records the run's counts. The database host is printed first.

Output: one JSON object (counts + lists by RFI number and initials / names, never ids).
Exit 0 ok; 1 when anything was listed (conflicts, unmatched / ambiguous / too many, RFI
numbers matching several RFIs, locked or failed writes); 2 bad file / sheet / header, unknown
project or column. RFI numbers not found (or only void / draft / private / deleted RFIs) are
reported but do not change the exit code."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from backend import people_directory as pd
from backend.log_reconcile import NUMBER_HEADERS, _fold, _number_text
from backend.store import fold_name, number_key

HEADER_SCAN_ROWS = 15
ENGR_HEADERS = ("engr", "engineer", "engr assigned", "engineer assigned")
DEFAULT_COLUMN = "Engineer assigned"
BATCH = 200       # --per-cell: progress every BATCH cells
BULK_BATCH = 500  # --bulk: cells per `set_internal_values_bulk` call
EXAMPLES = 5  # example RFI numbers per unmatched token
AUDIT_LIST_MAX = 200
AUDIT_ACTION = "engr_backfill"
FAILED = ("unmatched", "ambiguous", "too_many")
_SPACES = re.compile(r"\s+")
_SEPARATORS = re.compile(r"[,;/]")


class Refused(Exception):
    """Exit 2 with this message."""


@dataclass(frozen=True)
class LogRow:
    row: int       # the sheet's row number (1-based, as Excel shows it)
    number: str    # the log's number text ("05323.2")
    key: str       # `number_key` of it
    engr: str      # the Engr cell as text ("" when blank)


# ------------------------------------------------------------------ the workbook

def _text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_log(path: Path, sheet: str = "RFIs") -> list[LogRow]:
    """Every data row with an RFI number (blank numbers skipped), sheet order. ValueError: no
    such sheet, or no row within HEADER_SCAN_ROWS holding both headers (names those seen)."""
    import openpyxl

    try:
        wb = openpyxl.load_workbook(Path(path), read_only=True, data_only=True)
    except Exception as e:  # not a workbook
        raise ValueError(f"cannot open {str(path)!r} as a workbook: {e}") from None
    try:
        if sheet not in wb.sheetnames:
            raise ValueError(f"no sheet {sheet!r} (sheets: {', '.join(wb.sheetnames)})")
        rows = wb[sheet].iter_rows(values_only=True)
        seen: list[str] = []
        num_col = engr_col = None
        at = 0
        for i, row in enumerate(rows):
            if i >= HEADER_SCAN_ROWS:
                break
            folded = [_fold(c) for c in row]
            n = next((j for j, f in enumerate(folded) if f in NUMBER_HEADERS), None)
            e = next((j for j, f in enumerate(folded) if f in ENGR_HEADERS), None)
            if n is not None and e is not None:
                num_col, engr_col, at = n, e, i + 1
                break
            seen.extend(str(c).strip() for c in row if c is not None and str(c).strip())
        if num_col is None:
            shown = ", ".join(repr(s) for s in seen[:40])
            raise ValueError(f"no header row with an RFI number and an Engr column in the "
                             f"first {HEADER_SCAN_ROWS} rows of sheet {sheet!r} "
                             f"(cells seen: {shown})")
        out: list[LogRow] = []
        for i, row in enumerate(rows, start=at + 1):  # Excel row numbers, after the header
            raw = row[num_col] if num_col < len(row) else None
            if raw is None:
                continue
            number = _number_text(raw)
            key = number_key(number)
            if not key:
                continue
            engr = _text(row[engr_col]) if engr_col < len(row) else ""
            out.append(LogRow(i, number, key, engr))
        return out
    finally:
        wb.close()


# ------------------------------------------------------------------ matching (pure)

def match_engr(people: list[dict], text: str) -> pd.CellMatch:
    """`match_person_cell`, then (unmatched, the cell has spaces) once more split on the spaces
    too ("SJ YH" missing its comma): the split answer is kept when it matched, or when it
    names the parts more finely (so the report names "SJ", not "SJ YH")."""
    m = pd.match_person_cell(people, text)
    # only a cell with no separator at all: a mixed one ("Ann Moss, AG YH") keeps its resolved
    # names (splitting "Ann Moss" could pick other people holding "ANN" / "MOSS")
    if (m.result != "unmatched" or not _SPACES.search(text.strip())
            or _SEPARATORS.search(text)):
        return m
    alt = pd.match_person_cell(people, _SPACES.sub(",", text.strip()))
    if alt.result == "matched" or len(alt.parts) > len(m.parts):
        return alt
    return m


def parse_aliases(pairs) -> dict[str, str]:
    """["AMa=AM", ...] -> {"AMA": "AM"} (keys upper-cased; ValueError on a bad pair)."""
    out: dict[str, str] = {}
    for pair in pairs or ():
        src, sep, dst = str(pair).partition("=")
        if not sep or not src.strip() or not dst.strip():
            raise ValueError(f"bad --alias {pair!r} (want FROM=TO)")
        out[src.strip().upper()] = dst.strip()
    return out


_TOKEN = re.compile(r"[^\s,;/]+")


def apply_aliases(text: str, aliases: dict[str, str]) -> str:
    """Each whole token (between spaces / , ; /) found in `aliases` (case folded) replaced."""
    if not aliases:
        return text
    tokens = _TOKEN.findall(text)
    if (not _SEPARATORS.search(text) and len(tokens) > 1
            and any(_SEPARATORS.search(aliases.get(t.upper(), "")) for t in tokens)):
        # a space-only cell ("AG-YH AM") whose alias brings commas: keep every token boundary
        # a separator, else the inserted comma would stop the space split of the rest
        return ", ".join(aliases.get(t.upper(), t) for t in tokens)
    return _TOKEN.sub(lambda m: aliases.get(m.group(0).upper(), m.group(0)), text)


def _team_label(ids, labels: dict[str, str]) -> str:
    return "; ".join(labels.get(i, "Unknown person") for i in ids or [])


def plan(rows: list[LogRow], marks: list[dict], people: list[dict],
         stored: dict[str, object], aliases: dict[str, str] | None = None,
         merge_rounds: bool = False) -> dict:
    """The backfill plan. `marks` = `store.rfi_marks` (id, number, deleted, ignored);
    `people` = `store.list_directory`; `stored` = {rfi id: stored non-null value} of the
    target column. -> {"writes": {rfi id: [person ids]}, "numbers": {rfi id: number},
    "inactive": {person id}, "report": JSON-able counts + lists (labels only)}."""
    by_key: dict[str, list[dict]] = {}
    for m in marks:
        by_key.setdefault(number_key(m["number"]), []).append(m)
    labels = {str(p["id"]): pd.person_label(p) for p in people}
    status = {str(p["id"]): p.get("status") or "active" for p in people}

    grouped: dict[str, list[LogRow]] = {}
    for r in rows:
        grouped.setdefault(r.key, []).append(r)

    not_found: list[str] = []
    not_listed: list[str] = []  # only void / draft / private / deleted RFIs
    several: list[str] = []
    blank = 0
    cell_failed: dict[str, list[dict]] = {k: [] for k in FAILED}
    tokens: dict[str, dict] = {}
    dup_conflicts: list[dict] = []  # kept for the report's shape; rounds are merged now
    merged: list[dict] = []
    conflicts: list[dict] = []
    same = 0
    writes: dict[str, list[str]] = {}
    numbers: dict[str, str] = {}
    inactive: Counter = Counter()

    for key, group in grouped.items():
        shown = group[0].number
        live = [m for m in by_key.get(key, []) if not m["deleted"] and not m.get("ignored")]
        if not live:
            (not_listed if by_key.get(key) else not_found).append(shown)
            continue
        if len(live) > 1:
            several.append(shown)
            continue
        rfi = live[0]
        number = rfi["number"] or shown
        texts = list(dict.fromkeys(apply_aliases(r.engr, aliases or {})
                                   for r in group if r.engr.strip()))
        if not texts:
            blank += 1
            continue
        teams: list[list[str]] = []
        bad = None
        for text in texts:
            m = match_engr(people, text)
            if m.result == "matched":
                teams.append(m.ids)
                continue
            if m.result == "empty":
                continue
            bad = bad or m.result
            parts = [p for p, how in m.parts if how not in ("initials", "name")]
            cell_failed[m.result].append({"rfi": number, "engr": text, "parts": parts})
            if m.result == "unmatched":
                for part, how in m.parts:
                    if how != "unmatched":
                        continue
                    t = tokens.setdefault(part.upper(), {"token": part.upper(), "count": 0,
                                                         "examples": []})
                    t["count"] += 1
                    if len(t["examples"]) < EXAMPLES and number not in t["examples"]:
                        t["examples"].append(number)
        if bad is not None:
            continue
        if not teams:
            blank += 1
            continue
        team = list(dict.fromkeys(pid for t in teams for pid in t))
        if any(t != teams[0] for t in teams[1:]) and not merge_rounds:
            # review rounds with different teams: they wait for per-round RFI rows
            dup_conflicts.append({"rfi": number, "engr": texts,
                                  "rows": [r.row for r in group if r.engr.strip()]})
            continue
        if any(t != teams[0] for t in teams[1:]):
            if len(team) > pd.MAX_PERSONS_PER_VALUE:
                cell_failed["too_many"].append({"rfi": number, "engr": "; ".join(texts),
                                                "parts": []})
                continue
            merged.append({"rfi": number, "engr": texts,
                           "rows": [r.row for r in group if r.engr.strip()],
                           "team": _team_label(team, labels)})
        have = stored.get(rfi["id"])
        if have is not None:
            have_ids = have if isinstance(have, list) else [have]
            if list(have_ids) == list(team):
                same += 1
            else:
                conflicts.append({"rfi": number, "engr": texts[0],
                                  "log": _team_label(team, labels),
                                  "stored": _team_label(have_ids, labels)})
            continue
        writes[rfi["id"]] = list(team)
        numbers[rfi["id"]] = number
        for pid in team:
            if status.get(pid, "active") != "active":
                inactive[pid] += 1

    report = {
        "rowsRead": len(rows),
        "rfiNumbers": len(grouped),
        "counts": {
            "rfisMatched": len(grouped) - len(not_found) - len(not_listed) - len(several),
            "notFound": len(not_found),
            "voidDraftPrivateOrDeleted": len(not_listed),
            "numberMatchesSeveralRfis": len(several),
            "engrBlank": blank,
            "cellsToWrite": len(writes),
            "alreadySame": same,
            "conflictsStored": len(conflicts),
            "conflictsDuplicateRows": len(dup_conflicts),
            "roundsMerged": len(merged),
            "unmatched": len(cell_failed["unmatched"]),
            "ambiguous": len(cell_failed["ambiguous"]),
            "tooMany": len(cell_failed["too_many"]),
            "inactivePeopleUsed": len(inactive),
        },
        "notFound": not_found,
        "voidDraftPrivateOrDeleted": not_listed,
        "numberMatchesSeveralRfis": several,
        "conflictsStored": conflicts,
        "conflictsDuplicateRows": dup_conflicts,
        "roundsMerged": merged,
        "unmatchedTokens": sorted(tokens.values(), key=lambda t: (-t["count"], t["token"])),
        "unmatched": cell_failed["unmatched"],
        "ambiguous": cell_failed["ambiguous"],
        "tooMany": cell_failed["too_many"],
        "inactivePeopleUsed": sorted(
            ({"person": labels.get(p, "Unknown person"), "status": status.get(p), "cells": n}
             for p, n in inactive.items()), key=lambda e: (-e["cells"], e["person"])),
    }
    return {"writes": writes, "numbers": numbers, "inactive": set(inactive), "report": report}


def listed(report: dict) -> bool:
    """Anything that makes the run exit 1."""
    c = report["counts"]
    return any(c[k] for k in ("conflictsStored", "conflictsDuplicateRows", "unmatched",
                              "ambiguous", "tooMany", "numberMatchesSeveralRfis")) \
        or bool(report.get("locked")) or bool(report.get("failed")) \
        or bool(report.get("conflictsAtWrite")) or bool(report.get("stopped")) \
        or bool(report.get("auditFailed"))


# ------------------------------------------------------------------ the store

def find_column(store, project_id: str, wanted: str) -> dict:
    """The live project-scope RFI Person column whose id is `wanted` or whose folded name is
    (Refused: none, or several with that name)."""
    from backend import internal_columns as ic

    cols = [c for c in store.list_internal_columns(project_id, kind="rfi")
            if c.get("archivedAt") is None and c.get("type") == "person"
            and c.get("scope") == "project" and ic.kind_of(c) == "rfi"]
    hit = [c for c in cols if c["id"] == wanted]
    if not hit:
        hit = [c for c in cols if fold_name(c["name"]) == fold_name(wanted)]
    if len(hit) != 1:
        names = ", ".join(repr(c["name"]) for c in cols) or "none"
        what = "no" if not hit else "several"
        raise Refused(f"{what} project Person column {wanted!r} (Person columns: {names})")
    return hit[0]


def _write_cell(store, project_id: str, column: dict, rfi_id: str, team: list[str],
                number: str, *, by: str, allow: bool, out: dict) -> None:
    """One planned cell through `set_internal_value` (from empty: expected version None; a
    cleared cell's tombstone version is taken from the conflict it answers), counted in `out`."""
    from backend.errors import CellLocked, InternalValueConflict
    from backend.store import PersonNotAssignable, UnknownPerson

    audit = {"column": column["id"], "columnName": column["name"], "view": None,
             "viewName": None, "rfi": rfi_id, "rfiNumber": number, "source": AUDIT_ACTION}
    expected = None
    for _attempt in range(2):
        try:
            cell = store.set_internal_value(
                project_id, column_id=column["id"], rfi_id=rfi_id, value=team,
                expected_version=expected, by=by, by_name=None, audit=audit,
                allow_inactive=allow, strict=True)
        except InternalValueConflict as e:
            current = e.current or {}
            if current.get("value") is None and expected is None \
                    and current.get("version") is not None:
                expected = current["version"]  # an emptied cell: its tombstone
                continue
            if current.get("value") == team:
                out["alreadySame"] += 1
            else:
                out["conflicts"].append(number)
            return
        except CellLocked:
            out["locked"].append(number)
            return
        except (UnknownPerson, PersonNotAssignable, ValueError, KeyError) as e:
            out["failed"].append({"rfi": number, "error": type(e).__name__
                                  if not str(e) else str(e)})
            return
        else:
            if cell.get("version") is not None:
                out["written"] += 1
            return


def _new_result() -> dict:
    return {"written": 0, "alreadySame": 0, "conflicts": [], "locked": [], "failed": []}


def _planned(the_plan: dict) -> list[tuple[str, list[str]]]:
    return sorted(the_plan["writes"].items(), key=lambda kv: the_plan["numbers"][kv[0]])


def write(store, project_id: str, column: dict, the_plan: dict, *, by: str,
          progress=None, out: dict | None = None) -> dict:
    """`--per-cell`: every planned cell through `set_internal_value` (its own transaction,
    `internal_value_set` audit and live `cell` event), BATCH at a time.
    -> {written, alreadySame, conflicts, locked, failed} (lists by RFI number; filled into
    `out` when given, so a run stopped by an error still reports what it wrote)."""
    out = out if out is not None else _new_result()
    items = _planned(the_plan)
    allow = bool(the_plan["inactive"])
    for start in range(0, len(items), BATCH):
        for rfi_id, team in items[start:start + BATCH]:
            _write_cell(store, project_id, column, rfi_id, team, the_plan["numbers"][rfi_id],
                        by=by, allow=allow, out=out)
        if progress is not None:
            progress(min(start + BATCH, len(items)), len(items))
    return out


def _reason(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


def write_bulk(store, project_id: str, column: dict, the_plan: dict, *, by: str,
               run_info: dict | None = None, progress=None, out: dict | None = None) -> dict:
    """`--bulk` (the default): the planned cells through `Store.set_internal_values_bulk`,
    BULK_BATCH per call (one transaction, one `internal_values_bulk_set` audit and one live
    `columns` event each; empty cells only, cells under a live lock skipped). A cell found
    filled is `alreadySame` when it holds the planned team, else a conflict. A batch the
    store refuses as a whole (a person no longer assignable, a value refused) is retried cell
    by cell, so only the refused cells are listed under `failed`. Any other error of a batch
    (a deadlock, a dropped connection) lists that batch's RFIs under `failed` with the reason
    and the next batch is tried; the column archived or gone lists every remaining RFI and
    stops. Same result shape as `write` (filled into `out` when given)."""
    from backend.internal_columns import InvalidValue
    from backend.store import PersonNotAssignable, UnknownPerson

    out = out if out is not None else _new_result()
    items = _planned(the_plan)
    allow = bool(the_plan["inactive"])
    numbers = the_plan["numbers"]
    column_now: dict | None = None  # the column's values, read at the first skip

    def read_column() -> dict:
        return {c["rfiId"]: c["value"]
                for c in store.internal_column_values(project_id, column["id"])}

    for start in range(0, len(items), BULK_BATCH):
        batch = items[start:start + BULK_BATCH]
        try:
            got = store.set_internal_values_bulk(
                project_id, column_id=column["id"], items=batch, by=by, by_name=None,
                audit_run={"source": AUDIT_ACTION, **(run_info or {}),
                           "batch": start // BULK_BATCH + 1},
                allow_inactive=allow)
        except (UnknownPerson, PersonNotAssignable, InvalidValue):
            for rfi_id, team in batch:
                _write_cell(store, project_id, column, rfi_id, team, numbers[rfi_id],
                            by=by, allow=allow, out=out)
        except (KeyError, ValueError) as e:  # the column archived or gone: nothing more
            if isinstance(e, KeyError):
                reason = "column not found"
            elif str(e) == "archived":
                reason = "column archived"
            else:
                reason = _reason(e)
            out["failed"].extend({"rfi": numbers[i], "error": reason}
                                 for i, _ in items[start:])
            break
        except Exception as e:  # noqa: BLE001 - one batch lost; earlier ones are committed
            out["failed"].extend({"rfi": numbers[i], "error": _reason(e)} for i, _ in batch)
        else:
            out["written"] += len(got["written"])
            out["locked"].extend(numbers[i] for i in got["locked"])
            if got["skipped_not_empty"]:
                planned = dict(batch)
                if column_now is None:
                    column_now = read_column()
                elif any(column_now.get(i) is None for i in got["skipped_not_empty"]):
                    column_now = read_column()  # filled since the last read
                for i in got["skipped_not_empty"]:
                    have = column_now.get(i)
                    have = have if isinstance(have, list) or have is None else [have]
                    if have == planned[i]:
                        out["alreadySame"] += 1
                    else:
                        out["conflicts"].append(numbers[i])
        if progress is not None:
            progress(min(start + BULK_BATCH, len(items)), len(items))
    return out


def _cap(entries: list) -> list:
    return entries[:AUDIT_LIST_MAX]


def audit_detail(column: dict, report: dict, result: dict, sheet: str, file_name: str) -> dict:
    """The run's `engr_backfill` audit: the column, the file's name (no path), the counts and
    the listed RFIs (numbers only, capped)."""
    return {"column": column["id"], "columnName": column["name"], "file": file_name,
            "sheet": sheet, "rowsRead": report["rowsRead"], **report["counts"],
            "written": result["written"], "alreadySameAtWrite": result["alreadySame"],
            "conflictsAtWrite": _cap(result["conflicts"]), "locked": _cap(result["locked"]),
            "failed": len(result["failed"]),
            "conflictRfis": _cap([c["rfi"] for c in report["conflictsStored"]]
                                 + [c["rfi"] for c in report["conflictsDuplicateRows"]]),
            "unmatchedRfis": _cap([c["rfi"] for c in report["unmatched"]])}


# ------------------------------------------------------------------ wiring (tests replace this)

def _store_from_env():
    """(store, pool, settings)."""
    from backend.pg_store import open_store
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    store, pool = open_store(settings)
    return store, pool, settings


def _err(text: str) -> None:
    print(text, file=sys.stderr)


def run(store, settings, *, project: str, xlsx: str, sheet: str, column_name: str,
        confirm: bool, by: str | None, aliases: dict[str, str] | None = None,
        merge_rounds: bool = False, bulk: bool = True) -> int:
    path = Path(xlsx)
    if not path.is_file():
        raise Refused(f"no file {xlsx!r}")
    try:
        rows = read_log(path, sheet)
    except ValueError as e:
        raise Refused(str(e)) from None
    if store.get_project(project) is None:
        raise Refused(f"project {project!r} not found")
    column = find_column(store, project, column_name)
    people = store.list_directory(project)
    stored = {c["rfiId"]: c["value"] for c in store.internal_column_values(project, column["id"])}
    the_plan = plan(rows, store.rfi_marks(project), people, stored, aliases, merge_rounds)
    report = {"column": column["name"], "sheet": sheet, **the_plan["report"]}
    if not confirm:
        report["dryRun"] = True
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1 if listed(report) else 0
    print(f"database: {getattr(settings, 'pg_host', '?')} / {getattr(settings, 'pg_db', '?')}")
    progress = lambda done, total: _err(f"written {done} / {total}")  # noqa: E731
    mode = "bulk" if bulk else "per_cell"
    result = _new_result()
    stopped = None
    try:
        if bulk:
            write_bulk(store, project, column, the_plan, by=by, out=result,
                       run_info={"file": path.name, "sheet": sheet}, progress=progress)
        else:
            write(store, project, column, the_plan, by=by, progress=progress, out=result)
    except Exception as e:  # noqa: BLE001 - report and audit what was written, then exit 1
        stopped = _reason(e)
    # always: the run's audit row and the JSON report, also after an error
    detail = {**audit_detail(column, the_plan["report"], result, sheet, path.name),
              "mode": mode}
    if stopped:
        detail["stopped"] = stopped[:300]
    audit_failed = None
    try:
        store.add_audit(project, by, "engr_backfill", detail)
    except Exception as e:  # noqa: BLE001
        audit_failed = _reason(e)
    report.update(dryRun=False, mode=mode, written=result["written"],
                  alreadySameAtWrite=result["alreadySame"],
                  conflictsAtWrite=result["conflicts"], locked=result["locked"],
                  failed=result["failed"])
    if stopped:
        report["stopped"] = stopped
    if audit_failed:
        report["auditFailed"] = audit_failed
    if result["conflicts"]:
        report["counts"]["conflictsStored"] += len(result["conflicts"])
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if listed(report) else 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m backend.engr_backfill_cli",
                                description="Fill an NYA Person column from the Excel log's "
                                            "Engr column (empty cells only).")
    p.add_argument("--project", required=True)
    p.add_argument("--xlsx", required=True, help="NYA's Excel RFI log")
    p.add_argument("--sheet", default="RFIs")
    p.add_argument("--column", default=DEFAULT_COLUMN,
                   help="the project Person column (name or id)")
    p.add_argument("--confirm", action="store_true", help="write (default: a dry run)")
    p.add_argument("--by", help="who acts (audit log; required with --confirm)")
    p.add_argument("--alias", action="append", default=[], metavar="FROM=TO",
                   help="rewrite a whole Engr token before matching (repeatable), e.g. AMa=AM")
    p.add_argument("--merge-rounds", action="store_true",
                   help="merge the teams of an RFI's review rounds into one cell (default: list"
                        " them, unwritten)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--bulk", dest="bulk", action="store_true", default=True,
                      help="write in batches of %d cells, one transaction each (default)"
                           % BULK_BATCH)
    mode.add_argument("--per-cell", dest="bulk", action="store_false",
                      help="write each cell in its own transaction (per-cell audit and live"
                           " event; slow)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.confirm and not (args.by or "").strip():
        _err("--confirm needs --by <upn>")
        return 2
    try:
        aliases = parse_aliases(args.alias)
    except ValueError as e:
        _err(str(e))
        return 2
    pool = None
    try:
        store, pool, settings = _store_from_env()
        return run(store, settings, project=args.project, xlsx=args.xlsx, sheet=args.sheet,
                   column_name=args.column, confirm=args.confirm,
                   by=(args.by or "").strip() or None, aliases=aliases,
                   merge_rounds=args.merge_rounds, bulk=args.bulk)
    except Refused as e:
        _err(str(e))
        return 2
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
