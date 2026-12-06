"""NYA internal column values on view rows: a per-request overlay applied after the group
cache (docs/superpowers/specs/2026-12-04-internal-columns-design.md, "How values reach the
rows"). Values are no view input: an edit never rebuilds or re-keys a cached group; the
overlay writes only top-level keys of the per-request row copies."""
from __future__ import annotations

import json

import orjson

from backend.internal_columns import KEY_PREFIX, may_list, parse_key
from backend.rfi_columns import parse_ts

# a rows request with at most this many rows reads the values of those RFIs only (PK
# lookups); a bigger one reads the requested columns whole
RFI_IDS_MAX = 500


def listed_columns(view: dict, columns: list[dict], keys: list[str]) -> list[dict]:
    """The non-archived columns whose key is in `keys` and that `view` may list, in `keys`
    order."""
    by_key = {c["key"]: c for c in columns if c.get("archivedAt") is None}
    return [by_key[k] for k in keys if k in by_key and may_list(by_key[k], view)]


def overlay(store, project_id: str, view: dict, buckets: dict[str, list[dict]],
            keys: list[str], *, raw: bool = True) -> None:
    """Set every requested `nya:` key of every row in `buckets` to its stored value (None when
    there is none, or the column is archived / not listable on `view`) and `row["_internal"]`
    = {key: version} for keys with a stored row (tombstones too). `raw`: values are embedded
    as `orjson.Fragment` (the rows route, answered through orjson); else plain Python (answers
    encoded by `jsonable_encoder`: the decide route and its 409 body). Rows "back with NYA"
    (`_backWithNya`) also get `_earlierRound`: the keys whose non-null value was written before
    the return. One store read, plus one when such a row is loaded."""
    rows = [r for bucket in buckets.values() for r in bucket]
    col_ids = [cid for cid in (parse_key(k) for k in keys) if cid is not None]
    for row in rows:
        for k in keys:
            row[k] = None
        row["_internal"] = {}
    if not rows or not col_ids:
        return
    ids = [r.get("id") for r in rows] if len(rows) <= RFI_IDS_MAX else None
    values = store.get_internal_values(project_id, col_ids, view["id"], view.get("created_at"),
                                       ids)
    by_rfi: dict[str, list[tuple[str, str, int]]] = {}
    for (cid, rid), (text, version, _type) in values.items():
        by_rfi.setdefault(rid, []).append((cid, text, version))
    flagged: dict[str, dict] = {}
    for row in rows:
        cells = by_rfi.get(row.get("id"))
        if not cells:
            continue
        meta = row["_internal"]
        for cid, text, version in cells:
            key = KEY_PREFIX + cid
            meta[key] = version
            if text != "null":
                row[key] = orjson.Fragment(text) if raw else json.loads(text)
        if row.get("_backWithNya"):
            flagged[row["id"]] = row
    if not flagged:
        return
    times = store.get_internal_value_times(project_id, col_ids, list(flagged))
    for rid, row in flagged.items():
        since = parse_ts(row["_backWithNya"])
        row["_earlierRound"] = [KEY_PREFIX + cid for cid in col_ids
                                if row.get(KEY_PREFIX + cid) is not None
                                and (cid, rid) in times and since is not None
                                and times[(cid, rid)] < since]
