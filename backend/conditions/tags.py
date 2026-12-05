"""Generic tag parser (pure, no I/O): finds tags like "INC 3" or "WP 12" in free text.

A tag set (project data) names the tag word, its value range and known misspellings. The grammar
is `classify.TAG_RE` generalised to any word and value range; `classify` keeps its own copy until
phase F, and tests/test_conditions_tags.py proves both agree on the classifier suite.
"""
from __future__ import annotations

import hashlib
import json
import functools
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Literal

# --------------------------------------------------------------------------- normalisation

_DASHES = re.compile("[‐-―−‑]")
_WS = re.compile(r"\s+")


def normalize(text) -> str:
    """NFKC, unicode dashes -> '-', whitespace runs -> one space (same as `classify.normalize`)."""
    if not text:
        return ""
    if isinstance(text, str) and len(text) <= NORMALIZE_CACHE_MAX_LEN:
        return _normalize_text(text)  # remembered per text (the same titles come back)
    return _normalize(str(text))  # long texts (questions) are not held: per-RFI memos cover them


def _normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text)
    s = _DASHES.sub("-", s)
    return _WS.sub(" ", s)


NORMALIZE_CACHE_MAX_LEN = 256
_normalize_text = functools.lru_cache(maxsize=16384)(_normalize)


# --------------------------------------------------------------------------- tag sets

_TAGSET_KEYS = {"id", "name", "word", "values", "misspellings"}
MAX_WORD = 20
MAX_VALUE = 999


