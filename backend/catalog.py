"""The per-project field catalog: one read interface for every consumer.

`load_catalog` turns the store's catalog rows plus the connector built-ins (`backend.acc.fields`)
into frozen dataclasses. Fields and options are referenced by key / id; names are display only.
Option matching (`CatalogField.matches_option`) is the single rule every evaluator uses (spec:
"Option matching"). The Increment field's options are the catalog's too
(`named_fields.increment_field`).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field as dc_field
from datetime import datetime
from typing import Literal

from backend.acc.fields import BUILTIN_RFI_FIELDS, STATUS_OPTIONS, custom_key_allowed
from backend.fields import (_UUID, UNLABELLED_OPTION, attr_values, unnamed_field_label,  # noqa: F401
                            unnamed_option_label)
from backend.store import fold_name

ItemKind = Literal["rfi", "submittal"]
NameSource = Literal["manual", "import", "sync", "builtin"]
ValueKind = Literal["options", "text", "number", "date", "people", "location", "complex",
                    "unknown"]

_CUSTOM_TYPE = "string"
_CUSTOM_DATE_TYPE = "date"  # a custom field whose values are dates (ACC stores midnight UTC)
_CUSTOM_CATEGORY = "customAttributes"
_MAX_EXAMPLES = 2
_MAX_SAMPLES = 3


# ---------------------------------------------------------------- dataclasses

@dataclass(frozen=True)
class CatalogOption:
    id: str                      # stable reference; never shown
    name: str | None             # None = unnamed
    name_source: NameSource | None
    hidden: bool
    last_seen_at: datetime | None
    unnamed_number: int = 0      # 1-based among all the field's options (0 = named)

    @property
    def label(self) -> str:
        """What a reader sees: the name, else "Unnamed option N" (never the id)."""
        return self.name or unnamed_option_label(self.unnamed_number)


@dataclass(frozen=True)
class CatalogField:
    key: str                     # stable reference; = row key, saved-config key
    origin: Literal["builtin", "custom"]
    name: str | None
    name_source: NameSource | None
    type: str                    # formatting type (string, datetime, date, userId, ...)
    value_kind: ValueKind
    category: str                # ConfigTab group (core, dates, ..., customAttributes)
    hidden: bool
    options: tuple[CatalogOption, ...]   # sorted by name (natural), unnamed last
    unnamed_number: int = 0      # 1-based among all the project's custom fields (0 = named)
    seen: bool = False           # a sync saw it carrying a value (custom fields)
    _by_id: dict = dc_field(default=None, init=False, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_id", {o.id: o for o in self.options})

    @property
    def unnamed(self) -> bool:
        return not self.name

    @property
    def label(self) -> str:
        """What a reader sees: the name, else "Unnamed field N" (N = its place among all
        custom fields, first seen then key, so naming another never renumbers it; never the id)."""
        return self.name or unnamed_field_label(self.unnamed_number)

    @property
    def visible(self) -> bool:
        """Shown in pickers, tables, the detail panel and exports. Only an admin's `hidden`
        hides a field: an unnamed field is shown under its neutral label (user rule: hidden
        info is read as missing info)."""
        return not self.hidden

    def option(self, option_id: str) -> CatalogOption | None:
        return self._by_id.get(option_id)

    def option_text(self, option_id: str) -> str:
        """The option's label ("Unnamed option N" when it has no name); an id the catalog does
        not know reads "Unnamed option" (ids are never shown)."""
        opt = self.option(option_id)
        return opt.label if opt is not None else unnamed_option_label(0)

    def matches_option(self, option_id: str, value: object) -> bool:
        """Does a stored RFI value of this field match option `option_id`?

        1. `value == option_id` (exact, case-sensitive); or
        2. `value` is a string and the option has a display name N (hidden counts, unnamed
           has none) with `fold(value) == fold(N)` (case and spacing folded only).
        """
        if isinstance(value, str) and value == option_id:
            return True
        if not isinstance(value, str):
            return False
        opt = self.option(option_id)
        return bool(opt is not None and opt.name) and fold_name(value) == fold_name(opt.name)


@dataclass(frozen=True)
class Resolution:
    field: CatalogField | None   # None = key unknown to the catalog
    named: dict[str, str]        # option id -> name
    unnamed: list[str]           # known ids without a name
    unknown: list[str]           # ids the catalog has never seen


@dataclass(frozen=True)
class Catalog:
    project_id: str
    item_kind: ItemKind
    version: int
    fields: tuple[CatalogField, ...]     # built-ins (connector order), then custom by name
    _by_key: dict = dc_field(default=None, init=False, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_key", {f.key: f for f in self.fields})

    def field(self, key: str) -> CatalogField | None:
        """Any field, including hidden and unnamed ones."""
        return self._by_key.get(key)

    def visible_fields(self) -> list[CatalogField]:
        return [f for f in self.fields if f.visible]

    def attribute_names(self) -> dict[str, str]:
        """Custom key -> name, named fields only (hidden included: hidden is display-only).
        For matching by name (flag rules, imports); display uses `attribute_labels`."""
        return {f.key: f.name for f in self.fields if f.origin == "custom" and f.name}

    def attribute_labels(self) -> dict[str, str]:
        """Custom key -> display label, every custom field ("Unnamed field N" when unnamed)."""
        return {f.key: f.label for f in self.fields if f.origin == "custom"}

    def option_display_labels(self) -> dict[str, dict[str, str]]:
        """Custom key -> {option id -> display label}, every option ("Unnamed option N" when
        unnamed; hidden included); fields without options are left out. For cell text."""
        return {f.key: {o.id: o.label for o in f.options}
                for f in self.fields if f.origin == "custom" and f.options}

    def date_keys(self) -> frozenset[str]:
        """Custom fields whose values are dates (epoch milliseconds read as dates)."""
        return frozenset(f.key for f in self.fields
                         if f.origin == "custom" and f.value_kind == "date")

    def unnamed_fields(self) -> list[CatalogField]:
        """Custom fields without a name that are not hidden, in catalog (numbering) order."""
        return [f for f in self.fields if f.origin == "custom" and f.unnamed and not f.hidden]

    def option_labels(self) -> dict[str, dict[str, str]]:
        """Custom key -> {option id -> name}, named options only (hidden included); fields
        without a named option are left out."""
        out: dict[str, dict[str, str]] = {}
        for f in self.fields:
            if f.origin != "custom":
                continue
            named = {o.id: o.name for o in f.options if o.name}
            if named:
                out[f.key] = named
        return out

    def resolve(self, key: str, option_ids: Iterable[str]) -> Resolution:
        f = self.field(key)
        named: dict[str, str] = {}
        unnamed: list[str] = []
        unknown: list[str] = []
        for oid in dict.fromkeys(option_ids):
            opt = f.option(oid) if f is not None else None
            if opt is None:
                unknown.append(oid)
            elif opt.name:
                named[oid] = opt.name
            else:
                unnamed.append(oid)
        return Resolution(f, named, unnamed, unknown)


# ---------------------------------------------------------------- building

_DIGITS = re.compile(r"(\d+)")


def _natural(name: str) -> tuple:
    """Sort key: digit runs compared as integers, the rest as folded text."""
    parts = _DIGITS.split(fold_name(name))
    return tuple((0, int(p), "") if i % 2 else (1, 0, p) for i, p in enumerate(parts))


def _seen_key(row: dict) -> tuple:
    first = row.get("first_seen_at")
    return (first is None, first.timestamp() if first else 0.0)


def _named(row: dict) -> tuple[str | None, NameSource | None]:
    for col, source in (("name_manual", "manual"), ("name_import", "import"),
                        ("name_sync", "sync")):
        value = row.get(col)
        if value and not _UUID.match(str(value).strip()):  # an id in a name column is no name
            return value, source
    return None, None


def _positions(rows: list[dict], id_col: str) -> dict[str, int]:
    """id -> 1-based position among ALL `rows` (named or not) by first seen, then id: the
    stable "Unnamed ... N" number. Naming one row leaves a gap; nothing is renumbered."""
    ordered = sorted(rows, key=lambda r: (_seen_key(r), r[id_col]))
    return {r[id_col]: i for i, r in enumerate(ordered, 1)}


def _sorted_options(rows: list[dict]) -> tuple[CatalogOption, ...]:
    """Named options by natural name (then id), unnamed last by first seen, then id; an unnamed
    one numbered by its position among all the field's options (`_positions`)."""
    def key(row):
        name, _ = _named(row)
        if name:
            return (0, _natural(name), (False, 0.0), row["option_id"])
        return (1, (), _seen_key(row), row["option_id"])

    numbers = _positions(rows, "option_id")
    out = []
    for row in sorted(rows, key=key):
        name, source = _named(row)
        out.append(CatalogOption(row["option_id"], name, source, bool(row.get("hidden")),
                                 row.get("last_seen_at"),
                                 0 if name else numbers[row["option_id"]]))
    return tuple(out)


