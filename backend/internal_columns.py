"""NYA internal columns: types, validation and name rules (pure, no I/O).

Spec: docs/superpowers/specs/2026-12-04-internal-columns-design.md. A column is keyed
`nya:<id>` in views, rows and exports; its values are validated here (the server is the
authority; the frontend mirrors the limits for instant feedback)."""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from datetime import date
from typing import Any

from backend.store import check_item_kind, fold_name

TYPES = ("text", "notes", "date", "choice", "yesno", "number", "person")
AVAILABLE_TYPES = TYPES[:-1]
SCOPES = ("view", "project")
KEY_PREFIX = "nya:"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_NAME, MAX_TEXT, MAX_NOTES = 80, 500, 10_000
MAX_OPTIONS, MAX_OPTION_LABEL, MAX_COLUMNS = 100, 80, 200
MAX_NUMBER = 1e15
MAX_ID_SLUG = 36
AUDIT_ACTIONS = ("internal_column_created", "internal_column_updated",
                 "internal_column_archived", "internal_column_restored", "internal_value_set")
_OPTION_ID_RE = re.compile(r"^o([1-9][0-9]{0,8})$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TEXT_FOLD_RE = re.compile(r"\r\n|[\r\n\t]")

__all__ = ["TYPES", "AVAILABLE_TYPES", "SCOPES", "KEY_PREFIX", "ID_RE", "InvalidValue",
           "InvalidColumn", "column_key", "parse_key", "split_fields", "fold_name",
           "check_name", "new_column_id", "name_conflict", "check_new_column",
           "validate_options", "validate_value", "display_value", "may_list", "copy_plan",
           "sort_key"]


class InvalidValue(ValueError):
    """A cell value refused; `code` is bad_text | too_long | bad_date | bad_number |
    bad_yesno | unknown_option | retired_option | bad_person."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InvalidColumn(ValueError):
    """A column definition refused; `code` is invalid_name | invalid_type |
    type_not_available | invalid_scope | invalid_options | too_many_options."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ------------------------------------------------------------------ keys

def column_key(col_id: str) -> str:
    if not isinstance(col_id, str) or not ID_RE.match(col_id):
        raise ValueError(f"invalid internal column id {col_id!r}")
    return KEY_PREFIX + col_id


def parse_key(key: object) -> str | None:
    """`"nya:hot"` -> `"hot"`; anything else (other keys, a malformed id) -> None."""
    if not isinstance(key, str) or not key.startswith(KEY_PREFIX):
        return None
    col_id = key[len(KEY_PREFIX):]
    return col_id if ID_RE.match(col_id) else None


def split_fields(fields) -> tuple[Any, list[str]]:
    """(fields without `nya:` keys, the `nya:` keys in order). `None` / `"*"` (and any
    non-list) pass through with no keys."""
    if not isinstance(fields, (list, tuple)):
        return fields, []
    rest, keys = [], []
    for f in fields:
        (keys if isinstance(f, str) and f.startswith(KEY_PREFIX) else rest).append(f)
    return rest, keys


# ------------------------------------------------------------------ names and definitions

def _bad_chars(s: str) -> bool:
    return any(unicodedata.category(c)[0] == "C" for c in s)


def check_name(name: object) -> str:
    if not isinstance(name, str):
        raise InvalidColumn("invalid_name")
    name = name.strip()
    if not 1 <= len(name) <= MAX_NAME or _bad_chars(name):
        raise InvalidColumn("invalid_name")
    return name


def new_column_id(name: str, taken: set[str]) -> str:
    """ASCII slug of `name` (at most 36 characters, "col" when nothing is left); "-2",
    "-3"... on a clash with `taken` (every id ever issued, archived ones included)."""
    ascii_name = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.decode().lower()).strip("-")
    slug = slug[:MAX_ID_SLUG].strip("-") or "col"
    if slug not in taken:
        return slug
    n = 2
    while f"{slug}-{n}" in taken:
        n += 1
    return f"{slug}-{n}"


def _live(c: dict) -> bool:
    return c.get("archivedAt") is None


