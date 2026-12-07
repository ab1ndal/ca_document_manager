"""What the condition engine, search and decision signatures read for one submittal (plan
Task 8; Definitions "What the engine reads"): `engine_data(row, names)`, the stored record JSON
(without `source`) merged with the derived values and the resolved party names. Never the bare
record: it has no reviewers, resolved names, Received / Responded by NYA or Days held.

`SubmittalNames` resolves party names per party kind, built once per condition context (never
per row): users from the payload name, else `store.get_people` (ACC user id -> name); companies
from the payload name, else the `company_names` lookup list; roles from the payload name, else
`role_names`; else "Unnamed person / company / role N" (N = 1-based place of the id among the
kind's unnamed ids, sorted: stable per project). `store.get_companies` is never read here (it
maps a USER id to a company name). `nya` = `submittal_parties.stored_nya_parties` (stored
account parties ∪ setup config), never a source.

`build_row` (Task 9) is the table row built from the same `SubmittalRow` and names: every
built-in field (`submittal_fields.BUILTIN_FIELDS`) in display words, party fields as
`partylist` (`[{name, isNya, ...}]`), never a party, type or response id. `detail` adds the
review rounds and files for the detail panel.
"""
from __future__ import annotations

import functools
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Mapping

from backend import attachments, submittal_fields, submittal_parties, submittal_revisions
from backend.business_days import add_business_days
from backend.store import SubmittalRow
from backend.submittal_rules import STATE_WORDS, NyaParties, matches

__all__ = ["SubmittalNames", "engine_data", "days_held", "nya_due_date", "nya_review_due",
           "SUPERSEDED_BLANK_KEYS", "SUPERSEDED_BLANK_REASON", "build_row",
           "pick_fields", "detail", "ROW_META", "names_key", "state_word", "party_facts",
           "row_facts", "shown_files", "file_word"]

_UNNAMED = {"user": "Unnamed person", "company": "Unnamed company", "role": "Unnamed role"}
_LIST_PARTY_KEYS = ("ballInCourt", "watchers")
_ONE_PARTY_KEYS = ("manager", "subcontractor")


def _lookup_names(raw) -> dict[str, str]:
    out = {}
    for k, v in (raw or {}).items():
        name = v.get("name") if isinstance(v, dict) else v
        if isinstance(name, str) and name.strip():
            out[str(k)] = name.strip()
    return out


