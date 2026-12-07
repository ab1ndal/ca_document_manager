"""Microsoft Entra users -> the NYA firm list (pure, no I/O).

Two sources give the same `EntraUser`: Microsoft Graph `GET /users` objects (`from_graph`) and the
Entra admin center's "Download users" CSV (`parse_users_csv`). `plan_refresh` compares them with the
stored firm rows and says what to write; the store applies the plan (one transaction, idempotent).

Matching (binding, plan R2.3 / R3.1): object id first. A user with no object id match links by UPN /
mail only to a stored row that has **no** object id and is not left NYA, not "Not NYA staff"
(`excluded`) and not `link_blocked`, and never when that row was created more than a day before the
Entra account (a possible UPN re-use; an Admin answers "Same person / New person"). A user whose only
email match is a left / excluded row is added as a new person and that old row is blocked from email
matching. A CSV never links (`matches_unlinked_row`). A Graph refresh re-links a row whose object id
came from a CSV when a complete list no longer holds that id but holds a user with its UPN.

The refresh only writes Entra-owned fields (`ENTRA_FIELDS`) and Entra state; never the name
override, initials, review state or firm status, never deletes, and marks rows missing only from a
complete list and never more than max(5, half) of the rows with an object id (`missing_guard`).
Counts (`plan_counts`) hold numbers only, never names, emails or ids.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping

GRAPH_SELECT = ("id", "displayName", "givenName", "surname", "userPrincipalName", "mail",
                "accountEnabled", "userType", "jobTitle", "department", "createdDateTime")
GRAPH_PAGE_SIZE = 999  # Graph's maximum; no $filter (R2.3): guests are dropped in from_graph

MAX_TEXT = 200
ENTRA_FIELDS = ("display_name", "given_name", "surname", "upn", "mail", "job_title", "department")
REUSE_GRACE = timedelta(days=1)  # an Entra account created later than the row by more -> ask
MISSING_GUARD_FLOOR = 5

_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# CSV header (folded: lower-case, "[...]" suffix removed, spaces / underscores removed) -> field.
CSV_ALIASES = {
    "objectid": "oid", "id": "oid",
    "userprincipalname": "upn",
    "displayname": "display_name", "name": "display_name",
    "givenname": "given_name", "firstname": "given_name",
    "surname": "surname", "lastname": "surname",
    "mail": "mail", "email": "mail",
    "usertype": "user_type",
    "jobtitle": "job_title",
    "department": "department",
    "accountenabled": "account_enabled",
    "blocksignin": "block_sign_in",  # inverted into account_enabled
    "createddatetime": "created_at",
}
REQUIRED_CSV = {"oid": "Object ID", "upn": "User principal name"}  # field -> the admin center's words
_TRUE = {"yes", "true", "1"}
_FALSE = {"no", "false", "0"}


@dataclass(frozen=True, slots=True)
class EntraUser:
    oid: str
    upn: str
    mail: str
    display_name: str
    given_name: str
    surname: str
    job_title: str
    department: str
    account_enabled: bool | None  # None when the source did not carry it
    user_type: str
    created_at: datetime | None


def _text(value) -> str:
    return str(value if value is not None else "").strip()[:MAX_TEXT]


def _email(value) -> str:
    return _text(value).lower()


def _oid(value) -> str:
    oid = _text(value).lower()
    return oid if _GUID_RE.match(oid) else ""


def _is_guest(user_type: str, upn: str) -> bool:
    return user_type.casefold() == "guest" or "#ext#" in upn


def _when(value) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _user(*, oid, upn, mail, display_name, given_name, surname, job_title, department,
          account_enabled, user_type, created_at) -> EntraUser:
    return EntraUser(oid=oid, upn=upn, mail=_email(mail), display_name=_text(display_name),
                     given_name=_text(given_name), surname=_text(surname),
                     job_title=_text(job_title), department=_text(department),
                     account_enabled=account_enabled, user_type=_text(user_type),
                     created_at=created_at)


def from_graph(obj) -> tuple[EntraUser | None, str | None]:
    """A Graph user object -> `(user, None)`, or `(None, reason)` with reason `no_id` (missing /
    not a GUID), `no_upn` or `guest` (userType Guest or "#ext#" in the UPN; a null userType is a
    member)."""
    if not isinstance(obj, Mapping):
        return None, "no_id"
    oid = _oid(obj.get("id"))
    if not oid:
        return None, "no_id"
    upn = _email(obj.get("userPrincipalName"))
    if not upn:
        return None, "no_upn"
    user_type = _text(obj.get("userType"))
    if _is_guest(user_type, upn):
        return None, "guest"
    enabled = obj.get("accountEnabled")
    return _user(oid=oid, upn=upn, mail=obj.get("mail"), display_name=obj.get("displayName"),
                 given_name=obj.get("givenName"), surname=obj.get("surname"),
                 job_title=obj.get("jobTitle"), department=obj.get("department"),
                 account_enabled=enabled if isinstance(enabled, bool) else None,
                 user_type=user_type, created_at=_when(obj.get("createdDateTime"))), None


# --- CSV -----------------------------------------------------------------------------------------

class CsvFormatError(ValueError):
    """The file cannot be read as an Entra users download: `code` is `missing_columns` (`columns` =
    the required columns it lacks, `found` = the header it has), `too_large` or `bad_encoding`."""

    def __init__(self, code: str, columns: list[str] | None = None, found: list[str] | None = None):
        super().__init__(code)
        self.code = code
        self.columns = list(columns or [])
        self.found = list(found or [])


@dataclass(frozen=True)
class CsvResult:
    users: list[EntraUser]
    skipped: list[tuple[int, str]]  # (file line, reason): bad_object_id | no_upn | guest | duplicate
    ignored_columns: list[str]  # header names read past (their values are never kept)
    warnings: list[str] = field(default_factory=list)  # no_account_enabled
    fields: frozenset[str] = frozenset()  # EntraUser fields the file carries (plan_refresh `fields`)


def _fold_header(name: str) -> str:
    folded = re.sub(r"\[[^\]]*\]\s*$", "", name.strip().lower())
    return re.sub(r"[\s_]+", "", folded)


def _flag(value) -> bool | None:
    text = _text(value).casefold()
    return True if text in _TRUE else False if text in _FALSE else None


def parse_users_csv(data: bytes, *, max_rows: int = 20000, max_bytes: int = 5_000_000) -> CsvResult:
    """The admin center's "Download users" file -> users. UTF-8 with or without BOM, an optional
    leading `version:` line; needs object id and UPN columns. Only the aliased columns are read."""
    if len(data) > max_bytes:
        raise CsvFormatError("too_large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvFormatError("bad_encoding") from None
    offset = 0
    first, sep, rest = text.partition("\n")
    if first.strip().lower().startswith("version:"):
        text, offset = rest, 1
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None) or []
    columns: dict[str, int] = {}
    ignored: list[str] = []
    for i, name in enumerate(header):
        target = CSV_ALIASES.get(_fold_header(name))
        if target and target not in columns:
            columns[target] = i
        elif name.strip():
            ignored.append(name.strip())
    missing = [words for f, words in REQUIRED_CSV.items() if f not in columns]
    if missing:
        raise CsvFormatError("missing_columns", missing, [h.strip() for h in header if h.strip()])

    def cell(row: list[str], name: str) -> str:
        i = columns.get(name)
        return row[i] if i is not None and i < len(row) else ""

    users: list[EntraUser] = []
    skipped: list[tuple[int, str]] = []
    seen: set[str] = set()
    rows = 0
    for row in reader:
        line = reader.line_num + offset
        if not any(c.strip() for c in row):
            continue
        rows += 1
        if rows > max_rows:
            raise CsvFormatError("too_large")
        oid = _oid(cell(row, "oid"))
        upn = _email(cell(row, "upn"))
        user_type = _text(cell(row, "user_type"))
        if not oid:
            skipped.append((line, "bad_object_id"))
            continue
        if not upn:
            skipped.append((line, "no_upn"))
            continue
        if _is_guest(user_type, upn):
            skipped.append((line, "guest"))
            continue
        if oid in seen:
            skipped.append((line, "duplicate"))
            continue
        seen.add(oid)
        if "account_enabled" in columns:
            enabled = _flag(cell(row, "account_enabled"))
        else:
            blocked = _flag(cell(row, "block_sign_in"))
            enabled = None if blocked is None else not blocked
        users.append(_user(oid=oid, upn=upn, mail=cell(row, "mail"),
                           display_name=cell(row, "display_name"),
                           given_name=cell(row, "given_name"), surname=cell(row, "surname"),
                           job_title=cell(row, "job_title"), department=cell(row, "department"),
                           account_enabled=enabled, user_type=user_type,
                           created_at=_when(cell(row, "created_at"))))
    fields = {f for f in columns if f != "block_sign_in"}
    has_enabled = "account_enabled" in columns or "block_sign_in" in columns
    if has_enabled:
        fields.add("account_enabled")
    return CsvResult(users, skipped, ignored, [] if has_enabled else ["no_account_enabled"],
                     frozenset(fields))


# --- review suggestions --------------------------------------------------------------------------

def _domain(email: str) -> str:
    return email.rpartition("@")[2] if "@" in email else ""


def suggest_review(u: EntraUser, *, domains: frozenset[str]) -> tuple[str, str] | None:
    """A suggestion for the Admin's one-time prune, never applied by code: `("leave_out", code)`
    with `no_person_name` (no given name and no surname: rooms, shared mailboxes), `disabled`, or
    `outside_domains` (domains configured and neither UPN nor mail in them); else None."""
    if not u.given_name and not u.surname:
        return "leave_out", "no_person_name"
    if u.account_enabled is False:
        return "leave_out", "disabled"
    if domains and _domain(u.upn) not in domains and _domain(u.mail) not in domains:
        return "leave_out", "outside_domains"
    return None


# --- refresh plan --------------------------------------------------------------------------------

@dataclass(frozen=True)
class FirmRow:
    """What the plan needs of a stored firm person (`firm_people`; `mail` = its `email`)."""
    id: str
    oid: str | None
    upn: str
    mail: str
    display_name: str
    given_name: str
    surname: str
    job_title: str
    department: str
    entra_state: str  # enabled | disabled | missing | unknown
    source: str  # entra | csv | member | manual
    firm_status: str = "active"  # active | inactive | left
    review_state: str = "new"  # new | kept | excluded
    link_blocked: bool = False
    oid_source: str | None = None  # graph | csv | token | member
    created_at: datetime | None = None
    link_candidate_oid: str | None = None


@dataclass
class RefreshPlan:
    adds: list[EntraUser] = field(default_factory=list)  # new "To review" rows
    updates: list[tuple[str, dict]] = field(default_factory=list)  # row id -> changed ENTRA_FIELDS
    links: list[tuple[str, EntraUser]] = field(default_factory=list)  # oid-less row gets this oid
    relinks: list[tuple[str, EntraUser]] = field(default_factory=list)  # csv-oid row gets this oid
    disabled: list[str] = field(default_factory=list)  # row ids: account newly disabled
    enabled: list[str] = field(default_factory=list)  # row ids: disabled account enabled again
    missing: list[str] = field(default_factory=list)  # row ids: not in a complete list any more
    back: list[str] = field(default_factory=list)  # row ids: missing, listed again
    states: dict[str, str] = field(default_factory=dict)  # row id -> new entra_state (every change)
    skipped: dict[str, int] = field(default_factory=dict)  # reason -> count
    ambiguous: list[EntraUser] = field(default_factory=list)  # neither linked nor added
    link_candidates: list[tuple[str, str]] = field(default_factory=list)  # (row id, oid) to confirm
    blocks: list[tuple[str, str]] = field(default_factory=list)  # (old row id, new user's oid)
    suggestions: dict[str, str] = field(default_factory=dict)  # added user's oid -> suggestion code
    seen_oids: list[str] = field(default_factory=list)  # listed users matched or added
    warnings: list[str] = field(default_factory=list)  # codes, sorted


def _keys(*emails: str) -> set[str]:
    return {e for e in emails if e}


def _qualifies(row: FirmRow) -> bool:
    return not row.link_blocked and row.firm_status != "left" and row.review_state != "excluded"


def _changes(row: FirmRow, user: EntraUser, fields: frozenset[str] | None) -> dict:
    return {f: getattr(user, f) for f in ENTRA_FIELDS
            if (fields is None or f in fields) and getattr(user, f) != (getattr(row, f) or "")}


def _target_state(row: FirmRow, user: EntraUser) -> str:
    if user.account_enabled is True:
        return "enabled"
    if user.account_enabled is False:
        return "disabled"
    return "unknown" if row.entra_state == "missing" else row.entra_state


def plan_refresh(existing: Iterable[FirmRow], users: Iterable[EntraUser], *, complete: bool,
                 domains: frozenset[str] = frozenset(), source: str = "graph",
                 fields: frozenset[str] | None = None,
                 skipped: Mapping[str, int] | None = None) -> RefreshPlan:
    """What a refresh writes. `complete` = the whole tenant was read (Graph without a failed page;
    never a CSV); `source` = "graph" | "csv" (a CSV never links or re-links); `fields` = the
    EntraUser fields the source carried (None = all; a CSV without a column never blanks it);
    `skipped` = counts the reader already dropped (guests, bad ids). Deterministic: the same input
    in any order gives the same plan."""
    rows = sorted(existing, key=lambda r: r.id)
    plan = RefreshPlan(skipped=dict(skipped or {}))
    warnings: set[str] = set()

    by_oid = {r.oid: r for r in rows if r.oid}
    listed: dict[str, EntraUser] = {}
    for u in sorted(users, key=lambda u: (u.oid, u.upn, u.mail)):
        if u.oid in listed:
            plan.skipped["duplicate"] = plan.skipped.get("duplicate", 0) + 1
            continue
        listed[u.oid] = u

    matched: dict[str, tuple[FirmRow, EntraUser]] = {}  # row id -> (row, user)
    claims: dict[str, list[tuple[EntraUser, str]]] = {}  # row id -> [(user, "link" | "relink")]
    can_relink = source == "graph" and complete
    for oid, u in listed.items():
        row = by_oid.get(oid)
        if row is not None:
            matched[row.id] = (row, u)
            continue
        keys = _keys(u.upn, u.mail)
        unlinked = [r for r in rows if not r.oid and keys & _keys(r.upn, r.mail)]
        relinkable = [r for r in rows if can_relink and r.oid and r.oid_source == "csv"
                      and r.oid not in listed and _qualifies(r) and u.upn in _keys(r.upn, r.mail)]
        candidates = [(r, "link") for r in unlinked if _qualifies(r)] + \
                     [(r, "relink") for r in relinkable]
        if source == "csv" and any(how == "link" for _, how in candidates):
            plan.skipped["matches_unlinked_row"] = plan.skipped.get("matches_unlinked_row", 0) + 1
            continue
        if len(candidates) > 1:
            plan.ambiguous.append(u)
            warnings.add("ambiguous_link")
            continue
        if candidates:
            r, how = candidates[0]
            claims.setdefault(r.id, []).append((u, how))
            continue
        reused = [r for r in unlinked if not r.link_blocked]
        if reused:  # only left / excluded rows hold this email: a new person, the old row blocked
            warnings.add("upn_reused")
            plan.blocks.extend((r.id, u.oid) for r in reused)
        plan.adds.append(u)

    row_by_id = {r.id: r for r in rows}
    for rid, claimants in claims.items():
        row = row_by_id[rid]
        if len(claimants) > 1:
            plan.ambiguous.extend(u for u, _ in claimants)
            warnings.add("ambiguous_link")
            continue
        u, how = claimants[0]
        if how == "relink":
            plan.relinks.append((rid, u))
        elif u.created_at and row.created_at and u.created_at - row.created_at > REUSE_GRACE:
            plan.ambiguous.append(u)
            plan.link_candidates.append((rid, u.oid))
            warnings.add("upn_reused_candidate")
            continue
        else:
            plan.links.append((rid, u))
        matched[rid] = (row, u)

    for rid, (row, u) in sorted(matched.items()):
        changes = _changes(row, u, fields)
        if changes:
            plan.updates.append((rid, changes))
        target = _target_state(row, u)
        if target != row.entra_state:
            plan.states[rid] = target
        if row.entra_state == "missing":
            plan.back.append(rid)
        if u.account_enabled is False and row.entra_state != "disabled":
            plan.disabled.append(rid)
        if u.account_enabled is True and row.entra_state == "disabled":
            plan.enabled.append(rid)

    if complete and source == "graph":
        with_oid = [r for r in rows if r.oid]
        gone = [r.id for r in with_oid
                if r.oid not in listed and r.id not in matched and r.entra_state != "missing"]
        if len(gone) > max(MISSING_GUARD_FLOOR, len(with_oid) / 2):
            warnings.add("missing_guard")  # a wrong filter or a half-empty answer: flag nobody
        else:
            plan.missing = gone
            plan.states.update((rid, "missing") for rid in gone)

    plan.suggestions = {u.oid: s[1] for u in plan.adds
                        if (s := suggest_review(u, domains=domains))}
    plan.seen_oids = sorted([u.oid for _, u in matched.values()] + [u.oid for u in plan.adds])
    plan.adds.sort(key=lambda u: u.oid)
    plan.ambiguous.sort(key=lambda u: u.oid)
    for name in ("links", "relinks", "link_candidates", "blocks"):
        getattr(plan, name).sort(key=lambda t: (t[0], t[1] if isinstance(t[1], str) else t[1].oid))
    plan.states = dict(sorted(plan.states.items()))
    plan.skipped = dict(sorted(plan.skipped.items()))
    plan.warnings = sorted(warnings)
    return plan


def plan_counts(plan: RefreshPlan) -> dict:
    """Numbers only (logs, audit, UI): never names, emails or ids."""
    return {"adds": len(plan.adds), "links": len(plan.links), "relinks": len(plan.relinks),
            "updates": len(plan.updates), "disabled": len(plan.disabled),
            "enabled": len(plan.enabled), "missing": len(plan.missing), "back": len(plan.back),
            "ambiguous": len(plan.ambiguous), "linkCandidates": len(plan.link_candidates),
            "blocks": len(plan.blocks), "suggestions": len(plan.suggestions),
            "skipped": dict(plan.skipped)}