def _nonblank(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class TagSet:
    id: str
    name: str
    word: str
    values_from: int
    values_to: int
    misspellings: tuple[str, ...]

    @classmethod
    def from_json(cls, d) -> TagSet:
        if not isinstance(d, dict) or set(d) != _TAGSET_KEYS:
            raise ValueError("a tag set needs exactly id, name, word, values and misspellings")
        if not _nonblank(d["id"]) or not _nonblank(d["name"]):
            raise ValueError("a tag set needs an id and a name")
        word = d["word"]
        if not _nonblank(word) or len(word) > MAX_WORD:
            raise ValueError(f"the tag word must be 1-{MAX_WORD} characters")
        values = d["values"]
        if not isinstance(values, dict) or set(values) != {"from", "to"}:
            raise ValueError("values must be {from, to}")
        lo, hi = values["from"], values["to"]
        if not (_int(lo) and _int(hi) and 1 <= lo <= hi <= MAX_VALUE):
            raise ValueError(f"values must satisfy 1 <= from <= to <= {MAX_VALUE}")
        misspellings = d["misspellings"]
        if not isinstance(misspellings, list) or not all(_nonblank(m) for m in misspellings):
            raise ValueError("misspellings must be a list of non-empty strings")
        return cls(id=d["id"], name=d["name"], word=word, values_from=lo, values_to=hi,
                   misspellings=tuple(misspellings))

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "word": self.word,
                "values": {"from": self.values_from, "to": self.values_to},
                "misspellings": list(self.misspellings)}

    def digest(self) -> str:
        canonical = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha1(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Finding:
    raw: str
    values: frozenset[int]
    kind: Literal["clean", "misspelled"]


# --------------------------------------------------------------------------- grammar

# Not preceded by a word character (letters, digits, '_') nor by '/', '\' or '.' (URLs, filenames).
_LEFT = r"(?<![\w/\\.])"
_SEP = r"[\s#:.\-]*"
# A list followed by '/dd'-'/dddd' is a date ('3/4/2026'), by '.digit' a sheet number ('NC3.1').
_TAIL = r"(?!/\d{2,4})(?!\.\d)"
# A foot/inch mark or a unit word: a value followed by one (after a spaced range word) is a
# dimension, not an increment.
_UNIT = (r"(?:['\"’”′″]"
         r"|(?:ft|in|inch|inches|mm|cm|m|feet|foot)(?![A-Za-z]))")
_NOT_DIMENSION = rf"(?!\s*-?\s*{_UNIT})(?!/\d+\s*{_UNIT})"


@dataclass(frozen=True)
class _Grammar:
    tag: re.Pattern       # one tag: prefix, separator, value list
    token: re.Pattern     # inside a matched list: a range word, a repeated prefix or a value
    range_gap: re.Pattern  # the text between the two values of a range
    word: str             # casefolded tag word (a repeated prefix equal to it, without '.', is clean)


def _alternation(items: Iterable[str]) -> str:
    return "|".join(re.escape(s) for s in sorted(set(items), key=lambda s: (-len(s), s)))


_RANGE_WORDS = r"thru|through"


@lru_cache(maxsize=64)
def _grammar(tagset: TagSet) -> _Grammar:
    word = re.escape(tagset.word)
    # 'word' / 'words' are clean; 'word.' + space is a company suffix ('Acme Inc. 3-inch');
    # 'word.'/'word_' directly followed by a value, and every listed misspelling (plural too:
    # 'Increments 3 & 4'), are misspelled.
    listed = _alternation(tagset.misspellings)
    misspelled = "|".join(p for p in (rf"(?:{listed})s?" if listed else "", rf"{word}_",
                                      rf"{word}(?=\.\d)") if p)
    clean = rf"{word}s?(?![._])"
    prefix = rf"(?:(?P<clean>{clean})|(?P<misspelled>{misspelled}))"
    prefix_any = rf"(?:{clean}|{misspelled})"
    # Longest values first, none followed by another digit ('INC10', 'WP 120' -> nothing).
    values = _alternation(str(v) for v in range(tagset.values_from, tagset.values_to + 1))
    value = rf"(?:{values})(?!\d)"
    # After a spaced range word also no letter, date, sheet tail or dimension ('INC 3 - 4th
    # floor' = 3, "INC2 - 4' Diameter" = 2, 'INC 2 - 3/4"' = 2, 'INC 2 - 4 FT' = 2).
    value_spaced = rf"(?:{values})(?![\dA-Za-z])(?!/\d{{1,2}}/\d)(?!\.\d){_NOT_DIMENSION}"
    joiner = rf"\s*(?:/|&|,\s*and\b|,|\band\b)\s*(?:{prefix_any}{_SEP})?"
    # Inclusive ranges: '2-4', '2-INC4', 'INC 2 - INC 4', '1 - 3', '2 thru 4', '2 through INC 4'.
    range_ = (rf"(?:-{value}|\s*-\s*{prefix_any}{_SEP}{value}|\s*-\s*{value_spaced}"
              rf"|\s+(?:{_RANGE_WORDS})\s+(?:{prefix_any}{_SEP})?{value_spaced})")
    # Atomic, so a date/sheet tail cannot be dodged by backtracking to a shorter list.
    value_list = rf"(?P<list>(?>{value}(?:{joiner}{value}|{range_})*))"
    tag = re.compile(_LEFT + prefix + _SEP + value_list + _TAIL, re.IGNORECASE)
    prefixes = _alternation((*tagset.misspellings, f"{tagset.word}_", tagset.word))
    token = re.compile(rf"(?P<r>{_RANGE_WORDS})|(?P<p>{prefixes})s?(?P<dot>\.)?|(?P<v>{value})",
                       re.IGNORECASE)
    range_gap = re.compile(rf"\s*(?:-|{_RANGE_WORDS})\s*(?:{prefix_any}{_SEP})?", re.IGNORECASE)
    return _Grammar(tag=tag, token=token, range_gap=range_gap, word=tagset.word.casefold())


def _parse_list(grammar: _Grammar, list_text: str) -> tuple[frozenset[int], bool]:
    """Values named by a matched list (a dash or 'thru'/'through' between two values, maybe
    with a repeated prefix, is an inclusive range: '2-4', 'INC 2 - INC 4', '2 thru 4') and
    whether any repeated prefix in it is a misspelling."""
    values: set[int] = set()
    misspelled = False
    prev: re.Match | None = None
    for m in grammar.token.finditer(list_text):
        if m.group("r") is not None:
            continue
        if m.group("p") is not None:
            misspelled = misspelled or m.group("p").casefold() != grammar.word or bool(m.group("dot"))
            continue
        v = int(m.group("v"))
        values.add(v)
        if prev is not None and grammar.range_gap.fullmatch(list_text, prev.end(), m.start()):
            a = int(prev.group("v"))
            values.update(range(min(a, v), max(a, v) + 1))
        prev = m
    return frozenset(values), misspelled


FIND_CACHE_MAX_LEN = NORMALIZE_CACHE_MAX_LEN  # longer texts are not remembered by `_find`


def _find(tagset: TagSet, text: str) -> tuple[Finding, ...]:
    """Findings in normalised `text`; remembered for short texts only (titles, option labels
    repeat across builds), long ones (question bodies, megabytes over a project) never held."""
    if len(text) <= FIND_CACHE_MAX_LEN:
        return _find_cached(tagset, text)
    return _find_text(tagset, text)


def _find_text(tagset: TagSet, text: str) -> tuple[Finding, ...]:
    grammar = _grammar(tagset)
    out: list[Finding] = []
    for m in grammar.tag.finditer(text):
        values, list_misspelled = _parse_list(grammar, m.group("list"))
        kind = "clean" if m.group("clean") and not list_misspelled else "misspelled"
        out.append(Finding(raw=m.group(0), values=values, kind=kind))
    return tuple(out)


_find_cached = lru_cache(maxsize=50_000)(_find_text)


def find(text, tagset: TagSet) -> list[Finding]:
    """Every tag of `tagset` in `text`, in text order."""
    return list(_find(tagset, normalize(text)))


def find_labels(labels: Iterable, tagset: TagSet) -> list[Finding]:
    """Dropdown rule: tags in curated option labels count only when clean."""
    return [f for label in labels for f in find(label, tagset) if f.kind == "clean"]


def findings_key(findings: Iterable[Finding]) -> list:
    """Order-independent plain form of findings, for signatures."""
    return sorted([f.raw, sorted(f.values), f.kind] for f in findings)


# --------------------------------------------------------------------------- view names

# A view named "INC n" (the old by-name `?view=` spellings, e.g. "INC3"); moved from classify.
VIEW_RE = re.compile(r"^\s*INC\s*([1-6])\s*$", re.IGNORECASE)


def parse_view_increment(view) -> int | None:
    """'INC 3' -> 3; anything else (e.g. 'INC 7', 'Custom Search') -> None."""
    if not isinstance(view, str):
        return None
    m = VIEW_RE.match(view)
    return int(m.group(1)) if m else None