def _option_rows(pairs) -> tuple[CatalogOption, ...]:
    """`(id, name)` pairs (first id wins) -> sync-named options in natural name order."""
    rows, seen = [], set()
    for oid, name in pairs:
        oid = str(oid or "").strip()
        if not oid or oid in seen:
            continue
        seen.add(oid)
        rows.append({"option_id": oid, "name_sync": str(name or "").strip() or None})
    return tuple(CatalogOption(o.id, o.name, "sync" if o.name else None, False, None)
                 for o in _sorted_options(rows))


def _distinct_labels(pairs) -> list[tuple[str, str]]:
    """`(id, name)` pairs whose names are made distinct (case-folded): a repeated name gets
    " (2)", " (3)", ... in id order, so two options never read the same in the editor."""
    taken: set[str] = set()
    out = []
    for oid, name in sorted(((str(o), str(n or "").strip()) for o, n in pairs if o),
                            key=lambda p: p[0]):
        label, n = name, 1
        while label and label.casefold() in taken:
            n += 1
            label = f"{name} ({n})"
        if label:
            taken.add(label.casefold())
        out.append((oid, label))
    return out


def _spec_id(name: str) -> str:
    """The value a submittal stores for a spec section: the identifier part of the source's
    "identifier - title" name (the whole name when it has no " - ")."""
    return name.split(" - ", 1)[0].strip() or name


