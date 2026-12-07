"""Field value accessors for the condition engine (pure, no I/O).

One place that reads a value out of a stored RFI for a condition leaf: built-in keys, custom
attributes (by id), the pseudo-fields `daysOpen` / `anyText` and the injected
`receivedByNyaAt`; plus people ids, Pacific calendar dates, status groups and option names.

Submittals (`kind="submittal"`) read the dict `submittal_rows.engine_data` builds (record +
derived values + resolved party names), and only the keys of `submittal_fields.BUILTIN_FIELDS`
(plus `anyText`): any other key (e.g. `source`) has no value here, and the model refuses it in a
condition. Party values are names (a `{name, ...}` object reads as its name).

Discipline and Category (`acc.fields.VALUE_LIST_KEYS`) are lists of names with no option ids;
`with_value_lists` gives the conditions catalog an option per distinct stored value (id = the
text) so they filter like any dropdown. The project catalog itself is left as it is, so the
field catalog JSON and every view stay unchanged.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable
from datetime import date, datetime

from backend.acc.fields import BUILTIN_KEYS, VALUE_LIST_KEYS
from backend.catalog import Catalog, CatalogField, CatalogOption, _sorted_options
from backend.conditions.model import PSEUDO_FIELDS, ConditionContext
from backend.conditions.tags import normalize
from backend.fields import attr_values, epoch_ms_date, search_text
from backend.inc3_log import PT, calendar_date
from backend.inc3_log import pt_date as _instant_pt_date
from backend.rfi_rules import STATUS_GROUPS
from backend.store import fold_name

__all__ = [
    "CLOSED_STATUSES", "PSEUDO_FIELDS", "PT", "RECEIVED_KEY", "STATUS_GROUPS", "date_values",
    "days_open", "option_labels_for", "person_ids", "pt_date", "raw_values", "text_values",
    "today", "value_list_options", "with_value_lists",
]

RECEIVED_KEY = "receivedByNyaAt"
ANY_TEXT_KEY = "anyText"
DAYS_OPEN_KEY = "daysOpen"

CLOSED_STATUSES = ("closed", "void")

_PERSON_ID_KEYS = ("id", "oxygenId", "autodeskId")
_BARE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_ONLY_TYPE = "date"


# ---------------------------------------------------------------- raw values

def _present(value) -> bool:
    return value is not None and value != ""


def _submittal_values(data: dict, key: str) -> list:
    from backend.submittal_fields import BUILTIN_KEYS as SUBMITTAL_KEYS

    if key == ANY_TEXT_KEY:
        return [search_text(data, "submittal")]
    if key not in SUBMITTAL_KEYS:
        return []
    value = data.get(key)
    if key == "package" and data.get("_packageAliases"):
        # id and name both match (`submittal_rows.PACKAGE_ALIASES_KEY`): conditions and
        # records written before packages were keyed by id keep matching
        value = data["_packageAliases"]
    out = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict) and "name" in item:  # a party: its name only
            item = item.get("name")
        if _present(item):
            out.append(item)
    return out


def raw_values(data: dict, key: str, *, kind: str = "rfi") -> list:
    """The stored values of one field, empty ones dropped. Built-ins: `data[key]` as a list
    (list values flattened one level); custom keys: the values of every `customAttributes`
    entry with that id; `anyText`: the search-box text; `receivedByNyaAt`: as injected by the
    caller. Unknown keys and `daysOpen` (see `days_open`) have none. `kind="submittal"`: the
    `engine_data` dict, its built-in keys only (see the module doc)."""
    if kind != "rfi":
        return _submittal_values(data, key)
    if key == ANY_TEXT_KEY:
        return [search_text(data)]
    if key in BUILTIN_KEYS:
        value = data.get(key)
        items = value if isinstance(value, list) else [value]
        out = []
        for item in items:
            out.extend(item if isinstance(item, list) else [item])
        return [v for v in out if _present(v)]
    if key in PSEUDO_FIELDS:
        return []
    out = []
    for attr in data.get("customAttributes") or []:
        if isinstance(attr, dict) and attr.get("id") == key:
            out.extend(attr_values(attr))
    return out


def text_values(data: dict, key: str, *, kind: str = "rfi") -> list[str]:
    """The field's scalar values as `normalize()`-d text (people, lists of objects dropped)."""
    out = []
    for v in raw_values(data, key, kind=kind):
        if isinstance(v, (dict, list)):
            continue
        text = normalize(v)
        if text:
            out.append(text)
    return out


