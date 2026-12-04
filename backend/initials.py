"""Project member initials (pure, no I/O).

Default initials come from the display name: the first letter of each name part, uppercase,
at most 3 letters (with 4+ parts: the first two parts and the last). Only the letters A-Z count:
accented letters fold to their base letter ("É" -> "E"), digits, punctuation and letters with no
A-Z base are dropped, and a part left with no letters is ignored (project names are English).

Initials are unique per project, case-insensitively. On a conflict the default is extended with
the next letters of the LAST name part (ES -> ESI -> ESIO, never past MAX_LENGTH letters), then
with a number (ES2, ES3, ...), shortening the letters so the whole value stays within
MAX_LENGTH characters (MEH9 -> ME10 -> M100). Automatic values may therefore hold digits;
initials typed by a person are 1-MAX_LENGTH letters A-Z.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

MAX_LENGTH = 4
MAX_DEFAULT_LETTERS = 3
INITIALS_TAKEN = "initials_taken"
_MANUAL_RE = re.compile(r"^[A-Z]{1,%d}$" % MAX_LENGTH)


def _letters(word: str) -> str:
    folded = unicodedata.normalize("NFKD", word)
    return "".join(c for c in folded if "a" <= c.lower() <= "z" and c.isascii()).upper()


def name_parts(name: str | None) -> list[str]:
    """The name's parts as uppercase A-Z letters; parts with no letters dropped."""
    return [p for p in (_letters(w) for w in str(name or "").split()) if p]


def default_initials(name: str | None) -> str:
    """"Eleanor Siow" -> "ES"; "" when the name has no letters."""
    parts = name_parts(name)
    if len(parts) > MAX_DEFAULT_LETTERS:
        parts = parts[:MAX_DEFAULT_LETTERS - 1] + parts[-1:]
    return "".join(p[0] for p in parts)


def unique_initials(name: str | None, taken: Iterable[str | None]) -> str:
    """The default initials for `name`, extended until they are not in `taken` (any case).
    "" when the name has no letters."""
    base = default_initials(name)
    if not base:
        return ""
    used = {t.upper() for t in taken if t}
    if base not in used:
        return base
    candidate = base
    for letter in name_parts(name)[-1][1:]:
        candidate += letter
        if len(candidate) > MAX_LENGTH:
            break
        if candidate not in used:
            return candidate
    n = 2
    while True:
        digits = str(n)
        keep = MAX_LENGTH - len(digits)  # the letters kept so the value stays <= MAX_LENGTH
        if keep < 1:
            return ""  # 999 numbered variants of one default taken: leave it to a person
        candidate = base[:keep] + digits
        if candidate not in used:
            return candidate
        n += 1


def check_initials(value) -> str:
    """Initials a person typed: trimmed, uppercased, 1-MAX_LENGTH letters A-Z, else ValueError."""
    text = str(value or "").strip().upper()
    if not _MANUAL_RE.match(text):
        raise ValueError(f"initials must be 1 to {MAX_LENGTH} letters A-Z")
    return text