def _submittal_options(key: str, lookups: dict) -> tuple[CatalogOption, ...]:
    """Options of a submittal built-in from the stored lookup lists (`get_submittal_lookups`);
    ids are the values the record stores, names what the source calls them."""
    from backend.submittal_rules import STATE_WORDS, STATES

    lookups = lookups or {}
    if key == "state":  # the neutral words, in the rules' order
        return tuple(CatalogOption(s, STATE_WORDS[s], "builtin", False, None) for s in STATES)
    if key == "type":
        return _option_rows((lookups.get("types") or {}).items())
    if key == "response":
        return _option_rows((k, (v or {}).get("label") if isinstance(v, dict) else v)
                            for k, v in (lookups.get("responses") or {}).items())
    if key == "specSection":
        return _option_rows((_spec_id(str(n)), n)
                            for n in (lookups.get("specs") or {}).values() if n)
    if key == "package":  # keyed by the package key the record stores (titles repeat, C2)
        return _option_rows(_distinct_labels((lookups.get("packages") or {}).items()))
    return ()


def _builtin_options(key: str, rfi_types: dict[str, str], *, kind: str = "rfi",
                     submittal_lookups: dict | None = None) -> tuple[CatalogOption, ...]:
    if kind == "submittal":
        return _submittal_options(key, submittal_lookups or {})
    if key == "status":  # the platform's workflow order
        return tuple(CatalogOption(oid, name, "builtin", False, None)
                     for oid, name in STATUS_OPTIONS)
    if key == "rfiTypeId":
        rows = [{"option_id": str(oid), "name_sync": str(name or "").strip() or None}
                for oid, name in (rfi_types or {}).items() if oid]
        return tuple(CatalogOption(o.id, o.name, "sync" if o.name else None, False, None)
                     for o in _sorted_options(rows))
    return ()


