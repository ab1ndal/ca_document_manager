"""Increment classifier (pure, no I/O).

Decides whether an RFI belongs to increment N (1-6) from four evidence sources:
the RFI type name, the Increment dropdown, and loose INC tags in the title and question.
`classify` turns the evidence into a tier: "high" (auto-include) or "review" (a doubt: only a
mismatch between the title / type and the Increment field, or a question-only mention).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable, Literal

from backend.conditions.tags import normalize

CLASSIFIER_VERSION = 2

Source = Literal["type", "dropdown", "title", "question"]
SOURCES: tuple[str, ...] = ("type", "dropdown", "title", "question")


@dataclass(frozen=True)
class Evidence:
    source: Source
    raw: str
    incs: frozenset[int]
    kind: Literal["exact", "typo"]


@dataclass(frozen=True)
class Classification:
    tier: Literal["high", "review"]
    matched_by: str
    reason: str


# --------------------------------------------------------------------------- normalisation



# normalize: one copy, in backend.conditions.tags (this module is deleted after the switch)


# --------------------------------------------------------------------------- token grammar

# Not preceded by a word character (letters, digits, '_') nor by '/', '\' or '.' (URLs, filenames).
_LEFT = r"(?<![\w/\.])"
# 'INC' / 'INCs' are exact. 'INC.' + whitespace is a company suffix ('Acme Inc. 3-inch') and gives
# nothing; 'INC.3' and 'INC_3' are accepted as typos (review only). Everything else is a known
# typo, plural ('Increments 3 & 4', 'NCs 3') included: the spelled-out 'Increment' stays a
# misspelling, as in the stored `inc` tag set (`conditions_legacy.LEGACY_TAG_SET`).
_TYPO_WORDS = r"(?:Increment|I NC|[L1|]NC|INK|IMC|ICN|NC)s?|INC_|INC(?=\.\d)"
_EXACT_WORD = r"INCs?(?![._])"
_PREFIX_EXACT = rf"(?P<exact>{_EXACT_WORD})"
_PREFIX_TYPO = rf"(?P<typo>{_TYPO_WORDS})"
_PREFIX = rf"(?:{_PREFIX_EXACT}|{_PREFIX_TYPO})"
# Same prefixes, unnamed, for repeats inside a digit list ('INC2/NC3', 'INC2/INC #3', 'INC2-INC4').
_PREFIX_ANY = rf"(?:{_EXACT_WORD}|{_TYPO_WORDS})"
_SEP = r"[\s#:.\-]*"
_DIGIT = r"[1-6](?!\d)"
# A value after a spaced range word is not followed by a letter, a date, a sheet tail or a
# dimension either ('INC 3 - 4th floor' = 3, 'INC 1 - 3/4/2026' = 1, 'INC 1 - 3.5' = 1,
# "INC2 - 4' Diameter Pile" = 2, 'INC 3 - 4-inch' = 3, 'INC 2 - 3/4"' = 2, 'INC 2 - 4 FT' = 2).
_UNIT = (r"(?:['\"’”′″]"
         r"|(?:ft|in|inch|inches|mm|cm|m|feet|foot)(?![A-Za-z]))")
_NOT_DIMENSION = rf"(?!\s*-?\s*{_UNIT})(?!/\d+\s*{_UNIT})"
_DIGIT_SPACED = rf"[1-6](?![\dA-Za-z])(?!/\d{{1,2}}/\d)(?!\.\d){_NOT_DIMENSION}"
_JOINER = rf"\s*(?:/|&|,\s*and\b|,|\band\b)\s*(?:{_PREFIX_ANY}{_SEP})?"
# Inclusive ranges: '2-4', '2-INC4', 'INC 2 - INC 4', '1 - 3', '2 thru 4', '2 through INC 4'.
_RANGE = (rf"(?:-{_DIGIT}|\s*-\s*{_PREFIX_ANY}{_SEP}{_DIGIT}|\s*-\s*{_DIGIT_SPACED}"
          rf"|\s+(?:thru|through)\s+(?:{_PREFIX_ANY}{_SEP})?{_DIGIT_SPACED})")
# Atomic, so a date/sheet tail cannot be dodged by backtracking to a shorter list.
_LIST = rf"(?P<list>(?>{_DIGIT}(?:{_JOINER}{_DIGIT}|{_RANGE})*))"
# '3/4/2026' is a date, 'NC3.1' is a sheet number.
_TAIL = r"(?!/\d{2,4})(?!\.\d)"

TAG_RE = re.compile(_LEFT + _PREFIX + _SEP + _LIST + _TAIL, re.IGNORECASE)
TYPE_RE = re.compile(r"(?<![A-Za-z0-9])INC\s*([1-6])(?!\d)", re.IGNORECASE)
VIEW_RE = re.compile(r"^\s*INC\s*([1-6])\s*$", re.IGNORECASE)
_LIST_DIGIT = re.compile(r"[1-6]")
# Inside a matched list: range words, repeated prefix tokens (any non-plain 'INC' makes the
# evidence a typo) and values.
_LIST_TOKEN = re.compile(
    r"(?P<range>thru|through)|(?P<p>Increment|INC_|INC|I NC|[L1|]NC|INK|IMC|ICN|NC)s?(?P<dot>\.)?"
    r"|(?P<v>[1-6])", re.IGNORECASE)
# The text between two values of a range: a dash or 'thru'/'through', maybe a repeated prefix.
_RANGE_GAP = re.compile(rf"\s*(?:-|thru|through)\s*(?:{_PREFIX_ANY}{_SEP})?", re.IGNORECASE)


def _list_has_typo(list_text: str) -> bool:
    return any(m.group("p") is not None and (m.group("p").upper() != "INC" or m.group("dot"))
               for m in _LIST_TOKEN.finditer(list_text))


def _list_incs(list_text: str) -> frozenset[int]:
    """Values named by a matched list; a dash or 'thru'/'through' between two values is an
    inclusive range ('2-4', 'INC 2 - INC 4', '2 thru 4' = 2, 3, 4; '4-2' the same set). Every
    digit counts, also one inside a repeated misspelling ('INC2/1NC3' = 1, 2, 3; unchanged)."""
    out = {int(d) for d in _LIST_DIGIT.findall(list_text)}
    prev: re.Match | None = None
    for m in _LIST_TOKEN.finditer(list_text):
        if m.group("v") is None:
            continue
        v = int(m.group("v"))
        out.add(v)
        if prev is not None and _RANGE_GAP.fullmatch(list_text, prev.end(), m.start()):
            a = int(prev.group("v"))
            out.update(range(min(a, v), max(a, v) + 1))
        prev = m
    return frozenset(out)


def text_evidence(text, source: Source) -> list[Evidence]:
    out: list[Evidence] = []
    for m in TAG_RE.finditer(normalize(text)):
        incs = _list_incs(m.group("list"))
        kind = "exact" if m.group("exact") and not _list_has_typo(m.group("list")) else "typo"
        out.append(Evidence(source=source, raw=m.group(0), incs=incs, kind=kind))
    return out


def type_evidence(name) -> list[Evidence]:
    return [Evidence(source="type", raw=m.group(0), incs=frozenset({int(m.group(1))}), kind="exact")
            for m in TYPE_RE.finditer(normalize(name))]


def dropdown_evidence(custom_attributes, options: dict[str, str],
                      increment_key: str | None) -> list[Evidence]:
    """Evidence from the Increment dropdown (the project's field `increment_key`, found by name:
    `named_fields.increment_field`; None = the project has none); option ids missing from
    `options` are ignored."""
    out: list[Evidence] = []
    if not increment_key:
        return out
    for attr in custom_attributes or []:
        if not isinstance(attr, dict) or attr.get("id") != increment_key:
            continue
        for value in attr.get("values") or []:
            option_id = value.get("id") if isinstance(value, dict) else value
            label = options.get(option_id) if isinstance(option_id, str) else None
            if not label:
                continue
            found = frozenset(int(m.group(1)) for m in TYPE_RE.finditer(normalize(label)))
            if found:
                out.append(Evidence(source="dropdown", raw=normalize(label), incs=found, kind="exact"))
    return out


def collect_evidence(rfi: dict, type_names: dict[str, str], options: dict[str, str],
                     increment_key: str | None) -> list[Evidence]:
    return [
        *type_evidence((type_names or {}).get(rfi.get("rfiTypeId"))),
        *dropdown_evidence(rfi.get("customAttributes"), options, increment_key),
        *text_evidence(rfi.get("title"), "title"),
        *text_evidence(rfi.get("question"), "question"),
    ]


def evidence_signature(evidence: Iterable[Evidence]) -> str:
    items = sorted((e.source, e.raw, sorted(e.incs)) for e in evidence)
    payload = json.dumps([CLASSIFIER_VERSION, items])
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- tiers

def _incs(evidence: list[Evidence], source: str, exact_only: bool = False) -> set[int]:
    out: set[int] = set()
    for e in evidence:
        if e.source == source and (not exact_only or e.kind == "exact"):
            out |= e.incs
    return out


def mismatch(n: int, T: set[int], D: set[int], Tt: set[int]) -> str | None:
    """Why INC n is a doubt, or None. The Increment field (else, when it is empty, the type) is
    the reference; the title's tags (clean or misspelled) and the type are checked against it:
    - a source names INC n and the reference does not ("title says INC 3, field lacks it");
    - the reference names INC n but shares no increment with a source that names some."""
    if D:
        ref, ref_name, others = D, "the Increment field", (("title", Tt), ("type", T))
    elif T:
        ref, ref_name, others = T, "the type", (("title", Tt),)
    else:
        return None
    for source, named in others:
        if not named:
            continue
        if n in named and n not in ref:
            return f"{source} names INC {n}, {ref_name} does not"
        if n in ref and n not in named and not named & ref:
            return f"{ref_name} and the {source} have no increment in common"
    return None


def classify(evidence: Iterable[Evidence], n: int) -> Classification | None:
    """Placed when any source names INC n. A doubt ("review") only on a mismatch (`mismatch`)
    or a question-only mention; otherwise included ("high"): e.g. title INC 3 with the
    Increment field [INC 3, INC 4] is included in INC 3 and INC 4."""
    ev = list(evidence)
    T, D = _incs(ev, "type"), _incs(ev, "dropdown")
    Tt, Te, Q = _incs(ev, "title"), _incs(ev, "title", exact_only=True), _incs(ev, "question")
    placed = T | D | Tt
    if n not in placed | Q:
        return None
    # A clean title tag that agrees with the Increment field (or the type) governs placement:
    # an increment named only in the question is then not placed at all.
    if n not in placed and any(k in Te and (k in D or k in T) for k in range(1, 7)):
        return None

    why = None if n in placed else "question only"
    if why is None:
        why = mismatch(n, T, D, Tt)
    tier = "review" if why else "high"

    matched: list[str] = []
    for source in SOURCES:
        hits = [e for e in ev if e.source == source and n in e.incs]
        if hits:
            typo_only = all(e.kind == "typo" for e in hits)
            matched.append(f"{source}~{hits[0].raw}" if typo_only else source)

    parts: list[str] = []
    for source in SOURCES:
        raws = [e.raw for e in ev if e.source == source]
        if raws:
            parts.append(f"{source} = {', '.join(raws)}")
    if why:
        parts.append(why)
    elif n in T and (not D or n in D) and (not Tt or n in Tt):
        parts.append(f"type names INC {n}")
    elif n in D and n in Te:
        parts.append(f"dropdown and title agree on INC {n}")
    elif n in D:
        parts.append(f"Increment field lists INC {n}" + ("" if Tt or T else " (no title tag)"))
    elif n in T:
        parts.append(f"type names INC {n}")
    else:
        parts.append("title only" if n in Te else "typo-only title")
    return Classification(tier=tier, matched_by=", ".join(matched), reason="; ".join(parts))


def parse_view_increment(view) -> int | None:
    """'INC 3' -> 3; anything else (e.g. 'INC 7', 'Custom Search') -> None."""
    if not isinstance(view, str):
        return None
    m = VIEW_RE.match(view)
    return int(m.group(1)) if m else None
