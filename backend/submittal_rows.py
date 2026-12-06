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

Task 9 adds `build_row` (the table row) to this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Mapping

from backend import submittal_parties
from backend.store import SubmittalRow
from backend.submittal_rules import NyaParties, matches

__all__ = ["SubmittalNames", "engine_data", "days_held", "nya_due_date"]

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

    def name(self, kind: str | None, pid: str | None) -> str | None:
        """The party's name; an unnamed one -> "Unnamed company N"; no id -> None."""
        if not kind or not pid:
            return None
        known = self.payload.get((kind, pid))
        if known:
            return known
        table = {"user": self.people, "company": self.companies, "role": self.roles}.get(kind)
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
        lookups = lookups or {}
        people = {str(k): v for k, v in (people or {}).items() if v}
        companies = _lookup_names(lookups.get("company_names"))
        roles = _lookup_names(lookups.get("role_names"))
        payload: dict[tuple[str, str], str] = {}
        seen: set[tuple[str, str]] = set()
        for p in parties:
            if not isinstance(p, dict):
                continue
            kind, pid = p.get("kind"), p.get("id")
            if not kind or not isinstance(pid, str) or not pid:
                continue
            seen.add((kind, pid))
            if p.get("name"):
                payload.setdefault((kind, pid), str(p["name"]).strip())
        tables = {"user": people, "company": companies, "role": roles}
        unnamed: dict[tuple[str, str], int] = {}
        for kind in ("company", "role", "user"):
            nameless = sorted(pid for (k, pid) in seen if k == kind and (k, pid) not in payload
                              and not tables[kind].get(pid))
            for n, pid in enumerate(nameless, start=1):
                unnamed[(kind, pid)] = n
        return cls(people, companies, roles, payload, unnamed, frozenset(nya), today)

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


def _date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    from backend.conditions.fields import pt_date
    return pt_date(value)


def days_held(received, responded, today: date | None) -> int | None:
    """Responded (or today, Pacific date) minus Received, in calendar days (the log's
    `=I-F`); None without Received (or without a today to count to)."""
    start = _date(received)
    if start is None:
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
    current = item.revision
    reviewers = [p for p in row.parties or [] if p.get("role") == "reviewer"
                 and (current is None or p.get("revision") == current)]
    data["reviewers"] = _names(reviewers, names)
    data["receivedByNyaAt"] = _iso(row.received_at)
    data["respondedByNyaAt"] = _iso(row.responded_at)
    data["daysHeld"] = days_held(row.received_at, row.responded_at, names.today)
    data["nyaDueDate"] = nya_due_date(row.revisions, current, names.nya)
    data["attachmentsCount"] = int(row.files_count or 0)
    return data