def _builtin_fields(item_kind: str) -> tuple[dict, ...]:
    """The kind's built-in fields (`{key, name, type, category, value_kind}`)."""
    if item_kind == "submittal":
        from backend.submittal_fields import BUILTIN_FIELDS
        return BUILTIN_FIELDS
    return BUILTIN_RFI_FIELDS


def build_catalog(project_id: str, item_kind: ItemKind, rows: dict,
                  rfi_types: dict[str, str], *,
                  submittal_lookups: dict | None = None) -> Catalog:
    """Pure: `rows` in the `Store.get_catalog` shape + the synced RFI type map -> Catalog.
    Built-ins first in connector order (hidden from a stored built-in row), then custom fields
    by display name (natural), unnamed last by first seen, then key; an unnamed one numbered
    by its position among all custom fields by first seen, then key ("Unnamed field 3"; stable
    when another field is named). A custom field whose values are dates gets type `date`.
    Built-ins per kind: RFI `acc.fields.BUILTIN_RFI_FIELDS`, submittal
    `submittal_fields.BUILTIN_FIELDS` with options from `submittal_lookups`."""
    field_rows = rows.get("fields") or []
    builtin_rows = {r["field_key"]: r for r in field_rows if r.get("origin") == "builtin"}
    opts_by_field: dict[str, list[dict]] = {}
    for o in rows.get("options") or []:
        opts_by_field.setdefault(o["field_key"], []).append(o)

    fields: list[CatalogField] = []
    for b in _builtin_fields(item_kind):
        stored = builtin_rows.get(b["key"]) or {}
        fields.append(CatalogField(
            key=b["key"], origin="builtin", name=b["name"], name_source="builtin",
            type=b["type"], value_kind=b["value_kind"], category=b["category"],
            hidden=bool(stored.get("hidden")),
            options=_builtin_options(b["key"], rfi_types, kind=item_kind,
                                     submittal_lookups=submittal_lookups)))

    custom = [r for r in field_rows
              if r.get("origin") == "custom" and custom_key_allowed(r.get("field_key") or "")]

    def custom_key(row):
        name, _ = _named(row)
        if name:
            return (0, _natural(name), (False, 0.0), row["field_key"])
        return (1, (), _seen_key(row), row["field_key"])

    numbers = _positions(custom, "field_key")
    for row in sorted(custom, key=custom_key):
        name, source = _named(row)
        kind = row.get("value_kind") or "unknown"
        fields.append(CatalogField(
            key=row["field_key"], origin="custom", name=name, name_source=source,
            type=_CUSTOM_DATE_TYPE if kind == "date" else _CUSTOM_TYPE, value_kind=kind,
            category=_CUSTOM_CATEGORY, hidden=bool(row.get("hidden")),
            options=_sorted_options(opts_by_field.get(row["field_key"], [])),
            unnamed_number=0 if name else numbers[row["field_key"]],
            seen=row.get("first_seen_at") is not None))
    return Catalog(project_id, item_kind, int(rows.get("version") or 0), tuple(fields))


# ---------------------------------------------------------------- loading

def load_catalog(store, project_id: str, item_kind: ItemKind = "rfi") -> Catalog:
    """The project's catalog: one store read (`get_catalog` + the `rfi_types` config; for
    submittals `get_submittal_lookups` instead of the RFI types)."""
    if item_kind == "submittal":
        return build_catalog(project_id, item_kind, store.get_catalog(project_id, item_kind),
                             {}, submittal_lookups=store.get_submittal_lookups(project_id))
    return build_catalog(project_id, item_kind, store.get_catalog(project_id, item_kind),
                         store.get_config(project_id, "rfi_types") or {})


# ---------------------------------------------------------------- usage

@dataclass(frozen=True)
class Usage:
    rfis: int                    # RFIs carrying a value
    examples: tuple[str, ...]    # up to 2 RFI numbers (customIdentifier), highest first
    samples: tuple[str, ...]     # up to 3 distinct free-text values (text fields only)


def option_usage_key(field_key: str, option_id: str) -> str:
    return f"{field_key}\x00{option_id}"


