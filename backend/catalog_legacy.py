"""The legacy catalog source: today's `fieldList.json` + learned `attribute_labels` as catalog
rows, so `load_catalog(..., source="legacy")` names every field and option exactly as the
`backend.fields` helpers do. Field-list names are `name_manual` (they win, as today), learned
names `name_import`. `legacy_rows` also feeds the `seed-legacy` CLI (Task 11), so a seeded
catalog equals the legacy view by construction. Deleted with `fieldList.json` (Task 17).
"""
from __future__ import annotations

from backend.catalog import Catalog, build_catalog
from backend.fields import load_field_list
from backend.store import check_catalog_name

LEGACY_VERSION = -1
_BY = "legacy:fieldList.json"


def _name(value) -> str | None:
    """A valid catalog name (trimmed) or None, as `set_catalog_names` would store it."""
    try:
        return check_catalog_name(value)
    except ValueError:
        return None


def _field_row(key: str) -> dict:
    return {"field_key": key, "origin": "custom", "name_sync": None, "name_import": None,
            "name_manual": None, "value_kind": "unknown", "hidden": False,
            "first_seen_at": None, "last_seen_at": None, "updated_at": None,
            "updated_by": _BY}


def _option_row(key: str, option_id: str) -> dict:
    return {"field_key": key, "option_id": option_id, "name_sync": None, "name_import": None,
            "name_manual": None, "hidden": False, "first_seen_at": None, "last_seen_at": None,
            "updated_at": None, "updated_by": _BY}


def legacy_rows(learned: dict | None) -> dict:
    """`fieldList.json` custom fields (`groups` customAttributes + `custom_groups`) and the
    learned labels (`Store.get_attribute_labels()`) in the `Store.get_catalog` row shape.
    Precedence matches `fields.attribute_labels` / `fields.option_labels`: `custom_groups`
    over `groups` (both `name_manual`), learned names only as `name_import`. Invalid (blank)
    names are skipped; a field only gets a row when it or one of its options is named."""
    fl = load_field_list()
    fields: dict[str, dict] = {}
    options: dict[tuple[str, str], dict] = {}

    def name_field(key, value, col):
        key, value = str(key or "").strip(), _name(value)
        if key and value is not None:
            fields.setdefault(key, _field_row(key))[col] = value

    def name_option(key, option_id, value, col):
        key, option_id, value = (str(key or "").strip(), str(option_id or "").strip(),
                                 _name(value))
        if key and option_id and value is not None:
            fields.setdefault(key, _field_row(key))
            options.setdefault((key, option_id), _option_row(key, option_id))[col] = value

    # learned (import) names first; field-list (manual) names override per column
    learned = learned or {}
    for key, value in (learned.get("attributes") or {}).items():
        name_field(key, value, "name_import")
    for key, labels in (learned.get("options") or {}).items():
        if isinstance(labels, dict):
            for oid, value in labels.items():
                name_option(key, oid, value, "name_import")

    for g in fl.get("groups", []):
        if g.get("category") != "customAttributes" or not g.get("key"):
            continue
        name_field(g["key"], g.get("label"), "name_manual")
        for o in g.get("options") or []:
            name_option(g["key"], o.get("key"), o.get("label"), "name_manual")
    for key, group in fl.get("custom_groups", {}).items():
        name_field(key, group.get("label"), "name_manual")
        for oid, value in (group.get("options") or {}).items():
            name_option(key, oid, value, "name_manual")

    with_options = {key for key, _ in options}
    for key, row in fields.items():
        row["value_kind"] = "options" if key in with_options else "unknown"
    return {"version": LEGACY_VERSION, "fields": list(fields.values()),
            "options": list(options.values())}


def legacy_catalog(store, project_id: str) -> Catalog:
    """The project's catalog from the field list + its learned labels (version -1)."""
    rows = legacy_rows(store.get_attribute_labels(project_id))
    return build_catalog(project_id, "rfi", rows,
                         store.get_config(project_id, "rfi_types") or {})
