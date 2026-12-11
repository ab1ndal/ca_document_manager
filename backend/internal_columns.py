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
from typing import Any, NamedTuple

from backend.item_kinds import ALL_KINDS
from backend.people_directory import MAX_PERSONS_PER_VALUE, display_suffix
from backend.store import UNSET, fold_name

TYPES = ("text", "notes", "date", "choice", "yesno", "number", "person", "files")
AVAILABLE_TYPES = TYPES
# A Person column is project scope only (one owner per RFI, whichever view shows it). Its
# value is an ordered team of project directory ids, first = lead (people-directory plan,
# Task 5); ids are opaque 12-hex strings, never shown.
PERSON_ID_RE = re.compile(r"^[0-9a-f]{12}$")
UNKNOWN_PERSON = "Unknown person"
SCOPES = ("view", "project")
# The item kinds a column may be created for (every kind; the route also refuses a kind the
# project has not switched on: 404 `kind_not_enabled`). A column belongs to one kind: it is
# listed, named and copied only among that kind's views and columns.
ROUTE_ITEM_KINDS = ALL_KINDS
KEY_PREFIX = "nya:"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_NAME, MAX_TEXT, MAX_NOTES = 80, 500, 10_000
MAX_OPTIONS, MAX_OPTION_LABEL, MAX_COLUMNS = 100, 80, 200
MAX_NUMBER = 1e15
MAX_ID_SLUG = 36
# Files columns (autofill spec): a cell is an ordered list of file links; RFI columns only
MAX_FILES, MAX_FILE_REF, MAX_FILE_NAME = 50, 1000, 255
FILE_SOURCES = ("acc",)  # "share" (Azure File Share) is the next phase
FILES_KINDS = ("rfi",)
# auto-fill rules (`autofill`): rule -> the column type it fills
AUTOFILL_RULES = {"detail_refs": "text", "attachments": "files"}
AUTOFILL_CONTAINS_MAX = 40
AUDIT_ACTIONS = ("internal_column_created", "internal_column_updated",
                 "internal_column_archived", "internal_column_restored", "internal_value_set")
# view rows carry Notes values cut to this many characters (`_internalTrunc` names the cut
# cells); the full text comes from the one-RFI read (`Store.get_internal_cell`)
NOTES_PREVIEW = 200
# people are shown by display name only; a write without one reads as this
TEAMMATE = "A teammate"


def who(name) -> str:
    """The display name stored with a write, else the neutral "A teammate"."""
    return name.strip() if isinstance(name, str) and name.strip() else TEAMMATE


class ColumnValues(NamedTuple):
    """The stored cells of one column, as `Store.get_internal_values` reads them."""
    type: str
    cells: dict[str, tuple[str, int]]  # rfi id -> (value as JSON text, "null" = cleared; version)
    truncated: frozenset[str]  # rfi ids whose JSON text is a preview (`NOTES_PREVIEW`)


def preview_text(type_: str, value, preview: int | None) -> tuple[Any, bool]:
    """(the value a view row carries, whether it was cut): Notes longer than `preview`
    characters are cut to it; anything else, or `preview` None, is kept."""
    if (preview is not None and type_ == "notes" and isinstance(value, str)
            and len(value) > preview):
        return value[:preview], True
    return value, False


def stored_person_ids(value: object) -> list[str]:
    """The ids a stored (or embedded) Person value holds, never raising: a list's string
    entries in order, a bare string as one; anything else none."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


_OPTION_ID_RE = re.compile(r"^o([1-9][0-9]{0,8})$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TEXT_FOLD_RE = re.compile(r"\r\n|[\r\n\t]")

__all__ = ["TYPES", "AVAILABLE_TYPES", "SCOPES", "KEY_PREFIX", "ID_RE", "InvalidValue",
           "InvalidColumn", "column_key", "parse_key", "split_fields", "fold_name",
           "check_name", "new_column_id", "name_conflict", "check_new_column",
           "validate_options", "validate_value", "display_value", "may_list", "copy_plan",
           "sort_key", "person_ids", "stored_person_ids", "display_initials",
           "PERSON_ID_RE", "UNKNOWN_PERSON"]


class InvalidValue(ValueError):
    """A cell value refused; `code` is bad_text | too_long | bad_date | bad_number |
    bad_yesno | unknown_option | retired_option | bad_person | unknown_person |
    duplicate_person | too_many_people."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InvalidColumn(ValueError):
    """A column definition refused; `code` is invalid_name | invalid_type |
    type_not_available | invalid_scope | invalid_options | too_many_options |
    person_project_scope | files_rfi_only | autofill_bad_rule | autofill_wrong_type |
    autofill_project_scope | autofill_rfi_only."""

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


