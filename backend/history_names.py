"""Custom field and option names from RFI activity logs.

ACC keeps the values of custom RFI fields removed from the RFI template on old RFIs, but its
search, detail and exports no longer name them (the catalog shows "Unnamed field N" /
"Unnamed option N"). Every activity-log entry still carries the names as they were then: in
`differences` (`customAttributeId`, `propertyName`, option values `{"name", "id"}`) and in the
`rfi.customAttributes` snapshot (`id`, `name`, `values`). Names change over time (a field or an
option renamed in the template), so the entry with the latest `published` wins.

`harvest` is pure. `apply` merges what was harvested with what is remembered (project config
`CONFIG_KEY`, the published time per field/option, so an older RFI read later cannot overwrite
a newer name) and writes the names as `name_sync` (manual > import > sync is unchanged):
- only to catalog rows that exist, have no manual or import name and whose `name_sync` is empty
  or was written from history (a name ACC's search gives today is never replaced);
- duplicates: when two options of one field (or two fields) would show the same folded name,
  only the one with the newer `published` gets it, a tie or a clash with an existing name gives
  it to none (it stays "Unnamed ..."; never guess).
A name a history name lost to keeps the history name it had before (names are never cleared).
Used by the sync's activity crawl and `catalog_cli names-from-history`.
"""
from __future__ import annotations

from collections.abc import Iterable

from backend.store import catalog_display_name, check_catalog_name, fold_name

CONFIG_KEY = "catalog:history_names"
ITEM_KIND = "rfi"
BY = "sync"

Stamp = tuple[str, str]  # (published, name)
FieldNames = dict[str, Stamp]
OptionNames = dict[tuple[str, str], Stamp]


def _name(value) -> str | None:
    try:
        return check_catalog_name(value)
    except ValueError:
        return None


def _key(value) -> str | None:
    from backend.acc.fields import custom_key_allowed

    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if custom_key_allowed(value) else None


def _put(out: dict, key, published: str, name: str) -> None:
    have = out.get(key)
    if have is None or published > have[0]:
        out[key] = (published, name)


def harvest(entries: Iterable) -> tuple[FieldNames, OptionNames]:
    """`({field key: (published, name)}, {(field key, option id): (published, name)})` from
    activity entries, the latest `published` per field/option. Entries without a time, built-in
    or reserved keys, invalid names, text values (no option id) and bare ids are skipped."""
    fields: FieldNames = {}
    options: OptionNames = {}
    for entry in entries or ():
        if not isinstance(entry, dict):
            continue
        published = entry.get("published")
        if not isinstance(published, str) or not published:
            continue
        blobs = []
        diffs = entry.get("differences")
        if isinstance(diffs, list):
            blobs += [(d.get("customAttributeId"), d.get("propertyName"),
                       [d.get("oldValue"), d.get("newValue")])
                      for d in diffs if isinstance(d, dict)]
        rfi = entry.get("rfi")
        attrs = rfi.get("customAttributes") if isinstance(rfi, dict) else None
        if isinstance(attrs, list):
            blobs += [(a.get("id"), a.get("name"), [a.get("values")])
                      for a in attrs if isinstance(a, dict)]
        for key, prop, sides in blobs:
            key = _key(key)
            if key is None:
                continue
            name = _name(prop)
            if name is not None:
                _put(fields, key, published, name)
            for side in sides:
                for v in side if isinstance(side, list) else ():
                    if not isinstance(v, dict):
                        continue
                    oid, oname = v.get("id"), _name(v.get("name"))
                    if isinstance(oid, str) and oid.strip() and oname is not None:
                        _put(options, (key, oid.strip()), published, oname)
    return fields, options


def merge_latest(a: dict, b: dict) -> dict:
    """`a` updated with `b` where `b`'s published time is later."""
    out = dict(a)
    for k, (published, name) in b.items():
        _put(out, k, published, name)
    return out


def state_json(fields: FieldNames, options: OptionNames) -> dict:
    opts: dict[str, dict[str, list]] = {}
    for (k, oid), (p, n) in sorted(options.items()):
        opts.setdefault(k, {})[oid] = [p, n]
    return {"fields": {k: [p, n] for k, (p, n) in sorted(fields.items())}, "options": opts}


def _stamp(v) -> Stamp | None:
    if (isinstance(v, (list, tuple)) and len(v) == 2
            and all(isinstance(x, str) and x for x in v)):
        return v[0], v[1]
    return None


def state_from_json(raw) -> tuple[FieldNames, OptionNames]:
    """The remembered state; anything malformed is dropped (rebuilt by later reads)."""
    fields: FieldNames = {}
    options: OptionNames = {}
    if not isinstance(raw, dict):
        return fields, options
    if isinstance(raw.get("fields"), dict):
        for k, v in raw["fields"].items():
            if (s := _stamp(v)) is not None:
                fields[k] = s
    if isinstance(raw.get("options"), dict):
        for k, opts in raw["options"].items():
            if not isinstance(opts, dict):
                continue
            for oid, v in opts.items():
                if (s := _stamp(v)) is not None:
                    options[(k, oid)] = s
    return fields, options