def name_conflict(name: str, scope: str, view_id: str | None, columns: list[dict],
                  exclude_id: str | None = None) -> dict | None:
    """The non-archived column (other than `exclude_id`) whose name clashes (folded) with
    `name` in `scope`: a project-scope name with any column; a view-scope name with the same
    view's columns and with every project-scope column. None when free."""
    folded = fold_name(name)
    for c in columns:
        if not _live(c) or (exclude_id is not None and c.get("id") == exclude_id):
            continue
        if fold_name(c.get("name")) != folded:
            continue
        if (scope == "project" or c.get("scope") == "project"
                or c.get("viewId") == view_id):
            return c
    return None


def validate_options(options: object, previous: list[dict] | None) -> list[dict]:
    """Normalized `[{id, label, retired}]` in input order. An entry without an id gets
    `o<N>`, N = 1 + the highest number ever issued (previous ids, retired ones included), so
    ids are never reused; every previous id must still be present (retire, never remove);
    labels 1-80 characters, unique (folded) among all options."""
    if not isinstance(options, list):
        raise InvalidColumn("invalid_options")
    if len(options) > MAX_OPTIONS:
        raise InvalidColumn("too_many_options")
    previous = previous or []
    prev_ids = [o["id"] for o in previous]

    def num(oid: str) -> int:
        m = _OPTION_ID_RE.match(oid)
        return int(m.group(1)) if m else 0

    highest = max((num(i) for i in prev_ids), default=0)
    out, ids, labels = [], set(), set()
    for o in options:
        if not isinstance(o, dict):
            raise InvalidColumn("invalid_options")
        oid = o.get("id")
        label = o.get("label")
        retired = o.get("retired", False)
        if not isinstance(label, str) or not isinstance(retired, bool):
            raise InvalidColumn("invalid_options")
        label = label.strip()
        if not 1 <= len(label) <= MAX_OPTION_LABEL or _bad_chars(label):
            raise InvalidColumn("invalid_options")
        if oid is not None:
            if not isinstance(oid, str) or not _OPTION_ID_RE.match(oid) or oid in ids:
                raise InvalidColumn("invalid_options")
            highest = max(highest, num(oid))
        if fold_name(label) in labels:
            raise InvalidColumn("invalid_options")
        labels.add(fold_name(label))
        if oid is not None:
            ids.add(oid)
        out.append({"id": oid, "label": label, "retired": retired})
    if not set(prev_ids) <= ids:
        raise InvalidColumn("invalid_options")
    for o in out:
        if o["id"] is None:
            highest += 1
            o["id"] = f"o{highest}"
    return out


def check_new_column(body: dict) -> dict:
    """`{name, type, scope, viewId?, options?, itemKind?}` -> normalized definition;
    InvalidColumn (or ValueError for an unknown item kind)."""
    if not isinstance(body, dict):
        raise InvalidColumn("invalid_type")
    kind = body.get("itemKind") or "rfi"
    check_item_kind(kind)
    name = check_name(body.get("name"))
    type_ = body.get("type")
    if type_ not in TYPES:
        raise InvalidColumn("invalid_type")
    if type_ not in AVAILABLE_TYPES:
        raise InvalidColumn("type_not_available")
    scope = body.get("scope")
    view_id = body.get("viewId")
    if scope not in SCOPES:
        raise InvalidColumn("invalid_scope")
    if scope == "view" and not (isinstance(view_id, str) and view_id):
        raise InvalidColumn("invalid_scope")
    if scope == "project" and view_id is not None:
        raise InvalidColumn("invalid_scope")
    raw = body.get("options")
    if type_ == "choice":
        options = validate_options(raw if raw is not None else [], None)
    elif raw:
        raise InvalidColumn("invalid_options")
    else:
        options = []
    return {"name": name, "type": type_, "scope": scope,
            "viewId": view_id if scope == "view" else None, "options": options,
            "itemKind": kind}


