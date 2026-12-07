"""Text -> Person conversion of NYA columns (pure; people-directory plan, Task 5b).

Phase 1 shipped Text columns before the Person type, so a project may hold several same-name
Text "Engr" columns (one per INC view) with initials typed in them. A conversion takes **every**
non-archived same-name column of the project together (the set must be complete, else a
project-scope Person column could not take the name), matches each RFI's texts against the
project directory (`people_directory.match_person_cell`, every kind and status) and writes one
team per RFI where every text matched and all agree. Everything else keeps its text in the
archived source columns and is listed (never a partial team, never a guess).

Both stores run `check_sources` / `values_hash` / `plan_person_conversion` inside the convert
transaction (project row lock, then the source columns in sorted id order); the route runs the
same functions for the preview, which writes nothing."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

from backend import internal_columns as ic
from backend.people_directory import match_person_cell
from backend.store import fold_name

MAX_VALUES = 20_000  # over every source of one conversion (413 too_many_values)
AUDIT_TEXT_MAX = 200  # characters per text in the summary audit
AUDIT_LIST_MAX = 500  # entries per list in the summary audit (+ a "...More" count)
ROWS_MAX = 500  # non-matched rows listed in a preview / result (+ `rowsMore`)
FAILED = ("unmatched", "ambiguous", "too_many")  # in the order a failing RFI reports them
COUNT_KEYS = {"matched": "matched", "unmatched": "unmatched", "ambiguous": "ambiguous",
              "conflicting": "conflicting", "too_many": "tooMany", "empty": "empty"}
_INITIALS_LIKE = re.compile(r"^[A-Za-z]{1,4}$")


class ConversionRefused(Exception):
    """A source set the conversion refuses: `code` (not_text_column, names_differ,
    bad_sources -> 400; same_name_column_left_out -> 409) and `detail` (names, never ids)."""

    def __init__(self, code: str, **detail):
        super().__init__(code)
        self.code = code
        self.detail = detail


class StalePreview(Exception):
    """A source value changed since the preview (`values_hash` differs): nothing written."""


class TooManyValues(Exception):
    """Over MAX_VALUES values over all sources: refused whole, never a partial conversion."""


def _live(c: dict) -> bool:
    return c.get("archivedAt") is None


def view_name(column: dict, views: dict[str, dict]) -> str | None:
    """The name of the view owning a view-scope column (None: project scope, or the view is
    gone / recreated)."""
    if column.get("scope") != "view":
        return None
    view = views.get(column.get("viewId") or "")
    return view.get("name") if view is not None and ic.owns(view, column) else None


def _order(c: dict) -> tuple:
    return (c.get("scope") != "project", str(c.get("createdAt") or ""), c["id"])


def check_sources(columns: list[dict], col_ids: Iterable[str], views: dict[str, dict]
                  ) -> list[dict]:
    """The source columns of a conversion (project scope first, then by creation), checked
    against every column of the project (archived ones included) and its views by id:
    each id a non-archived RFI Text column (else `not_text_column` naming it; unknown ->
    KeyError); one folded name (`names_differ`); at most one project scope; and the set
    complete: every other non-archived RFI column whose folded name is the same (any type)
    is named in `same_name_column_left_out`."""
    ids = list(col_ids)
    if not ids or len(set(ids)) != len(ids):
        raise ConversionRefused("bad_sources")
    by_id = {c["id"]: c for c in columns}
    sources = []
    for cid in ids:
        c = by_id.get(cid)
        if c is None:
            raise KeyError(cid)
        if not _live(c) or c.get("type") != "text" or ic.kind_of(c) != "rfi":
            raise ConversionRefused("not_text_column", column={"name": c.get("name")})
        sources.append(c)
    if len({fold_name(c["name"]) for c in sources}) != 1:
        raise ConversionRefused("names_differ")
    if sum(1 for c in sources if c.get("scope") == "project") > 1:
        raise ConversionRefused("bad_sources")
    folded = fold_name(sources[0]["name"])
    left = [c for c in columns if _live(c) and ic.kind_of(c) == "rfi"
            and c["id"] not in set(ids) and fold_name(c.get("name")) == folded]
    if left:
        raise ConversionRefused("same_name_column_left_out", columns=[
            {"name": c["name"], "type": c["type"], "viewName": view_name(c, views)}
            for c in sorted(left, key=_order)])
    return sorted(sources, key=_order)


def target_name(sources: list[dict]) -> str:
    """The Person column's name: the first source's (`check_sources` order)."""
    return sources[0]["name"]


def values_hash(rows: Iterable[dict]) -> str:
    """sha256 over the sorted (column id, item id, version) of every stored value of the
    sources (no view id: values carry none); input order never changes it."""
    triples = sorted((str(r["columnId"]), str(r["itemId"]), int(r["version"])) for r in rows)
    h = hashlib.sha256()
    for c, i, v in triples:
        h.update(f"{c}\x1f{i}\x1f{v}\x1e".encode())
    return h.hexdigest()


def _text(value) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def plan_person_conversion(sources: list[dict], values: list[dict], people: list[dict],
                           views: dict[str, dict] | None = None) -> dict:
    """Per item (RFI): every source column's text, each through `match_person_cell` over
    `people` (the whole directory, every status). `matched` when every non-empty text matches
    and all matched teams are equal (same ids, same order); `conflicting` when two texts
    resolve to different teams; `unmatched` / `ambiguous` / `too_many` when any text fails
    (the whole RFI; `failedParts` names the parts); `empty` when every text is blank.
    -> {items: {item id: {texts, result, ids?, failedParts?}}, counts, unmatchedTexts}."""
    views = views or {}
    order = {c["id"]: n for n, c in enumerate(sources)}
    names = {c["id"]: view_name(c, views) for c in sources}
    status = {str(p["id"]): p.get("status") or "active" for p in people}
    by_item: dict[str, list[dict]] = {}
    for v in values:
        if v["columnId"] in order:
            by_item.setdefault(str(v["itemId"]), []).append(v)
    items: dict[str, dict] = {}
    counts = dict.fromkeys(("matched", "matchedInactive", *list(COUNT_KEYS.values())[1:]), 0)
    unmatched: dict[str, dict] = {}
    for item_id in sorted(by_item):
        cells = sorted(by_item[item_id], key=lambda v: order[v["columnId"]])
        texts, teams, failed, results = [], [], [], []
        for v in cells:
            text = _text(v.get("value")).strip()
            texts.append({"columnId": v["columnId"], "viewName": names[v["columnId"]],
                          "text": text})
            m = match_person_cell(people, text)
            if m.result == "empty":
                continue
            results.append(m.result)
            if m.result == "matched":
                teams.append(m.ids)
                continue
            for part, how in m.parts:
                if how in ("initials", "name"):
                    continue
                result = how or m.result
                failed.append({"text": part, "result": result,
                               "viewName": names[v["columnId"]]})
                if result == "unmatched":
                    key = part.upper()
                    entry = unmatched.setdefault(key, {"text": part, "count": 0,
                                                       "looksLikeInitials":
                                                       bool(_INITIALS_LIKE.match(part))})
                    entry["count"] += 1
        row: dict = {"texts": texts}
        bad = next((r for r in FAILED if r in results), None)
        if bad is not None:
            row.update(result=bad, failedParts=failed)
        elif not teams:
            row["result"] = "empty"
        elif any(t != teams[0] for t in teams[1:]):
            row["result"] = "conflicting"
        else:
            row.update(result="matched", ids=list(teams[0]))
            if any(status.get(i, "active") != "active" for i in teams[0]):
                counts["matchedInactive"] += 1
        counts[COUNT_KEYS[row["result"]]] += 1
        items[item_id] = row
    unmatched_texts = sorted(unmatched.values(), key=lambda e: (-e["count"], e["text"].upper()))
    return {"items": items, "counts": counts, "unmatchedTexts": unmatched_texts,
            "values": sum(len(c) for c in by_item.values())}


def view_columns_with(columns: list, source_keys: set[str], new_column: dict) -> list | None:
    """A view's saved `columns` with the Person column's key inserted right after the first
    source key it lists, with that entry's enabled flag (the archived source keys stay);
    None when the view lists no source key (or already lists the new key)."""
    new_key = ic.KEY_PREFIX + new_column["id"]
    keys = [(e.get("key") if isinstance(e, dict) else e) for e in columns or []]
    if new_key in keys:
        return None
    at = next((n for n, k in enumerate(keys) if k in source_keys), None)
    if at is None:
        return None
    first = columns[at]
    enabled = first.get("enabled", True) if isinstance(first, dict) else True
    entry = {**ic.nya_entry(new_column), "enabled": bool(enabled)}
    return [*columns[:at + 1], entry, *columns[at + 1:]]


def _cap(text: str) -> str:
    return text if len(text) <= AUDIT_TEXT_MAX else text[:AUDIT_TEXT_MAX] + "…"


def _capped(entries: list[dict], key: str, out: dict) -> None:
    out[key] = entries[:AUDIT_LIST_MAX]
    if len(entries) > AUDIT_LIST_MAX:
        out[key + "More"] = len(entries) - AUDIT_LIST_MAX


def summary_audit(plan: dict, sources: list[dict], views: dict[str, dict], column: dict,
                  numbers: dict[str, str | None]) -> dict:
    """`internal_column_converted`: the sources (`from`, with their ids: `convertedFrom` is
    read back from it), the new column, the counts and the RFIs that got no value with
    their texts (capped)."""
    lists: dict[str, list[dict]] = {"unmatched": [], "ambiguous": [], "conflicting": [],
                                    "tooMany": []}
    for item_id, row in plan["items"].items():
        if row["result"] in ("matched", "empty"):
            continue
        number = numbers.get(item_id) or ""
        if row["result"] == "conflicting":
            lists["conflicting"].append({"rfiNumber": number, "texts": [
                {"viewName": t["viewName"], "text": _cap(t["text"])} for t in row["texts"]]})
            continue
        text = "; ".join(t["text"] for t in row["texts"] if t["text"])
        lists[COUNT_KEYS[row["result"]]].append({"rfiNumber": number, "text": _cap(text)})
    out: dict = {"from": [{"column": c["id"], "view": c.get("viewId"), "name": c["name"],
                           "viewName": view_name(c, views)} for c in sources],
                 "to": column["id"], "name": column["name"],
                 "matched": plan["counts"]["matched"],
                 "matchedInactive": plan["counts"]["matchedInactive"]}
    for key, entries in lists.items():
        _capped(entries, key, out)
    return out


def converted_from(detail: dict) -> list[dict]:
    """The `[{column, view}]` sources of an `internal_column_converted` audit detail."""
    return [{"column": f.get("column"), "view": f.get("view")}
            for f in detail.get("from") or [] if isinstance(f, dict)]


def convert_rows(columns: list[dict], sources: list[dict], *, by: str, by_name: str | None,
                 now) -> tuple[list[dict], dict, dict]:
    """The rows a conversion writes, given every column of the project (the sources as
    locked): each source archived (version + 1), then the project-scope Person column under
    the target name (`internal_columns.plan_column` against the columns with the sources
    archived: DuplicateName only if the set was not complete) -> (archived sources, new
    column, its `internal_column_created` origin)."""
    archived = [{**c, "archivedAt": now, "archivedBy": by, "archivedByName": by_name,
                 "version": c["version"] + 1, "updatedAt": now, "updatedBy": by,
                 "updatedByName": by_name} for c in sources]
    done = {c["id"]: c for c in archived}
    work = [done.get(c["id"], c) for c in columns]
    column = ic.plan_column(work, {"name": target_name(sources), "type": "person",
                                   "scope": "project", "viewId": None, "options": [],
                                   "itemKind": "rfi"}, by=by, by_name=by_name, now=now)
    origin = {"convertedFrom": [{"column": c["id"], "view": c.get("viewId")}
                                for c in sources]}
    return archived, column, origin


def value_audit(column: dict, item_id: str, number: str | None, ids: list[str]) -> dict:
    """The `internal_value_set` detail of one converted value (no view: project scope)."""
    return {"column": column["id"], "columnName": column["name"], "rfi": item_id,
            "rfiNumber": number, "source": "convert", "before": None, "after": list(ids),
            "version": 1}


def value_audits(column: dict, matched: dict[str, list[str]], numbers: dict,
                 team: dict[str, dict]) -> list[tuple[str, dict]]:
    """(action, detail) of every converted value, by RFI id: `internal_value_set`, then one
    `inactive_person_assigned {source: "convert"}` per matched person whose status (`team`,
    read under the lock) is not active."""
    out: list[tuple[str, dict]] = []
    for item_id in sorted(matched):
        detail = value_audit(column, item_id, numbers.get(item_id), matched[item_id])
        out.append(("internal_value_set", detail))
        added = [(p, team[p]["status"]) for p in matched[item_id]
                 if p in team and team[p]["status"] != "active"]
        out.extend(("inactive_person_assigned", {**d, "source": "convert"})
                   for d in ic.inactive_audits(detail, added))
    return out


def created_detail(column: dict, origin: dict, sources: list[dict],
                   views: dict[str, dict]) -> dict:
    """The new Person column's `internal_column_created` detail: origin + sources by name."""
    return {**ic.created_audit(column, origin),
            "convertedFrom": [{"name": c["name"], "viewName": view_name(c, views)}
                              for c in sources]}


def columns_after(columns: list[dict], archived: list[dict], column: dict) -> list[dict]:
    """Every column of the project once the conversion is written."""
    done = {c["id"]: c for c in archived}
    return [*(done.get(c["id"], c) for c in columns), column]


def views_to_update(views: list[dict], sources: list[dict], column: dict
                    ) -> list[tuple[dict, list]]:
    """(view, its new `columns`) of every view (shared and private) listing a source key."""
    keys = {ic.KEY_PREFIX + c["id"] for c in sources}
    out = []
    for view in views:
        new_cols = view_columns_with(view.get("columns"), keys, column)
        if new_cols is not None:
            out.append((view, new_cols))
    return out


def converted_map(details: Iterable) -> dict[str, list[dict]]:
    """{Person column id: [{column, view}]} from `internal_column_converted` details."""
    return {str(d["to"]): converted_from(d) for d in details
            if isinstance(d, dict) and d.get("to")}
