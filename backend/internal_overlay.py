"""NYA internal column values on view rows: a per-request overlay applied after the group
cache (docs/superpowers/specs/2026-12-04-internal-columns-design.md, "How values reach the
rows"). Values are no view input: an edit never rebuilds or re-keys a cached group; the
overlay writes only top-level keys of the per-request row copies.

Person columns (people-directory plan, Task 5): a cell keeps its stored id list; the
response carries `internalPeople` (`people_map`, the ids it holds -> {label, initials,
status}), read per request, so a rename shows on the next request and cached rows never
hold labels."""
from __future__ import annotations

import logging

import orjson

from backend.internal_columns import (KEY_PREFIX, NOTES_PREVIEW, PERSON_ID_RE, UNKNOWN_PERSON,
                                      may_list, parse_key)
from backend.rfi_columns import parse_ts

log = logging.getLogger(__name__)

# a rows request with at most this many rows reads the values of those RFIs only (PK
# lookups); a bigger one reads the requested columns whole
RFI_IDS_MAX = 500


def listed_columns(view: dict, columns: list[dict], keys: list[str]) -> list[dict]:
    """The non-archived columns whose key is in `keys` and that `view` may list, in `keys`
    order."""
    by_key = {c["key"]: c for c in columns if c.get("archivedAt") is None}
    return [by_key[k] for k in keys if k in by_key and may_list(by_key[k], view)]


# `internalPeople` goes to every caller with `view`: the firm status is a manage_members detail
# (R2.7 S1), so "inactive at NYA" reads as plain "inactive" there (people routes keep it)
_SHOWN_STATUS = {"firm_inactive": "inactive"}


def people_map(store, project_id: str, ids, *, column: str | None = None) -> dict[str, dict]:
    """`{id: {label, initials, status}}` of the Person ids a response carries: one
    `directory_labels` read (none when `ids` holds no string). `status` is the project word:
    `firm_inactive` is shown as `inactive` (every caller with `view` gets this map). An id the
    project's directory does not hold, or a malformed entry, -> `{label: "Unknown person",
    initials: "", status: "unknown"}` and one WARNING naming the project (and `column`), never
    the value."""
    wanted = list(dict.fromkeys(i for i in ids if isinstance(i, str)))
    if not wanted:
        return {}
    known = store.directory_labels(project_id, [i for i in wanted if PERSON_ID_RE.match(i)])
    missing = sum(1 for i in wanted if i not in known)
    if missing:
        log.warning("internal values: %d unknown person id(s) in project %s%s", missing,
                    project_id, f" column {column}" if column else "")
    return {i: {**known[i], "status": _SHOWN_STATUS.get(known[i].get("status"),
                                                        known[i].get("status"))}
            if i in known else {"label": UNKNOWN_PERSON, "initials": "", "status": "unknown"}
            for i in wanted}


def team_entries(value) -> list:
    """The entries of one Person value (a stored list; a bare string read as one)."""
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else []


def overlay(store, project_id: str, view: dict, buckets: dict[str, list[dict]],
            keys: list[str], *, raw: bool = True,
            preview: int | None = NOTES_PREVIEW) -> dict[str, dict]:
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
    loaded. Writes only top-level keys of the per-request row copies.
    Returns the response's `internalPeople`: `people_map` of the ids the Person cells on these
    rows hold (Person columns known by the type the store read with the values; only their
    value texts are parsed; one `directory_labels` read when any), `{}` when none."""
    rows = [r for bucket in buckets.values() for r in bucket]
    col_ids = [cid for cid in (parse_key(k) for k in keys) if cid is not None]
    if not rows or not col_ids:
        return {}
    ids = [r.get("id") for r in rows] if len(rows) <= RFI_IDS_MAX else None
    kind = view.get("item_kind") or "rfi"
    # RFI views: today's call (no `kind=`); another kind reads only its own columns' cells
    values = (store.get_internal_values(project_id, col_ids, view["id"], view.get("created_at"),
                                        ids, preview=preview) if kind == "rfi"
              else store.get_internal_values(project_id, col_ids, view["id"],
                                             view.get("created_at"), ids, preview=preview,
                                             kind=kind))
    # requested order, so `_internal` / `_internalTrunc` list keys as the view does
    cols = [(cid, values[cid].cells, values[cid].truncated, values[cid].type == "person")
            for cid in dict.fromkeys(col_ids) if cid in values]
    if not cols:
        return {}
    load = orjson.Fragment if raw else orjson.loads
    # work in proportion to the stored cells, not rows x columns
    by_id = {r.get("id"): r for r in rows}
    metas: dict[str, dict] = {}  # rid -> the row's new `_internal`
    teams: dict[str, list] = {}  # Person column id -> the entries its cells here hold
    for cid, cells, truncated, person in cols:
        key = KEY_PREFIX + cid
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
                if person:
                    teams.setdefault(cid, []).extend(team_entries(orjson.loads(text)))
    people = _people_of(store, project_id, teams)
    flagged = {rid: by_id[rid] for rid in metas if by_id[rid].get("_backWithNya")}
    if not flagged:
        return people
    times = store.get_internal_value_times(project_id, col_ids, list(flagged))
    for rid, row in flagged.items():
        since = parse_ts(row["_backWithNya"])
        row["_earlierRound"] = [KEY_PREFIX + cid for cid in col_ids
                                if row.get(KEY_PREFIX + cid) is not None
                                and (cid, rid) in times and since is not None
                                and times[(cid, rid)] < since]
    return people


def _people_of(store, project_id: str, teams: dict[str, list]) -> dict[str, dict]:
    """One `people_map` read for every Person column's entries; malformed entries (not a
    12-hex string) are warned about per column (the count, never the value)."""
    if not teams:
        return {}
    for cid, entries in teams.items():
        bad = sum(1 for e in entries if not (isinstance(e, str) and PERSON_ID_RE.match(e)))
        if bad:
            log.warning("internal values: %d malformed person entr%s in project %s column %s",
                        bad, "y" if bad == 1 else "ies", project_id, cid)
    return people_map(store, project_id, [e for v in teams.values() for e in v],
                      column=", ".join(sorted(teams)))