def person_ids(value) -> set[str]:
    """Every person id in a stored people value: `id` / `oxygenId` / `autodeskId` of dicts
    (nested lists followed), plain strings as ids."""
    out: set[str] = set()
    if isinstance(value, str):
        if value:
            out.add(value)
    elif isinstance(value, dict):
        out.update(str(value[k]) for k in _PERSON_ID_KEYS if _present(value.get(k)))
    elif isinstance(value, list):
        for item in value:
            out |= person_ids(item)
    return out


# ---------------------------------------------------------------- dates

def pt_date(value, *, date_only: bool = False) -> date | None:
    """The Pacific calendar date of a stored timestamp; a bare `YYYY-MM-DD` is that date.
    `date_only` fields (ACC stores them as midnight UTC) read as their UTC calendar day, the
    day the table shows; so do 13-digit epoch milliseconds (how ACC stores some date custom
    fields). Unreadable values -> None."""
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    epoch_day = epoch_ms_date(value)
    if epoch_day is not None:
        return epoch_day
    if date_only or (isinstance(value, str) and _BARE_DATE.match(value)):
        return calendar_date(value)
    return _instant_pt_date(value)


def date_values(data: dict, key: str, catalog: Catalog, *, kind: str = "rfi") -> list[date]:
    """The field's values as calendar dates (unreadable ones dropped); date-only catalog
    fields (`type == "date"`, e.g. the due date) by their stored day."""
    f = catalog.field(key)
    date_only = f is not None and f.type == _DATE_ONLY_TYPE
    out = []
    for v in raw_values(data, key, kind=kind):
        d = pt_date(v, date_only=date_only)
        if d is not None:
            out.append(d)
    return out


def today(ctx: ConditionContext) -> date:
    """"Today" for every date leaf: the Pacific date of `ctx.now_pt`."""
    now = ctx.now_pt
    return now.astimezone(PT).date() if now.tzinfo else now.date()


def days_open(data: dict, ctx: ConditionContext) -> int | None:
    """Whole Pacific days from creation to closing (closed / void with a close date), else to
    today; None without a creation date. Never negative."""
    created = pt_date(data.get("createdAt"))
    if created is None:
        return None
    end = None
    if data.get("status") in CLOSED_STATUSES:
        end = pt_date(data.get("closedAt"))
    return max(((end or today(ctx)) - created).days, 0)


# ---------------------------------------------------------------- options

def _option_for(f: CatalogField, value) -> CatalogOption | None:
    if not isinstance(value, str):
        return None
    opt = f.option(value)
    if opt is not None:
        return opt
    return next((o for o in f.options if f.matches_option(o.id, value)), None)


def option_labels_for(data: dict, key: str, catalog: Catalog,
                      memo: dict | None = None, *, kind: str = "rfi") -> list[str]:
    """The catalog name of the option each stored value matches (`matches_option`: id exactly
    first, then folded name). Unknown or unnamed options contribute nothing. `memo`: a dict
    kept for one `catalog` and `key` (stored value -> name or None), so each distinct value
    is looked up once (a compiled condition keeps one per field)."""
    f = catalog.field(key)
    if f is None:
        return []
    out = []
    for v in raw_values(data, key, kind=kind):
        if memo is not None and isinstance(v, str):
            name = memo.get(v, _MISSING)
            if name is _MISSING:
                opt = _option_for(f, v)
                name = memo[v] = opt.name if opt is not None and opt.name else None
        else:
            opt = _option_for(f, v)
            name = opt.name if opt is not None and opt.name else None
        if name:
            out.append(name)
    return out


_MISSING = object()


def value_list_options(rfis: Iterable[dict], key: str) -> tuple[CatalogOption, ...]:
    """One option per distinct stored value of a value-list field (folded; the first spelling
    seen is kept as id and name), in the catalog's natural order."""
    seen: dict[str, str] = {}
    for data in rfis:
        for v in raw_values(data, key):
            if not isinstance(v, str):
                continue
            text = v.strip()
            if text:
                seen.setdefault(fold_name(text), text)
    return _sorted_options([{"option_id": t, "name_sync": t} for t in seen.values()])


def with_value_lists(catalog: Catalog, rfis: Iterable[dict]) -> Catalog:
    """The catalog conditions use: Discipline and Category as `options` fields whose options
    are their distinct stored values (`rfis` = the project's stored RFIs). Other fields are
    the same objects; `catalog` is not changed."""
    rows = list(rfis)
    fields = tuple(
        dataclasses.replace(f, value_kind="options", options=value_list_options(rows, f.key))
        if f.key in VALUE_LIST_KEYS and f.origin == "builtin" else f
        for f in catalog.fields)
    return dataclasses.replace(catalog, fields=fields)
