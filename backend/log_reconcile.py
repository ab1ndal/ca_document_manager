"""Reconcile NYA's Excel RFI log with the app (spec Revision 1, R8.3, rollout gate step 3):
every RFI number in the log must be in the app's All group or explained (not in ACC, never
with the NYA account, deleted in ACC). Reads the store only; the CLI is
`python -m backend.snapshot_cli reconcile-log`."""
from __future__ import annotations

import re
from pathlib import Path

from backend.store import VIEW_GROUPS, number_key

# header spellings (folded) of the RFI number column
NUMBER_HEADERS = ("rfi #", "rfi no", "rfi number")
HEADER_SCAN_ROWS = 50  # logs keep title / tally rows above the header
CLASSES = ("in_all", "not_in_acc", "never_with_nya", "gone_from_acc", "unexplained")
# each class as the CLI prints it
WORDS = {"in_all": "in All", "not_in_acc": "not in ACC",
         "never_with_nya": "never with NYA account", "gone_from_acc": "gone from ACC",
         "unexplained": "unexplained"}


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
        known: set[str] = set()
        for row in rows:  # continues after the header row
            if col >= len(row) or row[col] is None:
                continue
            key = number_key(_number_text(row[col]))
            if key and key not in known:
                known.add(key)
                out.append(key)
        return out
    finally:
        wb.close()


def reconcile(store, project_id: str, numbers: list[str]) -> dict:
    """Classify each log number (given order) by the project's stored rows with that number
    (`number_key`): in_all = a live, in-scope, NYA-marked, grouped row (the All group);
    else unexplained = a marked live row not in All (scope narrowed it, or not grouped
    yet); else gone_from_acc = a marked row deleted in ACC; else never_with_nya = stored,
    never marked; no stored row -> not_in_acc."""
    by_number: dict[str, list[dict]] = {}
    for m in store.rfi_marks(project_id):
        by_number.setdefault(number_key(m["number"]), []).append(m)
    groups = set(VIEW_GROUPS.values())
    out: dict[str, list[str]] = {c: [] for c in CLASSES}
    for n in numbers:
        rows = by_number.get(number_key(n), [])
        marked = [m for m in rows if m["marked"]]
        if not rows:
            cls = "not_in_acc"
        elif any(not m["deleted"] and m["inScope"] and m["viewGroup"] in groups
                 for m in marked):
            cls = "in_all"
        elif any(not m["deleted"] for m in marked):
            cls = "unexplained"
        elif marked:
            cls = "gone_from_acc"
        else:
            cls = "never_with_nya"
        out[cls].append(n)
    return out
