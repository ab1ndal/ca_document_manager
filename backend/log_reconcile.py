"""Reconcile NYA's Excel RFI log with the app (spec Revision 1, R8.3, rollout gate step 3):
every RFI number in the log must be in the app's All group or explained (not in ACC, never
with the NYA account as proven by a current activity log, deleted in ACC, draft, void or private).
Reads the store only; the CLI is `python -m backend.snapshot_cli reconcile-log`.

Submittals (`--kind submittal`, per revision): every (submittal number, version) pair of the
log's Submittals sheet is a revision row of the All group or explained (`reconcile_submittals`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from backend.store import VIEW_GROUPS, number_key

# header spellings (folded) of the RFI number column
NUMBER_HEADERS = ("rfi #", "rfi no", "rfi number")
HEADER_SCAN_ROWS = 50  # logs keep title / tally rows above the header
CLASSES = ("in_all", "not_in_acc", "never_with_nya", "gone_from_acc", "draft_void_or_private",
           "unexplained")
# each class as the CLI prints it
WORDS = {"in_all": "in All", "not_in_acc": "not in ACC",
         "never_with_nya": "never with NYA account", "gone_from_acc": "gone from ACC",
         "draft_void_or_private": "draft, void or private", "unexplained": "unexplained"}


def _fold(value) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[.:]", "", str(value or ""))).strip().lower()


def _number_text(value) -> str:
    """A log cell as an RFI number: integral floats without ".0"; text keeps its first
    token ("5209 reopened" -> "5209", "3112\\nreturned" -> "3112")."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    parts = str(value).split()
    return parts[0] if parts else ""


def read_log_numbers(path: Path, sheet: str = "RFIs") -> list[str]:
    """RFI numbers (`store.number_key`, first occurrence order, no repeats) from the column
    whose header folds to "rfi #" / "rfi no" / "rfi number" (first match within the first
    HEADER_SCAN_ROWS rows); blank cells skipped. No such sheet or header -> ValueError (the
    header case names the headers seen)."""
    out: list[str] = []
    known: set[str] = set()
    for key in read_log_rows(path, sheet):
        if key not in known:
            known.add(key)
            out.append(key)
    return out