@dataclass(frozen=True)
class SubmittalNames:
    """Party names and NYA's parties for one condition context (see the module doc)."""
    people: Mapping[str, str] = field(default_factory=dict)
    companies: Mapping[str, str] = field(default_factory=dict)
    roles: Mapping[str, str] = field(default_factory=dict)
    payload: Mapping[tuple[str, str], str] = field(default_factory=dict)
    unnamed: Mapping[tuple[str, str], int] = field(default_factory=dict)
    nya: NyaParties = frozenset()
    today: date | None = None
    # the project's NYA review time in business days (`submittal_revisions.review_days`)
    review_days: int = submittal_revisions.REVIEW_DAYS_DEFAULT

    def name(self, kind: str | None, pid: str | None) -> str | None:
        """The party's name; an unnamed one -> "Unnamed company N"; no id -> None."""
        if not kind or not pid:
            return None
        known = self.payload.get((kind, pid))
        if known:
            return known
        table = (self.people if kind == "user" else self.companies if kind == "company"
                 else self.roles if kind == "role" else None)
        got = table.get(pid) if table is not None else None
        if got:
            return got
        n = self.unnamed.get((kind, pid))
        return f"{_UNNAMED.get(kind, 'Unnamed party')} {n or 1}"

    def party_name(self, party) -> str | None:
        if not isinstance(party, dict):
            return None
        if party.get("name"):
            return str(party["name"])
        return self.name(party.get("kind"), party.get("id"))

    @classmethod
    def build(cls, *, people: Mapping[str, str] | None = None, lookups: Mapping | None = None,
              parties: Iterable[dict] = (), nya: NyaParties = frozenset(),
              today: date | None = None) -> "SubmittalNames":
        """From stored data: `people` (`get_people`), `lookups` (`get_submittal_lookups`),
        every stored party (list parties and revisions' task parties) for the payload names and
        the stable unnamed numbering."""
        return cls.from_facts(people=people, lookups=lookups, facts=party_facts(parties),
                              nya=nya, today=today)

    @classmethod
    def from_facts(cls, *, people: Mapping[str, str] | None = None,
                   lookups: Mapping | None = None, facts: Iterable[tuple] = (),
                   nya: NyaParties = frozenset(), today: date | None = None,
                   review_days: int = submittal_revisions.REVIEW_DAYS_DEFAULT
                   ) -> "SubmittalNames":
        """`build` from party facts (`party_facts`: `(kind, id, payload name or None)`), so a
        caller can keep each row's facts across builds (`ViewService` keeps them per row
        version) instead of walking every party again. Several payload names for one party:
        the first in sort order (stable whatever the row order)."""
        lookups = lookups or {}
        people = {str(k): v for k, v in (people or {}).items() if v}
        companies = _lookup_names(lookups.get("company_names"))
        roles = _lookup_names(lookups.get("role_names"))
        payload: dict[tuple[str, str], str] = {}
        seen: set[tuple[str, str]] = set()
        for kind, pid, name in sorted(set(facts), key=lambda f: (f[0], f[1], f[2] or "")):
            seen.add((kind, pid))
            if name:
                payload.setdefault((kind, pid), name)
        tables = {"user": people, "company": companies, "role": roles}
        unnamed: dict[tuple[str, str], int] = {}
        for kind in ("company", "role", "user"):
            nameless = sorted(pid for (k, pid) in seen if k == kind and (k, pid) not in payload
                              and not tables[kind].get(pid))
            for n, pid in enumerate(nameless, start=1):
                unnamed[(kind, pid)] = n
        return cls(people, companies, roles, payload, unnamed, frozenset(nya), today,
                   int(review_days))

    @classmethod
    def from_store(cls, store, project_id: str, *, parties: Iterable[dict] | None = None,
                   today: date | None = None) -> "SubmittalNames":
        """One read of each part: people, the lookup lists, NYA's stored parties and (unless
        given) every stored party of the project."""
        if parties is None:
            parties = _stored_parties(store.submittal_rederive_rows(project_id))
        return cls.build(people=store.get_people(project_id),
                         lookups=store.get_submittal_lookups(project_id), parties=parties,
                         nya=submittal_parties.stored_nya_parties(store, project_id),
                         today=today)


def _stored_parties(rows) -> list[dict]:
    out: list[dict] = []
    for item, derived in rows:
        out += list((derived or {}).get("parties") or [])
        for key in _LIST_PARTY_KEYS:
            out += [p for p in (item.data.get(key) or []) if isinstance(p, dict)]
        for key in _ONE_PARTY_KEYS:
            if isinstance(item.data.get(key), dict):
                out.append(item.data[key])
    return out


def row_parties(rows: Iterable[SubmittalRow]) -> list[dict]:
    """Every party of `rows` (for `SubmittalNames.build`)."""
    return _stored_parties((r.item, {"parties": r.parties}) for r in rows)


def party_facts(parties: Iterable[dict]) -> frozenset[tuple[str, str, str | None]]:
    """`(kind, id, payload name or None)` of every usable party (a kind and a string id)."""
    out = set()
    for p in parties:
        if not isinstance(p, dict):
            continue
        kind, pid = p.get("kind"), p.get("id")
        if not kind or not isinstance(pid, str) or not pid:
            continue
        name = str(p["name"]).strip() if p.get("name") else None
        out.add((kind, pid, name or None))
    return frozenset(out)


def row_facts(row: SubmittalRow) -> frozenset[tuple[str, str, str | None]]:
    """`party_facts` of one row (list parties and its stored derived parties)."""
    return party_facts(row_parties((row,)))


def _date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    from backend.conditions.fields import pt_date
    return pt_date(value)


def days_held(received, responded, today: date | None, *,
              superseded: bool = False) -> int | None:
    """Responded (or today, Pacific date) minus Received, in calendar days (the log's
    `=I-F`); None without Received (or without a today to count to). A superseded revision
    without Responded is None (it can't still be held)."""
    start = _date(received)
    if start is None:
        return None
    if superseded and _date(responded) is None:
        return None
    end = _date(responded) or today
    if end is None:
        return None
    return (end - start).days


