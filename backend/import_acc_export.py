"""Learn custom-attribute names, option labels and people names from an ACC RFI log export.

A plain project member cannot read ACC's attribute definitions, but can export the RFI log
(xlsx/csv) where every custom attribute is a column of labels. Joining the export to the stored
RFIs by RFI number lets us pair:

- a column with the stored attribute id whose values co-vary with it (attribute id -> name),
- each stored option id with the label in the same cell (option id -> label),
- people columns ("Assigned to", "Manager", "Created by", ...) with stored user ids
  (source "export", the highest-ranked name source).

Learned names land in the project's field catalog as import names (`name_import`; a name
given by hand always wins) and, until the legacy source is removed, also in the old
`attribute_labels` table. Nothing is ever deleted. Unknown headers and odd cells are skipped,
never fatal. `import_export` returns the full (CLI) summary plus an id-free `ui` part.

CLI: `python -m backend.import_acc_export --project <id> <export.xlsx|csv> [--dry-run]`
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import islice
from pathlib import Path

from backend.acc.fields import BUILTIN_RFI_FIELDS, custom_key_allowed
from backend.catalog import load_catalog
from backend.fields import (_UUID, _UUID_TEXT, UNNAMED_FIELD, attr_values, attribute_labels,
                            norm_attr_name, norm_label, option_labels)
from backend.store import check_catalog_name, fold_name, plan_names

logger = logging.getLogger(__name__)

HEADER_SCAN_ROWS = 30
# Read limits per sheet / CSV: a small zipped workbook can hold millions of cells, so rows are
# read lazily and the read stops (ExportTooLarge) past these (an ACC log is a few thousand rows).
MAX_ROWS = 50_000
MAX_CELLS = 5_000_000  # cells kept (trailing blank cells of a row are dropped, not counted)
MIN_PAIRS = 2  # joined rows with both a cell and a stored value before a column is trusted
MIN_SCORE = 0.8
MIN_SCORE_NAMED = 0.5  # the header already matches a known attribute name
MAX_CONFLICTS = 50

_ID_HEADER = re.compile(
    r"^(id|#|no\.?|number|rfi|rfi\s*(#|no\.?|num(ber)?|id)|rfi\s*number)$", re.I)
_IDENT = re.compile(r"^0*(\d+)((?:\.\d+)?)$")
_SPLIT = re.compile(r"\s*[;\n]\s*|\s*,\s*")
_SPLIT_PEOPLE = re.compile(r"\s*[;\n]\s*")

# Export header (normalised) -> (stored RFI key, "one" | "list")
PEOPLE_COLUMNS = {
    "assigned to": ("assignedTo", "list"),
    "assignee": ("assignedTo", "list"),
    "assignees": ("assignedTo", "list"),
    "manager": ("managerId", "one"),
    "rfi manager": ("managerId", "one"),
    "construction manager": ("constructionManagerId", "one"),
    "created by": ("createdBy", "one"),
    "creator": ("createdBy", "one"),
    "answered by": ("answeredBy", "one"),
    "closed by": ("closedBy", "one"),
    "responded by": ("respondedBy", "one"),
    "updated by": ("updatedBy", "one"),
    "reviewer": ("reviewers", "list"),
    "reviewers": ("reviewers", "list"),
    "co-reviewers": ("coReviewers", "list"),
    "co-reviewer": ("coReviewers", "list"),
    "watchers": ("watchers", "list"),
    "architect": ("architects", "list"),
    "architects": ("architects", "list"),
}

# Core RFI columns are never paired with a custom attribute.
_CORE_HEADERS = {
    "title", "subject", "question", "description", "status", "type", "rfi type", "priority",
    "due date", "due", "created", "created on", "created at", "date created", "updated",
    "updated on", "last updated", "closed on", "answered on", "official response",
    "official response status", "response", "responses", "location", "locations",
    "location details", "discipline", "category", "reference", "cost impact",
    "schedule impact", "suggested answer", "workflow", "ball in court", "comments",
    "attachments", "linked documents", "references",
}


# ====================================================================== reading

def cell_text(value) -> str:
    """Readable text of one cell; never raises."""
    try:
        if value is None:
            return ""
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, float):
            if math.isnan(value):
                return ""
            if value.is_integer():
                return str(int(value))
            return f"{value:.6f}".rstrip("0").rstrip(".")
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        return str(value).replace("\r", "").strip()
    except Exception:  # noqa: BLE001 - odd cells are blank, never fatal
        return ""


class ExportTooLarge(ValueError):
    """The export has more rows / cells than `MAX_ROWS` / `MAX_CELLS` (nothing is learned)."""


def _trimmed(row) -> list:
    """`row` as a list without its trailing blank cells."""
    out = list(row)
    while out and (out[-1] is None or out[-1] == ""):
        out.pop()
    return out


def _read_capped(rows, scan_only: bool = False) -> list[list]:
    """Rows of one sheet / CSV, read lazily up to the limits. With `scan_only`, only the rows
    `find_header` looks at, and only those when they hold no header (the sheet isn't used)."""
    out: list[list] = []
    cells = 0
    it = iter(rows)
    for row in islice(it, HEADER_SCAN_ROWS):
        out.append(_trimmed(row))
        cells += len(out[-1])
    if scan_only and find_header(out) is None:
        return out
    for row in islice(it, MAX_ROWS - len(out) + 1):
        out.append(_trimmed(row))
        cells += len(out[-1])
        if len(out) > MAX_ROWS or cells > MAX_CELLS:
            raise ExportTooLarge(
                f"the export is too large to read (at most {MAX_ROWS:,} rows and "
                f"{MAX_CELLS:,} cells per sheet)")
    if cells > MAX_CELLS:
        raise ExportTooLarge(f"the export is too large to read (at most {MAX_CELLS:,} cells)")
    return out


def read_rows(path: str | Path) -> list[list]:
    """Rows of an .xlsx/.xlsm (the first sheet with an RFI-number header) or .csv file, each
    without trailing blank cells. Raises `ExportTooLarge` past `MAX_ROWS` / `MAX_CELLS`; a
    sheet without a header is only read as far as the header scan."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            first: list[list] | None = None
            for ws in wb.worksheets:
                rows = _read_capped(ws.iter_rows(values_only=True), scan_only=True)
                if first is None:
                    first = rows
                if find_header(rows) is not None:
                    return rows
            return first or []
        finally:
            wb.close()
    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return _read_capped(csv.reader(text.splitlines(), dialect))


def find_header(rows: list[list]) -> tuple[int, int] | None:
    """(header row index, RFI-number column) within the first rows, or None."""
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        texts = [cell_text(c) for c in row]
        if sum(1 for t in texts if t) < 3:
            continue
        for j, t in enumerate(texts):
            if _ID_HEADER.match(t.strip()):
                return i, j
    return None


def norm_ident(value) -> str:
    """RFI number for joining: leading zeros and an "RFI"/"#" prefix dropped; a revision
    suffix (".1") kept: "00316.1" -> "316.1", 310.0 -> "310"."""
    text = cell_text(value)
    text = re.sub(r"^(rfi)?\s*#?\s*", "", text, flags=re.I).strip()
    m = _IDENT.match(text)
    if not m:
        return text.upper()
    return f"{int(m.group(1))}{m.group(2)}"


def _base_ident(ident: str) -> str:
    return ident.split(".", 1)[0]


# ====================================================================== learning

@dataclass
class Learned:
    attributes: dict[str, str] = field(default_factory=dict)  # attr id -> header (name)
    options: dict[str, dict[str, str]] = field(default_factory=dict)
    people: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    rows: int = 0
    joined: int = 0
    unmatched: int = 0
    ambiguous: int = 0
    columns: list[dict] = field(default_factory=list)  # [{header, attribute, score}]
    unused_columns: list[str] = field(default_factory=list)

    def conflict(self, text: str) -> None:
        if len(self.conflicts) < MAX_CONFLICTS:
            self.conflicts.append(text)


def _stored_values(rfi: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for attr in rfi.get("customAttributes") or []:
        if not isinstance(attr, dict) or not attr.get("id"):
            continue
        vals = [cell_text(v) for v in attr_values(attr)]
        vals = [v for v in vals if v]
        if vals:
            out[str(attr["id"])] = vals
    return out


def _option_like(values) -> bool:
    return bool(values) and all(_UUID.match(v) for v in values)


def _score(pairs: list[tuple[str, list[str]]]) -> float:
    """How well a column's cells co-vary with one attribute's stored values (0..1)."""
    both = [(c, v) for c, v in pairs if c and v]
    either = [(c, v) for c, v in pairs if c or v]
    if len(both) < MIN_PAIRS or not either:
        return 0.0
    presence = len(both) / len(either)
    if _option_like([x for _, v in both for x in v]):
        fwd: dict[str, Counter] = defaultdict(Counter)
        back: dict[str, Counter] = defaultdict(Counter)
        for c, v in both:
            if len(v) == 1:
                fwd[v[0]][norm_label(c)] += 1
                back[norm_label(c)][v[0]] += 1
        singles = sum(sum(c.values()) for c in fwd.values())
        if singles:
            f = sum(max(c.values()) for c in fwd.values()) / singles
            b = sum(max(c.values()) for c in back.values()) / singles
            consistency = min(f, b)
        else:
            consistency = 0.9 * sum(1 for c, v in both if len(_tokens(c)) == len(v)) / len(both)
    else:
        same = sum(1 for c, v in both
                   if norm_label(c) in (norm_label(", ".join(v)), norm_label(v[0])))
        consistency = same / len(both)
    return presence * consistency


def _tokens(cell: str) -> list[str]:
    return [t for t in _SPLIT.split(cell or "") if t]


def _people_tokens(cell: str, n: int) -> list[str]:
    parts = [t for t in _SPLIT_PEOPLE.split(cell or "") if t]
    if len(parts) == n:
        return parts
    parts = [t for t in _SPLIT.split(cell or "") if t]
    return parts if len(parts) == n else []


def _majority(votes: dict[str, Counter], what: str, learned: Learned) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, counter in votes.items():
        (label, _), *rest = counter.most_common()
        out[key] = label
        if rest:
            seen = ", ".join(f'"{lab}"' for lab, _ in counter.most_common(4))
            learned.conflict(f"{what}: one value read as {seen}; kept \"{label}\"")
    return out


def _learn_options(attr_id: str, name: str, pairs, known_labels: dict[str, str],
                   learned: Learned) -> dict[str, str]:
    votes: dict[str, Counter] = defaultdict(Counter)
    multi: list[tuple[list[str], list[str]]] = []
    for cell, vals in pairs:
        if not cell or not vals:
            continue
        if len(vals) == 1:
            votes[vals[0]][cell] += 1
        else:
            toks = _tokens(cell)
            if len(toks) == len(vals):
                multi.append((toks, vals))
    labels = _majority(votes, f"{name}", learned)
    progress = True
    while progress:
        progress = False
        for toks, vals in multi:
            known = {**known_labels, **labels}
            open_vals = [v for v in vals if v not in known]
            used = {norm_label(known[v]) for v in vals if v in known}
            open_toks = [t for t in toks if norm_label(t) not in used]
            if len(open_vals) == 1 and len(open_toks) == 1:
                labels[open_vals[0]] = open_toks[0]
                progress = True
    for oid, label in labels.items():
        if oid in known_labels and norm_label(known_labels[oid]) != norm_label(label):
            learned.conflict(f'{name}: export says "{label}", the catalog calls it '
                             f'"{known_labels[oid]}" (catalog name kept)')
    return {k: v for k, v in labels.items() if v and v != k}


def _learn_people(rows: list[tuple[str, dict]], key: str, kind: str,
                  stored_people: dict[str, str], learned: Learned) -> dict[str, Counter]:
    votes: dict[str, Counter] = defaultdict(Counter)
    for cell, rfi in rows:
        if not cell:
            continue
        value = rfi.get(key)
        if kind == "one":
            uid = value.get("id") if isinstance(value, dict) else value
            if isinstance(uid, str) and uid.strip():
                votes[uid.strip()][cell] += 1
            continue
        ids = []
        for e in value or []:
            if isinstance(e, dict):
                if str(e.get("type") or "user").lower() == "user" and e.get("id"):
                    ids.append(str(e["id"]))
            elif isinstance(e, str) and e:
                ids.append(e)
        if len(ids) == 1:
            votes[ids[0]][cell] += 1
        elif len(ids) > 1:
            toks = _people_tokens(cell, len(ids))
            if not toks:
                continue
            known = {**stored_people, **{k: c.most_common(1)[0][0] for k, c in votes.items()}}
            open_ids = [i for i in ids if i not in known]
            used = {norm_label(known[i]) for i in ids if i in known}
            open_toks = [t for t in toks if norm_label(t) not in used]
            if len(open_ids) == 1 and len(open_toks) == 1:
                votes[open_ids[0]][open_toks[0]] += 1
    return votes


def learn(rows: list[list], stored: list[dict], stored_people: dict[str, str] | None = None,
          known_names: dict[str, str] | None = None,
          known_options: dict[str, dict[str, str]] | None = None) -> Learned:
    """Learn labels from export `rows` joined to `stored` RFI data (pure)."""
    learned = Learned()
    head = find_header(rows)
    if head is None:
        raise ValueError("no header row with an RFI number column (e.g. \"ID\", \"RFI #\")")
    h, id_col = head
    headers = [cell_text(c) for c in rows[h]]
    body = [r for r in rows[h + 1:] if any(cell_text(c) for c in r)]
    learned.rows = len(body)

    by_ident: dict[str, list[dict]] = defaultdict(list)
    by_base: dict[str, list[dict]] = defaultdict(list)
    for rfi in stored:
        ident = norm_ident(rfi.get("customIdentifier"))
        if ident:
            by_ident[ident].append(rfi)
            by_base[_base_ident(ident)].append(rfi)

    joined: list[tuple[list[str], dict]] = []
    for r in body:
        cells = [cell_text(r[j]) if j < len(r) else "" for j in range(len(headers))]
        ident = norm_ident(cells[id_col]) if id_col < len(cells) else ""
        match = by_ident.get(ident) or []
        if not match and ident:
            base = by_base.get(_base_ident(ident)) or []
            match = base if len(base) == 1 else []
        if len(match) > 1:
            learned.ambiguous += 1
        elif not match:
            learned.unmatched += 1
        else:
            joined.append((cells, match[0]))
    learned.joined = len(joined)

    known_names = dict(known_names if known_names is not None else attribute_labels())
    known_options = known_options if known_options is not None else option_labels()
    name_index: dict[str, set[str]] = defaultdict(set)
    for aid, name in known_names.items():
        name_index[norm_attr_name(name)].add(aid)
    core = {norm_label(f["name"]) for f in BUILTIN_RFI_FIELDS} | _CORE_HEADERS

    values = [_stored_values(rfi) for _, rfi in joined]
    attr_ids = sorted({a for v in values for a in v})
    people_cols: list[tuple[int, str, str]] = []
    candidates: list[tuple[float, int, str]] = []
    for j, header in enumerate(headers):
        hn = norm_label(header)
        if j == id_col or not hn:
            continue
        if norm_attr_name(header) in PEOPLE_COLUMNS or hn in PEOPLE_COLUMNS:
            key, kind = PEOPLE_COLUMNS.get(norm_attr_name(header)) or PEOPLE_COLUMNS[hn]
            people_cols.append((j, key, kind))
            continue
        named = name_index.get(norm_attr_name(header), set())
        if (hn in core or norm_attr_name(header) in core) and not named:
            continue
        for aid in attr_ids:
            pairs = [(cells[j] if j < len(cells) else "", v.get(aid, []))
                     for (cells, _), v in zip(joined, values)]
            # a constant column pairs with any constant attribute: trust it only by name
            if aid not in named and len({norm_label(c) for c, v in pairs if c and v}) < 2:
                continue
            score = _score(pairs)
            threshold = MIN_SCORE_NAMED if aid in named else MIN_SCORE
            if score >= threshold:
                # a header that names the attribute ranks first
                candidates.append((aid in named, score, j, aid))

    used_cols: set[int] = set()
    used_attrs: set[str] = set()
    for _, score, j, aid in sorted(candidates, key=lambda c: (not c[0], -c[1], c[2], c[3])):
        if j in used_cols or aid in used_attrs:
            continue
        used_cols.add(j)
        used_attrs.add(aid)
        header = headers[j]
        learned.attributes[aid] = header
        learned.columns.append({"header": header, "attribute": aid, "score": round(score, 3)})
        known = known_names.get(aid)
        if known and norm_attr_name(known) != norm_attr_name(header):
            learned.conflict(f'column "{header}" matched the attribute the catalog calls '
                             f'"{known}"')
        pairs = [(cells[j] if j < len(cells) else "", v.get(aid, []))
                 for (cells, _), v in zip(joined, values)]
        if _option_like([x for _, v in pairs for x in v]):
            opts = _learn_options(aid, header, pairs, known_options.get(aid, {}), learned)
            if opts:
                learned.options[aid] = opts

    people_votes: dict[str, Counter] = defaultdict(Counter)
    stored_people = dict(stored_people or {})
    for j, key, kind in people_cols:
        col = [(cells[j] if j < len(cells) else "", rfi) for cells, rfi in joined]
        for uid, counter in _learn_people(col, key, kind, stored_people, learned).items():
            people_votes[uid].update(counter)
    learned.people = _majority(people_votes, "person", learned)

    mapped = used_cols | {j for j, _, _ in people_cols} | {id_col}
    learned.unused_columns = [headers[j] for j in range(len(headers))
                              if j not in mapped and headers[j]]
    return learned


# ====================================================================== apply

_UUID_ANYWHERE = re.compile(_UUID_TEXT, re.I)


def _id_free(texts) -> list[str]:
    """`texts` without any entry that carries an id (the UI never shows ids)."""
    return [t for t in texts if not _UUID_ANYWHERE.search(t)]


def _allowed(names: dict) -> dict:
    """Only keys a custom field may have (built-in and reserved keys are never stored)."""
    out = {}
    for key, value in names.items():
        if custom_key_allowed(key):
            out[key] = value
        else:
            logger.info("import: skipped reserved field key %r", key)
    return out


def _valid(name: str) -> str | None:
    try:
        return check_catalog_name(name)
    except ValueError:
        return None


def _ui_summary(learned: Learned, catalog, dry_run: bool, named: dict[str, int],
                people_named: int) -> dict:
    """The id-free summary the setup page shows: each matched column with the field's
    resulting display name (a name given by hand wins over the column header)."""
    columns: list[dict] = []
    kept: list[dict] = []
    for col in learned.columns:
        key, header = col["attribute"], col["header"]
        if not custom_key_allowed(key):
            continue
        f = catalog.field(key)
        if f is not None and f.name_source == "manual":
            name = f.name
            if fold_name(name) != fold_name(header):
                kept.append({"header": header, "name": name})
        else:
            name = _valid(header) or (f.label if f is not None else UNNAMED_FIELD)
        columns.append({"header": header, "field": name})
    def clean(entries: list[dict]) -> list[dict]:
        return [e for e in entries if len(_id_free(e.values())) == len(e)]

    return {
        "dryRun": dry_run,
        "rows": learned.rows,
        "joined": learned.joined,
        "unmatched": learned.unmatched,
        "ambiguous": learned.ambiguous,
        "columns": clean(columns),
        "fieldsNamed": named["fields"],
        "optionsNamed": named["options"],
        "peopleNamed": people_named,
        "kept": clean(kept),
        "conflicts": _id_free(learned.conflicts),
        "unusedColumns": _id_free(learned.unused_columns),
    }


def import_export(path: str | Path, store, project_id: str, dry_run: bool = False,
                  by: str = "import") -> dict:
    """Read `path`, learn from the stored RFIs and store the names (unless `dry_run`): as
    import names in the project's field catalog (`by` = who imported) and, while the legacy
    source exists, in the old learned-labels table. Returns the CLI summary; its `ui` key is
    the id-free part for the setup page."""
    rows = read_rows(path)
    stored = store.list_rfis(project_id)
    current = store.get_attribute_labels(project_id)
    catalog = load_catalog(store, project_id, source="catalog")
    # Known names: the legacy maps, with the catalog's names on top (a manual name counts).
    known_names = {**attribute_labels(current), **catalog.attribute_names()}
    known_options = option_labels(current)
    for key, labels in catalog.option_labels().items():
        known_options.setdefault(key, {}).update(labels)
    learned = learn(rows, stored, stored_people=store.get_people(project_id),
                    known_names=known_names, known_options=known_options)
    field_names = _allowed(learned.attributes)
    option_names = _allowed(learned.options)
    counts = {"attributes": 0, "options": 0}
    people_changed = 0
    if dry_run:
        cat_rows = store.get_catalog(project_id, "rfi")
        _, _, named = plan_names(
            {r["field_key"]: r for r in cat_rows["fields"]},
            {(r["field_key"], r["option_id"]): r for r in cat_rows["options"]},
            "import", field_names, option_names, by, datetime.now())
    else:
        named = store.set_catalog_names(project_id, "rfi", "import", field_names,
                                        option_names, by)
        # legacy dual write; removed with the legacy source (Task 17)
        counts = store.merge_attribute_labels(project_id, learned.attributes, learned.options)
        if learned.people:
            people_changed = store.merge_people(project_id, learned.people, "export")
    ui = _ui_summary(learned, catalog, dry_run, named,
                     len(learned.people) if dry_run else people_changed)
    return {
        "file": str(path),
        "dryRun": dry_run,
        "rows": learned.rows,
        "joined": learned.joined,
        "unmatched": learned.unmatched,
        "ambiguous": learned.ambiguous,
        "attributes": [{"header": c["header"], "id": c["attribute"], "score": c["score"]}
                       for c in learned.columns],
        "optionsFound": sum(len(v) for v in learned.options.values()),
        "peopleFound": len(learned.people),
        "attributesLearned": counts["attributes"],
        "optionsLearned": counts["options"],
        "peopleLearned": people_changed,
        "conflicts": learned.conflicts,
        "unusedColumns": learned.unused_columns,
        "catalogFieldsNamed": named["fields"],
        "catalogOptionsNamed": named["options"],
        "ui": ui,
    }


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.import_acc_export",
        description="Learn custom-attribute names, option labels and people names from an "
                    "ACC RFI log export (.xlsx or .csv).")
    parser.add_argument("--project", required=True, help="the project id")
    parser.add_argument("file", help="the exported RFI log (.xlsx, .xlsm or .csv)")
    parser.add_argument("--dry-run", action="store_true", help="report only; store nothing")
    args = parser.parse_args(argv)
    if not Path(args.file).is_file():
        print(f"file not found: {args.file}", file=sys.stderr)
        return 2
    pool = None
    try:
        store, pool = _store_from_env()
        summary = import_export(args.file, store, args.project, dry_run=args.dry_run)
    except ValueError as e:
        print(f"cannot import {args.file}: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
