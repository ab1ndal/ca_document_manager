"""Pure helpers: field list, custom attribute flattening, field picking, query parsing."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_FIELD_LIST_PATH = Path(__file__).parent / "userInput" / "fieldList.json"
_INCREMENT_ATTR = "ba7a05f1-6973-45f6-afbd-62d30cf79979"

ROW_META = (
    "id", "customIdentifier", "title", "status", "matchedBy", "reason",
    "signature", "decision", "decisionVersion", "decisionStale", "newState",
)

# Mirrors the enabled keys of frontend/src/lib/fieldDefaults.js DEFAULT_FIELDS.
DEFAULT_FIELD_KEYS = ("customIdentifier", "title", "question", "createdAt", "dueDate", "status")

# String fields searched by matches_query.
_SEARCH_KEYS = ("title", "question", "customIdentifier")


@lru_cache(maxsize=1)
def load_field_list() -> dict:
    with open(_FIELD_LIST_PATH, encoding="utf-8") as f:
        return json.load(f)


def increment_options() -> dict[str, str]:
    group = load_field_list().get("custom_groups", {}).get(_INCREMENT_ATTR, {})
    return dict(group.get("options", {}))


def attribute_label(attr_id: str) -> str:
    """Label of a custom attribute; unknown ids read "Custom field" (IDs are never shown)."""
    return attribute_labels().get(attr_id) or "Custom field"


@lru_cache(maxsize=1)
def _attribute_labels() -> dict[str, str]:
    fl = load_field_list()
    out = {k: v.get("label") for k, v in fl.get("custom_groups", {}).items() if v.get("label")}
    for g in fl.get("groups", []):
        if g.get("category") == "customAttributes" and g.get("key") and g.get("label"):
            out.setdefault(g["key"], g["label"])
    return out


def attribute_labels() -> dict[str, str]:
    """attr id -> label for every custom attribute the field list knows."""
    return dict(_attribute_labels())


def option_labels() -> dict[str, dict[str, str]]:
    """attr id -> {option id -> label} (fieldList custom_groups)."""
    return {k: dict(v.get("options") or {})
            for k, v in load_field_list().get("custom_groups", {}).items()}


def _attr_values(attr: dict) -> list:
    values = attr.get("values")
    if values is None and "value" in attr:
        values = attr.get("value")
    if values is None:
        return []
    if not isinstance(values, list):
        values = [values]
    return [v for v in values if v is not None and v != ""]


def _location_names(value, locations: dict | None):
    if not isinstance(value, list):
        return value
    out = []
    for item in value:
        if isinstance(item, dict):
            lid = item.get("id")
            name = item.get("name") or (locations or {}).get(lid) or "Unknown location"
        else:
            name = (locations or {}).get(item) or "Unknown location"
        if name is not None:
            out.append(str(name))
    return out


_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _option_text(value, options: dict) -> str:
    """Option id -> label. An unknown option id is never shown raw (user rule: no IDs in the UI);
    free-text values (text/number attributes) are shown as they are."""
    if isinstance(value, str):
        if value in options:
            return str(options[value])
        return "Unlabelled option" if _UUID.match(value) else value
    return str(value)


def flatten_custom_attributes(rfi: dict, locations: dict | None = None) -> dict:
    """Return a new dict with customAttributes flattened to {attr_id: "label, label"}.
    Unknown attributes and unknown option ids are kept raw (never dropped). A `locations` list
    (ids or {id, name}) becomes a list of names, using `locations` (id -> path) when known."""
    out = {k: v for k, v in rfi.items() if k != "customAttributes"}
    mapping = load_field_list().get("custom_groups", {})
    for attr in rfi.get("customAttributes") or []:
        if not isinstance(attr, dict):
            continue
        attr_id = attr.get("id")
        values = _attr_values(attr)
        if not attr_id or not values:
            continue
        options = mapping.get(attr_id, {}).get("options", {})
        out[attr_id] = ", ".join(_option_text(v, options) for v in values)
    if "locations" in out:
        out["locations"] = _location_names(out["locations"], locations)
    return out


def pick_fields(row: dict, keys) -> dict:
    wanted = list(DEFAULT_FIELD_KEYS if keys is None else keys)
    out = {k: row.get(k) for k in wanted}
    for k in ROW_META:
        out[k] = row.get(k)
    return out


def parse_query(q) -> list[str]:
    """Split on uppercase OR outside double quotes; surrounding quotes are removed."""
    if not q:
        return []
    terms, buf, in_quotes = [], [], False
    # tokenise by whitespace-preserving scan
    parts = re.split(r'(\s+)', q)
    cur: list[str] = []

    def flush():
        t = "".join(cur).strip()
        if len(t) >= 2 and t.startswith('"') and t.endswith('"'):
            t = t[1:-1].strip()
        if t:
            terms.append(t)
        cur.clear()

    for part in parts:
        if not in_quotes and part == "OR":
            flush()
            continue
        cur.append(part)
        if not part.isspace():
            if part.count('"') % 2:
                in_quotes = not in_quotes
    flush()
    return terms


def matches_query(row: dict, terms: list[str]) -> bool:
    """OR semantics, case-insensitive substring over title, question, customIdentifier."""
    if not terms:
        return True
    hay = " \n".join(str(row.get(k) or "") for k in _SEARCH_KEYS).lower()
    return any(t.lower() in hay for t in terms)


def strip_increment_terms(terms: list[str], n: int) -> list[str]:
    """Drop terms that are exactly an increment tag for n ('INC3' / 'INC 3', any case)."""
    tag = re.compile(rf"^inc\s*{int(n)}$", re.IGNORECASE)
    return [t for t in terms if not tag.match(t.strip())]