def kind_of(column_or_view: dict) -> str:
    """The item kind of a column (`itemKind`) or a view (`item_kind`); absent = "rfi"."""
    return (column_or_view.get("itemKind") or column_or_view.get("item_kind") or "rfi")


def name_conflict(name: str, scope: str, view_id: str | None, columns: list[dict],
                  exclude_id: str | None = None, kind: str | None = None) -> dict | None:
    """The non-archived column (other than `exclude_id`) whose name clashes (folded) with
    `name` in `scope`: a project-scope name with any column; a view-scope name with the same
    view's columns and with every project-scope column. `kind`: only columns of that item
    kind count (an RFI "Addl Notes" never blocks a submittal one); None = every kind. None
    when free."""
    folded = fold_name(name)
    for c in columns:
        if not _live(c) or (exclude_id is not None and c.get("id") == exclude_id):
            continue
        if kind is not None and kind_of(c) != kind:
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
    if kind not in ROUTE_ITEM_KINDS:
        raise ValueError(f"unknown item kind {kind!r}")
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
    if type_ == "person" and scope != "project":
        raise InvalidColumn("person_project_scope")
    if type_ == "files" and kind not in FILES_KINDS:
        raise InvalidColumn("files_rfi_only")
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
    """A column of the view's item kind that is project scope, or view scope owned by this
    very view (same id and created_at: a view recreated under the same id is another view).
    A column of another kind is never listable."""
    if kind_of(column) != kind_of(view):
        return False
    if column.get("scope") == "project":
        return True
    return (column.get("viewId") == view.get("id")
            and column.get("viewCreatedAt") == view.get("created_at"))


def copy_plan(sources: list[dict], view_id: str, columns: list[dict], *,
              kind: str = "rfi") -> tuple[list[dict], list[str]]:
    """New view-scope definitions for `view_id` (a view of item kind `kind`) copying each
    source's name, type and options (ids, labels, retired flags as they are); no values (the
    definitions take the target view's kind when added). A source of another kind, or an
    archived one, is skipped; a name clashing with `columns`
    of that kind or a copy planned before it is skipped and returned."""
    planned: list[dict] = []
    skipped: list[str] = []
    for src in sources:
        if not _live(src) or kind_of(src) != kind:
            continue
        name = src["name"]
        probe = columns + [{**p, "id": None, "archivedAt": None} for p in planned]
        if name_conflict(name, "view", view_id, probe, kind=kind) is not None:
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