def nya_due_date(revisions, current: int | None, nya: NyaParties) -> str | None:
    """The earliest due date (ISO date) of an open NYA task in the current revision, else
    None."""
    revs = list(revisions or [])
    if not revs:
        return None
    if current is None:
        rev = max(revs, key=lambda r: r.get("number") if r.get("number") is not None else -1)
    else:
        rev = next((r for r in revs if r.get("number") == current), None)
    dues = []
    for s in (rev or {}).get("steps") or []:
        for t in s.get("tasks") or []:
            if t.get("status") == "completed" or not matches(t.get("party") or {}, nya):
                continue
            d = _date(t.get("dueDate"))
            if d is not None:
                dues.append(d)
    return min(dues).isoformat() if dues else None


@functools.lru_cache(maxsize=1 << 14)
def nya_review_due(received, n: int) -> str | None:
    """Received by NYA (Pacific date) + `n` business days (Mon-Fri, no holidays), ISO date;
    None without Received."""
    start = _date(received)
    return add_business_days(start, int(n)).isoformat() if start is not None else None


# Keys of the open review round that an earlier revision row leaves blank (ACC keeps them only
# for the current round; a past row never carries the current round's value), and the reason
# the table and exports show for each (`_blank`)
SUPERSEDED_BLANK_KEYS = ("responseComment", "sentToReviewAt", "statusLabel", "respondedAt",
                         "dueDate", "managerDueDate", "submitterDueDate", "response",
                         "receivedFromSubmitter", "returnedAt")
SUPERSEDED_BLANK_REASON = "earlier revision: ACC keeps this only for the current review round"
# per-revision values the detail read stores (`revisions[r]`)
_REVISION_KEYS = ("response", "receivedFromSubmitter", "returnedAt")
_ROUND_KEYS = ("responseComment", "sentToReviewAt", "statusLabel", "respondedAt", "dueDate",
               "managerDueDate", "submitterDueDate")


def row_revision(row: SubmittalRow) -> int | None:
    """The revision of a table row (`revision_no`); an item-level row: the item's."""
    return row.revision_no if row.revision_no is not None else row.item.revision


def superseded(row: SubmittalRow) -> bool:
    """An earlier revision row (not the current one); item-level rows never are."""
    return row.revision_no is not None and not row.is_current


def current_revision_of(row: SubmittalRow) -> int:
    """The item's current revision (`submittal_revisions.current_revision`: the source's)."""
    return submittal_revisions.current_revision(row.item.revision, row.revisions)[0]


def _revision_dict(revisions, r) -> dict | None:
    return next((rev for rev in revisions or () if isinstance(rev, dict)
                 and rev.get("number") == r), None)


def _iso(value) -> str | None:
    if value is None:
        return None
    return value.isoformat() if isinstance(value, (datetime, date)) else str(value)


def _names(values, names: SubmittalNames) -> list[str]:
    out: list[str] = []
    for p in values or []:
        n = names.party_name(p)
        if n and n not in out:
            out.append(n)
    return out


def engine_data(row: SubmittalRow, names: SubmittalNames) -> dict:
    """The dict filters, highlights, search and decision signatures read for one submittal:
    the record JSON (no `source`), party fields as resolved names (`ballInCourt`, `reviewers`
    and `watchers` lists; `manager` / `subcontractor` one name), and the derived values
    `receivedByNyaAt`, `respondedByNyaAt` (ISO), `daysHeld`, `nyaDueDate`,
    `attachmentsCount`. Never a party id."""
    item = row.item
    data = {k: v for k, v in (item.data or {}).items() if k != "source"}
    for key in _LIST_PARTY_KEYS:
        data[key] = _names(data.get(key), names)
    for key in _ONE_PARTY_KEYS:
        data[key] = names.party_name(data.get(key))
    current = row_revision(row)
    past = superseded(row)
    if row.revision_no is not None:
        # the revision overlay (plan Definitions): this row's own round values; an earlier
        # row never carries the current round's
        data["revision"] = current
        rev = _revision_dict(row.revisions, current)
        for key in _REVISION_KEYS:
            got = (rev or {}).get(key)
            if got is not None:
                data[key] = got
            elif past:
                data[key] = None
        if past:
            data["state"] = "superseded"
            for key in _ROUND_KEYS:
                data[key] = None
            data["ballInCourt"] = []
    on_current = not past
    reviewers = [p for p in row.parties or [] if p.get("role") == "reviewer"
                 and (current is None or p.get("revision") == current
                      or (on_current and row.revision_no is not None
                          and p.get("revision") is None))]
    data["reviewers"] = _names(reviewers, names)
    data["receivedByNyaAt"] = _iso(row.received_at)
    data["respondedByNyaAt"] = _iso(row.responded_at)
    data["daysHeld"] = days_held(row.received_at, row.responded_at, names.today,
                                 superseded=past)
    data["nyaDueDate"] = nya_due_date(row.revisions, current, names.nya)
    data["nyaReviewDue"] = nya_review_due(row.received_at, names.review_days)
    data["attachmentsCount"] = int(row.files_count or 0)
    data[PACKAGE_ALIASES_KEY] = _package_aliases(item.data or {})
    return data


