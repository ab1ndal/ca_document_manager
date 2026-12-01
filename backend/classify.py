"""Increment classifier (pure, no I/O).

Decides whether an RFI belongs to increment N (1-6) from four evidence sources:
the RFI type name, the Increment dropdown, and loose INC tags in the title and question.
`classify` turns the evidence into a tier: "high" (auto-include) or "review".
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Literal

CLASSIFIER_VERSION = 2
INCREMENT_ATTR = "ba7a05f1-6973-45f6-afbd-62d30cf79979"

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

_DASHES = re.compile("[‐-―−‑]")
_WS = re.compile(r"\s+")


def normalize(text) -> str:
    """NFKC, unicode dashes -> '-', whitespace runs -> one space."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = _DASHES.sub("-", s)
    return _WS.sub(" ", s)


# --------------------------------------------------------------------------- token grammar

# Not preceded by a word character (letters, digits, '_') nor by '/', '\' or '.' (URLs, filenames).
_LEFT = r"(?<![\w/\\.])"
# 'INC' is exact. 'INC.' + whitespace is a company suffix ('Acme Inc. 3-inch') and gives nothing;
# 'INC.3' and 'INC_3' are accepted as typos (review only). Everything else is a known typo.
_TYPO_WORDS = r"Increment|INC_|INC(?=\.\d)|I NC|[L1|]NC|INK|IMC|ICN|NC"
_PREFIX_EXACT = r"(?P<exact>INC)(?![._])"
_PREFIX_TYPO = rf"(?P<typo>{_TYPO_WORDS})"
_PREFIX = rf"(?:{_PREFIX_EXACT}|{_PREFIX_TYPO})"
# Same prefixes, unnamed, for repeats inside a digit list ('INC2/NC3', 'INC2/INC #3').
_PREFIX_ANY = rf"(?:INC(?![._])|{_TYPO_WORDS})"
_SEP = r"[\s#:.\-]*"
_DIGIT = r"[1-6](?!\d)"
_JOINER = rf"\s*(?:/|&|,|\band\b)\s*(?:{_PREFIX_ANY}{_SEP})?"
# Atomic, so a date/sheet tail cannot be dodged by backtracking to a shorter list.
_LIST = rf"(?P<list>(?>{_DIGIT}(?:{_JOINER}{_DIGIT}|-{_DIGIT})*))"
# '3/4/2026' is a date, 'NC3.1' is a sheet number.
_TAIL = r"(?!/\d{2,4})(?!\.\d)"

TAG_RE = re.compile(_LEFT + _PREFIX + _SEP + _LIST + _TAIL, re.IGNORECASE)
TYPE_RE = re.compile(r"(?<![A-Za-z0-9])INC\s*([1-6])(?!\d)", re.IGNORECASE)
VIEW_RE = re.compile(r"^\s*INC\s*([1-6])\s*$", re.IGNORECASE)
_LIST_DIGIT = re.compile(r"[1-6]")
# A dash directly between two digits is an inclusive range ('2-4' = 2, 3, 4; '4-2' the same set).
_LIST_RANGE = re.compile(r"([1-6])(?=-([1-6]))")
# Prefix tokens repeated inside a matched list; any non-plain 'INC' makes the evidence a typo.
_LIST_PREFIX = re.compile(r"(?P<p>Increment|INC_|INC|I NC|[L1|]NC|INK|IMC|ICN|NC)(?P<dot>\.)?", re.IGNORECASE)


def _list_has_typo(list_text: str) -> bool:
    return any(m.group("p").upper() != "INC" or m.group("dot") for m in _LIST_PREFIX.finditer(list_text))


def _list_incs(list_text: str) -> frozenset[int]:
    out = {int(d) for d in _LIST_DIGIT.findall(list_text)}
    for m in _LIST_RANGE.finditer(list_text):
        a, b = int(m.group(1)), int(m.group(2))
        out.update(range(min(a, b), max(a, b) + 1))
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


def dropdown_evidence(custom_attributes, options: dict[str, str]) -> list[Evidence]:
    """Evidence from the Increment dropdown; option ids missing from `options` are ignored."""
    out: list[Evidence] = []
    for attr in custom_attributes or []:
        if not isinstance(attr, dict) or attr.get("id") != INCREMENT_ATTR:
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


def collect_evidence(rfi: dict, type_names: dict[str, str], options: dict[str, str]) -> list[Evidence]:
    return [
        *type_evidence((type_names or {}).get(rfi.get("rfiTypeId"))),
        *dropdown_evidence(rfi.get("customAttributes"), options),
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


def classify(evidence: Iterable[Evidence], n: int) -> Classification | None:
    ev = list(evidence)
    T, D = _incs(ev, "type"), _incs(ev, "dropdown")
    Tt, Te, Q = _incs(ev, "title"), _incs(ev, "title", exact_only=True), _incs(ev, "question")
    if n not in T | D | Tt | Q:
        return None
    # A clean title tag that agrees with the Increment field (or the type) governs placement:
    # an increment named only in the question is then not placed at all.
    if n not in T | D | Tt and any(k in Te and (k in D or k in T) for k in range(1, 7)):
        return None

    def disagree(s: set[int]) -> bool:
        return bool(s) and n not in s

    by_type = n in T and not disagree(D) and not disagree(Tt)
    by_agreement = not T and n in D and n in Te and not disagree(Tt)
    tier = "high" if by_type or by_agreement else "review"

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
    if tier == "high":
        parts.append(f"type names INC {n}" if by_type else f"dropdown and title agree on INC {n}")
    else:
        if disagree(T):
            parts.append("type names another increment")
        if disagree(D):
            parts.append("dropdown disagrees")
        if disagree(Tt):
            parts.append("title disagrees")
        if n not in T | D | Tt:
            parts.append("question only")
        elif not T and n in D and n not in Te and not disagree(Tt):
            parts.append("dropdown without a clean title tag")
        elif not T and not D and n in Tt:
            parts.append("title only" if n in Te else "typo-only title")
    return Classification(tier=tier, matched_by=", ".join(matched), reason="; ".join(parts))


def parse_view_increment(view) -> int | None:
    """'INC 3' -> 3; anything else (e.g. 'INC 7', 'Custom Search') -> None."""
    if not isinstance(view, str):
        return None
    m = VIEW_RE.match(view)
    return int(m.group(1)) if m else None