def person_ids(value: object) -> list[str]:
    """The ordered, distinct directory ids of a Person value (the shape only; the store
    checks they are people of the project): None / [] -> []; a bare string id -> [id]; a
    non-list -> bad_person; an entry that is not a 12-hex id -> unknown_person; duplicates
    -> duplicate_person; over `MAX_PERSONS_PER_VALUE` -> too_many_people."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise InvalidValue("bad_person")
    for v in value:
        if not isinstance(v, str) or not PERSON_ID_RE.match(v):
            raise InvalidValue("unknown_person")
    if len(set(value)) != len(value):
        raise InvalidValue("duplicate_person")
    if len(value) > MAX_PERSONS_PER_VALUE:
        raise InvalidValue("too_many_people")
    return list(value)


def validate_value(column: dict, value: object) -> object:
    """The normalized value to store, or None (clears); InvalidValue. Person: the
    `person_ids` list (empty -> None)."""
    if value is None:
        return None
    t = column.get("type")
    if t == "person":
        return person_ids(value) or None
    if t == "files":
        return file_list(value) or None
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


def file_list(value: object) -> list[dict]:
    """A Files value normalized: `[{src, ref, name}]` in order, at most MAX_FILES, a ref listed
    once (later repeats dropped). Shape and lengths only: a file may leave ACC later (the
    cell keeps it). -> InvalidValue("bad_files") / ("too_many_files")."""
    if not isinstance(value, list):
        raise InvalidValue("bad_files")
    out, seen = [], set()
    for f in value:
        if not isinstance(f, dict):
            raise InvalidValue("bad_files")
        src, ref, name = f.get("src"), f.get("ref"), f.get("name")
        if src not in FILE_SOURCES or not isinstance(ref, str) or not isinstance(name, str):
            raise InvalidValue("bad_files")
        name = name.strip()
        if not 1 <= len(ref) <= MAX_FILE_REF or not 1 <= len(name) <= MAX_FILE_NAME \
                or _bad_chars(ref) or _bad_chars(name):
            raise InvalidValue("bad_files")
        if ref in seen:
            continue
        seen.add(ref)
        out.append({"src": src, "ref": ref, "name": name})
    if len(out) > MAX_FILES:
        raise InvalidValue("too_many_files")
    return out


def file_names(value: object) -> list[str]:
    """The names of a stored Files value, never raising (anything else: [])."""
    return [str(f.get("name")) for f in value if isinstance(f, dict) and f.get("name")] \
        if isinstance(value, list) else []


def _number_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value)


def person_entry(people: dict | None, person_id: str) -> dict:
    """`people[person_id]` (`{label, initials, status}`), else the "Unknown person" entry."""
    entry = (people or {}).get(person_id)
    return entry if entry else {"label": UNKNOWN_PERSON, "initials": "", "status": "unknown"}


def display_value(column: dict, value: object, people: dict | None = None, *,
                  with_status: bool = False) -> str | None:
    """What the table and export show (never an id); parity with the frontend. Person: the
    team's labels from `people` (`{id: {label, initials, status}}` as `directory_labels`)
    joined with "; " ("Eleanor Siow (ES); Ana Zhou (AZ)"), an id not in it "Unknown
    person"; `with_status` adds " (inactive)" / " (left NYA)" (the archived-column export,
    read for PM review)."""
    if value is None:
        return None
    t = column.get("type")
    if t == "person":
        parts = []
        for pid in stored_person_ids(value):
            e = person_entry(people, pid)
            parts.append(e["label"] + (display_suffix(e.get("status") or "")
                                       if with_status else ""))
        return "; ".join(parts) or None
    if t == "files":
        return "; ".join(file_names(value)) or None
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


def display_initials(value: object, people: dict | None = None) -> str | None:
    """The team as the log writes it: initials joined with ", " ("AG, AZ"; a company's
    initials are its whole short label: "CB, YH, HDR, SCHUFF"); someone without initials by
    their label, an id not in `people` "Unknown person"."""
    parts = []
    for pid in stored_person_ids(value):
        e = person_entry(people, pid)
        parts.append((e.get("initials") or "").strip() or e["label"])
    return ", ".join(parts) or None


def sort_key(column: dict, value: object, people: dict | None = None) -> tuple:
    """Sort order of what the cell shows (parity with the frontend comparator): choice by
    option position (active before retired, unknown after), numbers numeric, dates ISO, Yes
    before No, text casefolded, Person by the lead's label (casefolded) then the team size;
    None (and an empty team) always last."""
    if value is None:
        return (9,)
    t = column.get("type")
    if t == "person":
        ids = stored_person_ids(value)
        if not ids:
            return (9,)
        return (0, person_entry(people, ids[0])["label"].casefold(), len(ids))
    if t == "choice":
        options = column.get("options") or []
        for pos, o in enumerate(options):
            if o.get("id") == value:
                return (1, pos) if o.get("retired") else (0, pos)
        return (2, 0)
    if t == "files":
        names = file_names(value)
        return (0, names[0].casefold(), len(names)) if names else (9,)
    if t == "number":
        return (0, value)
    if t == "yesno":
        return (0, 0 if value else 1)
    return (0, str(value).casefold())


# ------------------------------------------------------------------ store planning (pure)
# Shared by every Store implementation: each one locks the project row, reads the project's
# columns (and views), plans with the functions below and writes the planned rows with their
# audit rows in one transaction.

# (database column, API key) of an internal_columns row
COLUMN_FIELDS = (("id", "id"), ("item_kind", "itemKind"), ("name", "name"), ("type", "type"),
                 ("scope", "scope"), ("view_id", "viewId"), ("view_created_at", "viewCreatedAt"),
                 ("options", "options"), ("autofill", "autofill"),
                 ("archived_at", "archivedAt"),
                 ("archived_by", "archivedBy"), ("archived_by_name", "archivedByName"),
                 ("version", "version"), ("created_at", "createdAt"),
                 ("created_by", "createdBy"), ("created_by_name", "createdByName"),
                 ("updated_at", "updatedAt"), ("updated_by", "updatedBy"),
                 ("updated_by_name", "updatedByName"))
COLUMN_API_KEYS = tuple(api for _, api in COLUMN_FIELDS)


def owns(view: dict, column: dict) -> bool:
    """`view` owns the view-scope `column` (same id and created_at)."""
    return (column.get("scope") == "view" and column.get("viewId") == view.get("id")
            and column.get("viewCreatedAt") == view.get("created_at"))


def owned_live_names(columns: list[dict], view: dict) -> list[str]:
    return [c["name"] for c in columns if _live(c) and owns(view, c)]


def column_out(column: dict, views: list[dict]) -> dict:
    """The column as the store returns it: its fields plus `key` and `orphaned` (a
    non-archived view-scope column whose view is gone or was recreated)."""
    out = {k: copy.deepcopy(column.get(k)) for k in COLUMN_API_KEYS}
    out["key"] = KEY_PREFIX + column["id"]
    out["orphaned"] = bool(column.get("scope") == "view" and _live(column)
                           and not any(owns(v, column) for v in views))
    return out


def nya_entry(column: dict) -> dict:
    """The view `columns` entry listing `column` (shown)."""
    return {"key": KEY_PREFIX + column["id"], "label": column["name"],
            "type": f"nya-{column['type']}", "category": "nya", "enabled": True}


def plan_column(columns: list[dict], definition: dict, *, by: str, by_name: str | None,
                now, view_created_at=None) -> dict:
    """The new column row for `definition` (as `check_new_column` returns it) given every
    column of the project (archived ones included: ids are never reused). Live columns at
    MAX_COLUMNS -> ValueError("too_many_columns"); a folded-name clash -> DuplicateName."""
    from backend.errors import DuplicateName

    if sum(1 for c in columns if _live(c)) >= MAX_COLUMNS:
        raise ValueError("too_many_columns")
    clash = name_conflict(definition["name"], definition["scope"], definition.get("viewId"),
                          columns, kind=definition.get("itemKind") or "rfi")
    if clash is not None:
        raise DuplicateName(definition["name"], "internal_column")
    col_id = new_column_id(definition["name"], {c["id"] for c in columns})
    return {"id": col_id, "itemKind": definition.get("itemKind") or "rfi",
            "name": definition["name"], "type": definition["type"],
            "scope": definition["scope"], "viewId": definition.get("viewId"),
            "viewCreatedAt": view_created_at if definition["scope"] == "view" else None,
            "options": copy.deepcopy(definition.get("options") or []), "autofill": None,
            "archivedAt": None, "archivedBy": None, "archivedByName": None, "version": 1,
            "createdAt": now, "createdBy": by, "createdByName": by_name,
            "updatedAt": now, "updatedBy": by, "updatedByName": by_name}


def plan_view_columns(row: dict, columns: list[dict], *,
                      strip_foreign: bool = False) -> tuple[dict, list[str]]:
    """Check a view row about to be written against the project's NYA columns: a private
    view owning live columns -> ViewHasInternalColumns; every `nya:` key must name a column
    (archived allowed; else ValueError("unknown_internal_column")); a view-scope column not
    owned by this view -> ValueError("foreign_internal_column"), or with `strip_foreign`
    dropped and its name returned. -> (row, dropped names)."""
    from backend.errors import ViewHasInternalColumns

    if row.get("visibility") == "private":
        names = owned_live_names(columns, row)
        if names:
            raise ViewHasInternalColumns(row["id"], names)
    by_id = {c["id"]: c for c in columns}
    kept, dropped = [], []
    for entry in row.get("columns") or []:
        key = entry.get("key") if isinstance(entry, dict) else entry
        if isinstance(key, str) and key.startswith(KEY_PREFIX):
            col = by_id.get(parse_key(key) or "")
            if col is None:
                raise ValueError("unknown_internal_column")
            if kind_of(col) != kind_of(row) or (col["scope"] == "view"
                                                and not owns(row, col)):
                if not strip_foreign:
                    raise ValueError("foreign_internal_column")
                dropped.append(col["name"])
                continue
        kept.append(entry)
    if dropped:
        row = {**row, "columns": kept}
    return row, dropped


def scope_view_created_at(views: list[dict], definition: dict):
    """The owning view's created_at of a view-scope definition (None for project scope): the
    view must exist (ValueError("view_missing")) and be shared ("view_not_shared")."""
    if definition["scope"] != "view":
        return None
    view = next((v for v in views if v["id"] == definition.get("viewId")), None)
    if view is None:
        raise ValueError("view_missing")
    if view.get("visibility") != "shared":
        raise ValueError("view_not_shared")
    return view["created_at"]


def created_audit(column: dict, origin: dict | None = None) -> dict:
    """The `internal_column_created` audit detail."""
    detail = {"column": column["id"], "name": column["name"], "type": column["type"],
              "scope": column["scope"], "view": column.get("viewId")}
    if origin is not None:
        detail["origin"] = origin
    return detail


def plan_created_view(row: dict, columns: list[dict], *, strip_foreign: bool,
                      copy_internal: bool, by: str, now) -> tuple[dict, list[str], list[str],
                                                                  list[tuple[dict, dict]]]:
    """A new view row (`plan_new_view`) against the project's NYA columns -> (row, dropped
    names, copied names, [(new column, origin)]). Without `copy_internal`: as
    `plan_view_columns`. With it (Save as "Copy this view's NYA columns (empty)"; a shared
    view only, else ValueError("view_not_shared")): each live view-scope column of another
    view becomes a new view-scope column of the new view, its key at the same position; an
    archived one, a name clash or the limit drops the key (named)."""
    from backend.errors import DuplicateName

    if not copy_internal:
        row, dropped = plan_view_columns(row, columns, strip_foreign=strip_foreign)
        return row, dropped, [], []
    if row.get("visibility") != "shared":
        raise ValueError("view_not_shared")
    by_id = {c["id"]: c for c in columns}
    work = list(columns)
    entries, dropped, copied, created = [], [], [], []
    for entry in row.get("columns") or []:
        key = entry.get("key") if isinstance(entry, dict) else entry
        if isinstance(key, str) and key.startswith(KEY_PREFIX):
            col = by_id.get(parse_key(key) or "")
            if col is None:
                raise ValueError("unknown_internal_column")
            if col["scope"] == "view" and not owns(row, col):
                if not _live(col):
                    dropped.append(col["name"])
                    continue
                try:
                    new = plan_column(work, {"name": col["name"], "type": col["type"],
                                             "scope": "view", "viewId": row["id"],
                                             "options": col.get("options") or [],
                                             "itemKind": col.get("itemKind") or "rfi"},
                                      by=by, by_name=None, now=now,
                                      view_created_at=row["created_at"])
                except (ValueError, DuplicateName):
                    dropped.append(col["name"])
                    continue
                work.append(new)
                created.append((new, {"copiedFrom": {"column": col["id"],
                                                     "view": col["viewId"]}}))
                copied.append(col["name"])
                entries.append({**entry, "key": KEY_PREFIX + new["id"]})
                continue
        entries.append(entry)
    row, _ = plan_view_columns({**row, "columns": entries}, work)
    return row, dropped, copied, created


def plan_added_columns(definitions: list[dict], view: dict, columns: list[dict], *, by: str,
                       by_name: str | None, now) -> tuple[list[tuple[dict, dict]], list[str]]:
    """`add_internal_columns`' new columns for the shared `view`: every definition
    ({name, type, options, origin}) is checked first (InvalidColumn, nothing planned); a
    folded-name clash (with live columns or an earlier definition) is skipped and named; the
    batch over MAX_COLUMNS -> ValueError("too_many_columns"). -> ([(column, origin)],
    skipped names)."""
    kind = kind_of(view)
    normalized = []
    for d in definitions:
        if not isinstance(d, dict):
            raise InvalidColumn("invalid_type")
        n = check_new_column({"name": d.get("name"), "type": d.get("type"), "scope": "view",
                              "viewId": view["id"], "options": d.get("options") or None,
                              "itemKind": kind})
        normalized.append((n, d.get("origin")))
    work = list(columns)
    planned, skipped = [], []
    for n, origin in normalized:
        if name_conflict(n["name"], "view", view["id"], work, kind=kind) is not None:
            skipped.append(n["name"])
            continue
        col = plan_column(work, n, by=by, by_name=by_name, now=now,
                          view_created_at=view["created_at"])
        work.append(col)
        planned.append((col, origin))
    return planned, skipped


def has_internal_keys(columns) -> bool:
    return any(isinstance(k, str) and k.startswith(KEY_PREFIX)
               for k in ((c.get("key") if isinstance(c, dict) else c) for c in columns or []))


# The only type change a column allows: every Text value is a valid Notes value, so no stored
# value is rewritten. Any other change would need values converted (out of scope).
TYPE_CHANGES = {("text", "notes")}


def check_autofill(column: dict, rule) -> dict | None:
    """A column's auto-fill rule normalized (None clears it): `{"rule": "detail_refs", "v": 1}`
    on a Text column, `{"rule": "attachments", "v": 1, "contains": "SSK"}` on a Files column
    (`contains` 1-40 characters, matched case-insensitively in the shown file name). RFI
    columns of project scope only (one value per row, filled for every RFI NYA took part in).
    -> InvalidColumn(autofill_bad_rule | autofill_wrong_type | autofill_project_scope |
    autofill_rfi_only)."""
    if rule is None:
        return None
    if not isinstance(rule, dict) or rule.get("rule") not in AUTOFILL_RULES:
        raise InvalidColumn("autofill_bad_rule")
    name = rule["rule"]
    if column.get("type") != AUTOFILL_RULES[name]:
        raise InvalidColumn("autofill_wrong_type")
    if kind_of(column) != "rfi":
        raise InvalidColumn("autofill_rfi_only")
    if column.get("scope") != "project":
        raise InvalidColumn("autofill_project_scope")
    out = {"rule": name, "v": 1}
    if name == "attachments":
        contains = rule.get("contains")
        if not isinstance(contains, str) or _bad_chars(contains):
            raise InvalidColumn("autofill_bad_rule")
        contains = contains.strip()
        if not 1 <= len(contains) <= AUTOFILL_CONTAINS_MAX:
            raise InvalidColumn("autofill_bad_rule")
        out["contains"] = contains
    return out


def plan_column_update(columns: list[dict], cur: dict, *, name=None, options=None,
                       type_=None, autofill=UNSET) -> dict:
    """The changed fields of `cur` (name, options and/or type; validated). The name clash check
    is skipped while the column is archived (re-checked on restore). A type equal to the
    current one is no change; Text -> Notes is the only allowed change, any other
    InvalidColumn("type_change_not_allowed")."""
    from backend.errors import DuplicateName

    changes: dict = {}
    if type_ is not None and type_ != cur["type"]:
        if (cur["type"], type_) not in TYPE_CHANGES:
            raise InvalidColumn("type_change_not_allowed")
        changes["type"] = type_
    if name is not None:
        name = check_name(name)
        if _live(cur) and name_conflict(name, cur["scope"], cur.get("viewId"), columns,
                                        exclude_id=cur["id"], kind=kind_of(cur)) is not None:
            raise DuplicateName(name, "internal_column")
        changes["name"] = name
    if options is not None:
        if cur["type"] != "choice":
            raise InvalidColumn("invalid_options")
        changes["options"] = validate_options(options, cur.get("options") or [])
    after = {**cur, **changes}
    if autofill is not UNSET:
        rule = check_autofill(after, autofill)
        if rule != cur.get("autofill"):
            changes["autofill"] = rule
    elif "type" in changes and cur.get("autofill") is not None:
        check_autofill(after, cur["autofill"])  # a type change must keep the rule valid
    return changes


def column_update_audit(col_id: str, cur: dict, new: dict) -> dict:
    """The `internal_column_updated` audit detail (shared by both stores): name and options
    before / after, plus the type when it changed."""
    before = {"name": cur["name"], "options": cur["options"]}
    after = {"name": new["name"], "options": new["options"]}
    if new["type"] != cur["type"]:
        before["type"] = cur["type"]
        after["type"] = new["type"]
    if new.get("autofill") != cur.get("autofill"):
        before["autofill"] = cur.get("autofill")
        after["autofill"] = new.get("autofill")
    return {"column": col_id, "before": before, "after": after}


def check_restore(columns: list[dict], cur: dict, views: list[dict]) -> None:
    """Restore rules: a view-scope column needs its very view (else view_missing), shared
    (view_not_shared); no live name clash (DuplicateName); room (too_many_columns)."""
    from backend.errors import DuplicateName

    if cur["scope"] == "view":
        view = next((v for v in views if owns(v, cur)), None)
        if view is None:
            raise ValueError("view_missing")
        if view.get("visibility") != "shared":
            raise ValueError("view_not_shared")
    if name_conflict(cur["name"], cur["scope"], cur.get("viewId"), columns,
                     exclude_id=cur["id"], kind=kind_of(cur)) is not None:
        raise DuplicateName(cur["name"], "internal_column")
    if sum(1 for c in columns if _live(c)) >= MAX_COLUMNS:
        raise ValueError("too_many_columns")


def same_value(a, b) -> bool:
    """Stored-value equality (a bool is never equal to a number)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def cell_out(stored: dict | None) -> dict:
    """{value, version, updatedAt, updatedBy, updatedByName} of a stored cell (None: none)."""
    if stored is None:
        return {"value": None, "version": None, "updatedAt": None, "updatedBy": None,
                "updatedByName": None}
    return {k: stored.get(k) for k in ("value", "version", "updatedAt", "updatedBy",
                                       "updatedByName")}