# the other values a "Package" condition matches besides the stored one: the payload's package
# key and title, so a condition written with a package name (before packages were keyed by
# id) and a record stored with the name (before the same change) still match id conditions
PACKAGE_ALIASES_KEY = "_packageAliases"


def _package_aliases(rec: Mapping) -> list[str]:
    if rec.get("package") in (None, ""):
        return []  # no package: "is empty" holds whatever the payload carries
    raw = ((rec.get("source") or {}).get("raw") or {})
    out: list[str] = []
    for v in (rec.get("package"), raw.get("packageId"), raw.get("packageTitle")):
        v = str(v).strip() if v is not None else ""
        if v and v not in out:
            out.append(v)
    return out


# ---------------------------------------------------------------- table rows (Task 9)

# keys every picked row carries (the RFI `fields.ROW_META` with the submittal number / state)
ROW_META = ("id", "number", "title", "state", "matchedBy", "reason", "signature", "decision",
            "decisionVersion", "decisionStale", "newState", "flags", "revision", "submittalId",
            "revisionLabel", "isCurrentRevision", "currentRevision")
# row meta kept only when set (an earlier revision row's blank keys and why)
BLANK_META = "_blank"
_PARTYLIST_KEYS = ("ballInCourt", "watchers")
UNNAMED_TYPE = "Unnamed type"
UNNAMED_PACKAGE = "Unnamed package"
UNNAMED_RESPONSE = "Unnamed response"
_FILE_WORDS = {
    "submission": "Submission", "for_review": "For review",
    "review_response": "Review response", "final_response": "Final response",
    "previous_submission": "Previous submission", "previous_for_review": "Previous for review",
    "previous_review_response": "Previous review response",
    "previous_final_response": "Previous final response", "other": "Other",
}
_TASK_WORDS = {"not_started": "Not started", "in_progress": "In progress",
               "completed": "Completed", "unknown": "Other"}


def file_word(category) -> str:
    """A neutral file category in the app's words (unknown -> "Other")."""
    return _FILE_WORDS.get(str(category or ""), "Other")


def _stored_name(f: dict) -> str:
    name = f.get("name")
    return name if isinstance(name, str) else ""


def shown_files(files) -> list[dict]:
    """A stored or freshly listed files list (`submittal_derived.files` entries, or the same
    shape built from `source.files`) as the client sees it: `{ref, name, category,
    revision, uploaded}` (`uploaded` False: listed by the source but not uploaded yet, so not
    downloadable and left out of the zip). `ref` is opaque (`attachments.file_refs` over the stored names: the n-th file
    of that name), resolved again against a fresh source listing on download; the source's
    own file id / storage URN never leaves the server. `name`: the shown name (never an
    id-only one: "Attachment N")."""
    entries = [f for f in files or [] if isinstance(f, dict)]
    names = [_stored_name(f) for f in entries]
    shown = attachments.shown_names([{"name": n, "file": n} for n in names])
    refs = attachments.file_refs(names)
    return [{"ref": ref, "name": name, "category": file_word(f.get("category")),
             "revision": f.get("revision"), "uploaded": f.get("uploaded") is not False}
            for f, name, ref in zip(entries, shown, refs)]


