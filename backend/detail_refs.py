"""Drawing detail references in an RFI's text (pure, no I/O; spec
docs/superpowers/specs/2026-12-11-autofill-columns-design.md, "Detail reference scan").

A reference is `<detail>/<sheet>` as written ("6/S7.236", "17B/S7.221", "D/S7.207",
"3/A8.52.01", "17F/S.206" stays a typo): a detail of a digit then up to 3 digits / capitals, or
one capital; a sheet of 1-2 letters, an optional "." / "-", a digit, then digits, capitals and
dots. Spaces around the "/" are dropped, one trailing "." / "," / ";" / ":" / ")" too. Dates,
"N/A", "and/or", "INC2/INC3", "w/ S7.2", fractions and URLs never match (golden tests). Sources:
title, question, submitted responses, the official response; never drafts."""
from __future__ import annotations

import logging
import re
from datetime import datetime

from backend.inc3_log import plain_text
from backend.rfi_columns import parse_ts

log = logging.getLogger(__name__)

MAX_VALUE = 500  # the Text column limit (`internal_columns.MAX_TEXT`)
SEPARATOR = "; "
# left: not inside a word, a path or a URL; right: no word, "/" or "." continues it (a trailing
# "." is matched and dropped below, so a sentence end still counts)
_REF = re.compile(r"(?<![\w/.:\-])(\d[0-9A-Z]{0,3}|[A-Z])\s*/\s*([A-Za-z]{1,2}[.\-]?\d[0-9A-Z.]*)"
                  r"(?![\w/])")
_TRAILING = ".,;:)"


def find_refs(text) -> list[str]:
    """Every reference in `text` in order (duplicates kept), cleaned as written."""
    out = []
    for m in _REF.finditer(str(text or "")):
        sheet = m.group(2)
        if sheet[-1] in _TRAILING:
            sheet = sheet[:-1]
        if not sheet or not any(c.isdigit() for c in sheet):
            continue
        out.append(f"{m.group(1)}/{sheet}")
    return out


def _in(at, start: datetime | None, end: datetime | None) -> bool:
    try:
        t = parse_ts(at) if at else None
    except (TypeError, ValueError):
        t = None
    if t is None:
        return start is None and end is None
    return (start is None or t >= start) and (end is None or t < end)


def scan(data: dict, *, start: datetime | None = None, end: datetime | None = None,
         official: bool = True) -> list[str]:
    """The distinct references of one row, first appearance first: title, question, every
    submitted response created in `[start, end)` (a review round's window; None = open), the
    official response when `official` (the current round row only). Never draft responses."""
    data = data or {}
    texts = [data.get("title"), plain_text(data.get("question"))]
    for r in data.get("responses") or []:
        if (isinstance(r, dict) and str(r.get("state") or "").lower() == "submitted"
                and _in(r.get("createdAt"), start, end)):
            texts.append(plain_text(r.get("text")))
    if official:
        texts.append(plain_text(data.get("officialResponse")))
    return list(dict.fromkeys(ref for t in texts for ref in find_refs(t)))


def value(refs: list[str], limit: int = MAX_VALUE) -> str | None:
    """The cell text: `refs` joined "; "; whole references up to `limit` characters (a WARNING
    when some are left out); None when there are none."""
    out: list[str] = []
    size = 0
    for ref in refs:
        add = len(ref) + (len(SEPARATOR) if out else 0)
        if size + add > limit:
            log.warning("detail references cut at %d characters: %d of %d kept", limit,
                        len(out), len(refs))
            break
        out.append(ref)
        size += add
    return SEPARATOR.join(out) or None


def fold(ref: str) -> str:
    """A reference for the loose comparison of suggestions: case and whitespace ignored
    ("6 / s7.236" = "6/S7.236")."""
    return re.sub(r"\s+", "", str(ref or "")).casefold()


def present(cell_text) -> set[str]:
    """The folded references a cell already holds: the ones the scan finds in it (whatever
    separates them) plus every ";" / "," / line separated part as typed."""
    text = str(cell_text or "")
    parts = [p for p in re.split(r"[;,\n]+", text) if p.strip()]
    return {fold(r) for r in find_refs(text)} | {fold(p) for p in parts}