def plan_value(column: dict, stored: dict | None, value, expected_version: int | None, *,
               strict: bool = False):
    """The write of one cell, given the locked column and the stored cell (None: no row,
    else {value, version, ...}): ("noop", None) when the stored value already equals the new
    one (a retried write whose response was lost; also a retired choice kept), else
    ("write", normalized value). Refusals: InvalidValue; InternalValueConflict when
    `expected_version` is not the stored version (None = no row); `strict`: also before a
    no-op (the caller must know whether this write changed the cell)."""
    from backend.errors import InternalValueConflict

    if strict and expected_version != (stored["version"] if stored is not None else None):
        raise InternalValueConflict(cell_out(stored))
    stored_value = stored["value"] if stored is not None else None
    try:
        normalized = validate_value(column, value)
    except InvalidValue:
        if stored_value is not None and same_value(value, stored_value):
            return "noop", None
        raise
    if normalized is None and stored_value is None:
        return "noop", None  # clearing an empty (or never written) cell
    if (normalized is not None and stored_value is not None
            and same_value(normalized, stored_value)):
        return "noop", None
    current_version = stored["version"] if stored is not None else None
    if expected_version != current_version:
        raise InternalValueConflict(cell_out(stored))
    return "write", normalized


# ------------------------------------------------------------------ Person writes (pure)
# Shared by both stores' `set_internal_value`: the store locks the column, then the people of
# the new team (`team_ids`; directory rows FOR SHARE in id order, then their firm rows), then
# the cell; `check_team` judges the planned write against the stored team.