def names_key(names: SubmittalNames) -> str:
    """A stable hash of everything `names` resolves (payload / people / company / role names,
    the unnamed numbering, NYA's parties): the submittal row-memo context holds it, so a name
    or NYA-party change re-evaluates every row and nothing else does."""
    def items(m) -> list:
        return sorted([str(k), str(v)] for k, v in (m or {}).items())
    raw = json.dumps([items(names.people), items(names.companies), items(names.roles),
                      items(names.payload), items(names.unnamed),
                      sorted([list(p) for p in names.nya]), int(names.review_days)],
                     separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def state_word(state) -> str:
    """A neutral state in the app's words ("in_review" -> "In review"; unknown -> "Other")."""
    return STATE_WORDS.get(str(state or ""), STATE_WORDS["unknown"])


def _response_word(key, lookups: Mapping) -> str | None:
    """The source's own word for a response key; a key without a stored name -> "Unnamed
    response" (never the key)."""
    if key in (None, ""):
        return None
    got = (lookups.get("responses") or {}).get(key)
    label = got.get("label") if isinstance(got, dict) else got
    return label.strip() if isinstance(label, str) and label.strip() else UNNAMED_RESPONSE


def _type_word(key, lookups: Mapping) -> str | None:
    if key in (None, ""):
        return None
    got = (lookups.get("types") or {}).get(key)
    return got.strip() if isinstance(got, str) and got.strip() else UNNAMED_TYPE


def _package_word(rec: Mapping, lookups: Mapping) -> str | None:
    """The shown package name: the stored lookup's label of the record's package key (ACC
    package titles are not unique, so the record keeps the key), else the title the source
    payload carried, else "Unnamed package" (never the key). A source whose payload holds no
    package key (`packageId`) stores the name itself: shown as it is."""
    key = rec.get("package")
    if key in (None, ""):
        return None
    got = (lookups.get("packages") or {}).get(key)
    if isinstance(got, str) and got.strip():
        return got.strip()
    raw = ((rec.get("source") or {}).get("raw") or {})
    if raw.get("packageId") != key:
        return key
    title = raw.get("packageTitle")
    return title.strip() if isinstance(title, str) and title.strip() else UNNAMED_PACKAGE


def _party_list(values, names: SubmittalNames) -> list[dict]:
    """`[{name, isNya}]` of a list of parties (one entry per distinct name, in order)."""
    out: list[dict] = []
    seen: set[str] = set()
    for p in values or []:
        name = names.party_name(p)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "isNya": matches(p, names.nya)})
    return out


def _current_revision(revisions, current: int | None) -> dict | None:
    revs = [r for r in revisions or [] if isinstance(r, dict)]
    if not revs:
        return None
    if current is None:
        return max(revs, key=lambda r: r.get("number") if r.get("number") is not None else -1)
    return next((r for r in revs if r.get("number") == current), None)


def _reviewers(row: SubmittalRow, names: SubmittalNames, lookups: Mapping) -> list[dict]:
    """`[{name, isNya, response, open}]`: the review tasks of the current revision (in step
    order), else (review rounds not read) the stored reviewer parties of the current
    revision."""
    current = row_revision(row)
    out: list[dict] = []
    rev = _current_revision(row.revisions, current)
    if rev is not None:
        for step in rev.get("steps") or []:
            for t in step.get("tasks") or []:
                party = t.get("party") or {}
                name = names.party_name(party)
                if not name:
                    continue
                entry = {"name": name, "isNya": matches(party, names.nya),
                         "response": _response_word(t.get("response"), lookups),
                         "open": t.get("status") != "completed"}
                if entry not in out:
                    out.append(entry)
        return out
    loose = row.revision_no is not None and not superseded(row)
    for p in row.parties or []:
        if p.get("role") != "reviewer" or (
                current is not None and p.get("revision") != current
                and not (loose and p.get("revision") is None)):
            continue
        name = names.party_name(p)
        entry = {"name": name, "isNya": matches(p, names.nya), "response": None,
                 "open": bool(p.get("open"))}
        if name and entry not in out:
            out.append(entry)
    return out


