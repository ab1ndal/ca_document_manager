"""Custom field and option names from RFI activity logs.

ACC keeps the values of custom RFI fields removed from the RFI template on old RFIs, but its
search, detail and exports no longer name them (the catalog shows "Unnamed field N" /
"Unnamed option N"). Every activity-log entry still carries the names as they were then: in
`differences` (`customAttributeId`, `propertyName`, option values `{"name", "id"}`) and in the
`rfi.customAttributes` snapshot (`id`, `name`, `values`). Names change over time (a field or an
option renamed in the template), so the entry with the latest `published` wins (compared as
times: parsed with `parse_ts`, kept as normalised UTC ISO text; an unparseable time is skipped).

`harvest` is pure. `apply` merges what was harvested with what is remembered (project config
`CONFIG_KEY`, the published time per field/option, so an older RFI read later cannot overwrite
a newer name) and writes the names as `name_sync` (manual > import > sync is unchanged):
- only to catalog rows that exist, have no manual or import name and whose `name_sync` is empty
  or was written from history (a name ACC's search gives today is never replaced);
- duplicates: when two options of one field (or two fields) would show the same folded name,
  only the one with the newer `published` gets it, a tie or a clash with an existing name gives
  it to none (it stays "Unnamed ..."; never guess). Names of hidden rows count as taken (the
  row may be shown again). A row that history named before and that now gets no name (lost a
  contest, e.g. an ACC admin deleted a field and created a new one with the same name) has its
  `name_sync` cleared (compare-and-clear), so it reads "Unnamed ..." again.
Used by the sync's activity crawl and `catalog_cli names-from-history`.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone

from backend.rfi_columns import parse_ts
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


def norm_ts(value) -> str | None:
    """`value` (ACC ISO time) as fixed-width UTC ISO text (compares as time), else None."""
    try:
        at = parse_ts(value) if isinstance(value, (str, datetime)) else None
    except (TypeError, ValueError):
        return None
    if at is None:
        return None
    return at.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _put(out: dict, key, published: str, name: str) -> None:
    """Keep the later of `out[key]` and (published, name); `published` normalised."""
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
        published = norm_ts(entry.get("published"))
        if published is None:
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
    """`a` updated with `b` where `b`'s published time is later (unparseable times dropped)."""
    out = {}
    for src in (a, b):
        for k, (published, name) in src.items():
            if (published := norm_ts(published)) is not None:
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
        published = norm_ts(v[0])
        return (published, v[1]) if published is not None else None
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


def _resolve(rows: dict, prev: dict, merged: dict, fixed_extra: Iterable[str] = ()
             ) -> tuple[dict, dict]:
    """({row id: name} history gives, {row id: its history name to clear}), one scope (all
    fields, or one field's options). Hidden rows' names count as taken."""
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
    clear = {rid: rows[rid]["name_sync"] for rid in cands
             if rid not in out and rows[rid].get("name_sync")}
    return out, clear


def plan(catalog: dict, prev: tuple[FieldNames, OptionNames],
         merged: tuple[FieldNames, OptionNames]
         ) -> tuple[dict[str, str], dict[str, dict[str, str]], dict]:
    """Names to write as `name_sync` (changed rows only), as `set_catalog_names` maps, and the
    history names to clear (its `clear` argument)."""
    from backend.acc.fields import BUILTIN_RFI_FIELDS

    fields = {r["field_key"]: r for r in catalog["fields"] if r["origin"] == "custom"}
    builtin_names = [f["name"] for f in BUILTIN_RFI_FIELDS]
    builtin_names += [catalog_display_name(r) for r in catalog["fields"]
                      if r["origin"] != "custom" and catalog_display_name(r)]
    won, lost = _resolve(fields, prev[0], merged[0], builtin_names)
    field_out = {k: n for k, n in won.items() if fields[k]["name_sync"] != n}
    clear: dict = {"fields": lost, "options": {}}
    by_field: dict[str, dict] = {}
    for r in catalog["options"]:
        if r["field_key"] in fields:
            by_field.setdefault(r["field_key"], {})[(r["field_key"], r["option_id"])] = r
    option_out: dict[str, dict[str, str]] = {}
    for key, rows in by_field.items():
        won, lost = _resolve(rows, prev[1], merged[1])
        for rid, n in won.items():
            if rows[rid]["name_sync"] != n:
                option_out.setdefault(key, {})[rid[1]] = n
        for rid, n in lost.items():
            clear["options"].setdefault(key, {})[rid[1]] = n
    return field_out, option_out, clear