_AUDIT_TARGET_KEYS = ("column", "columnName", "view", "viewName", "rfi", "rfiNumber",
                      "itemKind", "itemNumber")


def team_ids(column: dict, value) -> list[str]:
    """The ids of a Person column's new value (`person_ids`: InvalidValue on a bad shape);
    [] for any other type."""
    return person_ids(value) if column.get("type") == "person" else []


def team_person(d: dict, firm: dict | None, *, firm_reserved: bool = False) -> dict:
    """One person as the write judges it, from a directory row (`id, kind, name, initials,
    inactive_at`) and its firm row (staff: `firm_status`, the name parts, `initials`):
    `{id, kind, name, initials, status, name_override, display_name, given_name, surname}`.
    `initials` = the shown ones (`firm_rules.effective_initials`: the row's own, else the firm
    initials only when `firm_reserved`, i.e. reserved for this row in its project)."""
    from backend.firm_rules import effective_initials
    from backend.people_directory import status_of

    shown = effective_initials(d, firm, firm_reserved)
    firm = firm or {}
    return {"id": d["id"], "kind": d["kind"], "name": d.get("name"),
            "initials": shown,
            "status": status_of(d.get("inactive_at"), firm.get("firm_status")),
            **{k: firm.get(k) for k in ("name_override", "display_name", "given_name",
                                        "surname")}}


