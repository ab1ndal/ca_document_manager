"""NYA internal column values on view rows: a per-request overlay applied after the group
cache (docs/superpowers/specs/2026-12-04-internal-columns-design.md, "How values reach the
rows"). Values are no view input: an edit never rebuilds or re-keys a cached group; the
overlay writes only top-level keys of the per-request row copies."""
from __future__ import annotations

import orjson

from backend.internal_columns import KEY_PREFIX, NOTES_PREVIEW, may_list, parse_key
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
            keys: list[str], *, raw: bool = True, preview: int | None = NOTES_PREVIEW) -> None:
    """Sparse: a row gets a requested `nya:` key only when it has a stored non-null value
    there (no key = empty: never written, cleared, the column archived or not listable on
    `view`), and `row["_internal"]` = {key: version} only when it has a stored row for some
    requested key (tombstones too: their version is the next write's expected version);
    rows without either carry neither key. `preview`: Notes longer than that many characters
    are cut to it and their keys listed in `row["_internalTrunc"]` (None: full text). `raw`:
    values are embedded as `orjson.Fragment` (the rows route, answered through orjson); else
    plain Python (answers encoded by `jsonable_encoder`: the decide route and its 409 body).
    Rows "back with NYA" (`_backWithNya`) also get `_earlierRound`: the keys whose non-null
    value was written before the return. One store read, plus one when such a row is
    loaded. Writes only top-level keys of the per-request row copies."""
    rows = [r for bucket in buckets.values() for r in bucket]
    col_ids = [cid for cid in (parse_key(k) for k in keys) if cid is not None]
    if not rows or not col_ids:
        return
    ids = [r.get("id") for r in rows] if len(rows) <= RFI_IDS_MAX else None
    kind = view.get("item_kind") or "rfi"
    # RFI views: today's call (no `kind=`); another kind reads only its own columns' cells
    values = (store.get_internal_values(project_id, col_ids, view["id"], view.get("created_at"),
                                        ids, preview=preview) if kind == "rfi"
              else store.get_internal_values(project_id, col_ids, view["id"],
                                             view.get("created_at"), ids, preview=preview,
                                             kind=kind))
    # requested order, so `_internal` / `_internalTrunc` list keys as the view does
    cols = [(KEY_PREFIX + cid, values[cid].cells, values[cid].truncated)
            for cid in dict.fromkeys(col_ids) if cid in values]
    if not cols:
        return
    load = orjson.Fragment if raw else orjson.loads
    # work in proportion to the stored cells, not rows x columns
    by_id = {r.get("id"): r for r in rows}
    metas: dict[str, dict] = {}  # rid -> the row's new `_internal`
    for key, cells, truncated in cols:
        for rid, (text, version) in cells.items():
            row = by_id.get(rid)
            if row is None:  # a whole-column read: an RFI not in this group
                continue
            meta = metas.get(rid)
            if meta is None:
                meta = metas[rid] = row["_internal"] = {}
            meta[key] = version
            if text != "null":
                row[key] = load(text)
                if rid in truncated:
                    row.setdefault("_internalTrunc", []).append(key)
    flagged = {rid: by_id[rid] for rid in metas if by_id[rid].get("_backWithNya")}
    if not flagged:
        return
    times = store.get_internal_value_times(project_id, col_ids, list(flagged))
    for rid, row in flagged.items():
        since = parse_ts(row["_backWithNya"])
        row["_earlierRound"] = [KEY_PREFIX + cid for cid in col_ids
                                if row.get(KEY_PREFIX + cid) is not None
                                and (cid, rid) in times and since is not None
                                and times[(cid, rid)] < since]