def _planned(store, project_id: str, fields: FieldNames, options: OptionNames):
    prev = state_from_json(store.get_config(project_id, CONFIG_KEY))
    merged = (merge_latest(prev[0], fields), merge_latest(prev[1], options))
    return prev, merged, plan(store.get_catalog(project_id, ITEM_KIND), prev, merged)


def preview(store, project_id: str, fields: FieldNames, options: OptionNames
            ) -> tuple[dict[str, str], dict[str, dict[str, str]], dict]:
    """What `apply` would write and clear (as `plan`); reads only."""
    return _planned(store, project_id, fields, options)[2]


def apply(store, project_id: str, fields: FieldNames, options: OptionNames, *,
          dry_run: bool = False) -> dict[str, int]:
    """Merge harvested names into the remembered state, write the changed names as
    `name_sync` (`by` "sync") and clear history names that lost (compare-and-clear).
    `dry_run` writes nothing. Returns `{"fieldsNamed": n, "optionsNamed": n, "cleared": n}`
    (as planned)."""
    prev, merged, (field_names, option_names, clear) = _planned(store, project_id, fields,
                                                                options)
    out = {"fieldsNamed": len(field_names),
           "optionsNamed": sum(len(v) for v in option_names.values()),
           "cleared": len(clear["fields"]) + sum(len(v) for v in clear["options"].values())}
    if dry_run:
        return out
    if any(out.values()):
        store.set_catalog_names(project_id, ITEM_KIND, "sync", field_names, option_names, BY,
                                clear=clear)
    if merged != prev:
        store.set_config(project_id, CONFIG_KEY, state_json(*merged))
    return out


def unnamed(catalog: dict) -> tuple[set[str], set[tuple[str, str]]]:
    """Custom field keys and (field, option) ids with no name from any source."""
    fields = {r["field_key"] for r in catalog["fields"]
              if r["origin"] == "custom" and not catalog_display_name(r)}
    options = {(r["field_key"], r["option_id"]) for r in catalog["options"]
               if not catalog_display_name(r)}
    return fields, options


# ---------------------------------------------------------------- company / role names

PARTY_KINDS = ("company", "role")
PARTY_SOURCE = "history"  # `store.PARTY_NAME_SOURCES`: below export, above learned
_PARTY_DEPTH = 8

PartyNames = dict[str, dict[str, str]]  # kind -> {id: name}


def party_names(entries: Iterable) -> PartyNames:
    """`{"company": {id: name}, "role": {id: name}}` from every `{id, name, type: company|role}`
    object anywhere in the activity entries (snapshots, differences); the entry with the
    latest `published` wins per id (entries without a readable time count as oldest). Pure."""
    stamped: dict[tuple[str, str], tuple[str, str]] = {}

    def walk(value, published: str, depth: int) -> None:
        if depth > _PARTY_DEPTH:
            return
        if isinstance(value, dict):
            kind = str(value.get("type") or "").strip().lower()
            pid, name = value.get("id"), value.get("name")
            if kind in PARTY_KINDS and isinstance(pid, (str, int)) and isinstance(name, str):
                pid, name = str(pid).strip(), " ".join(name.split())
                if pid and name and name != pid:
                    have = stamped.get((kind, pid))
                    if have is None or published >= have[0]:
                        stamped[(kind, pid)] = (published, name)
            for v in value.values():
                if isinstance(v, (dict, list)):
                    walk(v, published, depth + 1)
        elif isinstance(value, list):
            for v in value:
                walk(v, published, depth + 1)

    for entry in entries or []:
        if isinstance(entry, dict):
            walk(entry, norm_ts(entry.get("published")) or "", 0)
    out: PartyNames = {k: {} for k in PARTY_KINDS}
    for (kind, pid), (_, name) in sorted(stamped.items()):
        out[kind][pid] = name
    return out


def merge_party_names(a: PartyNames, b: PartyNames) -> PartyNames:
    """`b` over `a` (b = entries read later)."""
    return {k: {**(a or {}).get(k, {}), **(b or {}).get(k, {})} for k in PARTY_KINDS}


def store_party_names(store, project_id: str, names: PartyNames) -> int:
    """Write harvested names as source "history" (`store.set_party_names`: never over a
    payload / admin / export name). Returns the names added or changed."""
    return sum(store.set_party_names(project_id, kind, names.get(kind) or {}, PARTY_SOURCE)
               for kind in PARTY_KINDS if names.get(kind))