def check_team(column: dict, people: dict[str, dict], normalized, stored: dict | None, *,
               allow_inactive: bool) -> list[tuple[str, str]]:
    """A Person write about to happen: every id of the new team must be a person of the
    project (`people`, read under the lock; else UnknownPerson); only the ids **added**
    relative to the stored team are judged by `people_directory.assignable` (kept or removed
    ones pass whatever their status) -> PersonNotAssignable(code, {label, status}). Returns
    the added (id, status) whose status is not active (one `inactive_person_assigned` audit
    each). Other types: []."""
    from backend.people_directory import assignable, person_label
    from backend.store import PersonNotAssignable, UnknownPerson

    if column.get("type") != "person":
        return []
    team = stored_person_ids(normalized)
    if any(pid not in people for pid in team):
        raise UnknownPerson()
    before = set(stored_person_ids(stored["value"] if stored is not None else None))
    out = []
    for pid in team:
        if pid in before:
            continue
        p = people[pid]
        code = assignable(p, allow_inactive=allow_inactive)
        if code is not None:
            raise PersonNotAssignable(code, {"label": person_label(p), "status": p["status"]})
        if p["status"] != "active":
            out.append((pid, p["status"]))
    return out


def inactive_audits(audit: dict, added_inactive: list[tuple[str, str]]) -> list[dict]:
    """The `inactive_person_assigned` details of a write: the cell (as its
    `internal_value_set` audit names it) + the person's directory id and status."""
    target = {k: audit[k] for k in _AUDIT_TARGET_KEYS if k in audit}
    return [{**target, "person": pid, "status": status} for pid, status in added_inactive]