def _owned(row: dict, prev: Stamp | None) -> bool:
    """History may write this row's `name_sync`: no manual/import name, and `name_sync` empty
    or the name history last remembered for it."""
    if row.get("name_manual") or row.get("name_import"):
        return False
    return not row.get("name_sync") or (prev is not None and row["name_sync"] == prev[1])


def _resolve(rows: dict, prev: dict, merged: dict, fixed_extra: Iterable[str] = ()) -> dict:
    """{row id: name} history gives, one scope (all fields, or one field's options)."""
    cands = {rid: merged[rid] for rid, row in rows.items()
             if rid in merged and _owned(row, prev.get(rid))}
    fixed = {fold_name(n) for n in fixed_extra}
    fixed |= {fold_name(catalog_display_name(row)) for rid, row in rows.items()
              if rid not in cands and catalog_display_name(row)}
    groups: dict[str, list] = {}
    for rid, (published, name) in cands.items():
        groups.setdefault(fold_name(name), []).append((published, rid, name))
    out = {}
    for folded, members in groups.items():
        if folded in fixed:
            continue
        members.sort(reverse=True)
        if len(members) > 1 and members[0][0] == members[1][0]:
            continue  # a tie: never guess
        out[members[0][1]] = members[0][2]
    return out


def plan(catalog: dict, prev: tuple[FieldNames, OptionNames],
         merged: tuple[FieldNames, OptionNames]
         ) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Names to write as `name_sync` (changed rows only), as `set_catalog_names` maps."""
    from backend.acc.fields import BUILTIN_RFI_FIELDS

    fields = {r["field_key"]: r for r in catalog["fields"] if r["origin"] == "custom"}
    builtin_names = [f["name"] for f in BUILTIN_RFI_FIELDS]
    builtin_names += [catalog_display_name(r) for r in catalog["fields"]
                      if r["origin"] != "custom" and catalog_display_name(r)]
    field_out = {k: n for k, n in _resolve(fields, prev[0], merged[0], builtin_names).items()
                 if fields[k]["name_sync"] != n}
    by_field: dict[str, dict] = {}
    for r in catalog["options"]:
        if r["field_key"] in fields:
            by_field.setdefault(r["field_key"], {})[(r["field_key"], r["option_id"])] = r
    option_out: dict[str, dict[str, str]] = {}
    for key, rows in by_field.items():
        for rid, n in _resolve(rows, prev[1], merged[1]).items():
            if rows[rid]["name_sync"] != n:
                option_out.setdefault(key, {})[rid[1]] = n
    return field_out, option_out


def _planned(store, project_id: str, fields: FieldNames, options: OptionNames):
    prev = state_from_json(store.get_config(project_id, CONFIG_KEY))
    merged = (merge_latest(prev[0], fields), merge_latest(prev[1], options))
    return prev, merged, plan(store.get_catalog(project_id, ITEM_KIND), prev, merged)


def preview(store, project_id: str, fields: FieldNames, options: OptionNames
            ) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """The names `apply` would write (as `plan`); reads only."""
    return _planned(store, project_id, fields, options)[2]


def apply(store, project_id: str, fields: FieldNames, options: OptionNames, *,
          dry_run: bool = False) -> dict[str, int]:
    """Merge harvested names into the remembered state and write the changed names as
    `name_sync` (`by` "sync"). `dry_run` writes nothing. Returns
    `{"fieldsNamed": n, "optionsNamed": n}`."""
    prev, merged, (field_names, option_names) = _planned(store, project_id, fields, options)
    if dry_run:
        return {"fieldsNamed": len(field_names),
                "optionsNamed": sum(len(v) for v in option_names.values())}
    counts = {"fields": 0, "options": 0}
    if field_names or option_names:
        counts = store.set_catalog_names(project_id, ITEM_KIND, "sync", field_names,
                                         option_names, BY)
    if merged != prev:
        store.set_config(project_id, CONFIG_KEY, state_json(*merged))
    return {"fieldsNamed": counts["fields"], "optionsNamed": counts["options"]}


def unnamed(catalog: dict) -> tuple[set[str], set[tuple[str, str]]]:
    """Custom field keys and (field, option) ids with no name from any source."""
    fields = {r["field_key"] for r in catalog["fields"]
              if r["origin"] == "custom" and not catalog_display_name(r)}
    options = {(r["field_key"], r["option_id"]) for r in catalog["options"]
               if not catalog_display_name(r)}
    return fields, options
