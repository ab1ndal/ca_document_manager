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

Review rounds (`rfi_rounds.enabled()`, `RFI_ROUNDS` on): an RFI the app lists as several round
rows (`rfi_rounds.listed_rounds`, read in bulk) gets one cell per round row instead. Its log
rows, ordered by the log's "RFI Rec'd" date (blank last, ties in sheet order), map row i to
listed round i (round 1 = the bare id, later rounds `<id>~<n>`). Listed, never written (exit
1): more log rows than listed rounds (`moreLogRowsThanRounds`), a Rec'd date more than
RECD_TOLERANCE_DAYS from its round's Received (`recdFarFromRound`, the whole RFI). Fewer rows
than rounds: the rounds with a row are written, the rest reported (`roundsWithoutLogRow`). One
log row: written to the current listed round only while round 1 holds no value, else reported
(`singleRowMultiRound`; earlier backfills put single rows on round 1, left alone);
`--late-values` also lists the round-1 cells whose log row was received at/after round 2's
Received (`lateValues`, for a PM; never moved). Labels "4487.1 (reopened)". RFIs listed as one
row keep the rules above (`--merge-rounds` too). `RFI_ROUNDS=0`: exactly as before.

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
reported but do not change the exit code.

Submittals (`--kind submittal`, default sheet `Submittals`): one cell per submittal revision
row (`<submittal id>~<revision>`). Header row: the first of the first HEADER_SCAN_ROWS rows
holding a "Submittal No." header and an Engr header (plus a version column). Each (Submittal
No., version) pair is matched to a revision row exactly as `snapshot_cli reconcile-log --kind
submittal` does (`log_reconcile.classify_submittal_pairs`; "1 (reopened)" is 1); only pairs
in the All group are written, the rest are reported under `notListed` with reconcile-log's
reasons (not failing), rows with no number are counted (`noNumber`). Several log rows of one
pair are its rounds, as above. The column must be a project-scope Person column of the
submittal kind (the RFI "Engineer assigned" is another column); `--create-column` creates it
when missing (audited `internal_column_created`) and lists it, shown, in every saved
submittal view (one `update_views`); a dry run says "would create" and which views would
change. Labels everywhere are "03 30 00-12 rev 2", never an id."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from backend import people_directory as pd
from backend.log_reconcile import (NUMBER_HEADERS, SUB_NUMBER_HEADERS, SUB_VERSION_HEADERS,
                                   SUB_WORDS, LogPair, _fold, _log_version, _number_text,
                                   fold_submittal_number, pair_label)
from backend.store import fold_name, number_key

HEADER_SCAN_ROWS = 15
ENGR_HEADERS = ("engr", "engineer", "engr assigned", "engineer assigned")
# the log's "RFI Rec'd" date column (review rounds: orders an RFI's log rows)
RECD_HEADERS = ("rfi rec'd", "rfi recd", "rfi received", "rec'd", "recd", "received",
                "date received")
RECD_TOLERANCE_DAYS = 3  # a log row's Rec'd date this far from its round's Received is listed
_PT = ZoneInfo("America/Los_Angeles")
_DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%m-%d-%Y", "%d-%b-%Y", "%d-%b-%y")
DEFAULT_COLUMN = "Engineer assigned"
BATCH = 200       # --per-cell: progress every BATCH cells
BULK_BATCH = 500  # --bulk: cells per `set_internal_values_bulk` call
EXAMPLES = 5  # example RFI numbers per unmatched token
AUDIT_LIST_MAX = 200
AUDIT_ACTION = "engr_backfill"
FAILED = ("unmatched", "ambiguous", "too_many")
# review rounds (`plan` with `rounds`): the lists; the first two fail the run (exit 1)
ROUND_LISTS = ("moreLogRowsThanRounds", "recdFarFromRound", "roundsWithoutLogRow",
               "singleRowMultiRound", "lateValues")
KINDS = ("rfi", "submittal")
DEFAULT_SHEETS = {"rfi": "RFIs", "submittal": "Submittals"}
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
    recd: date | None = None  # the "RFI Rec'd" date (None: blank, unreadable or no column)