# ------------------------------------------------------------------ bulk fill (pure)
# Shared by both stores' `set_internal_values_bulk` (one column, many cells, fill-empty only).

BULK_MAX = 5000  # cells per call
# `update_autofilled_values`: up to this many written cells send one live `cell` event each;
# more (a rule change rewrites a column) send one `columns` event, as the bulk fill
AUTOFILL_CELL_EVENTS_MAX = 50


def bulk_normalize(column: dict, items) -> list[tuple[str, object]]:
    """[(item id, value)] -> [(item id, normalized value)], every value validated as the
    single write validates it (`validate_value`) before anything is read or written.
    ValueError("duplicate_item") / ("too_many_items"); InvalidValue (also "empty" for a value
    that would clear the cell: a fill never clears)."""
    pairs = [(str(i), v) for i, v in items]
    if len(pairs) > BULK_MAX:
        raise ValueError("too_many_items")
    if len({i for i, _ in pairs}) != len(pairs):
        raise ValueError("duplicate_item")
    out = []
    for item_id, value in pairs:
        normalized = validate_value(column, value)
        if normalized is None:
            raise InvalidValue("empty")
        out.append((item_id, normalized))
    return out


def bulk_team_ids(column: dict, normalized: list[tuple[str, object]]) -> list[str]:
    """Every person id named by the planned values (sorted, distinct; [] unless Person)."""
    if column.get("type") != "person":
        return []
    return sorted({pid for _, v in normalized for pid in stored_person_ids(v)})


def refillable(cleared_by, refill_cleared_by: str | None) -> bool:
    """A cleared (null) cell a fill may write: any (`refill_cleared_by` None, today's rule), else
    only one cleared by that identity (Auto-fill never refills a cell a person cleared)."""
    return refill_cleared_by is None or cleared_by == refill_cleared_by