def read_log_rows(path: Path, sheet: str = "RFIs") -> list[str]:
    """Every log row's RFI number (`store.number_key`) in sheet order, repeats kept: several
    rows of one number are its review rounds (NYA's log adds a row when an RFI comes back),
    oldest first. Same header rules and errors as `read_log_numbers`."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(path), read_only=True, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            raise ValueError(f"no sheet {sheet!r} (sheets: {', '.join(wb.sheetnames)})")
        rows = wb[sheet].iter_rows(values_only=True)
        seen: list[str] = []
        col = None
        for i, row in enumerate(rows):
            if i >= HEADER_SCAN_ROWS:
                break
            for j, cell in enumerate(row):
                if cell is None or str(cell).strip() == "":
                    continue
                if _fold(cell) in NUMBER_HEADERS:
                    col = j
                    break
                seen.append(str(cell).strip())
            if col is not None:
                break
        if col is None:
            shown = ", ".join(repr(s) for s in seen[:40])
            raise ValueError(f"no RFI number column in sheet {sheet!r} (headers seen: {shown})")
        out: list[str] = []
        for row in rows:  # continues after the header row
            if col >= len(row) or row[col] is None:
                continue
            key = number_key(_number_text(row[col]))
            if key:
                out.append(key)
        return out
    finally:
        wb.close()


# review rounds (`rfi_rounds`): (number, round) pairs of numbers the log lists more than once
ROUND_CLASSES = ("round_listed", "round_not_split", "nya_not_party_in_round",
                 "no_reopen_in_acc", "round_not_in_log")
ROUND_WORDS = {"round_listed": "round listed",
               "round_not_split": "round not split yet (history not read)",
               "nya_not_party_in_round": "NYA not a party in that round",
               "no_reopen_in_acc": "no reopen in ACC (an extra log row in one round)",
               "round_not_in_log": "round in the app, not in the log"}


def reconcile_rounds(store, project_id: str, rows: list[str]) -> dict[str, list[str]]:
    """The (number, round) pairs: a number's log rows (sheet order = oldest first) are its
    rounds 1, 2, ...; each pair from round 2 on is a listed round row of that RFI
    (`round_listed`), or explained: the RFI's activity log is not read / old format so the
    reopen is not split yet (`round_not_split`), the round is stored without NYA's mark
    (`nya_not_party_in_round`), or its log shows no such reopen (`no_reopen_in_acc`). A
    listed round the log has no row for is `round_not_in_log`. Labels ("4487.1 (reopened)"),
    never ids; numbers whose stored RFI is not in the All group are the RFI pass's business
    (`reconcile`), left out here. Informational: never an exit code."""
    from backend import rfi_rounds

    count: dict[str, int] = {}
    for n in rows:
        count[n] = count.get(n, 0) + 1
    by_number: dict[str, list[dict]] = {}
    for m in store.rfi_marks(project_id):
        if m.get("marked") and not m.get("deleted") and not m.get("ignored"):
            by_number.setdefault(number_key(m["number"]), []).append(m)
    want = {m["id"]: n for n, ms in by_number.items() if n in count for m in ms
            if len(ms) == 1}  # a number on several RFIs: no pairing, the RFI pass lists it
    ids = sorted(want)
    inputs: dict = {}
    for i in range(0, len(ids), 500):  # data + log per RFI: bounded reads
        inputs.update(store.rfi_round_inputs(project_id, ids[i:i + 500]))
    out: dict[str, list[str]] = {c: [] for c in ROUND_CLASSES}
    for rid, key in sorted(want.items(), key=lambda kv: kv[1]):
        inp = inputs.get(rid) or {}
        number = str((inp.get("data") or {}).get("customIdentifier") or key)
        stored = {r.round_no: r for r in inp.get("rounds") or ()}
        listed = {v.round_no for v in rfi_rounds.listed_rounds(rid, list(stored.values()))}
        logged = count.get(key, 0)
        for n in range(2, max(logged, max(listed, default=1)) + 1):
            label = rfi_rounds.round_label(number, n)
            if n > logged:
                out["round_not_in_log"].append(label)
            elif n in listed:
                out["round_listed"].append(label)
            elif n in stored:
                out["nya_not_party_in_round"].append(label)
            elif not inp.get("logCurrent"):
                out["round_not_split"].append(label)
            else:
                out["no_reopen_in_acc"].append(label)
    return out


def _never_with_nya(store, project_id: str, ids: set[str]) -> set[str]:
    """The unmarked `ids` proven never with the NYA account: the stored activity log is
    current (`activity_signature` of the stored row, not stale nor old-format), the current
    received rule finds no entry in it (`received_at` is None) and does not hold on the
    current data. Anything unproven (log unread/stale, rule unusable, the rule holds but the
    row is unmarked) is left out, so the caller counts it unexplained: a broken or
    incomplete mark must fail the gate, never pass as "never with NYA"."""
    from backend.activity import activity_signature
    from backend.conditions.model import CompileError
    from backend.conditions.history import compile_received, received_at
    from backend.conditions.project import context, received_definition

    if not ids:
        return set()
    defn = received_definition(store, project_id)
    compiled = compile_received(defn, context(store, project_id))
    if isinstance(compiled, CompileError):
        return set()
    rows = store.get_rfis(project_id, ids)
    sigs = store.get_history_signatures(project_id, list(rows))
    out: set[str] = set()
    for rid, row in rows.items():
        want = activity_signature(row.data)
        have = sigs.get(rid, (None, None))[0]
        if not want or have != want:
            continue
        log = store.get_rfi_history(project_id, rid).get("activity")
        if log is None or received_at(log, compiled) is not None:
            continue
        if compiled.matches(row.data):
            continue
        out.add(rid)
    return out


def reconcile(store, project_id: str, numbers: list[str]) -> dict:
    """Classify each log number (given order) by the project's stored rows with that number
    (`number_key`): in_all = a live, in-scope, NYA-marked, grouped row (the All group);
    else unexplained = a marked live row not in All (scope narrowed it, or not grouped
    yet); else gone_from_acc = a marked row deleted in ACC; else never_with_nya = stored,
    never marked, and every such row proven so (`_never_with_nya`: current activity log,
    the received rule matches neither the log nor the current data); an unproven unmarked
    row is unexplained; no stored row -> not_in_acc. Ignored rows (`rfi_marks` "ignored":
    draft/void or history-inaccessible, Revision 2) are left out first; a number whose only stored
    rows are ignored -> draft_void_or_private."""
    by_number: dict[str, list[dict]] = {}
    for m in store.rfi_marks(project_id):
        by_number.setdefault(number_key(m["number"]), []).append(m)
    groups = set(VIEW_GROUPS.values())
    stored_of = {n: by_number.get(number_key(n), []) for n in numbers}
    rows_of = {n: [m for m in stored if not m.get("ignored")] for n, stored in stored_of.items()}
    unmarked = {m["id"] for n in numbers for m in rows_of[n]
                if not any(x["marked"] for x in rows_of[n])}
    proven = _never_with_nya(store, project_id, unmarked)
    out: dict[str, list[str]] = {c: [] for c in CLASSES}
    for n in numbers:
        rows = rows_of[n]
        marked = [m for m in rows if m["marked"]]
        if not rows:
            cls = "draft_void_or_private" if stored_of[n] else "not_in_acc"
        elif any(not m["deleted"] and m["inScope"] and m["viewGroup"] in groups
                 for m in marked):
            cls = "in_all"
        elif any(not m["deleted"] for m in marked):
            cls = "unexplained"
        elif marked:
            cls = "gone_from_acc"
        elif all(m["id"] in proven for m in rows):
            cls = "never_with_nya"
        else:
            cls = "unexplained"
        out[cls].append(n)
    return out


# ====================================================================== submittals (per revision)

# header spellings (folded) of the submittal number and version columns
SUB_NUMBER_HEADERS = ("submittal no", "submittal #", "submittal number")
SUB_VERSION_HEADERS = ("version", "rev", "revision")
SUB_CLASSES = ("in_all", "not_in_acc", "unofficial_number", "revision_not_read",
               "nya_not_party", "void_draft_or_private", "bad_version", "unexplained")
SUB_WORDS = {"in_all": "in All",
             "not_in_acc": "not in ACC (never synced, or deleted there)",
             "unofficial_number": "unofficial number",
             "revision_not_read": "revision not read yet",
             "nya_not_party": "NYA not a party in that revision (ball history unknown)",
             "void_draft_or_private": "void, draft or private",
             "bad_version": "version unreadable",
             "unexplained": "unexplained"}
SUB_FAILING = ("bad_version", "unexplained")  # exit 1 when any pair lands here
_VERSION = re.compile(r"(\d+)(?:\.0+)?(\s*\(\s*reopened\s*\))?", re.IGNORECASE)


@dataclass(frozen=True)
class LogPair:
    number: str            # as the log shows it (stripped)
    version: int | None    # None: blank or unreadable
    reopened: bool = False


def fold_submittal_number(value) -> str:
    """One fold for submittal numbers: case and inner whitespace ("03 30 00-12")."""
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _cell_text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _log_version(value) -> tuple[int | None, bool]:
    """(version, reopened) of a log cell: 0, 1.0, "2", "0 (reopened)" -> 0, 1, 2, 0."""
    if value is None or isinstance(value, bool):
        return None, False
    if isinstance(value, int):
        return (value, False) if value >= 0 else (None, False)
    if isinstance(value, float):
        return (int(value), False) if value.is_integer() and value >= 0 else (None, False)
    m = _VERSION.fullmatch(str(value).strip())
    if m is None:
        return None, False
    return int(m.group(1)), bool(m.group(2))


def read_log_pairs(path: Path, sheet: str = "Submittals") -> list[LogPair]:
    """(number, version) pairs of the log's submittal sheet, first occurrence order, no
    repeats (a reopened row and another row of the same pair are one pair, `reopened` kept).
    The header row: the first within HEADER_SCAN_ROWS holding a number header (folded:
    "submittal no" / "submittal #" / "submittal number"); its version column folds to
    "version" / "rev" / "revision". Blank numbers are skipped. No such sheet, number or
    version header -> ValueError naming what is missing and the headers seen."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(path), read_only=True, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            raise ValueError(f"no sheet {sheet!r} (sheets: {', '.join(wb.sheetnames)})")
        rows = wb[sheet].iter_rows(values_only=True)
        seen: list[str] = []
        num_col = ver_col = None
        for i, row in enumerate(rows):
            if i >= HEADER_SCAN_ROWS:
                break
            folded = [_fold(c) for c in row]
            if any(f in SUB_NUMBER_HEADERS for f in folded):
                num_col = next(j for j, f in enumerate(folded) if f in SUB_NUMBER_HEADERS)
                ver_col = next((j for j, f in enumerate(folded) if f in SUB_VERSION_HEADERS),
                               None)
                if ver_col is None:
                    shown = ", ".join(repr(str(c).strip()) for c in row
                                      if c is not None and str(c).strip())
                    raise ValueError(f"no version column in sheet {sheet!r} "
                                     f"(headers seen: {shown})")
                break
            seen.extend(str(c).strip() for c in row if c is not None and str(c).strip())
        if num_col is None:
            shown = ", ".join(repr(s) for s in seen[:40])
            raise ValueError(f"no submittal number column in sheet {sheet!r} "
                             f"(headers seen: {shown})")
        order: list[tuple[str, int | None]] = []
        pairs: dict[tuple[str, int | None], LogPair] = {}
        for row in rows:  # continues after the header row
            number = _cell_text(row[num_col]) if num_col < len(row) else ""
            if not number:
                continue
            version, reopened = _log_version(row[ver_col] if ver_col < len(row) else None)
            key = (fold_submittal_number(number), version)
            got = pairs.get(key)
            if got is None:
                order.append(key)
                pairs[key] = LogPair(number, version, reopened)
            elif reopened and not got.reopened:
                pairs[key] = LogPair(got.number, got.version, True)
        return [pairs[k] for k in order]
    finally:
        wb.close()