def _date(value) -> date | None:
    """A log cell as a calendar date: a date / datetime, or text in a common date format."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _fold_header(value) -> str:
    return _fold(str(value or "").replace("\u2019", "'").replace("\u2018", "'"))


# ------------------------------------------------------------------ the workbook

def _text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_log(path: Path, sheet: str = "RFIs",
             value_headers: tuple[str, ...] = ENGR_HEADERS) -> list[LogRow]:
    """Every data row with an RFI number (blank numbers skipped), sheet order. ValueError: no
    such sheet, or no row within HEADER_SCAN_ROWS holding both headers (names those seen).
    `value_headers` (folded) name the value column read into `LogRow.engr` (default the Engr
    column; `log_text_import_cli` reads another one)."""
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
        num_col = engr_col = recd_col = None
        at = 0
        for i, row in enumerate(rows):
            if i >= HEADER_SCAN_ROWS:
                break
            folded = [_fold_header(c) for c in row]
            n = next((j for j, f in enumerate(folded) if f in NUMBER_HEADERS), None)
            e = next((j for j, f in enumerate(folded) if f in value_headers), None)
            if n is not None and e is not None:
                num_col, engr_col, at = n, e, i + 1
                recd_col = next((j for h in RECD_HEADERS for j, f in enumerate(folded)
                                 if f == h), None)
                break
            seen.extend(str(c).strip() for c in row if c is not None and str(c).strip())
        if num_col is None:
            shown = ", ".join(repr(s) for s in seen[:40])
            what = "an Engr" if value_headers == ENGR_HEADERS else repr(value_headers[0])
            raise ValueError(f"no header row with an RFI number and {what} column in the "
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
            recd = (_date(row[recd_col]) if recd_col is not None and recd_col < len(row)
                    else None)
            out.append(LogRow(i, number, key, engr, recd))
        return out
    finally:
        wb.close()


@dataclass(frozen=True)
class SubLogRow:
    row: int        # the sheet's row number (1-based)
    pair: LogPair   # (number as the log shows it, version, reopened)
    engr: str       # the Engr cell as text ("" when blank)

    @property
    def key(self) -> tuple[str, int | None]:
        """The pair's identity: the folded number and the version ("1 (reopened)" is 1)."""
        return fold_submittal_number(self.pair.number), self.pair.version


def read_submittal_log(path: Path, sheet: str = "Submittals") -> tuple[list[SubLogRow], int]:
    """`--kind submittal`: (every data row with a submittal number, sheet order; the count of
    rows holding something but no number). Header row: the first of the first
    HEADER_SCAN_ROWS rows holding a submittal number header (`log_reconcile`: "Submittal
    No." / "Submittal #" / "Submittal Number") and an Engr header; its version column
    ("version" / "rev" / "revision") must be there too. Versions read as `reconcile-log
    --kind submittal` reads them ("1 (reopened)" is 1; unreadable = None). ValueError: not
    a workbook, no such sheet, no such header row, no version column."""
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
        num_col = ver_col = engr_col = None
        at = 0
        for i, row in enumerate(rows):
            if i >= HEADER_SCAN_ROWS:
                break
            folded = [_fold(c) for c in row]
            n = next((j for j, f in enumerate(folded) if f in SUB_NUMBER_HEADERS), None)
            e = next((j for j, f in enumerate(folded) if f in ENGR_HEADERS), None)
            if n is not None and e is not None:
                ver_col = next((j for j, f in enumerate(folded) if f in SUB_VERSION_HEADERS),
                               None)
                if ver_col is None:
                    shown = ", ".join(repr(str(c).strip()) for c in row
                                      if c is not None and str(c).strip())
                    raise ValueError(f"no version column in the header row of sheet "
                                     f"{sheet!r} (headers seen: {shown})")
                num_col, engr_col, at = n, e, i + 1
                break
            seen.extend(str(c).strip() for c in row if c is not None and str(c).strip())
        if num_col is None:
            shown = ", ".join(repr(s) for s in seen[:40])
            raise ValueError(f"no header row with a submittal number and an Engr column in "
                             f"the first {HEADER_SCAN_ROWS} rows of sheet {sheet!r} "
                             f"(cells seen: {shown})")
        out: list[SubLogRow] = []
        no_number = 0
        for i, row in enumerate(rows, start=at + 1):  # Excel row numbers, after the header
            number = _text(row[num_col]) if num_col < len(row) else ""
            if not number:
                if any(_text(c) for c in row):
                    no_number += 1
                continue
            version, reopened = _log_version(row[ver_col] if ver_col < len(row) else None)
            engr = _text(row[engr_col]) if engr_col < len(row) else ""
            out.append(SubLogRow(i, LogPair(number, version, reopened), engr))
        return out, no_number
    finally:
        wb.close()