def plan_bulk(column: dict, normalized: list[tuple[str, object]], stored: dict[str, dict],
              locked: set[str], people: dict[str, dict], *, allow_inactive: bool,
              refill_cleared_by: str | None = None):
    """The fill of one call, given the cells as locked (`stored`: item id -> {value, version}
    of the rows that exist) and the items under a live cell lock: -> (writes [(item id,
    normalized, stored row or None, added inactive [(person id, status)])],
    skipped_not_empty [ids], locked [ids]). An empty cell is no row or a null (cleared) row;
    a locked cell is skipped whatever it holds. Person values are judged by `check_team` against the
    (empty) stored team: UnknownPerson / PersonNotAssignable fail the whole call."""
    writes, skipped, held = [], [], []
    for item_id, value in normalized:
        if item_id in locked:
            held.append(item_id)
            continue
        row = stored.get(item_id)
        if row is not None and (row.get("value") is not None
                                or not refillable(row.get("updatedBy"), refill_cleared_by)):
            skipped.append(item_id)
            continue
        added = check_team(column, people, value, row, allow_inactive=allow_inactive)
        writes.append((item_id, value, row, added))
    return writes, skipped, held


def bulk_inactive(writes, written) -> dict[str, tuple[str, int]]:
    """{person id: (status, cells)} over the planned writes that were really written (ids in
    `written`): a cell lost to a concurrent writer names nobody."""
    out: dict[str, tuple[str, int]] = {}
    for item_id, _value, _row, added in writes:
        if item_id not in written:
            continue
        for pid, status in added:
            out[pid] = (status, out.get(pid, (status, 0))[1] + 1)
    return out


def bulk_audit(column: dict, *, requested: int, written: int, skipped: int, locked: int,
               inactive: dict[str, tuple[str, int]], audit_run: dict | None) -> dict:
    """The one `internal_values_bulk_set` audit detail of a call (ids and counts only)."""
    return {"column": column["id"], "columnName": column.get("name"),
            "itemKind": kind_of(column), "count": written, "requested": requested,
            "skippedNotEmpty": skipped, "locked": locked,
            "inactivePeople": [{"person": pid, "status": st, "cells": n}
                               for pid, (st, n) in sorted(inactive.items())],
            "run": dict(audit_run or {})}


# ------------------------------------------------------------------ auto-fill writes (pure)
# Shared by both stores' `update_autofilled_values`: a cell Auto-fill wrote last (and no person
# since) follows the rule's output; a person's cell is never touched (suggestions instead).


def autofill_normalize(column: dict, items) -> list[tuple[str, object, int]]:
    """[(item id, value, expected version)] validated as single saves (value None clears);
    ValueError("duplicate_item") / ("too_many_items"); InvalidValue."""
    out = [(str(i), validate_value(column, v), int(ver)) for i, v, ver in items]
    if len(out) > BULK_MAX:
        raise ValueError("too_many_items")
    if len({i for i, _, _ in out}) != len(out):
        raise ValueError("duplicate_item")
    return out


def plan_autofill_updates(planned, stored: dict[str, dict], locked: set[str], *, by: str):
    """-> (writes [(item id, value, stored version)], skipped [ids], locked [ids]): a write
    only where the stored cell is still at the expected version and was last written by `by`
    (the Auto-fill identity) and its value differs; anything else is skipped (a person wrote
    it meanwhile, or the value already matches)."""
    writes, skipped, held = [], [], []
    for item_id, value, version in planned:
        if item_id in locked:
            held.append(item_id)
            continue
        row = stored.get(item_id)
        if (row is None or row.get("version") != version or row.get("updatedBy") != by
                or (row.get("value") is None and value is None)
                or (value is not None and row.get("value") is not None
                    and same_value(value, row["value"]))):
            skipped.append(item_id)
            continue
        writes.append((item_id, value, version))
    return writes, skipped, held


def autofill_update_audit(column: dict, *, written, skipped, locked, audit_run) -> dict:
    """The one `internal_values_autofill_updated` audit of a call (ids and counts only)."""
    return {"column": column["id"], "columnName": column.get("name"),
            "itemKind": kind_of(column), "count": len(written), "items": list(written)[:200],
            "skipped": len(skipped), "locked": len(locked), "run": dict(audit_run or {})}


MAX_DISMISS = 50


def dismiss_values(values) -> list[str]:
    """Suggestion values a person dismisses on one cell (a reference, or a file ref): distinct
    non-empty strings of at most MAX_FILE_REF characters, at most MAX_DISMISS; else
    ValueError("bad_dismiss")."""
    if not isinstance(values, (list, tuple)) or len(values) > MAX_DISMISS:
        raise ValueError("bad_dismiss")
    out = []
    for v in values:
        if not isinstance(v, str) or not 1 <= len(v) <= MAX_FILE_REF:
            raise ValueError("bad_dismiss")
        out.append(v)
    return list(dict.fromkeys(out))
