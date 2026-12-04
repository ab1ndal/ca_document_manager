"""Pure helpers: field list, custom attribute flattening, field picking, query parsing."""
from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

_FIELD_LIST_PATH = Path(__file__).parent / "userInput" / "fieldList.json"

ROW_META = (
    "id", "customIdentifier", "title", "status", "matchedBy", "reason",
    "signature", "decision", "decisionVersion", "decisionStale", "newState", "flags",
)

# Mirrors the enabled keys of frontend/src/lib/fieldDefaults.js DEFAULT_FIELDS.
DEFAULT_FIELD_KEYS = ("customIdentifier", "title", "question", "createdAt", "dueDate", "status")

# String fields searched by matches_query.
_SEARCH_KEYS = ("title", "question", "customIdentifier")


@lru_cache(maxsize=1)
def _field_list() -> dict:
    """The parsed `fieldList.json`, read once. Shared: never mutate it or hand it out."""
    with open(_FIELD_LIST_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_field_list() -> dict:
    """The field list (a fresh copy: callers may change it without touching the cache)."""
    return copy.deepcopy(_field_list())


def increment_options(key: str | None) -> dict[str, str]:
    """The field list's options (id -> label) of the custom field `key` (the project's
    Increment field, found by name: `named_fields.increment_field`); {} when it has none."""
    group = _field_list().get("custom_groups", {}).get(key, {}) if key else {}
    return dict(group.get("options", {}))


def attribute_label(attr_id: str, learned: dict | None = None) -> str:
    """Label of a custom attribute; unknown ids read "Custom field" (IDs are never shown)."""
    return attribute_labels(learned).get(attr_id) or "Custom field"


_ORDER_PREFIX = re.compile(r"^\s*\d+\s*[-–—.:)]\s*")


def norm_attr_name(name) -> str:
    """Attribute name for matching: ACC's "NN - " ordering prefix dropped, case and spacing
    folded ("14 - Impact To Ongoing Work" == "impact to ongoing work")."""
    text = _ORDER_PREFIX.sub("", str(name or ""))
    return " ".join(text.split()).lower()


def norm_label(label) -> str:
    """Option label for matching (case and spacing folded)."""
    return " ".join(str(label or "").split()).lower()


@lru_cache(maxsize=1)
def _attribute_labels() -> dict[str, str]:
    fl = _field_list()
    out = {k: v.get("label") for k, v in fl.get("custom_groups", {}).items() if v.get("label")}
    for g in fl.get("groups", []):
        if g.get("category") == "customAttributes" and g.get("key") and g.get("label"):
            out.setdefault(g["key"], g["label"])
    return out


def attribute_labels(learned: dict | None = None) -> dict[str, str]:
    """attr id -> label for every custom attribute the field list knows, plus names learned
    from an ACC export (`learned` = `Store.get_attribute_labels()`); the field list wins."""
    out = dict((learned or {}).get("attributes") or {})
    out.update(_attribute_labels())
    return out


def option_labels(learned: dict | None = None) -> dict[str, dict[str, str]]:
    """attr id -> {option id -> label}: fieldList custom_groups, learned labels fill gaps."""
    out = {k: dict(v) for k, v in ((learned or {}).get("options") or {}).items()
           if isinstance(v, dict)}
    for k, v in _field_list().get("custom_groups", {}).items():
        out.setdefault(k, {}).update(v.get("options") or {})
    return out


def field_catalog(learned: dict | None = None) -> list[dict]:
    """The selectable fields (`groups`), plus custom attributes named by an ACC export that the
    field list does not have (they stay hidden until a name is known)."""
    groups = copy.deepcopy(_field_list().get("groups", []))
    if not learned:
        return list(groups)
    known = {g.get("key") for g in groups}
    names = (learned or {}).get("attributes") or {}
    opts = (learned or {}).get("options") or {}
    extra = []
    for aid, name in sorted(names.items(), key=lambda kv: norm_attr_name(kv[1])):
        if aid in known or not str(name or "").strip():
            continue
        g = {"key": aid, "label": str(name).strip(), "type": "string",
             "category": "customAttributes"}
        if opts.get(aid):
            g["options"] = [{"key": k, "label": v}
                            for k, v in sorted(opts[aid].items(), key=lambda kv: kv[1])]
        extra.append(g)
    return list(groups) + extra


def custom_field_order(learned: dict | None = None) -> list[str]:
    """Custom attribute ids in display order: the field list's custom-attribute fields, then its
    other known ids (`custom_groups`), then names learned from an ACC export (alphabetical, the
    same order as `field_catalog`)."""
    fl = _field_list()
    order = [g["key"] for g in fl.get("groups", [])
             if g.get("category") == "customAttributes" and g.get("key")]
    order += list(fl.get("custom_groups", {}))
    names = (learned or {}).get("attributes") or {}
    order += [aid for aid, _ in sorted(names.items(), key=lambda kv: norm_attr_name(kv[1]))]
    return list(dict.fromkeys(order))


def attr_values(attr: dict) -> list:
    """The non-empty values of one customAttributes entry (`values` list or single `value`)."""
    return _attr_values(attr)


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


_UUID_TEXT = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_UUID = re.compile(rf"^{_UUID_TEXT}$", re.I)
UNNAMED_FIELD = "Unnamed field"  # a custom field with no name (its id is never shown)
UNNAMED_OPTION = "Unnamed option"  # an option with no name: numbered per field when known
UNLABELLED_OPTION = UNNAMED_OPTION  # an option id the catalog does not know (never shown raw)


def unnamed_field_label(n: int) -> str:
    """The neutral, numbered label of the n-th unnamed custom field ("Unnamed field 2")."""
    return f"{UNNAMED_FIELD} {n}" if n > 0 else UNNAMED_FIELD


def unnamed_option_label(n: int) -> str:
    """The neutral, numbered label of a field's n-th unnamed option ("Unnamed option 1")."""
    return f"{UNNAMED_OPTION} {n}" if n > 0 else UNNAMED_OPTION


# Epoch milliseconds with 13 digits: 2001-09-09 .. 2286-11-20. ACC date custom fields can be
# stored this way (a "number" that is really a date picker value, always midnight UTC).
_EPOCH_MS_MIN, _EPOCH_MS_MAX = 10 ** 12, 10 ** 13 - 1
_MS_PER_DAY = 86_400_000


def epoch_ms_date(value) -> date | None:
    """The calendar day of a 13-digit epoch-milliseconds date value, else None. Only a number
    (int or integral float, never text) at exactly midnight UTC counts: ACC stores a date-only
    value that way, while a 13-digit code ("2024010112345") or an ordinary large number almost
    never lands on a whole day and must not be shown as a date. The UTC day: the app shows such
    dates by their stored day (as the due date), so PT never shifts it to the day before."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    if (not isinstance(value, int) or not _EPOCH_MS_MIN <= value <= _EPOCH_MS_MAX
            or value % _MS_PER_DAY):
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()


def date_value_text(value):
    """A date custom-field value for display: epoch milliseconds -> "YYYY-MM-DD"; anything
    else (ISO text) unchanged."""
    d = epoch_ms_date(value)
    return d.isoformat() if d is not None else value


def _option_text(value, options: dict) -> str:
    """Option id -> label. An unknown option id is never shown raw (user rule: no IDs in the UI);
    free-text values (text/number attributes) are shown as they are. ACC activity differences
    carry objects: an option `{"id", "name"}` reads as the catalog label for its id, else its
    own name; a text value `{"name": text}` as the text; nothing usable -> "Unnamed option"."""
    if isinstance(value, dict):
        vid = value.get("id")
        if isinstance(vid, str) and vid in options:
            return str(options[vid])
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return _option_text(name.strip(), options)
        if isinstance(name, (int, float)) and not isinstance(name, bool):
            return str(name)
        return UNLABELLED_OPTION if value.get("id") else ""
    if isinstance(value, list):
        return ", ".join(_option_text(v, options) for v in value if v is not None and v != "")
    if isinstance(value, str):
        if value in options:
            return str(options[value])
        return UNLABELLED_OPTION if _UUID.match(value.strip()) else value
    return str(value)


def is_uuid(value) -> bool:
    """A whole value that is an ACC id (never shown in the UI)."""
    return isinstance(value, str) and bool(_UUID.match(value.strip()))


def flatten_custom_attributes(rfi: dict, locations: dict | None = None,
                              labels: dict | None = None, options: dict | None = None,
                              dates=None) -> dict:
    """Return a new dict with customAttributes flattened to {attr_id: "label, label"}.
    Option ids use the field list plus learned `labels` (`Store.get_attribute_labels()`), or a
    precomputed `options` map (`option_labels(labels)`); unknown option ids read
    "Unnamed option", free text is kept. A `locations` list (ids or {id, name}) becomes a
    list of names, using `locations` (id -> path) when known. Attributes in `dates` (date
    custom fields) read epoch-millisecond values as "YYYY-MM-DD" (stored data unchanged)."""
    out = {k: v for k, v in rfi.items() if k != "customAttributes"}
    dates = dates or ()
    mapping = options if options is not None else option_labels(labels)
    for attr in rfi.get("customAttributes") or []:
        if not isinstance(attr, dict):
            continue
        attr_id = attr.get("id")
        values = _attr_values(attr)
        if not attr_id or not values:
            continue
        options_ = mapping.get(attr_id, {})
        if attr_id in dates:
            values = [date_value_text(v) for v in values]
        out[attr_id] = ", ".join(_option_text(v, options_) for v in values)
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
    terms, in_quotes = [], False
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


def search_text(row: dict) -> str:
    """The text the search box (and the "Any text" condition field) looks in: title, question
    and RFI number, as stored."""
    return " \n".join(str(row.get(k) or "") for k in _SEARCH_KEYS)


def matches_query(row: dict, terms: list[str]) -> bool:
    """OR semantics, case-insensitive substring over title, question, customIdentifier."""
    if not terms:
        return True
    hay = search_text(row).lower()
    return any(t.lower() in hay for t in terms)


def strip_increment_terms(terms: list[str], n: int) -> list[str]:
    """Drop terms that are exactly an increment tag for n ('INC3' / 'INC 3', any case)."""
    tag = re.compile(rf"^inc\s*{int(n)}$", re.IGNORECASE)
    return [t for t in terms if not tag.match(t.strip())]