def catalog_usage(store, project_id: str, item_kind: ItemKind = "rfi") -> dict[str, Usage]:
    """Per custom field key and per `option_usage_key(field, option)`: how many stored RFIs
    carry it, the highest RFI numbers and (text fields) sample values. One query reading only
    the RFI numbers and custom attributes (`Store.list_custom_attributes`), one pass over them;
    ids never appear in examples or samples."""
    if item_kind != "rfi":  # custom fields are RFI-only (submittals: none, Q5)
        return {}
    kinds = {r["field_key"]: r.get("value_kind")
             for r in store.get_catalog(project_id, item_kind).get("fields") or []}
    rfis = sorted(store.list_custom_attributes(project_id),
                  key=lambda r: _natural(r[0]), reverse=True)
    counts: dict[str, int] = {}
    examples: dict[str, list[str]] = {}
    samples: dict[str, list[str]] = {}

    def hit(key: str, ident: str) -> None:
        counts[key] = counts.get(key, 0) + 1
        ex = examples.setdefault(key, [])
        if ident and len(ex) < _MAX_EXAMPLES:
            ex.append(ident)

    for ident, attrs in rfis:
        seen: dict[str, list] = {}
        for attr in attrs or []:
            if not isinstance(attr, dict) or not attr.get("id"):
                continue
            values = attr_values(attr)
            if values:
                seen.setdefault(attr["id"], []).extend(values)
        for key, values in seen.items():
            hit(key, ident)
            for oid in dict.fromkeys(v for v in values if isinstance(v, str) and _UUID.match(v)):
                hit(option_usage_key(key, oid), ident)
            if kinds.get(key) == "text":
                sm = samples.setdefault(key, [])
                for v in values:
                    text = str(v).strip()
                    if (len(sm) < _MAX_SAMPLES and text and not _UUID.match(text)
                            and text not in sm):
                        sm.append(text)
    return {k: Usage(n, tuple(examples.get(k, ())), tuple(samples.get(k, ())))
            for k, n in counts.items()}


# ---------------------------------------------------------------- JSON

_NO_USAGE = Usage(0, (), ())


def _usage_json(u: Usage | None) -> dict:
    u = u or _NO_USAGE
    return {"rfis": u.rfis, "examples": list(u.examples), "samples": list(u.samples)}


def catalog_json(catalog: Catalog, *, all_: bool = False, usage: dict | None = None) -> dict:
    """The frontend JSON (`GET /fields`). Default: visible (not hidden) fields, named or not,
    with their non-hidden options. `all_=True`: every field and option plus per field/option
    `usage` (zeros when `usage` lacks it). Unnamed fields and options carry `"name": null`,
    `"unnamed": true` and their neutral `label` ("Unnamed field 2"); named ones' label is
    their name. `unnamedFields`: how many custom fields have no name, are not hidden and were
    seen carrying a value (the main page's admin warning; no RFI scan, so it can include a
    field whose values have since been removed: the warning points at the whole Fields section,
    not only its "Fields missing names" list, which needs values on stored RFIs)."""
    usage = usage or {}
    out = []
    for f in catalog.fields if all_ else catalog.visible_fields():
        options = []
        for o in f.options:
            if not all_ and o.hidden:
                continue
            oj = {"id": o.id, "name": o.name, "label": o.label, "unnamed": not o.name,
                  "nameSource": o.name_source, "hidden": o.hidden}
            if all_:
                oj["usage"] = _usage_json(usage.get(option_usage_key(f.key, o.id)))
            options.append(oj)
        fj = {"key": f.key, "origin": f.origin, "name": f.name, "label": f.label,
              "unnamed": f.unnamed, "nameSource": f.name_source,
              "type": f.type, "valueKind": f.value_kind, "category": f.category,
              "hidden": f.hidden, "options": options}
        if all_:
            fj["usage"] = _usage_json(usage.get(f.key))
        out.append(fj)
    return {"projectId": catalog.project_id, "itemKind": catalog.item_kind,
            "version": catalog.version, "fields": out,
            "unnamedFields": sum(1 for f in catalog.unnamed_fields() if f.seen)}
