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
from backend.acc.fields import BUILTIN_RFI_FIELDS
from backend.fields import _UUID, UNNAMED_FIELD, parse_query, strip_increment_terms
from backend.named_fields import IncrementField
from backend.store import OPEN_STATUSES, normalize_view_columns

__all__ = ["DEFAULT_FIELDS", "LEGACY_TAG_SET", "column_keys", "legacy_base_filter",
           "legacy_base_filter_v1", "legacy_columns",
           "legacy_received", "legacy_scope", "legacy_signature_fresh", "legacy_view",
           "legacy_view_query", "mirror_config"]

LEGACY_TAG_SET: dict = {
    "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
    "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}

_INCS = range(1, 7)
_TYPE = "rfiTypeId"
_TITLE = "title"
_QUESTION = "question"
# Leaf labels by field; any other field is the project's Increment field (its key is found by
# name, `named_fields.increment_field`, and passed in: never a hard-coded id).
_LABELS = {_TYPE: "Type names INC {}", _TITLE: "Title tag INC {}",
           _QUESTION: "Question mentions INC {}"}
_DROPDOWN_LABEL = "Increment field says INC {}"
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

def _tag(field: str, match: str, m: int | None = None) -> dict:
    leaf = {"field": field, "op": "has_tag", "tag": LEGACY_TAG_SET["id"], "match": match}
    if m is not None:
        leaf["values"] = [m]
        leaf["label"] = _LABELS.get(field, _DROPDOWN_LABEL).format(m)
    return leaf


def _not_disagree(field: str, n: int) -> dict:
    """`nd(S)`: the field names no increment, or names n among others."""
    return {"any": [_tag(field, "none"), _tag(field, "any", n)]}


def _review(n: int, D: str) -> dict:
    """Any mention of INC n, except a question-only mention when the title's clean tag and the
    Increment field `D` (dropdown or type) agree on some increment (unchanged since v1)."""
    T, Ti, Q = _TYPE, _TITLE, _QUESTION
    settled = [{"all": [_tag(Ti, "clean", m), _tag(field, "any", m)]}
               for m in _INCS for field in (T, D)]
    return {"any": [_tag(T, "any", n), _tag(D, "any", n), _tag(Ti, "any", n),
                    {"all": [_tag(Q, "any", n), {"none": settled}]}]}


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


def _shares(a: str, b: str) -> list[dict]:
    """`a` and `b` name a common increment (one `all` per increment)."""
    return [{"all": [_tag(a, "any", m), _tag(b, "any", m)]} for m in _INCS]


def legacy_base_filter(n: int, increment_key: str) -> dict:
    """`classify.classify(ev, n)` as a base filter: include unless a mismatch (`classify.
    mismatch`): the Increment field (`increment_key`) names INC n and shares an increment with the title and
    with the type (each when it names any); or the field is empty and the type names INC n and
    shares one with the title; or neither names any and the title names INC n. Review = any
    mention of INC n (question-only rule as `_review`)."""
    T, D, Ti = _TYPE, increment_key, _TITLE
    include = {"any": [
        {"all": [_tag(D, "any", n), {"any": [_tag(Ti, "none"), *_shares(Ti, D)]},
                 {"any": [_tag(T, "none"), *_shares(T, D)]}]},
        {"all": [_tag(D, "none"), _tag(T, "any", n),
                 {"any": [_tag(Ti, "none"), *_shares(Ti, T)]}]},
        {"all": [_tag(D, "none"), _tag(T, "none"), _tag(Ti, "any", n)]}]}
    return {"include": _cond(include), "review": _cond(_review(n, D))}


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


_BUILTINS = {b["key"]: b for b in BUILTIN_RFI_FIELDS}

# The legacy table's columns for an increment with no saved fields: a copy of the frontend's
# DEFAULT_FIELDS (frontend/src/lib/fieldDefaults.js; pinned by tests/test_conditions_legacy.py).
DEFAULT_FIELDS: tuple[dict, ...] = (
    {"key": "customIdentifier", "label": "RFI#", "order": 1, "enabled": True, "type": "string"},
    {"key": "title", "label": "Title", "order": 2, "enabled": True, "type": "string"},
    {"key": "question", "label": "Question", "order": 3, "enabled": True, "type": "string"},
    {"key": "receivedByNyaAt", "label": "Received by NYA", "order": 4, "enabled": True,
     "type": "datetime"},
    {"key": "respondedByNyaAt", "label": "Responded by NYA", "order": 5, "enabled": True,
     "type": "datetime"},
    {"key": "dueDate", "label": "Due (per ACC)", "order": 6, "enabled": True, "type": "date"},
    {"key": "status", "label": "Status", "order": 7, "enabled": True, "type": "string"},
)


def _saved_fields(saved_cfg: object) -> list:
    """A saved INC config's fields; none saved (no config, no or empty `fields`) -> the
    defaults the legacy table shows then."""
    fields = saved_cfg.get("fields") if isinstance(saved_cfg, dict) else None
    return fields if isinstance(fields, list) and fields else [dict(f) for f in DEFAULT_FIELDS]


def _field_meta(key: str, catalog) -> tuple[str, str]:
    """(label, type) for `key` as the field list shows it: the catalog's name, else the
    built-in's, else the neutral "Unnamed field" (an id is never a label)."""
    f = catalog.field(key) if catalog is not None else None
    b = _BUILTINS.get(key)
    name = (f.name if f is not None else None) or (b["name"] if b else None) or UNNAMED_FIELD
    type_ = (f.type if f is not None else None) or (b["type"] if b else None) or "string"
    return name, type_


def _is_label(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not _UUID.match(value.strip())


def legacy_columns(fields: object, catalog=None) -> list[dict]:
    """ConfigTab's `{key, type, label, order, enabled}` column objects from a saved `fields`
    list (also view `columns`), normalised as views store them (`normalize_view_columns`:
    in order, renumbered, one per key, junk skipped, plain keys enabled), with a missing label
    / type (or a raw id as the label) from `catalog` / the field list."""
    out = []
    for col in normalize_view_columns(fields):
        label, type_ = _field_meta(col["key"], catalog)
        out.append({"key": col["key"], "type": col.get("type") or type_,
                    "label": col["label"] if _is_label(col.get("label")) else label,
                    "order": col["order"], "enabled": col["enabled"],
                    **({"category": col["category"]} if "category" in col else {})})
    return out


def column_keys(columns: object) -> list[str]:
    """The enabled column keys in order (what a table shows)."""
    return [c["key"] for c in legacy_columns(columns) if c["enabled"]]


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