def may_list(column: dict, view: dict) -> bool:
    """A project-scope column, or a view-scope column owned by this very view (same id and
    created_at: a view recreated under the same id is another view)."""
    if column.get("scope") == "project":
        return True
    return (column.get("viewId") == view.get("id")
            and column.get("viewCreatedAt") == view.get("created_at"))


def copy_plan(sources: list[dict], view_id: str, columns: list[dict]) -> tuple[list[dict], list[str]]:
    """New view-scope definitions for `view_id` copying each source's name, type and options
    (ids, labels, retired flags as they are); no values. A name clashing with `columns` or a
    copy planned before it is skipped and returned; archived sources are skipped."""
    planned: list[dict] = []
    skipped: list[str] = []
    for src in sources:
        if not _live(src):
            continue
        name = src["name"]
        probe = columns + [{**p, "id": None, "archivedAt": None} for p in planned]
        if name_conflict(name, "view", view_id, probe) is not None:
            skipped.append(name)
            continue
        planned.append({"name": name, "type": src["type"], "scope": "view",
                        "viewId": view_id, "options": copy.deepcopy(src.get("options") or [])})
    return planned, skipped


# ------------------------------------------------------------------ values

def _option(column: dict, oid) -> dict | None:
    for o in column.get("options") or []:
        if o.get("id") == oid:
            return o
    return None


def validate_value(column: dict, value: object) -> object:
    """The normalized value to store, or None (clears); InvalidValue."""
    if value is None:
        return None
    t = column.get("type")
    if t in ("text", "notes"):
        if not isinstance(value, str):
            raise InvalidValue("bad_text")
        if t == "text":
            value = _TEXT_FOLD_RE.sub(" ", value).strip()
            limit = MAX_TEXT
        else:
            value = value.rstrip()
            if not value.strip():
                value = ""
            limit = MAX_NOTES
        if not value:
            return None
        if len(value) > limit:
            raise InvalidValue("too_long")
        return value
    if t == "date":
        m = _DATE_RE.match(value) if isinstance(value, str) else None
        if not m:
            raise InvalidValue("bad_date")
        y, mo, d = (int(x) for x in m.groups())
        if not 1900 <= y <= 2199:
            raise InvalidValue("bad_date")
        try:
            date(y, mo, d)
        except ValueError:
            raise InvalidValue("bad_date") from None
        return value
    if t == "number":
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or abs(value) > MAX_NUMBER):
            raise InvalidValue("bad_number")
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    if t == "yesno":
        if not isinstance(value, bool):
            raise InvalidValue("bad_yesno")
        return value
    if t == "choice":
        opt = _option(column, value) if isinstance(value, str) else None
        if opt is None:
            raise InvalidValue("unknown_option")
        if opt.get("retired"):
            raise InvalidValue("retired_option")
        return value
    raise InvalidValue("bad_person")


def _number_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value)


def display_value(column: dict, value: object) -> str | None:
    """What the table and export show (never an id); parity with the frontend."""
    if value is None:
        return None
    t = column.get("type")
    if t == "choice":
        opt = _option(column, value)
        if opt is None:
            return "Unknown option"
        return opt["label"] + (" (retired)" if opt.get("retired") else "")
    if t == "yesno":
        return "Yes" if value else "No"
    if t == "number":
        return _number_text(value)
    if t == "date":
        m = _DATE_RE.match(value) if isinstance(value, str) else None
        return f"{m.group(2)}/{m.group(3)}/{m.group(1)}" if m else str(value)
    return str(value)


def sort_key(column: dict, value: object) -> tuple:
    """Sort order of what the cell shows (parity with the frontend comparator): choice by
    option position (active before retired, unknown after), numbers numeric, dates ISO, Yes
    before No, text casefolded; None always last."""
    if value is None:
        return (9,)
    t = column.get("type")
    if t == "choice":
        options = column.get("options") or []
        for pos, o in enumerate(options):
            if o.get("id") == value:
                return (1, pos) if o.get("retired") else (0, pos)
        return (2, 0)
    if t == "number":
        return (0, value)
    if t == "yesno":
        return (0, 0 if value else 1)
    return (0, str(value).casefold())
