"""Today's (legacy) increment rules written as condition data (pure, no I/O).

The one sanctioned home of the legacy constants: the `inc` tag set, the open-and-assigned scope,
the "received by NYA" definition and the INC 1-6 views whose base filters reproduce
`classify.classify` line for line (spec "UCSF migration"; proven by
tests/test_conditions_legacy.py). Also the bridges back: legacy decision freshness and the
config mirror written for rollback.
"""
from __future__ import annotations

import copy
import re

from backend import classify
from backend.conditions import history
from backend.conditions.presets import (DEFAULT_FIELDS, column_keys, increment_base_filter,
                                        review_rule, tag_leaf)
from backend.conditions.presets import view_columns as legacy_columns
from backend.fields import parse_query, strip_increment_terms
from backend.named_fields import IncrementField
from backend.store import OPEN_STATUSES

__all__ = ["DEFAULT_FIELDS", "LEGACY_TAG_SET", "column_keys", "legacy_base_filter",
           "legacy_base_filter_v1", "legacy_columns",
           "legacy_received", "legacy_scope", "legacy_signature_fresh", "legacy_view",
           "legacy_view_query", "mirror_config"]

LEGACY_TAG_SET: dict = {
    "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
    "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}

_TYPE = "rfiTypeId"
_TITLE = "title"
_INC_VIEW = re.compile(r"^inc-([1-6])$")


def _cond(root: dict) -> dict:
    return {"v": 1, "kind": "rfi", "root": root}


def legacy_scope() -> dict:
    """Open and assigned to the connected account (piece 1's default scope)."""
    return _cond({"all": [
        {"field": "status", "op": "in", "values": list(OPEN_STATUSES)},
        {"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}]})


def legacy_received() -> dict:
    """Spec §3: first time the RFI was assigned to the connected account (LEGACY_RECEIVED)."""
    return copy.deepcopy(history.LEGACY_RECEIVED)


# ---------------------------------------------------------------- base filters

# The rule's helpers live in `conditions.presets` (any tag set); here always the `inc` 1-6 set.

def _tag(field: str, match: str, m: int | None = None) -> dict:
    return tag_leaf(LEGACY_TAG_SET, field, match, m)


def _not_disagree(field: str, n: int) -> dict:
    """`nd(S)`: the field names no increment, or names n among others."""
    return {"any": [_tag(field, "none"), _tag(field, "any", n)]}


def _review(n: int, D: str) -> dict:
    """Any mention of INC n, except a question-only mention when the title's clean tag and the
    Increment field `D` (dropdown or type) agree on some increment (unchanged since v1)."""
    return review_rule(LEGACY_TAG_SET, n, D)


def legacy_base_filter_v1(n: int, increment_key: str) -> dict:
    """The rule `migrate-legacy` wrote before 2026-12-03 (include = by type or by a clean title
    tag naming INC n that the Increment field `increment_key` also names). Frozen:
    `conditions_cli inc-rule` recognises stored views by it; never change it."""
    T, D, Ti = _TYPE, increment_key, _TITLE
    include = {"any": [
        {"all": [_tag(T, "any", n), _not_disagree(D, n), _not_disagree(Ti, n)]},
        {"all": [_tag(T, "none"), _tag(D, "any", n), _tag(Ti, "clean", n),
                 _not_disagree(Ti, n)]}]}
    return {"include": _cond(include), "review": _cond(_review(n, D))}


def legacy_base_filter(n: int, increment_key: str) -> dict:
    """`classify.classify(ev, n)` as a base filter (`presets.increment_base_filter` on the
    `inc` 1-6 tag set): include unless a mismatch (`classify.mismatch`). Review = any mention
    of INC n (question-only rule as `_review`)."""
    return increment_base_filter(n, increment_key, LEGACY_TAG_SET)


# ---------------------------------------------------------------- views

def _encode_term(term: str) -> str:
    """A term written so `parse_query` reads it back as itself: quoted when it holds a
    standalone OR or would lose surrounding quotes, as-is when quoting would break it
    (inner quoted phrases, an unterminated quote). A term neither form keeps is refused."""
    for written in (term, f'"{term}"'):
        if parse_query(written) == [term]:
            return written
    raise ValueError(f"search term {term!r} can't be written back as one term")


def legacy_view_query(search_term: str | None, n: int) -> str:
    """The saved search with the INC n terms `strip_increment_terms` drops today removed;
    `parse_query(result)` gives exactly the remaining terms."""
    return " OR ".join(_encode_term(t)
                       for t in strip_increment_terms(parse_query(search_term), n))


# DEFAULT_FIELDS, legacy_columns (= presets.view_columns) and column_keys: conditions.presets.


def _saved_fields(saved_cfg: object) -> list:
    """A saved INC config's fields; none saved (no config, no or empty `fields`) -> the
    defaults the legacy table shows then."""
    fields = saved_cfg.get("fields") if isinstance(saved_cfg, dict) else None
    return fields if isinstance(fields, list) and fields else [dict(f) for f in DEFAULT_FIELDS]


def legacy_view(n: int, saved_cfg: dict | None, catalog=None, *, increment_key: str) -> dict:
    """View `inc-n` from today's saved INC n config (`{"searchTerm", "fields"}`); its columns
    are the config's field objects (`legacy_columns`); `increment_key`: the project's
    Increment field."""
    cfg = saved_cfg if isinstance(saved_cfg, dict) else {}
    return {"id": f"inc-{n}", "name": f"INC {n}", "visibility": "shared", "owner_key": None,
            "filter": _cond({"all": []}), "base_filter": legacy_base_filter(n, increment_key),
            "query": legacy_view_query(cfg.get("searchTerm") or "", n),
            "columns": legacy_columns(_saved_fields(cfg), catalog), "position": n}


def mirror_config(view: dict, saved_cfg: dict | None = None,
                  catalog=None) -> tuple[str, dict] | None:
    """For an `inc-N` view, the legacy config key and value it writes back (rollback), in
    ConfigTab's shape and merged with the saved INC N config `saved_cfg`: the view's columns
    in its order (a field the config had keeps its label/type), then the config's other fields
    switched off (nothing is lost); other config keys are kept."""
    m = _INC_VIEW.match(str(view.get("id") or ""))
    if m is None:
        return None
    saved = saved_cfg if isinstance(saved_cfg, dict) else {}
    before = {c["key"]: c for c in legacy_columns(_saved_fields(saved), catalog)}
    cols = legacy_columns(view.get("columns"), catalog)
    in_view = {c["key"] for c in cols}
    merged = [{**c, **{k: v for k, v in before.get(c["key"], {}).items()
                       if k not in ("enabled", "order")}} for c in cols]
    merged += [{**c, "enabled": False, "order": len(cols) + i}
               for i, c in enumerate((c for k, c in before.items() if k not in in_view), 1)]
    return f"INC {m.group(1)}", {**saved, "searchTerm": view.get("query") or "",
                                 "fields": legacy_columns(merged, catalog)}


# ---------------------------------------------------------------- decisions

def legacy_signature_fresh(data: dict, decision_signature: str | None,
                           types: dict[str, str], increment: IncrementField) -> bool:
    """Is a legacy decision (by its classifier signature) still fresh for `data`?"""
    evidence = classify.collect_evidence(data, types, increment.options, increment.key)
    return classify.evidence_signature(evidence) == decision_signature