def pair_label(pair: LogPair) -> str:
    """How the report names a pair: "03 30 00-12 rev 2" (never a key or id)."""
    from backend.submittal_revisions import submittal_revision_label

    if pair.version is None:
        return f"{pair.number} (version unreadable)"
    return submittal_revision_label(pair.number, pair.version)


def _sub_item_class(item, derived: dict, marks: dict, version: int, nya,
                    groups: set) -> str:
    from backend import submittal_revisions
    from backend.sync_submittals import merged_parties

    row = marks.get(version)
    # the current revision as the sync sets it (a stored revision above the listed one counts)
    current, _ = submittal_revisions.current_revision(item.revision, derived.get("revisions"))
    is_current = bool(row["is_current"]) if row is not None else version == current
    if submittal_revisions.row_ignored(item.state, item.inaccessible_at is not None,
                                       is_current):
        return "void_draft_or_private"
    if row is None:
        if not item.has_detail or version > current:
            return "revision_not_read"
        return "unexplained"
    if row.get("nya_first_seen_at") is not None:
        return ("in_all" if item.in_scope and row.get("view_group") in groups
                else "unexplained")
    parties = merged_parties(derived.get("parties") or [], derived.get("revisions"),
                             derived.get("parties") or [])
    took = submittal_revisions.took_part_in(version, current, parties,
                                            derived.get("revisions"), item.data, nya)
    return "unexplained" if took else "nya_not_party"


