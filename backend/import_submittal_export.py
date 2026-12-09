"""Learn party names from an ACC Submittals log export (setup flow Task 6).

The Submittals API gives companies, roles and people only as ids (the Admin company / user
reads answer 403 / 404 for a plain member), so the table shows "Unnamed company N". ACC's
Submittals log export (Submittals -> Export, xlsx) writes the same parties as names. Joining
the export to the stored submittals pairs each stored party id with the name in its column:

- the join: the export's "ID" (ACC's system number, `systemNumber` / raw `identifier`), else
  its "Number" (the stored number, or "<Spec #>-<Number>"); one row per submittal (its
  current revision). "Unspecified" numbers join only by the ID.
- party columns -> the stored party of that role: "Ball in court" (`ball`), "Manager",
  "Responsible contractor" (+ "Responsible contractor company": the company of a person, or
  the company itself), "Watchers", "Reviewers" (the current revision's review tasks),
  "Created by" / "Updated by" (raw `createdBy` / `updatedBy`). A person's cell reads
  "Name (Company)" or "Name (Removed)" (a user removed from the project): the name, plus the
  company when given. A list cell ("; "-separated) is paired only when it has as many
  distinct names as the stored slot has parties: one each, or all but one already known.
- a row whose submittal changed in ACC since the export (another revision, or another
  "Updated at" than the stored one, up to the export's time zone) pairs only "Created by":
  every other column may hold the state before or after the change.
- each party gets the name most of its cells give; another reading is a conflict (listed,
  the majority kept).

What is written (`dry_run` False), each only where nothing is known yet, never over a name
the project already has (a different one is a conflict, kept):

- company / role names -> the `company_names` / `role_names` lookup lists, source "export"
  (the sync keeps them: `sync_submittals.build_party_names` ranks payload > admin > export >
  learned), written under the submittal sync lock (`lock`);
- people names (+ the company of a person) -> `store.merge_people(..., "export")`.

Custom fields arrive from ACC with their names (`customAttributes[].name`), so nothing is
named from the export; each custom column is checked against the stored fields instead
(`fieldChecks`, `fieldNotes`): a column matching no stored field, a stored field with no
column (removed from ACC's template, or left out of the export), two fields with one name,
a custom column named like an ACC column ("Created By" next to "Created by"), a field matched
only by its values (renamed, or without a name), values that disagree, options removed from
ACC's template that stored submittals still carry.

`import_submittal_export` returns the CLI summary with an id-free `ui` part (names only,
never an id). CLI: `python -m backend.import_submittal_export --project <id> <export.xlsx>
[--dry-run]`.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, ContextManager, Iterable

from backend.fields import norm_attr_name, norm_label
from backend.import_acc_export import (MAX_CONFLICTS, MIN_PAIRS, MIN_SCORE, _id_free,
                                       cell_text, find_header, read_rows)

logger = logging.getLogger(__name__)

KIND = "submittal"
# A header row: a cell naming the submittal's ID or number.
ID_HEADER = re.compile(r"^(id|number|#|no\.?|submittal\s*(#|no\.?|num(ber)?|id))$", re.I)
UNSPECIFIED = "unspecified"
# ACC's own columns of the Submittals log export, spelled as ACC writes them. Any other column
# is a project custom field (ACC writes those after its own).
ACC_COLUMNS = (
    "Number", "ID", "Spec #", "Spec", "Spec sub section", "Priority", "Ball in court",
    "Pending action from", "Ball in court due date", "Status", "Revision", "Title", "Type",
    "Package #", "Package", "Review response(s)", "Final response", "Responsible contractor",
    "Responsible contractor company", "Manager", "Reviewers", "Watchers", "Sent to submitter",
    "Submitter due date", "Received from submitter", "Submit days off", "Manager due date",
    "Sent for review", "Received from review", "Published", "Required Date",
    "Required approval date", "Required on job site date", "Lead time (days)", "Created at",
    "Created by", "Updated at", "Updated by", "Description")
BUILTIN_HEADERS = frozenset(norm_label(h) for h in ACC_COLUMNS)
_ACC_SPELLING = {norm_label(h): h for h in ACC_COLUMNS}
# Party columns (folded header) -> (what they pair with, "one" | "list", changes over time)
PARTY_COLUMNS: dict[str, tuple[str, str, bool]] = {
    "ball in court": ("ball", "list", True),
    "manager": ("manager", "one", True),
    "responsible contractor": ("subcontractor", "one", True),
    "responsible contractor company": ("subcontractor_company", "one", True),
    "watchers": ("watcher", "list", True),
    "reviewers": ("reviewer", "list", True),
    "created by": ("raw:createdBy", "one", False),
    "updated by": ("raw:updatedBy", "one", True),
}
_KEY_COLUMNS = ("id", "number", "spec #", "revision", "updated at")
_SPLIT_LIST = re.compile(r"\s*[;\n]\s*")
_SPLIT_VALUES = re.compile(r"\s*[;\n]\s*|\s*,\s*")
_REMOVED = "removed"  # ACC's "(Removed)": a user removed from the project
_TIME_SLACK = timedelta(seconds=2)
_ZONE_STEP = 900  # seconds: time zones are whole quarter hours
_ZONE_MAX = 14 * 3600
UNNAMED_FIELD = "Unnamed field"


class SyncBusy(RuntimeError):
    """The submittal sync lock never came free: nothing was written."""


# ====================================================================== stored items

@dataclass(frozen=True)
class Item:
    """One stored submittal as the import reads it."""
    id: str
    number: str | None
    system_number: str | None
    spec: str | None
    revision: int | None
    updated_at: datetime | None
    parties: tuple[dict, ...]
    raw: dict


def _ts(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        out = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


def _system_number(value) -> str | None:
    text = cell_text(value)
    m = re.fullmatch(r"0*(\d+)(?:\.0+)?", text)
    return m.group(1) if m else None


def items_from_rows(rows: Iterable[tuple]) -> list[Item]:
    """`store.submittal_rederive_rows` -> Items (the record JSON, its raw payload, the derived
    parties)."""
    out = []
    for s, derived in rows:
        data = s.data or {}
        raw = (data.get("source") or {}).get("raw") or {}
        out.append(Item(
            id=str(s.id), number=s.number or data.get("number"),
            system_number=_system_number(data.get("systemNumber") or raw.get("identifier")),
            spec=data.get("specSection"), revision=s.revision,
            updated_at=_ts(data.get("updatedAt")),
            parties=tuple(p for p in (derived or {}).get("parties") or [] if isinstance(p, dict)),
            raw=raw if isinstance(raw, dict) else {}))
    return out


# ====================================================================== the export

# ACC's US text date-times ("11/14/2026 10:00 AM", with or without seconds, 24 h too)
_US_TIME_FORMATS = ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M",
                    "%m/%d/%Y %H:%M:%S")
_US_DATE_FORMATS = ("%m/%d/%Y",)
_REVISION = re.compile(r"^(\d+)(?:\.0+)?(?:\s*\(.*\))?$")  # "2", "2.0", "1 (reopened)"


def _excel_time(value) -> datetime | None:
    """An export time as written (naive, the exporter's time zone), or None."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = " ".join(cell_text(value).split())
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in _US_TIME_FORMATS + _US_DATE_FORMATS:
        try:
            return datetime.strptime(text.upper(), fmt)
        except ValueError:
            continue
    return None


def _excel_date_only(value) -> date | None:
    """The day of a date-only export cell (a `date` value, "11/14/2026" or "2026-11-14"),
    else None (a time is written, or no date at all)."""
    if isinstance(value, datetime):
        return None
    if isinstance(value, date):
        return value
    text = " ".join(cell_text(value).split())
    for fmt in _US_DATE_FORMATS + ("%Y-%m-%d",):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _same_day(stored: datetime, day: date) -> bool:
    """`stored` (aware) falls on `day` in some time zone of UTC-12 .. UTC+14."""
    start = datetime(day.year, day.month, day.day)
    utc = stored.astimezone(timezone.utc).replace(tzinfo=None)
    return start - timedelta(seconds=_ZONE_MAX) <= utc < start + timedelta(hours=36)


def _revision_number(text: str) -> int | None:
    """An export "Revision" cell as its number ("1 (reopened)" folds into 1), else None."""
    m = _REVISION.match(" ".join(str(text or "").split()))
    return int(m.group(1)) if m else None


def _same_moment(stored: datetime, exported: datetime) -> bool:
    """`exported` (naive, some time zone) is `stored` (aware): the difference is a whole
    quarter-hour offset of at most 14 h, give or take `_TIME_SLACK`."""
    diff = (stored.astimezone(timezone.utc).replace(tzinfo=None) - exported).total_seconds()
    if abs(diff) > _ZONE_MAX + _TIME_SLACK.total_seconds():
        return False
    rest = diff - round(diff / _ZONE_STEP) * _ZONE_STEP
    return abs(rest) <= _TIME_SLACK.total_seconds()


def _norm_number(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def split_person(token: str) -> tuple[str, str | None]:
    """"Name (Company)" -> (name, company); "Name (Removed)" -> (name, None). The company is
    the last balanced parenthesis, so it may hold parentheses itself ("A (B (C))")."""
    text = token.strip()
    if not text.endswith(")"):
        return text, None
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[i], 0)
        if depth == 0:
            break
    else:
        return text, None
    name, tail = text[:i].strip(), text[i + 1:-1].strip()
    if not name:
        return text, None
    if not tail or tail.casefold() == _REMOVED:
        return name, None
    return name, tail


def _same_person_name(a: str, b: str) -> bool:
    """Two names of one person agree, ACC's "(Removed)" marker and case aside."""
    return norm_label(split_person(a)[0]) == norm_label(split_person(b)[0])


def _list_tokens(cell: str) -> list[str]:
    """Distinct names of a list cell (ACC repeats a reviewer once per task), in order."""
    out, seen = [], set()
    for t in _SPLIT_LIST.split(cell or ""):
        if t and norm_label(t) not in seen:
            seen.add(norm_label(t))
            out.append(t)
    return out


def _attr_labels(attr: dict) -> list[tuple[str, bool]]:
    """(label, removed from the template) of one stored custom attribute's values."""
    values = attr.get("values")
    if values is None:
        values = attr.get("value")
    if values is None:
        return []
    if not isinstance(values, list):
        values = [values]
    out = []
    for v in values:
        if isinstance(v, dict):
            label = cell_text(v.get("value"))
            removed = v.get("isRemoved") is True
        else:
            label, removed = cell_text(v), False
        if label:
            out.append((_value_text(label), removed))
    return out


def _value_text(text: str) -> str:
    """A cell / stored value for comparing: a midnight time reads as its date."""
    return re.sub(r"[T ]00:00(:00(\.0+)?)?(Z|\+00:00)?$", "", text.strip())


# ====================================================================== learning

@dataclass
class Learned:
    rows: int = 0
    joined: int = 0
    unmatched: int = 0
    ambiguous: int = 0
    changed: int = 0           # joined rows whose submittal changed since the export
    names: dict[tuple[str, str], str] = field(default_factory=dict)   # (kind, id) -> name
    user_companies: dict[str, str] = field(default_factory=dict)      # user id -> company
    conflicts: list[str] = field(default_factory=list)
    field_checks: list[dict] = field(default_factory=list)  # [{header, field, status}]
    field_notes: list[str] = field(default_factory=list)
    unused_columns: list[str] = field(default_factory=list)

    def conflict(self, text: str) -> None:
        if len(self.conflicts) < MAX_CONFLICTS and text not in self.conflicts:
            self.conflicts.append(text)

    def note(self, text: str) -> None:
        if len(self.field_notes) < MAX_CONFLICTS and text not in self.field_notes:
            self.field_notes.append(text)


_KIND_WORD = {"user": "person", "company": "company", "role": "role"}


class _Votes:
    def __init__(self):
        self.names: dict[tuple[str, str], Counter] = defaultdict(Counter)
        self.companies: dict[str, Counter] = defaultdict(Counter)

    def add(self, kind: str, pid: str, token: str, *, company_col: bool = False) -> None:
        if kind == "user":
            name, company = split_person(token)
            if company_col:  # "Responsible contractor company": the person's company only
                self.companies[pid][token.strip()] += 1
                return
            if name:
                self.names[(kind, pid)][name] += 1
            if company:
                self.companies[pid][company] += 1
        elif token.strip():
            self.names[(kind, pid)][token.strip()] += 1

    def leader(self, key: tuple[str, str]) -> str | None:
        c = self.names.get(key)
        return c.most_common(1)[0][0] if c else None


def _parties_of(item: Item, role: str) -> list[tuple[str, str]]:
    """Distinct (kind, id) of one slot: list roles; reviewers of the current revision only."""
    out: list[tuple[str, str]] = []
    for p in item.parties:
        if p.get("role") != role or p.get("kind") not in _KIND_WORD or not p.get("id"):
            continue
        if role == "reviewer" and p.get("revision") != item.revision:
            continue
        key = (p["kind"], str(p["id"]))
        if key not in out:
            out.append(key)
    return out


def _pair_list(parties: list[tuple[str, str]], tokens: list[str], votes: _Votes,
               known: Callable[[tuple[str, str]], str | None]) -> None:
    """Pair a list slot with its cell: one party and one name, or all but one known."""
    if not parties or len(parties) != len(tokens):
        return
    if len(parties) == 1:
        votes.add(*parties[0], tokens[0])
        return
    names = {k: known(k) or votes.leader(k) for k in parties}
    open_parties = [k for k in parties if not names[k]]
    used = {f for n in names.values() if n
            for f in (norm_label(n), norm_label(split_person(n)[0]))}
    open_tokens = [t for t in tokens
                   if norm_label(t) not in used and norm_label(split_person(t)[0]) not in used]
    if len(open_parties) == 1 and len(open_tokens) == 1:
        votes.add(*open_parties[0], open_tokens[0])


def _majority(votes: dict, what: Callable, learned: Learned) -> dict:
    out = {}
    for key in sorted(votes, key=str):
        counter = votes[key]
        (label, _), *rest = counter.most_common()
        out[key] = label
        if rest:
            seen = ", ".join(f'"{lab}"' for lab, _ in counter.most_common(4))
            learned.conflict(f"The export names one {what(key)} {seen}; kept \"{label}\"")
    return out


def _classify(headers: list[str], attr_names: set[str]) -> tuple[dict[str, int], list[int]]:
    """(ACC column (folded) -> index, custom column indexes). ACC's column is the first one
    with its folded name, unless it is spelled otherwise than ACC spells it while a custom
    field has that name ("Created By" with no "Created by" before it); every other column,
    a second "Created by" included, is a custom column."""
    builtin: dict[str, int] = {}
    custom: list[int] = []
    attr_folded = {norm_attr_name(n) for n in attr_names}
    for j, h in enumerate(headers):
        f = norm_label(h)
        if not f:
            continue
        acc = f in BUILTIN_HEADERS and f not in builtin
        if acc and norm_attr_name(h) in attr_folded and h.strip() != _ACC_SPELLING[f]:
            acc = False
        if acc:
            builtin[f] = j
        else:
            custom.append(j)
    return builtin, custom


def learn(rows: list[list], items: list[Item], *, people: dict[str, str] | None = None,
          companies: dict[str, str] | None = None, roles: dict[str, str] | None = None
          ) -> Learned:
    """Learn party names and check the custom columns of export `rows` against the stored
    `items` (pure). `people` / `companies` / `roles`: the names the project already has."""
    learned = Learned()
    head = find_header(rows, ID_HEADER)
    if head is None:
        raise ValueError("no header row with a submittal ID or number column")
    h = head[0]
    headers = [cell_text(c) for c in rows[h]]
    body = [r for r in rows[h + 1:] if any(cell_text(c) for c in r)]
    learned.rows = len(body)

    attrs = _stored_attributes(items)
    names_by_attr = {aid: a["names"].most_common(1)[0][0] for aid, a in attrs.items()
                     if a["names"]}
    builtin, custom_cols = _classify(headers, set(names_by_attr.values()))
    col = builtin.get

    # ------------------------------------------------------------------ join
    by_sys: dict[str, list[Item]] = defaultdict(list)
    by_num: dict[str, list[Item]] = defaultdict(list)
    for it in items:
        if it.system_number:
            by_sys[it.system_number].append(it)
        if it.number:
            by_num[_norm_number(it.number)].append(it)

    def cell(cells: list, name: str) -> str:
        j = col(name)
        return cells[j] if j is not None and j < len(cells) else ""

    joined: list[tuple[list, list[str], Item, bool]] = []  # (raw row, texts, item, fresh)
    for r in body:
        texts = [cell_text(r[j]) if j < len(r) else "" for j in range(len(headers))]
        match: list[Item] = []
        sys_no = _system_number(cell(texts, "id"))
        if sys_no:
            match = by_sys.get(sys_no) or []
        number = cell(texts, "number")
        if not match and number and number.casefold() != UNSPECIFIED:
            match = by_num.get(_norm_number(number)) or []
            spec = cell(texts, "spec #")
            if not match and spec:
                match = by_num.get(_norm_number(f"{spec}-{number}")) or []
        if len(match) > 1:
            learned.ambiguous += 1
            continue
        if not match:
            learned.unmatched += 1
            continue
        item = match[0]
        fresh = _fresh(r, texts, item, col)
        if not fresh:
            learned.changed += 1
        joined.append((r, texts, item, fresh))
    learned.joined = len(joined)

    # ------------------------------------------------------------------ parties
    people = dict(people or {})
    known_tables = {"user": people, "company": dict(companies or {}), "role": dict(roles or {})}

    def known(key: tuple[str, str]) -> str | None:
        return known_tables[key[0]].get(key[1])

    votes = _Votes()
    party_cols = [(j, PARTY_COLUMNS[norm_label(headers[j])]) for j in builtin.values()
                  if norm_label(headers[j]) in PARTY_COLUMNS]
    for j, (role, shape, changes) in sorted(party_cols, key=lambda c: c[0]):
        for _, texts, item, fresh in joined:
            if changes and not fresh:
                continue
            text = texts[j] if j < len(texts) else ""
            if not text:
                continue
            if role.startswith("raw:"):
                uid = item.raw.get(role[4:])
                if isinstance(uid, str) and uid.strip():
                    votes.add("user", uid.strip(), text)
                continue
            if role == "subcontractor_company":
                subs = _parties_of(item, "subcontractor")
                if len(subs) == 1:
                    kind, pid = subs[0]
                    if kind == "user":
                        votes.add(kind, pid, text, company_col=True)
                    elif kind == "company":
                        votes.add(kind, pid, text)
                continue
            parties = _parties_of(item, role)
            if shape == "one":
                if len(parties) == 1:
                    votes.add(*parties[0], text)
                continue
            _pair_list(parties, _list_tokens(text), votes, known)

    learned.names = _majority(votes.names, lambda k: _KIND_WORD[k[0]], learned)
    learned.user_companies = _majority(votes.companies, lambda _k: "person's company",
                                       learned)

    # ------------------------------------------------------------------ custom fields
    _check_fields(learned, headers, custom_cols, joined, attrs, names_by_attr)

    learned.unused_columns = [headers[j] for f, j in sorted(builtin.items(), key=lambda x: x[1])
                              if f not in PARTY_COLUMNS and f not in _KEY_COLUMNS]
    return learned


def _fresh(row: list, texts: list[str], item: Item, col) -> bool:
    """The export row shows the submittal as stored: same revision and the same "Updated at"
    (up to the export's time zone; a date-only cell: the same day). A column the export has
    but whose cell is blank or can't be read (when the stored side has the value) is no
    proof: not fresh (only "Created by" is read)."""
    j = col("revision")
    if j is not None and item.revision is not None:
        number = _revision_number(texts[j] if j < len(texts) else "")
        if number is None or number != item.revision:
            return False
    j = col("updated at")
    if j is not None and item.updated_at is not None:
        cell = row[j] if j < len(row) else None
        day = _excel_date_only(cell)
        if day is not None:
            return _same_day(item.updated_at, day)
        exported = _excel_time(cell)
        if exported is None or not _same_moment(item.updated_at, exported):
            return False
    return True


# ---------------------------------------------------------------------- custom fields

def _stored_attributes(items: list[Item]) -> dict[str, dict]:
    """attribute id -> {names: Counter, values: {item id: [labels]}, removed: Counter}."""
    out: dict[str, dict] = {}
    for it in items:
        for attr in it.raw.get("customAttributes") or []:
            if not isinstance(attr, dict) or not attr.get("id"):
                continue
            a = out.setdefault(str(attr["id"]), {"names": Counter(), "values": {},
                                                 "removed": Counter()})
            name = cell_text(attr.get("name"))
            if name:
                a["names"][name] += 1
            labels = _attr_labels(attr)
            if labels:
                a["values"][it.id] = [label for label, _ in labels]
            for label, removed in labels:
                if removed:
                    a["removed"][label] += 1
    return out


def _same_value(cell: str, stored: list[str]) -> bool:
    if norm_label(_value_text(cell)) in (norm_label(", ".join(stored)),
                                         norm_label("; ".join(stored))):
        return True
    tokens = {norm_label(_value_text(t)) for t in _SPLIT_VALUES.split(cell) if t}
    return tokens == {norm_label(v) for v in stored}


def _agreement(j: int, aid: str, joined, attrs) -> tuple[int, int, int]:
    """(agree, compared, distinct cell values) of column `j` and attribute `aid` over the
    rows whose submittal did not change since the export."""
    agree = compared = 0
    distinct: set[str] = set()
    values = attrs[aid]["values"]
    for _, texts, item, fresh in joined:
        if not fresh:
            continue
        cell = _value_text(texts[j]) if j < len(texts) else ""
        stored = values.get(item.id) or []
        if not cell and not stored:
            continue
        compared += 1
        if cell:
            distinct.add(norm_label(cell))
        if cell and stored and _same_value(cell, stored):
            agree += 1
    return agree, compared, len(distinct)


def _check_fields(learned: Learned, headers: list[str], custom_cols: list[int], joined,
                  attrs: dict[str, dict], names_by_attr: dict[str, str]) -> None:
    """Pair each custom column with a stored custom field and say what doesn't fit."""
    by_name: dict[str, list[str]] = defaultdict(list)
    for aid, name in names_by_attr.items():
        by_name[norm_attr_name(name)].append(aid)
    for a in attrs.values():
        if len(a["names"]) > 1:
            current, *older = [n for n, _ in a["names"].most_common()]
            learned.note(f'The ACC field "{current}" is also called '
                         + ", ".join(f'"{n}"' for n in older) + " on some stored submittals")
    for aids in by_name.values():
        if len(aids) > 1:
            learned.note(f'{len(aids)} ACC fields are called "{names_by_attr[aids[0]]}"; '
                         "a column with that name is matched by its values")

    paired_cols: set[int] = set()
    paired_attrs: set[str] = set()

    def check(j: int, aid: str, how: str) -> None:
        header = headers[j]
        name = names_by_attr.get(aid) or UNNAMED_FIELD
        agree, compared, _ = _agreement(j, aid, joined, attrs)
        if compared < MIN_PAIRS:
            status = "few_values"
        elif agree / compared >= MIN_SCORE:
            status = "match" if how == "name" else "by_values"
        else:
            status = "values_differ"
            learned.note(f'Column "{header}" agrees with the ACC field "{name}" on only '
                         f"{agree} of {compared} submittals")
        if how == "values":
            if aid in names_by_attr:
                learned.note(f'Column "{header}" holds the values of the ACC field the stored '
                             f'submittals call "{name}" (renamed in ACC? the next sync reads '
                             "the new name)")
            else:
                learned.note(f'Column "{header}" holds the values of an ACC field without a '
                             "name")
        learned.field_checks.append({"header": header, "field": name, "status": status})
        paired_cols.add(j)
        paired_attrs.add(aid)

    # 1. by name (several fields with the name: the one whose values agree best)
    for j in custom_cols:
        header = headers[j]
        if norm_label(header) in BUILTIN_HEADERS:
            learned.note(f'Column "{header}" has the name of an ACC column; it was read as a '
                         "custom field")
        aids = [a for a in by_name.get(norm_attr_name(header), []) if a not in paired_attrs]
        if len(aids) == 1:
            check(j, aids[0], "name")
        elif len(aids) > 1:
            scored = sorted(((_agreement(j, a, joined, attrs), a) for a in aids),
                            key=lambda s: (-(s[0][0] / s[0][1] if s[0][1] else 0), s[1]))
            (agree, compared, _), best = scored[0]
            if compared >= MIN_PAIRS and agree / compared >= MIN_SCORE:
                check(j, best, "name")
            else:
                learned.note(f'Column "{header}" matches none of the ACC fields with its name '
                             "by its values")
    # 2. by values: a column left over and a field left over whose values agree
    candidates = []
    for j in custom_cols:
        if j in paired_cols:
            continue
        for aid in attrs:
            if aid in paired_attrs:
                continue
            agree, compared, distinct = _agreement(j, aid, joined, attrs)
            # a constant column agrees with any constant field: never trusted by values
            if compared >= MIN_PAIRS and distinct >= 2 and agree / compared >= MIN_SCORE:
                candidates.append((-agree / compared, -agree, j, aid))
    for _, _, j, aid in sorted(candidates):
        if j not in paired_cols and aid not in paired_attrs:
            check(j, aid, "values")
    # 3. what is left
    for j in custom_cols:
        if j not in paired_cols:
            learned.note(f'Column "{headers[j]}" matches no ACC field on the stored submittals '
                         "(a field no stored submittal has a value in)")
    for aid, a in attrs.items():
        if aid not in paired_attrs and a["values"]:
            name = names_by_attr.get(aid)
            what = f'The ACC field "{name}"' if name else "An ACC field without a name"
            learned.note(f"{what} has no column in this export (removed from ACC's template, "
                         "or left out of the export)")
        for label, n in sorted(a["removed"].items()):
            name = names_by_attr.get(aid) or "a field without a name"
            learned.note(f'The option "{label}" of "{name}" was removed from ACC\'s template '
                         f"({n} stored {'submittal still carries' if n == 1 else 'submittals still carry'} it)")


# ====================================================================== apply

def _lookup_name(entry) -> str | None:
    name = entry.get("name") if isinstance(entry, dict) else entry
    return name.strip() if isinstance(name, str) and name.strip() else None


@dataclass
class Plan:
    people: dict[str, str] = field(default_factory=dict)      # user id -> name (merge_people)
    people_companies: dict[str, str] = field(default_factory=dict)  # with a name in `people`
    # people already named in the project who only gain their company (the name untouched:
    # `fill_people_companies`)
    company_only: dict[str, str] = field(default_factory=dict)
    companies: dict[str, dict] = field(default_factory=dict)  # the whole new company_names
    roles: dict[str, dict] = field(default_factory=dict)      # the whole new role_names
    counts: dict[str, int] = field(default_factory=lambda: {
        "peopleNamed": 0, "companiesNamed": 0, "rolesNamed": 0, "peopleCompanies": 0})


def plan_names(learned: Learned, people: dict[str, str], user_companies: dict[str, str],
               lookups: dict) -> Plan:
    """What an apply writes: names only where the project has none (a different known name
    is a conflict, kept), except a company named only by learning (source "learned", the
    lowest rank): the export's name replaces it, as `sync_submittals.build_party_names`
    orders them (payload > admin > export > learned)."""
    plan = Plan()
    tables = {"company": dict(lookups.get("company_names") or {}),
              "role": dict(lookups.get("role_names") or {})}
    for (kind, pid), name in sorted(learned.names.items()):
        if kind == "user":
            have = people.get(pid)
            if not have:
                plan.people[pid] = name
                plan.counts["peopleNamed"] += 1
            elif not _same_person_name(have, name):
                learned.conflict(f'The export calls a person "{name}"; this project knows them '
                                 f'as "{have}" (kept)')
            continue
        table = tables[kind]
        entry = table.get(pid)
        have = _lookup_name(entry)
        learned_only = isinstance(entry, dict) and entry.get("source") == "learned"
        if not have or (learned_only and norm_label(have) != norm_label(name)):
            table[pid] = {"name": name, "source": "export"}
            plan.counts["companiesNamed" if kind == "company" else "rolesNamed"] += 1
        elif norm_label(have) != norm_label(name):
            learned.conflict(f'The export calls a {kind} "{name}"; this project knows it as '
                             f'"{have}" (kept)')
    for uid, company in sorted(learned.user_companies.items()):
        if (user_companies.get(uid) or "").strip():
            continue
        name = plan.people.get(uid) or people.get(uid)
        exported = learned.names.get(("user", uid))
        if not name or (uid not in plan.people and exported
                        and not _same_person_name(exported, name)):
            continue  # a company is stored with a name; never next to a name in doubt
        if uid in plan.people:
            plan.people_companies[uid] = company
        else:  # named already: only the company is written, never the name again
            plan.company_only[uid] = company
        plan.counts["peopleCompanies"] += 1
    if plan.counts["companiesNamed"]:
        plan.companies = tables["company"]
    if plan.counts["rolesNamed"]:
        plan.roles = tables["role"]
    return plan


def _ui_summary(learned: Learned, counts: dict[str, int], dry_run: bool) -> dict:
    def clean(entries: list[dict]) -> list[dict]:
        return [e for e in entries if len(_id_free([str(v) for v in e.values()])) == len(e)]

    return {
        "kind": KIND,
        "dryRun": dry_run,
        "rows": learned.rows,
        "joined": learned.joined,
        "unmatched": learned.unmatched,
        "ambiguous": learned.ambiguous,
        "changed": learned.changed,
        **counts,
        "fieldChecks": clean(learned.field_checks),
        "fieldNotes": _id_free(learned.field_notes),
        "conflicts": _id_free(learned.conflicts),
        "unusedColumns": _id_free(learned.unused_columns),
        # the RFI summary's keys, empty: one preview shape for both kinds
        "fieldsNamed": 0,
        "optionsNamed": 0,
        "columns": [],
        "kept": [],
    }


LockFactory = Callable[[], ContextManager]


def import_submittal_export(path: str | Path, store, project_id: str, dry_run: bool = False,
                            by: str = "import", lock: LockFactory | None = None) -> dict:
    """Read `path`, learn from the stored submittals and (unless `dry_run`) store the names.
    `lock()`: a context manager around the write yielding a falsy value when the submittal
    sync lock never came free (-> `SyncBusy`, nothing written); the lookups are read again
    under it. Returns the CLI summary; its `ui` key is the id-free part for the setup page."""
    rows = read_rows(path, ID_HEADER)
    items = items_from_rows(store.submittal_rederive_rows(project_id))

    def read_known():
        people = store.get_people(project_id)
        lookups = store.get_submittal_lookups(project_id)
        companies = {k: n for k, v in (lookups.get("company_names") or {}).items()
                     if (n := _lookup_name(v))}
        roles = {k: n for k, v in (lookups.get("role_names") or {}).items()
                 if (n := _lookup_name(v))}
        return people, lookups, companies, roles

    people, lookups, companies, roles = read_known()
    learned = learn(rows, items, people=people, companies=companies, roles=roles)
    if dry_run:
        plan = plan_names(learned, people, store.get_companies(project_id), lookups)
        counts = plan.counts
    else:
        with (lock() if lock is not None else contextlib.nullcontext(True)) as held:
            if not held:
                raise SyncBusy("the submittal sync lock never came free")
            people, lookups, _, _ = read_known()
            plan = plan_names(learned, people, store.get_companies(project_id), lookups)
            lists = {}
            if plan.counts["companiesNamed"]:
                lists["company_names"] = plan.companies
            if plan.counts["rolesNamed"]:
                lists["role_names"] = plan.roles
            if lists:
                store.set_submittal_lookups(project_id, lists, now=datetime.now(timezone.utc))
            counts = dict(plan.counts)
            if plan.people:
                # names added or changed: the planned new names
                counts["peopleNamed"] = store.merge_people(project_id, plan.people, "export",
                                                           plan.people_companies or None)
            if plan.company_only:
                # a named person who only gains their company (counts in peopleCompanies)
                store.fill_people_companies(project_id, plan.company_only)
    ui = _ui_summary(learned, counts, dry_run)
    return {
        "file": str(path),
        "kind": KIND,
        "dryRun": dry_run,
        "rows": learned.rows,
        "joined": learned.joined,
        "unmatched": learned.unmatched,
        "ambiguous": learned.ambiguous,
        "changed": learned.changed,
        **counts,
        "namesFound": len(learned.names),
        "conflicts": learned.conflicts,
        "fieldChecks": learned.field_checks,
        "fieldNotes": learned.field_notes,
        "unusedColumns": learned.unused_columns,
        "ui": ui,
    }


def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


CLI_LOCK_WAIT = 300.0
CLI_LOCK_RETRY = 2.0


def main(argv: list[str] | None = None) -> int:
    import time

    from backend import sync_core

    parser = argparse.ArgumentParser(
        prog="python -m backend.import_submittal_export",
        description="Learn company, role and people names from an ACC Submittals log export "
                    "(.xlsx or .csv) and check its custom columns.")
    parser.add_argument("--project", required=True, help="the project id")
    parser.add_argument("file", help="the exported Submittals log (.xlsx, .xlsm or .csv)")
    parser.add_argument("--dry-run", action="store_true", help="report only; store nothing")
    args = parser.parse_args(argv)
    if not Path(args.file).is_file():
        print(f"file not found: {args.file}", file=sys.stderr)
        return 2
    pool = None
    try:
        store, pool = _store_from_env()

        def lock():
            return sync_core.waiting_sync_lock(store, args.project, time.sleep, CLI_LOCK_WAIT,
                                               CLI_LOCK_RETRY, kind=KIND)

        summary = import_submittal_export(args.file, store, args.project,
                                          dry_run=args.dry_run, lock=lock)
    except SyncBusy:
        print("a submittal sync is running; nothing written, run again", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"cannot import {args.file}: {e}", file=sys.stderr)
        return 2
    finally:
        if pool is not None:
            pool.close()
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
