"""Today's (legacy) increment rules written as condition data (pure, no I/O).

The one sanctioned home of the legacy constants: the `inc` tag set, the open-and-assigned scope,
the "received by NYA" definition and the INC 1-6 views whose base filters reproduce
`classify.classify` line for line (spec "UCSF migration"; proven by
tests/test_conditions_legacy.py). Also the bridges back: legacy decision freshness and the
config mirror written for rollback.
"""
from __future__ import annotations

import re

from backend import classify
from backend.fields import increment_options, parse_query, strip_increment_terms
from backend.store import OPEN_STATUSES

__all__ = ["LEGACY_TAG_SET", "legacy_base_filter", "legacy_received", "legacy_scope",
           "legacy_signature_fresh", "legacy_view", "legacy_view_query", "mirror_config"]

LEGACY_TAG_SET: dict = {
    "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
    "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}

_INCS = range(1, 7)
_TYPE = "rfiTypeId"
_DROPDOWN = classify.INCREMENT_ATTR
_TITLE = "title"
_QUESTION = "question"
_LABELS = {_TYPE: "Type names INC {}", _DROPDOWN: "Increment field says INC {}",
           _TITLE: "Title tag INC {}", _QUESTION: "Question mentions INC {}"}
_INC_VIEW = re.compile(r"^inc-([1-6])$")


def _cond(root: dict) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def legacy_scope() -> dict:
    """Open and assigned to the connected account (piece 1's default scope)."""
    return _cond({"all": [
        {"field": "status", "op": "in", "values": list(OPEN_STATUSES)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})


def legacy_received() -> dict:
    """Spec §3: first time the RFI was assigned to the connected account."""
    # TODO(wave D merge): return copy.deepcopy(history.DEFAULT_RECEIVED)
    return {"v": 1, "kind": "rfi", "when": "first_true_in_history",
            "condition": {"all": [{"field": "assignedTo", "op": "in",
                                   "values": [{"ref": "connection"}]}]},
            "fallback": ["openedAt", "createdAt"]}


# ---------------------------------------------------------------- base filters

def _tag(field: str, match: str, m: int | None = None) -> dict:
    leaf = {"field": field, "op": "has_tag", "tag": LEGACY_TAG_SET["id"], "match": match}
    if m is not None:
        leaf["values"] = [m]
        leaf["label"] = _LABELS[field].format(m)
    return leaf


def _not_disagree(field: str, n: int) -> dict:
    """`nd(S)`: the field names no increment, or names n among others."""
    return {"any": [_tag(field, "none"), _tag(field, "any", n)]}


def legacy_base_filter(n: int) -> dict:
    """`classify.classify(ev, n)` as a base filter: include = by type or by title/dropdown
    agreement; review = any mention of INC n, except a question-only mention when the title's
    clean tag and the Increment field (dropdown or type) agree on some increment."""
    T, D, Ti, Q = _TYPE, _DROPDOWN, _TITLE, _QUESTION
    include = {"any": [
        {"all": [_tag(T, "any", n), _not_disagree(D, n), _not_disagree(Ti, n)]},
        {"all": [_tag(T, "none"), _tag(D, "any", n), _tag(Ti, "clean", n),
                 _not_disagree(Ti, n)]}]}
    settled = [{"all": [_tag(Ti, "clean", m), _tag(field, "any", m)]}
               for m in _INCS for field in (T, D)]
    review = {"any": [_tag(T, "any", n), _tag(D, "any", n), _tag(Ti, "any", n),
                      {"all": [_tag(Q, "any", n), {"none": settled}]}]}
    return {"include": _cond(include), "review": _cond(review)}


# ---------------------------------------------------------------- views

def _encode_term(term: str) -> str:
    """A term written so `parse_query` reads it back as itself: quoted when it holds a
    standalone OR or would lose surrounding quotes, as-is when quoting would break it
    (inner quoted phrases, an unterminated quote)."""
    if parse_query(term) == [term]:
        return term
    return f'"{term}"'


def legacy_view_query(search_term: str | None, n: int) -> str:
    """The saved search with the INC n terms `strip_increment_terms` drops today removed;
    `parse_query(result)` gives exactly the remaining terms."""
    return " OR ".join(_encode_term(t)
                       for t in strip_increment_terms(parse_query(search_term), n))


def legacy_view(n: int, saved_cfg: dict | None) -> dict:
    """View `inc-n` from today's saved INC n config (`{"searchTerm", "fields"}`)."""
    cfg = saved_cfg if isinstance(saved_cfg, dict) else {}
    return {"id": f"inc-{n}", "name": f"INC {n}", "visibility": "shared", "owner_key": None,
            "filter": _cond({"all": []}), "base_filter": legacy_base_filter(n),
            "query": legacy_view_query(cfg.get("searchTerm") or "", n),
            "columns": list(cfg.get("fields") or []), "position": n}


def mirror_config(view: dict) -> tuple[str, dict] | None:
    """For an `inc-N` view, the legacy config key and value it writes back (rollback)."""
    m = _INC_VIEW.match(str(view.get("id") or ""))
    if m is None:
        return None
    return f"INC {m.group(1)}", {"searchTerm": view.get("query") or "",
                                 "fields": list(view.get("columns") or [])}


# ---------------------------------------------------------------- decisions

def legacy_signature_fresh(data: dict, decision_signature: str | None,
                           types: dict[str, str]) -> bool:
    """Is a legacy decision (by its classifier signature) still fresh for `data`?"""
    evidence = classify.collect_evidence(data, types, increment_options())
    return classify.evidence_signature(evidence) == decision_signature