def classify_submittal_pairs(store, project_id: str, pairs: list[LogPair]
                             ) -> list[tuple[LogPair, str, list[tuple[str, str]]]]:
    """Per log pair (given order): `(pair, class, listed)` with class in `SUB_CLASSES` by the
    stored items with that number (`fold_submittal_number`) and their revision rows, and
    `listed` = `[(row key, stored number)]` of the items whose revision row is in the All
    group (non-empty only for "in_all"; more than one when several items share the number).
    One read of the items (`submittal_rederive_rows`, deleted ones left out: "not in ACC"
    covers deleted there) and one of the revision rows. Shared by `reconcile_submittals` and
    `engr_backfill_cli --kind submittal`."""
    from backend import submittal_parties
    from backend.submittal_revisions import row_key

    items = store.submittal_rederive_rows(project_id)
    marks = store.submittal_revision_marks(project_id, [item.id for item, _ in items])
    by_number: dict[str, list] = {}
    for item, derived in items:
        by_number.setdefault(fold_submittal_number(item.number), []).append(
            (item, derived or {}))
    nya = submittal_parties.stored_nya_parties(store, project_id)
    groups = set(VIEW_GROUPS.values())
    out: list[tuple[LogPair, str, list[tuple[str, str]]]] = []
    for pair in pairs:
        folded = fold_submittal_number(pair.number)
        listed: list[tuple[str, str]] = []
        if not folded or not any(ch.isdigit() for ch in folded):
            cls = "unofficial_number"
        elif pair.version is None:
            cls = "bad_version"
        elif folded not in by_number:
            cls = "not_in_acc"
        else:
            found = []
            for item, derived in by_number[folded]:
                c = _sub_item_class(item, derived, marks.get(item.id) or {}, pair.version,
                                    nya, groups)
                found.append(c)
                if c == "in_all":
                    listed.append((row_key(item.id, pair.version), item.number or pair.number))
            cls = ("in_all" if "in_all" in found
                   else "unexplained" if "unexplained" in found else found[0])
        out.append((pair, cls, listed))
    return out


def reconcile_submittals(store, project_id: str, pairs: list[LogPair]) -> dict:
    """`{class: [label]}` (`SUB_CLASSES`, labels by `pair_label`, the log's order) of each
    log pair (`classify_submittal_pairs`)."""
    out: dict[str, list[str]] = {c: [] for c in SUB_CLASSES}
    for pair, cls, _listed in classify_submittal_pairs(store, project_id, pairs):
        out[cls].append(pair_label(pair))
    return out