def build_row(row: SubmittalRow, ctx: Mapping, fields="*", *, data: dict | None = None
              ) -> dict:
    """The table row of one submittal (see the module doc), from one `SubmittalRow` and the
    request context (`ctx["names"]`: `SubmittalNames`; `ctx["lookups"]`: the stored lookup
    lists; `ctx["highlights"]`: the request's highlights, else no flags). `data`: its
    `engine_data` when the caller has it. `fields`: "*" = every key (meta keys present), a
    list = those keys + `ROW_META`, None = the default columns + `ROW_META`."""
    names: SubmittalNames = ctx["names"]
    lookups = ctx.get("lookups") or {}
    item = row.item
    rec = item.data or {}
    if data is None:
        data = engine_data(row, names)
    out: dict = {}
    for f in submittal_fields.BUILTIN_FIELDS:
        out[f["key"]] = data.get(f["key"])
    past = superseded(row)
    revision = row_revision(row)
    out["id"] = row.row_key or item.id
    out["submittalId"] = item.id
    out["number"] = item.number
    out["title"] = item.title if item.title is not None else rec.get("title")
    out["state"] = state_word(data.get("state") if row.revision_no is not None else item.state)
    out["revision"] = revision
    out["revisionLabel"] = (submittal_revisions.submittal_revision_label(item.number, revision)
                            if revision is not None else None)
    out["isCurrentRevision"] = not past
    out["currentRevision"] = current_revision_of(row)
    out["type"] = _type_word(rec.get("type"), lookups)
    out["package"] = _package_word(rec, lookups)
    out["response"] = _response_word(data.get("response"), lookups)
    out["responseComment"] = data.get("responseComment")
    for key in _PARTYLIST_KEYS:
        out[key] = [] if past and key == "ballInCourt" else _party_list(rec.get(key), names)
    out["reviewers"] = _reviewers(row, names, lookups)
    if past:
        blank = {k: SUPERSEDED_BLANK_REASON for k in SUPERSEDED_BLANK_KEYS
                 if data.get(k) in (None, "")}
        if blank:
            out[BLANK_META] = blank
    highlights = ctx.get("highlights")
    out["flags"] = highlights.row(data) if highlights is not None else []
    return pick_fields(out, fields)


def pick_fields(row: dict, fields) -> dict:
    """`fields` "*" -> the whole row with every `ROW_META` key present; a list -> those keys
    plus `ROW_META`; None -> the default columns plus `ROW_META`."""
    if fields == "*":
        out = dict(row)
        for k in ROW_META:
            out.setdefault(k, None)
        return out
    wanted = list(submittal_fields.DEFAULT_SHOWN if fields is None else fields)
    out = {k: row.get(k) for k in wanted}
    for k in ROW_META:
        out[k] = row.get(k)
    if row.get(BLANK_META):
        out[BLANK_META] = row[BLANK_META]
    return out


def detail(row: SubmittalRow, ctx: Mapping, files: list | None, *,
           focus: int | None = None) -> dict:
    """The detail panel's payload: the full row, the source's own status word, every
    revision (oldest first) with its steps and tasks (names, never ids) and the files
    (`shown_files`: `{ref, name, category, revision}`; `ref` is the opaque download
    reference, never shown, never the source's file id; the files of the `focus` revision
    (default: the row's) flagged `thisRevision`), plus `focusRevision` / `currentRevision`.
    `revisions` / `files` None = not read yet ([] = read, none)."""
    focus = row_revision(row) if focus is None else focus
    names: SubmittalNames = ctx["names"]
    lookups = ctx.get("lookups") or {}
    revisions = []
    for rev in sorted((r for r in row.revisions or [] if isinstance(r, dict)),
                      key=lambda r: r.get("number") if r.get("number") is not None else -1):
        steps = []
        for s in rev.get("steps") or []:
            tasks = [{"name": names.party_name(t.get("party") or {}),
                      "isNya": matches(t.get("party") or {}, names.nya),
                      "status": _TASK_WORDS.get(str(t.get("status") or ""), "Other"),
                      "response": _response_word(t.get("response"), lookups),
                      "comment": t.get("responseComment"),
                      "respondedAt": t.get("respondedAt"), "dueDate": t.get("dueDate")}
                     for t in s.get("tasks") or []]
            steps.append({"number": s.get("number"),
                          "status": _TASK_WORDS.get(str(s.get("status") or ""), "Other"),
                          "startedAt": s.get("startedAt"),
                          "completedAt": s.get("completedAt"),
                          "dueDate": s.get("dueDate"), "tasks": tasks})
        revisions.append({"number": rev.get("number"),
                          "response": _response_word(rev.get("response"), lookups),
                          "receivedFromSubmitter": rev.get("receivedFromSubmitter"),
                          "returnedAt": rev.get("returnedAt"), "steps": steps})
    shown = None
    if files is not None:
        shown = shown_files(files)
        for f in shown:
            f["thisRevision"] = focus is not None and f.get("revision") == focus
    return {
        "submittal": build_row(row, ctx, "*"),
        "statusLabel": (None if superseded(row)
                        else (row.item.data or {}).get("statusLabel") or None),
        "revisions": revisions if row.revisions is not None else None,
        "files": shown,
        "hasDetail": row.item.has_detail,
        "focusRevision": focus,
        "currentRevision": current_revision_of(row),
    }