def log_pairs(rows: list[SubLogRow]) -> list[LogPair]:
    """One `LogPair` per pair of `rows` (first occurrence order), as
    `log_reconcile.classify_submittal_pairs` takes them."""
    out: dict[tuple, LogPair] = {}
    for r in rows:
        out.setdefault(r.key, r.pair)
    return list(out.values())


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


def _plan_cells(entries, people: list[dict], stored: dict[str, object],
                aliases: dict[str, str] | None, merge_rounds: bool, key: str) -> dict:
    """The Engr cells of `entries` = [(item id, label, log rows of that item)] against the
    people and the stored values ({item id: non-null value}): what to write and what is
    listed. Report entries name the item by its label under `key` ("rfi" / "submittal")."""
    labels = {str(p["id"]): pd.person_label(p) for p in people}
    status = {str(p["id"]): p.get("status") or "active" for p in people}
    blank = 0
    cell_failed: dict[str, list[dict]] = {k: [] for k in FAILED}
    tokens: dict[str, dict] = {}
    dup_conflicts: list[dict] = []
    merged: list[dict] = []
    conflicts: list[dict] = []
    same = 0
    writes: dict[str, list[str]] = {}
    numbers: dict[str, str] = {}
    inactive: Counter = Counter()

    for item_id, number, group in entries:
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
            cell_failed[m.result].append({key: number, "engr": text, "parts": parts})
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
            # review rounds with different teams: they wait for per-round rows
            dup_conflicts.append({key: number, "engr": texts,
                                  "rows": [r.row for r in group if r.engr.strip()]})
            continue
        if any(t != teams[0] for t in teams[1:]):
            if len(team) > pd.MAX_PERSONS_PER_VALUE:
                cell_failed["too_many"].append({key: number, "engr": "; ".join(texts),
                                                "parts": []})
                continue
            merged.append({key: number, "engr": texts,
                           "rows": [r.row for r in group if r.engr.strip()],
                           "team": _team_label(team, labels)})
        have = stored.get(item_id)
        if have is not None:
            have_ids = have if isinstance(have, list) else [have]
            if list(have_ids) == list(team):
                same += 1
            else:
                conflicts.append({key: number, "engr": texts[0],
                                  "log": _team_label(team, labels),
                                  "stored": _team_label(have_ids, labels)})
            continue
        writes[item_id] = list(team)
        numbers[item_id] = number
        for pid in team:
            if status.get(pid, "active") != "active":
                inactive[pid] += 1

    counts = {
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
    }
    lists = {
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
    return {"writes": writes, "numbers": numbers, "inactive": set(inactive),
            "counts": counts, "lists": lists}


def _pt_day(at) -> date | None:
    if at is None:
        return None
    if isinstance(at, datetime):
        return (at.astimezone(_PT) if at.tzinfo else at).date()
    return at


def _far(recd: date | None, received) -> bool:
    """A log row's Rec'd date more than RECD_TOLERANCE_DAYS from a round's Received (Pacific
    day); a blank on either side is never far."""
    day = _pt_day(received)
    return recd is not None and day is not None \
        and abs((recd - day).days) > RECD_TOLERANCE_DAYS


def _round_received(info: dict, view):
    """A listed round's Received by NYA: round 1's is the RFI's own."""
    return info.get("received") if view.round_no == 1 else view.received


def _iso_day(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _plan_round_rows(rfi_id: str, number: str, group: list[LogRow], info: dict,
                     stored: dict[str, object], late_values: bool,
                     out: dict) -> list[tuple[str, str, list[LogRow]]]:
    """Review rounds: an RFI with several listed rounds (`info["listed"]`, `RoundView`s in
    round order; `info["received"]` = round 1's Received). Its log rows ordered by Rec'd
    (blank last, ties in sheet order) map row i to listed round i. -> the cell entries
    [(row key, round label, [log row])]; what is listed instead goes into `out`'s lists
    (ROUND_LISTS)."""
    from backend.rfi_rounds import round_label

    listed = info["listed"]
    ordered = sorted(group, key=lambda r: (r.recd is None, r.recd or date.min, r.row))
    if len(ordered) > len(listed):
        out["moreLogRowsThanRounds"].append({
            "rfi": number, "rows": [r.row for r in ordered], "engr": [r.engr for r in ordered],
            "rounds": [round_label(number, v.round_no) for v in listed]})
        return []
    if len(ordered) == 1:
        row = ordered[0]
        current = next((v for v in listed if v.is_current), None)
        has_first = stored.get(rfi_id) is not None
        if has_first or current is None:
            out["singleRowMultiRound"].append({
                "rfi": number, "row": row.row, "engr": row.engr,
                "reason": ("round 1 holds a value" if has_first
                           else "the current round is not listed")})
            later = next((v for v in listed if v.round_no > 1), None)
            if late_values and has_first and later is not None:
                day = _pt_day(later.received)
                if row.recd is not None and day is not None and row.recd >= day:
                    out["lateValues"].append({
                        "rfi": round_label(number, 1), "row": row.row, "engr": row.engr,
                        "logRecd": _iso_day(row.recd),
                        "laterRound": round_label(number, later.round_no),
                        "laterRoundReceived": _iso_day(day)})
            return []
        pairs = [(row, current)]
    else:
        pairs = list(zip(ordered, listed))
    far = [{"rfi": round_label(number, v.round_no), "row": r.row, "engr": r.engr,
            "logRecd": _iso_day(r.recd),
            "roundReceived": _iso_day(_pt_day(_round_received(info, v)))}
           for r, v in pairs if _far(r.recd, _round_received(info, v))]
    if far:
        out["recdFarFromRound"].extend(far)
        return []
    used = {v.round_no for _r, v in pairs}
    out["roundsWithoutLogRow"].extend(round_label(number, v.round_no) for v in listed
                                      if v.round_no not in used)
    return [(v.key, round_label(number, v.round_no), [r]) for r, v in pairs]


def round_infos(store, project_id: str, rfi_ids) -> dict[str, dict]:
    """{rfi id: {"listed": [RoundView], "received": round 1's Received}} of the RFIs among
    `rfi_ids` with stored rounds (`store.rfi_round_ids`), from one bulk
    `store.rfi_round_inputs` read; RFIs listing round 1 alone are left out (their one row is
    the bare id, as today); a later round listed alone keeps its row key."""
    from backend.rfi_rounds import listed_rounds

    wanted = set(rfi_ids)
    ids = [i for i in store.rfi_round_ids(project_id) if i in wanted]
    out: dict[str, dict] = {}
    for rid, inputs in store.rfi_round_inputs(project_id, ids).items():
        listed = listed_rounds(rid, inputs.get("rounds") or ())
        # only round 1 listed: its row is the bare id, as today; anything else (two or
        # more rounds, a later round alone, none listed) maps through the round keys
        if [v.round_no for v in listed] != [1]:
            out[rid] = {"listed": listed, "received": inputs.get("receivedAt")}
    return out


def plan(rows: list[LogRow], marks: list[dict], people: list[dict],
         stored: dict[str, object], aliases: dict[str, str] | None = None,
         merge_rounds: bool = False, rounds: dict[str, dict] | None = None,
         late_values: bool = False) -> dict:
    """The backfill plan. `marks` = `store.rfi_marks` (id, number, deleted, ignored);
    `people` = `store.list_directory`; `stored` = {item id: stored non-null value} of the
    target column (round rows by row key). `rounds` (review rounds on, `rfi_rounds.enabled`;
    `round_infos`): the RFIs with two or more listed rounds; their log rows map to the rounds
    (`_plan_round_rows`), every other RFI is planned as before (one row in the app: several
    log rows = one cell, different teams listed unless `merge_rounds`). None = rounds off:
    today's plan exactly. -> {"writes": {item id: [person ids]}, "numbers": {item id:
    label}, "inactive": {person id}, "kind": "rfi", "report": JSON-able counts + lists
    (labels only)}."""
    by_key: dict[str, list[dict]] = {}
    for m in marks:
        by_key.setdefault(number_key(m["number"]), []).append(m)

    grouped: dict[str, list[LogRow]] = {}
    for r in rows:
        grouped.setdefault(r.key, []).append(r)

    not_found: list[str] = []
    not_listed: list[str] = []  # only void / draft / private / deleted RFIs
    several: list[str] = []
    entries: list[tuple[str, str, list[LogRow]]] = []
    round_lists: dict[str, list] = {k: [] for k in ROUND_LISTS}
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
        info = (rounds or {}).get(rfi["id"])
        if info is not None:
            entries.extend(_plan_round_rows(rfi["id"], rfi["number"] or shown, group, info,
                                            stored, late_values, round_lists))
            continue
        entries.append((rfi["id"], rfi["number"] or shown, group))
    cells = _plan_cells(entries, people, stored, aliases, merge_rounds, "rfi")

    report = {
        "rowsRead": len(rows),
        "rfiNumbers": len(grouped),
        "counts": {
            "rfisMatched": len(grouped) - len(not_found) - len(not_listed) - len(several),
            "notFound": len(not_found),
            "voidDraftPrivateOrDeleted": len(not_listed),
            "numberMatchesSeveralRfis": len(several),
            **cells["counts"],
        },
        "notFound": not_found,
        "voidDraftPrivateOrDeleted": not_listed,
        "numberMatchesSeveralRfis": several,
        **cells["lists"],
    }
    if rounds is not None:
        report["reviewRounds"] = True
        for k in ROUND_LISTS:
            if k != "lateValues" or late_values:
                report["counts"][k] = len(round_lists[k])
                report[k] = round_lists[k]
    return {"writes": cells["writes"], "numbers": cells["numbers"],
            "inactive": cells["inactive"], "kind": "rfi", "report": report}


def plan_submittals(rows: list[SubLogRow], classified: dict, people: list[dict],
                    stored: dict[str, object], aliases: dict[str, str] | None = None,
                    merge_rounds: bool = False, no_number: int = 0) -> dict:
    """`--kind submittal`: the plan per (number, version) pair. `classified` = {pair key:
    (class, [(row key, stored number)])} from `log_reconcile.classify_submittal_pairs`; only
    "in_all" pairs (a listed revision row) are written. "unexplained" and "bad_version" pairs
    are listed under `pairsUnexplained` / `versionUnreadable` (failing, as in reconcile-log:
    an Engr value is never dropped quietly); every other class is reported under `notListed`
    by reconcile-log's words (not failing); a pair listed in several submittals is
    `pairMatchesSeveralRows` (failing). Several log rows of one pair (a reopened round
    too) are its rounds, as RFI rounds. Same shape as `plan`, keyed by revision row key,
    labelled "03 30 00-12 rev 2"."""
    from backend.submittal_revisions import submittal_revision_label

    grouped: dict[tuple, list[SubLogRow]] = {}
    for r in rows:
        grouped.setdefault(r.key, []).append(r)
    not_listed: dict[str, list[str]] = {}
    unexplained: list[str] = []
    bad_version: list[str] = []
    several: list[str] = []
    entries: list[tuple[str, str, list[SubLogRow]]] = []
    for key, group in grouped.items():
        pair = group[0].pair
        cls, listed_rows = classified.get(key, ("unexplained", []))
        if cls == "unexplained":
            unexplained.append(pair_label(pair))
            continue
        if cls == "bad_version":
            bad_version.append(pair_label(pair))
            continue
        if cls != "in_all":
            not_listed.setdefault(SUB_WORDS[cls], []).append(pair_label(pair))
            continue
        if len(listed_rows) > 1:
            several.append(pair_label(pair))
            continue
        row_key, number = listed_rows[0]
        entries.append((row_key, submittal_revision_label(number, pair.version), group))
    cells = _plan_cells(entries, people, stored, aliases, merge_rounds, "submittal")
    unlisted = sum(len(v) for v in not_listed.values())
    report = {
        "rowsRead": len(rows),
        "logPairs": len(grouped),
        "counts": {
            "revisionRowsMatched": (len(grouped) - unlisted - len(unexplained)
                                    - len(bad_version) - len(several)),
            "noNumber": no_number,
            "notListed": unlisted,
            "pairsUnexplained": len(unexplained),
            "versionUnreadable": len(bad_version),
            "pairMatchesSeveralRows": len(several),
            **cells["counts"],
        },
        "notListed": not_listed,
        "pairsUnexplained": unexplained,
        "versionUnreadable": bad_version,
        "pairMatchesSeveralRows": several,
        **cells["lists"],
    }
    return {"writes": cells["writes"], "numbers": cells["numbers"],
            "inactive": cells["inactive"], "kind": "submittal", "report": report}


def listed(report: dict) -> bool:
    """Anything that makes the run exit 1."""
    c = report["counts"]
    return any(c.get(k) for k in ("conflictsStored", "conflictsDuplicateRows", "unmatched",
                                  "ambiguous", "tooMany", "numberMatchesSeveralRfis",
                                  "pairMatchesSeveralRows", "pairsUnexplained",
                                  "versionUnreadable", "moreLogRowsThanRounds",
                                  "recdFarFromRound")) \
        or bool(report.get("locked")) or bool(report.get("failed")) \
        or bool(report.get("viewsError")) \
        or bool(report.get("conflictsAtWrite")) or bool(report.get("stopped")) \
        or bool(report.get("auditFailed"))


# ------------------------------------------------------------------ the store

class NoColumn(Refused):
    """No such column (exit 2, unless `--create-column` creates it)."""


def find_column(store, project_id: str, wanted: str, kind: str = "rfi") -> dict:
    """The live project-scope Person column of item kind `kind` whose id is `wanted` or whose
    folded name is (NoColumn: none; Refused: several with that name). The RFI and the
    submittal "Engineer assigned" are two columns: one kind never finds the other's."""
    from backend import internal_columns as ic

    cols = [c for c in store.list_internal_columns(project_id, kind=kind)
            if c.get("archivedAt") is None and c.get("type") == "person"
            and c.get("scope") == "project" and ic.kind_of(c) == kind]
    hit = [c for c in cols if c["id"] == wanted]
    if not hit:
        hit = [c for c in cols if fold_name(c["name"]) == fold_name(wanted)]
    if len(hit) != 1:
        names = ", ".join(repr(c["name"]) for c in cols) or "none"
        noun = "project Person column" if kind == "rfi" else f"{kind} project Person column"
        if not hit:
            hint = (" (--create-column creates it)" if kind != "rfi" else "")
            raise NoColumn(f"no {noun} {wanted!r} (Person columns: {names}){hint}")
        raise Refused(f"several {noun}s {wanted!r} (Person columns: {names})")
    return hit[0]


def _with_column(columns, column: dict | None) -> tuple[list[dict] | None, str]:
    """`column` for one view: a view not listing its `nya:` key gets it appended last, shown;
    an existing listing is left alone (a hidden one stays hidden: someone chose that).
    `column` None (a dry run before it exists): every view would get it. -> (the new columns
    or None when the view is not changed, "added" | "current" | "listed (hidden)")."""
    from backend import internal_columns as ic
    from backend.store import normalize_view_columns

    if column is None:
        return None, "added"
    cols = normalize_view_columns(columns)
    key = ic.column_key(column["id"])
    at = next((c for c in cols if c["key"] == key), None)
    if at is not None:
        return None, ("current" if at["enabled"] else "listed (hidden)")
    cols.append(ic.nya_entry(column))
    for i, c in enumerate(cols, start=1):
        c["order"] = i
    return cols, "added"


def _view_label(view: dict) -> str:
    """A view by name and visibility only (never its id)."""
    return f"{view.get('name')} ({view.get('visibility')})"


def ensure_column(store, project_id: str, name: str, kind: str, *, confirm: bool,
                  by: str | None) -> tuple[dict | None, dict]:
    """`--create-column`: the `kind` Person column `name` (created when missing: Person,
    project scope, that kind, audited `internal_column_created` by the store as the app's
    create route), then added (shown) to every saved view of `kind` not listing it yet,
    shared and private, in ONE `update_views` (versioned; shared views audited
    `view_updated`); existing listings are left alone. Without `confirm` nothing is written:
    "would create" and the views that would change. Idempotent (a re-run writes no view).
    -> (column or None in a dry run before it exists, report part); `update_views` refused
    (a view changed or gone meanwhile, a view column refused) -> report `error` + `note`,
    no view written (the caller writes no cell, reports and audits)."""
    from backend import internal_columns as ic
    from backend.errors import DuplicateName, StaleView, ViewHasInternalColumns

    out: dict = {}
    try:
        column = find_column(store, project_id, name, kind)
        out["column"] = "exists"
    except NoColumn:
        column = None
        if not confirm:
            out["column"] = "would create"
        else:
            try:
                definition = ic.check_new_column({"name": name, "type": "person",
                                                  "scope": "project", "itemKind": kind})
                column, _ = store.create_internal_column(project_id, definition, by=by,
                                                         by_name=None)
            except (ic.InvalidColumn, DuplicateName, ValueError) as e:
                raise Refused(f"cannot create the {kind} Person column {name!r}: "
                              f"{_reason(e)}") from None
            out["column"] = "created"
    due: list[tuple[str, dict, int]] = []
    views: dict[str, object] = {}
    for v in store.list_all_views(project_id, kind):
        cols, state = _with_column(v.get("columns"), column)
        views[_view_label(v)] = state
        if cols is not None:
            due.append((v["id"], {"columns": cols}, v["version"]))
    out["views"] = views
    out["viewsDue"] = sum(1 for state in views.values() if state == "added")
    if confirm and due:
        try:
            store.update_views(project_id, due, by)
        except (StaleView, KeyError):
            out["error"] = "view_changed"
            out["note"] = "a view changed meanwhile; no view changed; run it again"
            return column, out
        except (ValueError, ViewHasInternalColumns) as e:
            out["error"] = "view_refused"
            # a ValueError names a code ("unknown_internal_column"); never print a view id
            why = _reason(e) if isinstance(e, ValueError) else type(e).__name__
            out["note"] = f"the views were not updated: {why}"[:300]
            return column, out
        out["viewsUpdated"] = len(due)
    return column, out


def _write_cell(store, project_id: str, column: dict, rfi_id: str, team: list[str],
                number: str, *, by: str, allow: bool, out: dict, kind: str = "rfi") -> None:
    """One planned cell through `set_internal_value` (from empty: expected version None; a
    cleared cell's tombstone version is taken from the conflict it answers), counted in `out`.
    `rfi_id` is the item id (a submittal revision row key for `kind` "submittal"); the audit
    names it as the app's value route does (`rfiNumber`, else `itemKind` + `itemNumber`)."""
    from backend.errors import CellLocked, InternalValueConflict
    from backend.store import PersonNotAssignable, UnknownPerson

    audit = {"column": column["id"], "columnName": column["name"], "view": None,
             "viewName": None, "rfi": rfi_id, "source": AUDIT_ACTION}
    if kind == "rfi":
        audit["rfiNumber"] = number
    else:
        audit.update({"itemKind": kind, "itemNumber": number})
    key = kind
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
            out["failed"].append({key: number, "error": type(e).__name__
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
    kind = the_plan.get("kind", "rfi")
    for start in range(0, len(items), BATCH):
        for rfi_id, team in items[start:start + BATCH]:
            _write_cell(store, project_id, column, rfi_id, team, the_plan["numbers"][rfi_id],
                        by=by, allow=allow, out=out, kind=kind)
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
    kind = the_plan.get("kind", "rfi")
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
                            by=by, allow=allow, out=out, kind=kind)
        except (KeyError, ValueError) as e:  # the column archived or gone: nothing more
            if isinstance(e, KeyError):
                reason = "column not found"
            elif str(e) == "archived":
                reason = "column archived"
            else:
                reason = _reason(e)
            out["failed"].extend({kind: numbers[i], "error": reason}
                                 for i, _ in items[start:])
            break
        except Exception as e:  # noqa: BLE001 - one batch lost; earlier ones are committed
            out["failed"].extend({kind: numbers[i], "error": _reason(e)} for i, _ in batch)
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


def audit_detail(column: dict, report: dict, result: dict, sheet: str, file_name: str,
                 kind: str = "rfi") -> dict:
    """The run's `engr_backfill` audit: the column, the file's name (no path), the counts and
    the listed items (RFI numbers / submittal revision labels only, capped)."""
    plural = "Rfis" if kind == "rfi" else "Submittals"
    out = {"column": column["id"], "columnName": column["name"], "file": file_name,
           "sheet": sheet, "rowsRead": report["rowsRead"], **report["counts"],
           "written": result["written"], "alreadySameAtWrite": result["alreadySame"],
           "conflictsAtWrite": _cap(result["conflicts"]), "locked": _cap(result["locked"]),
           "failed": len(result["failed"]),
           f"conflict{plural}": _cap([c[kind] for c in report["conflictsStored"]]
                                     + [c[kind] for c in report["conflictsDuplicateRows"]]),
           f"unmatched{plural}": _cap([c[kind] for c in report["unmatched"]])}
    if kind != "rfi":
        out["kind"] = kind
    return out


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


def run(store, settings, *, project: str, xlsx: str, sheet: str | None, column_name: str,
        confirm: bool, by: str | None, aliases: dict[str, str] | None = None,
        merge_rounds: bool = False, bulk: bool = True, kind: str = "rfi",
        create_column: bool = False, late_values: bool = False) -> int:
    from backend.item_kinds import enabled_kinds

    sheet = sheet or DEFAULT_SHEETS[kind]
    path = Path(xlsx)
    if not path.is_file():
        raise Refused(f"no file {xlsx!r}")
    no_number = 0
    try:
        if kind == "rfi":
            rows = read_log(path, sheet)
        else:
            rows, no_number = read_submittal_log(path, sheet)
    except ValueError as e:
        raise Refused(str(e)) from None
    proj = store.get_project(project)
    if proj is None:
        raise Refused(f"project {project!r} not found")
    if kind != "rfi" and kind not in enabled_kinds(proj):
        raise Refused(f"{kind}s are turned off for project {project!r}")
    db_line = f"database: {getattr(settings, 'pg_host', '?')} / {getattr(settings, 'pg_db', '?')}"
    setup = None
    if create_column:
        if confirm:
            print(db_line)  # before the first write
        column, setup = ensure_column(store, project, column_name, kind, confirm=confirm, by=by)
    else:
        column = find_column(store, project, column_name, kind)
    people = store.list_directory(project)
    stored = ({} if column is None else
              {c["rfiId"]: c["value"] for c in store.internal_column_values(project, column["id"])})
    if kind == "rfi":
        from backend import rfi_rounds

        marks = store.rfi_marks(project)
        rounds = None
        if rfi_rounds.enabled():
            keys = {r.key for r in rows}
            rounds = round_infos(store, project, (
                m["id"] for m in marks if not m["deleted"] and not m.get("ignored")
                and number_key(m["number"]) in keys))
        the_plan = plan(rows, marks, people, stored, aliases, merge_rounds, rounds,
                        late_values)
    else:
        from backend.log_reconcile import classify_submittal_pairs

        classified = {(fold_submittal_number(pair.number), pair.version): (cls, found)
                      for pair, cls, found in classify_submittal_pairs(store, project,
                                                                       log_pairs(rows))}
        the_plan = plan_submittals(rows, classified, people, stored, aliases, merge_rounds,
                                   no_number)
    report = {"column": column["name"] if column is not None else column_name, "sheet": sheet}
    if kind != "rfi":
        report["kind"] = kind
    if setup is not None:
        report["createColumn"] = setup
    report.update(the_plan["report"])
    if not confirm:
        report["dryRun"] = True
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1 if listed(report) else 0
    views_error = setup.get("error") if setup is not None else None
    if not create_column:
        print(db_line)
    progress = lambda done, total: _err(f"written {done} / {total}")  # noqa: E731
    mode = "bulk" if bulk else "per_cell"
    result = _new_result()
    stopped = None
    try:
        if views_error:
            pass  # the views were not updated: no cell is written either (run it again)
        elif bulk:
            write_bulk(store, project, column, the_plan, by=by, out=result,
                       run_info={"file": path.name, "sheet": sheet}, progress=progress)
        else:
            write(store, project, column, the_plan, by=by, progress=progress, out=result)
    except Exception as e:  # noqa: BLE001 - report and audit what was written, then exit 1
        stopped = _reason(e)
    # always: the run's audit row and the JSON report, also after an error
    detail = {**audit_detail(column, the_plan["report"], result, sheet, path.name, kind),
              "mode": mode}
    if setup is not None:
        detail["columnCreated"] = setup.get("column") == "created"
        detail["viewsUpdated"] = setup.get("viewsUpdated", 0)
        if views_error:
            detail["viewsError"] = views_error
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
    if views_error:
        report["viewsError"] = views_error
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
    p.add_argument("--xlsx", required=True, help="NYA's Excel RFI / submittal log")
    p.add_argument("--kind", choices=KINDS, default="rfi",
                   help="rfi (default; sheet RFIs) or submittal (sheet Submittals, one cell"
                        " per revision row)")
    p.add_argument("--sheet", default=None, help="default: RFIs / Submittals by --kind")
    p.add_argument("--column", default=DEFAULT_COLUMN,
                   help="the project Person column of that kind (name or id)")
    p.add_argument("--create-column", action="store_true",
                   help="--kind submittal: create the submittal Person column when missing and"
                        " list it in every saved submittal view")
    p.add_argument("--confirm", action="store_true", help="write (default: a dry run)")
    p.add_argument("--by", help="who acts (audit log; required with --confirm)")
    p.add_argument("--alias", action="append", default=[], metavar="FROM=TO",
                   help="rewrite a whole Engr token before matching (repeatable), e.g. AMa=AM")
    p.add_argument("--merge-rounds", action="store_true",
                   help="merge the teams of several log rows into one cell (default: list"
                        " them, unwritten); with review rounds on only for RFIs listed as one"
                        " row (never reopened)")
    p.add_argument("--late-values", action="store_true",
                   help="--kind rfi, review rounds on: also list round-1 cells that look like"
                        " a later round's (the log's one row received at/after round 2;"
                        " never moved)")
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
    if args.create_column and args.kind == "rfi":
        _err("--create-column needs --kind submittal")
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
                   merge_rounds=args.merge_rounds, bulk=args.bulk, kind=args.kind,
                   create_column=args.create_column, late_values=args.late_values)
    except Refused as e:
        _err(str(e))
        return 2
    finally:
        if pool is not None:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
