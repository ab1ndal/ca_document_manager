"""Cleaning rules of the one-time INC 3 log backfill (`log_text_import_cli`), pure: one log
cell's text -> the value to store, or a problem (listed, never written). The rules were agreed
column by column (`docs/superpowers/specs/2026-12-11-inc3-log-backfill-mapping.md`); a mapping
file names one rule per log column by its id (`CLEANERS`)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.detail_refs import fold


@dataclass(frozen=True)
class Cleaned:
    value: object = None           # None with no problem = a blank cell (nothing to write)
    problem: str | None = None     # listed, not written
    notes: list[str] = field(default_factory=list)  # written, but named in the report


_PARTS = re.compile(r"[\r\n;]+")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_YES, _NO = {"y", "yes"}, {"n", "no"}
# Drawing / Spec Impact
_MARKER = re.compile(r"^(?:BB\s+Studio|Studio|BB)\s*:\s*", re.IGNORECASE)
_PDF_DATED = re.compile(r"_\d{6}(?:-\d+)?(?:\s*\(\d+\))?\.pdf$", re.IGNORECASE)
_PDF = re.compile(r"\.pdf$", re.IGNORECASE)
_ANSWERS = {"yes": "Yes", "drawing": "Drawing", "written nma": "Written NMA"}
# a sheet number ("S7.236", "A8.52.01-3", "S-501"), optionally a detail before it ("3/S-501")
_DRAWING_REF = re.compile(r"^(?:\w{1,4}\s*/\s*)?[A-Za-z]{1,3}[-.]?\d[\w.\-]*$")


def _lines(text: str) -> list[str]:
    return [p.strip() for p in _PARTS.split(text) if p.strip()]


def _distinct(parts: list[str]) -> list[str]:
    out: list[str] = []
    for p in parts:
        if fold(p) not in {fold(o) for o in out}:
            out.append(p)
    return out


def _text(raw: str, column: dict) -> Cleaned:
    return Cleaned("; ".join(_lines(raw)))


def _notes(raw: str, column: dict) -> Cleaned:
    return Cleaned(raw.strip())


def _number(raw: str, column: dict) -> Cleaned:
    t = raw.strip()
    if not _NUMBER.match(t):
        return Cleaned(problem="not_a_number")
    n = float(t)
    return Cleaned(int(n) if n.is_integer() else n)


def _yes_no(raw: str, column: dict) -> Cleaned:
    t = raw.strip().casefold()
    if t in _YES:
        return Cleaned(True)
    if t in _NO:
        return Cleaned(False)
    return Cleaned(problem="not_yes_no")


def _choice(raw: str, column: dict) -> Cleaned:
    t = raw.strip().casefold()
    for o in column.get("options") or []:
        if not o.get("retired") and str(o.get("label") or "").strip().casefold() == t:
            return Cleaned(o["id"])
    return Cleaned(problem="no_option")


def _seq(raw: str, column: dict) -> Cleaned:
    items = [i.strip() for i in raw.split(",") if i.strip()]
    return Cleaned(", ".join("All" if i.casefold() == "all" else i for i in items))


def _drawing_impact(raw: str, column: dict) -> Cleaned:
    parts, notes = [], []
    for p in _lines(raw):
        p = _MARKER.sub("", p)
        p = _PDF.sub("", _PDF_DATED.sub("", p)).strip().rstrip(".").strip()
        if not p:
            continue
        answer = _ANSWERS.get(" ".join(p.split()).casefold())
        if answer:
            p = answer
        elif not _DRAWING_REF.match(p):
            notes.append(p)
        parts.append(p)
    parts = _distinct(parts)
    return Cleaned("; ".join(parts), notes=[n for n in notes if n in parts])


CLEANERS = {
    "text": _text, "detail_ref": _text, "notes": _notes, "number": _number,
    "yes_no": _yes_no, "choice": _choice, "seq": _seq, "drawing_impact": _drawing_impact,
}
# the column types each rule writes into
TYPES = {
    "text": ("text",), "detail_ref": ("text",), "seq": ("text",), "drawing_impact": ("text",),
    "notes": ("notes",), "number": ("number",), "yes_no": ("yesno",), "choice": ("choice",),
}
# rules whose values from several log rows of one cell are joined "; " (the others must agree)
JOINED = {"text", "detail_ref", "seq", "drawing_impact"}


def clean(rule: str, raw: str, column: dict) -> Cleaned:
    """One log cell's text cleaned by `rule` (a CLEANERS id; else ValueError). A blank cell
    -> Cleaned() (no value, no problem)."""
    try:
        fn = CLEANERS[rule]
    except KeyError:
        raise ValueError(f"unknown cleaning {rule!r} (known: {', '.join(CLEANERS)})") from None
    if not str(raw or "").strip():
        return Cleaned()
    got = fn(str(raw), column)
    if got.problem is None and got.value in ("", None):
        return Cleaned()
    return got
